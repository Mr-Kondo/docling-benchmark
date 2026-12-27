"""保存済みの run の report.html を作り直す（先に evaluate する）。"""

import argparse

from docling_benchmark.visualization.report import write_report

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--run", required=True, help="run のフォルダー")
print(write_report(parser.parse_args().run))
