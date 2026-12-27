"""`python -m docling_benchmark report` を呼ぶ。"""

import sys

from docling_benchmark.cli import main

sys.exit(main(["report", *sys.argv[1:]]))
