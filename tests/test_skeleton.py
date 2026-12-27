import subprocess
import sys


def test_importing_the_package_does_not_load_ml_libraries():
    # 親プロセスと単体テストは ML ライブラリなしで動く（設計のパッケージ構成）。
    code = (
        "import sys, docling_benchmark;"
        "print([m for m in ('torch', 'transformers', 'docling') if m in sys.modules])"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_module_help_exits_zero():
    subprocess.run([sys.executable, "-m", "docling_benchmark", "--help"], capture_output=True, check=True)
