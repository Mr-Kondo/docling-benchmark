#!/usr/bin/env bash
# Colab 専用。システムの torch を使う venv に、固定版を入れて確かめる。
set -euo pipefail
cd "$(dirname "$0")/.."
VENV="${VENV:-/content/venv}"

# Colab の python -m venv は ensurepip で失敗するので、uv で作る。
[ -x "$VENV/bin/python" ] || uv venv --seed --system-site-packages --python "$(command -v python3)" "$VENV"
"$VENV/bin/python" -m pip install --no-deps -r requirements-colab.txt
"$VENV/bin/python" -m pip install --no-deps -e .

"$VENV/bin/python" - <<'PY'
import torch, transformers, docling, easyocr  # noqa: F401

import docling_benchmark  # noqa: F401

assert torch.cuda.is_available(), "GPU のランタイムを選んでください"
x = torch.ones(512, 512, device="cuda")
print("ok", torch.__version__, torch.cuda.get_device_name(0), float((x @ x)[0, 0]))
PY
