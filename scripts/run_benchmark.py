"""`python -m docling_benchmark run` を呼ぶ。"""

import sys

from docling_benchmark.cli import main

sys.exit(main(["run", *sys.argv[1:]]))
