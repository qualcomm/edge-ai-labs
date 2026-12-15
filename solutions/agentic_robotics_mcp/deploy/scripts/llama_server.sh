#!/usr/bin/env bash
# Serve a Gemma GGUF through whichever llama-server this machine has, with the
# native (jinja template) tool calling the client relies on.
set -euo pipefail
server="${LLAMA_SERVER:-}"
if [[ -z "$server" ]]; then
    server="${LLAMA_CPP:-$HOME/git/llama.cpp}/build/bin/llama-server"
    if [[ ! -x "$server" ]]; then
        server="$(command -v llama-server || true)"
    fi
fi
if [[ -z "$server" || ! -x "$server" ]]; then
    echo "llama-server not found. Set LLAMA_SERVER to its path, set LLAMA_CPP to a" \
         "source checkout containing build/bin/llama-server, or put llama-server on PATH." >&2
    exit 1
fi
exec "$server" \
    -m "${GEMMA_GGUF:-$HOME/models/gemma-4-e2b-it-bf16.gguf}" \
    --jinja -ngl "${LLAMA_NGL:-auto}" -c "${LLAMA_CTX:-8192}" --reasoning off \
    --host 127.0.0.1 --port "${LLAMA_PORT:-8080}" "$@"
