# ExecuTorch runners (platforms/executorch)

Prebuilt aarch64 runner binaries + their `.cpp` sources, built against
`~/git/executorch/build-x86/` (QNN backend, QAIRT 2.46). Each
`.cpp` is either upstream or a small patch of upstream — diff against the
same-named file under `~/git/executorch/examples/qualcomm/oss_scripts/llama/`
if upstream moves.

| Binary | What | Source |
|---|---|---|
| `qnn_executor_runner` | generic single-graph QNN/HTP runner; persistent stdin mode (`--input_list_path=-`) — one raw file per line → `output_0_0.raw`, `FRAME_READY <n>` on stdout | patched (`qnn_executor_runner.cpp`) |
| `xnnpack_executor_runner` | XNNPACK (CPU) runner, upstream `--server_mode` persistent protocol; RF-DETR projector + decoder | patched (`xnnpack_executor_runner.cpp`) |
| `qnn_llama_runner` | text-only LLM, load-run-exit | upstream |
| `qnn_llm_runner_host` | text LLM, host-side persistent | patched |
| `qnn_multimodal_runner` | VLM/ALM (InternVL3 / SmolVLM / GraniteSpeech), load-run-exit | upstream |
| **`qnn_multimodal_persistent`** | **same as `qnn_multimodal_runner`, but loads once and serves many requests from stdin** | new (`qnn_multimodal_persistent.cpp`) |

