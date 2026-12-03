/*
 * Copyright (c) Qualcomm Innovation Center, Inc.
 * All rights reserved.
 *
 * This source code is licensed under the BSD-style license found in the
 * LICENSE file in the root directory of this source tree.
 */

/**
 * @file
 *
 * Persistent variant of qnn_multimodal_runner.
 *
 * The upstream qnn_multimodal_runner loads the encoder / token-embedding /
 * decoder .pte files, initializes the QNN HTP contexts, allocates the KV cache,
 * runs ONE generation, and exits. Re-launching it per request re-pays ~2-3s of
 * model/context load every time.
 *
 * This binary loads everything ONCE, then serves many independent requests from
 * stdin -- one request per line -- keeping the Modules, QNN contexts, KV cache
 * and tokenizer warm across all of them. Each request calls
 * QNNMultimodalRunner::reset() first so it is a fresh inference, not a
 * continuation of the previous conversation.
 *
 * Same fixed-workspace / stdin-trigger pattern as the persistent
 * qnn_executor_runner in platforms/ventuno_q/runners/.
 *
 * ---- Protocol -------------------------------------------------------------
 * stdout, on startup once the model is warm:
 *     READY
 * Then, per request line on stdin (fields TAB-separated):
 *     <image_spec>\t[prompt]\t[seq_len]
 *       image_spec : path to a preprocessed image tensor .raw file, OR a path
 *                    to an input_list.txt whose (space-separated) entries are
 *                    such .raw files. A ".raw" suffix picks the direct path.
 *       prompt     : optional; defaults to --prompt. May contain spaces (but
 *                    not tabs). "<image>" is prepended automatically if absent.
 *       seq_len    : optional int; defaults to --seq_len.
 * Response on stdout, one line, after the generated text has been written to
 * --output_path (truncated + rewritten each request):
 *     RESULT_READY <n> tokens=<generated> tps=<decode_tokens_per_sec>
 *   or, on a bad/missing input file (no abort, keep serving):
 *     RESULT_ERROR <n> <reason>
 * ET_LOG diagnostics and the human-readable generated text both go to stderr.
 * Loop ends on stdin EOF.
 */

#include <executorch/backends/qualcomm/runtime/QnnExecuTorch.h>
#include <executorch/examples/qualcomm/oss_scripts/llama/runner/multimodal_runner/chat_template.h>
#include <executorch/examples/qualcomm/oss_scripts/llama/runner/multimodal_runner/encoder.h>
#include <executorch/examples/qualcomm/oss_scripts/llama/runner/multimodal_runner/multimodal_runner.h>
#include <executorch/examples/qualcomm/oss_scripts/llama/runner/multimodal_runner/utils.h>
#include <executorch/extension/llm/runner/audio.h>
#include <executorch/extension/llm/runner/image.h>
#include <executorch/extension/llm/runner/irunner.h>
#include <executorch/extension/llm/runner/multimodal_input.h>
#include <executorch/runtime/platform/log.h>
#include <gflags/gflags.h>

#include <unistd.h>

#include <cstdint>
#include <cstdio>
#include <fstream>
#include <iostream>
#include <numeric>
#include <string>
#include <vector>

using executorch::aten::ScalarType;
using executorch::extension::llm::Audio;
using executorch::extension::llm::Image;
using ::executorch::extension::llm::make_audio_input;
using ::executorch::extension::llm::make_image_input;
using ::executorch::extension::llm::make_text_input;
using executorch::extension::llm::MultimodalInput;
using executorch::runtime::MethodMeta;
using executorch::runtime::Result;

// Model paths
DEFINE_string(
    tok_embedding_path,
    "tok_embedding.pte",
    "Path to tok_embedding model serialized in flatbuffer format.");
DEFINE_string(
    encoder_path,
    "encoder.pte",
    "Path to vision encoder model serialized in flatbuffer format.");
DEFINE_string(
    decoder_path,
    "decoder.pte",
    "Path to decoder model serialized in flatbuffer format.");

DEFINE_string(tokenizer_path, "tokenizer.bin", "Tokenizer path.");
DEFINE_string(
    output_path,
    "outputs.txt",
    "Where the generated text of the *most recent* request is written "
    "(truncated + rewritten each request).");
DEFINE_string(
    performance_output_path,
    "/dev/null",
    "Where the multimodal runner writes its per-generate inference-speed line "
    "(overwritten each request). /dev/null to discard.");

// Model configuration
DEFINE_string(
    decoder_model_version,
    "internvl3",
    "The decoder model version (internvl3 / smolvlm / granite_speech / ...).");
DEFINE_string(
    prompt,
    "Describe this image.",
    "Default text prompt, used when a request line omits its prompt field.");
DEFINE_string(system_prompt, "", "System prompt for the model.");

// Generation parameters
DEFINE_double(
    temperature,
    0.0f,
    "Temperature; 0 = greedy argmax (deterministic).");
DEFINE_int32(
    seq_len,
    512,
    "Default total tokens (prompt + output) when a request omits its seq_len field.");
DEFINE_int32(
    eval_mode,
    1,
    "0: TokenGenerator(kv) / 1: HybridMode (prefill+kv) / 2: Lookahead Decoding");
DEFINE_bool(shared_buffer, false, "Use zero-copy shared buffers.");

// Lookahead decoding parameters
DEFINE_int32(ngram, 0, "[Lookahead] n-gram size.");
DEFINE_int32(window, 0, "[Lookahead] window size.");
DEFINE_int32(gcap, 0, "[Lookahead] max speculations.");

DEFINE_bool(
    stream,
    false,
    "Stream generated tokens to stdout as they are produced. Per request the "
    "runner then emits: 'RESULT_STREAM <n>' on its own line, then the raw "
    "answer text (generated tokens only -- prompt echo is disabled), then "
    "'\\nRESULT_READY <n> tokens=<g> tps=<x>' (RESULT_READY always starts a "
    "line). Without --stream, only the terminal RESULT_READY / RESULT_ERROR "
    "line is printed and the full text goes to --output_path.");

namespace {

// The multimodal runner + ExecuTorch print diagnostics ("PyTorchObserver ...",
// rpcmem chatter, etc.) to C stdout via printf. To keep the protocol stream on
// stdout clean, main() dups the real stdout to g_protocol_fd and then points
// fd 1 at stderr, so ALL of that chatter is diverted to stderr and only these
// explicit protocol writes reach the driver.
int g_protocol_fd = -1;

void emit(const char* data, size_t n) {
  if (g_protocol_fd < 0) {
    return;
  }
  size_t off = 0;
  while (off < n) {
    ssize_t w = ::write(g_protocol_fd, data + off, n - off);
    if (w <= 0) {
      break;
    }
    off += static_cast<size_t>(w);
  }
}
void emit(const std::string& s) {
  emit(s.data(), s.size());
}

std::vector<std::string> split_tabs(const std::string& line) {
  std::vector<std::string> out;
  size_t start = 0;
  while (true) {
    size_t tab = line.find('\t', start);
    if (tab == std::string::npos) {
      out.push_back(line.substr(start));
      break;
    }
    out.push_back(line.substr(start, tab - start));
    start = tab + 1;
  }
  return out;
}

// Expected byte size of one encoder input tensor (float32).
std::streamsize expected_input_bytes(const std::vector<int32_t>& size) {
  size_t n = std::accumulate(
      size.begin(), size.end(), size_t{1}, std::multiplies<size_t>());
  return static_cast<std::streamsize>(n * sizeof(float));
}

// Validate a .raw file matches the encoder's expected input size, so we can
// report RESULT_ERROR instead of aborting inside load_image()'s ET_CHECK.
bool raw_file_ok(
    const std::string& path,
    std::streamsize expected_bytes,
    std::string& reason) {
  std::ifstream f(path, std::ios::binary | std::ios::ate);
  if (!f.is_open()) {
    reason = "cannot_open:" + path;
    return false;
  }
  std::streamsize sz = f.tellg();
  if (sz != expected_bytes) {
    reason = "size_mismatch:" + path + ":got_" + std::to_string(sz) + "_want_" +
        std::to_string(expected_bytes);
    return false;
  }
  return true;
}

} // namespace

int main(int argc, char** argv) {
  gflags::ParseCommandLineFlags(&argc, &argv, true);

  // Keep the protocol stream (READY / RESULT_* / streamed tokens) clean:
  // stash the real stdout, then redirect fd 1 -> stderr so every printf /
  // std::cout the runner and ExecuTorch emit ("PyTorchObserver ...", rpcmem
  // notices, ...) goes to stderr instead of the driver's pipe.
  g_protocol_fd = dup(STDOUT_FILENO);
  ::fflush(stdout);
  dup2(STDERR_FILENO, STDOUT_FILENO);

  ET_LOG(Info, "Load Encoder:        %s", FLAGS_encoder_path.c_str());
  auto encoder = std::make_unique<executorch::extension::Module>(
      FLAGS_encoder_path.c_str(),
      executorch::extension::Module::LoadMode::MmapUseMlockIgnoreErrors);
  ET_LOG(Info, "Load Token Embedding: %s", FLAGS_tok_embedding_path.c_str());
  auto tok_embedding = std::make_unique<executorch::extension::Module>(
      FLAGS_tok_embedding_path.c_str(),
      executorch::extension::Module::LoadMode::MmapUseMlockIgnoreErrors);
  ET_LOG(Info, "Load Text Decoder:   %s", FLAGS_decoder_path.c_str());
  auto text_decoder = std::make_unique<executorch::extension::Module>(
      FLAGS_decoder_path.c_str(),
      executorch::extension::Module::LoadMode::MmapUseMlockIgnoreErrors);

  example::QNNMultimodalRunner runner(
      std::move(encoder),
      std::move(tok_embedding),
      std::move(text_decoder),
      FLAGS_decoder_model_version.c_str(),
      FLAGS_tokenizer_path.c_str(),
      /*dump_logits_path=*/"",
      FLAGS_performance_output_path.c_str(),
      FLAGS_temperature,
      FLAGS_eval_mode,
      FLAGS_shared_buffer,
      FLAGS_ngram,
      FLAGS_window,
      FLAGS_gcap);

  auto model_version = runner.get_model_version().get();
  const example::Modality modality = example::modality_of(model_version);

  // Warm up: force the full load path (QNN context deserialize + "level=1
  // optimization" + KV cache allocation) now, so the first real request is
  // as fast as every subsequent one.
  ET_CHECK_MSG(
      runner.load() == executorch::runtime::Error::Ok,
      "runner.load() failed");

  Result<MethodMeta> method_meta = runner.get_encoder_method_meta();
  auto input_meta = method_meta->input_tensor_meta(0);
  std::vector<int32_t> expected_size(
      input_meta->sizes().begin(), input_meta->sizes().end());
  ScalarType expected_dtype = input_meta->scalar_type();
  const std::streamsize expected_bytes = expected_input_bytes(expected_size);

  executorch::extension::llm::GenerationConfig base_config;
  base_config.echo = true;
  base_config.ignore_eos = false;
  base_config.max_new_tokens = -1;
  base_config.warming = false;
  base_config.temperature = static_cast<float>(FLAGS_temperature);
  base_config.num_bos = 0;
  base_config.num_eos = 0;

  emit("READY\n");
  ET_LOG(Info, "qnn_multimodal_persistent ready; waiting on stdin");

  std::string line;
  int req = 0;
  while (std::getline(std::cin, line)) {
    if (!line.empty() && line.back() == '\r') {
      line.pop_back();
    }
    if (line.empty()) {
      continue;
    }
    const int idx = req++;

    std::vector<std::string> fields = split_tabs(line);
    const std::string image_spec = fields[0];
    std::string user_prompt =
        (fields.size() > 1 && !fields[1].empty()) ? fields[1] : FLAGS_prompt;
    int seq_len = FLAGS_seq_len;
    if (fields.size() > 2 && !fields[2].empty()) {
      try {
        seq_len = std::stoi(fields[2]);
      } catch (...) {
        emit("RESULT_ERROR " + std::to_string(idx) + " bad_seq_len:" +
             fields[2] + "\n");
        continue;
      }
    }

    // Resolve the image spec to a list of .raw files.
    std::vector<std::string> raw_files;
    if (image_spec.size() >= 4 &&
        image_spec.compare(image_spec.size() - 4, 4, ".raw") == 0) {
      raw_files = {image_spec};
    } else {
      std::ifstream probe(image_spec);
      if (!probe.is_open()) {
        emit("RESULT_ERROR " + std::to_string(idx) +
             " cannot_open_list:" + image_spec + "\n");
        continue;
      }
      raw_files = example::load_raw_files(image_spec.c_str());
    }
    if (raw_files.empty()) {
      emit("RESULT_ERROR " + std::to_string(idx) + " no_raw_files\n");
      continue;
    }

    // Validate every raw file up-front (avoid load_image() ET_CHECK abort).
    bool inputs_ok = true;
    std::string reason;
    if (modality == example::Modality::kVision) {
      for (const auto& rf : raw_files) {
        if (!raw_file_ok(rf, expected_bytes, reason)) {
          inputs_ok = false;
          break;
        }
      }
    }
    if (!inputs_ok) {
      emit("RESULT_ERROR " + std::to_string(idx) + " " + reason + "\n");
      continue;
    }

    // Build the message exactly like qnn_multimodal_runner does: prepend
    // "<image>" if missing, apply the model chat template, split the
    // formatted prompt around the image token.
    std::vector<std::string> prompts_vec = {user_prompt};
    std::vector<std::string> no_audio;
    std::vector<Message> messages =
        prepare_messages(prompts_vec, raw_files, no_audio);

    std::vector<char> buf;
    buf.reserve(static_cast<size_t>(5) * seq_len);
    if (FLAGS_stream) {
      // Marker so the driver switches to raw-byte read mode; the answer text
      // follows immediately, terminated by a line starting "RESULT_READY <n>".
      emit("RESULT_STREAM " + std::to_string(idx) + "\n");
    }
    auto token_cb = [&](const std::string& piece) {
      buf.insert(buf.end(), piece.begin(), piece.end());
      if (FLAGS_stream) {
        emit(piece.data(), piece.size());
      }
    };

    // Stats has a const member so it isn't copy-assignable -- pull out just
    // the fields we report.
    int64_t gen_tokens = 0;
    long first_token_ms = 0;
    long inference_end_ms = 0;
    auto stats_cb = [&](const executorch::llm::Stats& s) {
      gen_tokens = s.num_generated_tokens;
      first_token_ms = s.first_token_ms;
      inference_end_ms = s.inference_end_ms;
    };

    executorch::extension::llm::GenerationConfig config = base_config;
    config.seq_len = seq_len;
    // In streaming mode, suppress the echoed prompt so only generated tokens
    // reach the driver. (dispatch_inputs strips the <image> token, so the
    // echoed prefix isn't exactly formatted_prompt -- cleanest to just not
    // echo.) --output_path is then answer-only for this request too.
    config.echo = FLAGS_stream ? false : base_config.echo;

    for (const Message& msg : messages) {
      std::vector<MultimodalInput> inputs;
      if (modality == example::Modality::kAudio) {
        for (const std::string& fp : msg.files_path) {
          Audio audio;
          example::load_audio(fp, audio, expected_size, expected_dtype);
          inputs.emplace_back(make_audio_input(audio));
        }
      } else { // kVision
        for (const std::string& fp : msg.files_path) {
          Image image;
          example::load_image(fp, image, expected_size, expected_dtype);
          inputs.emplace_back(make_image_input(image));
        }
      }
      std::string formatted_prompt =
          apply_chat_template(msg.text, FLAGS_system_prompt, model_version);
      inputs.emplace_back(make_text_input(formatted_prompt));
      inputs = dispatch_inputs(inputs, formatted_prompt);

      runner.reset(); // fresh, independent inference
      runner.generate(inputs, config, token_cb, stats_cb);
    }

    // Persist the text of this request.
    {
      std::ofstream fout(FLAGS_output_path.c_str(), std::ios::trunc);
      fout.write(buf.data(), static_cast<std::streamsize>(buf.size()));
    }

    // Human-readable echo to stderr.
    ET_LOG(
        Info,
        "[req %d] %.*s",
        idx,
        static_cast<int>(buf.size()),
        buf.data());

    double tps = 0.0;
    if (gen_tokens > 1 && inference_end_ms > first_token_ms) {
      tps = 1000.0 * (gen_tokens - 1) /
          static_cast<double>(inference_end_ms - first_token_ms);
    }
    // In streaming mode the last token usually has no trailing newline, so
    // start RESULT_READY on a fresh line.
    char rr[128];
    std::snprintf(
        rr,
        sizeof(rr),
        "%sRESULT_READY %d tokens=%lld tps=%.4g\n",
        FLAGS_stream ? "\n" : "",
        idx,
        static_cast<long long>(gen_tokens),
        tps);
    emit(rr);
  }

  ET_LOG(Info, "stdin closed; qnn_multimodal_persistent exiting after %d req", req);
  return 0;
}
