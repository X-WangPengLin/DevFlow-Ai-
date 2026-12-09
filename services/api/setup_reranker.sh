#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)"
dir="$root/data/models/mmarco-minilm-arm64"
python="$root/data/models/rerank-venv/bin/python"
revision=1427fd652930e4ba29e8149678df786c240d8825
mkdir -p "$dir"

fetch() {
  local file="$1" expected="$2" target="$dir/${1##*/}"
  if [[ -f "$target" ]] && printf '%s  %s\n' "$expected" "$target" | shasum -a 256 -c --status; then
    return
  fi
  curl --fail --location --retry 2 --max-time 400 --silent --show-error \
    "https://huggingface.co/cross-encoder/mmarco-mMiniLMv2-L12-H384-v1/resolve/$revision/$file" -o "$target.part"
  printf '%s  %s\n' "$expected" "$target.part" | shasum -a 256 -c
  mv "$target.part" "$target"
}

fetch onnx/model_qint8_arm64.onnx 1825907d6c1a9001ff78124780bbde20a614a8c3df3b63409cf3c72c6fe5c8b4
fetch tokenizer.json 62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626
if [[ ! -x "$python" ]]; then uv venv --python 3.12 "$(dirname "$python")"; fi
uv pip install --python "$python" -r "$root/services/api/requirements-rerank-arm64.txt"
