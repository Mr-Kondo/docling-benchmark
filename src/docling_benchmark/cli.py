"""`python -m docling_benchmark` のコマンド。"""

import argparse
import logging
import sys
from pathlib import Path

from . import runner
from .config import METHODS, ConfigError, load_config
from .evaluation.aggregate import evaluate_run
from .visualization.report import write_report

# run の引数と、上書きする benchmark 区分のキー。
_PATHS = {"input": "input_dir", "ground_truth": "ground_truth_dir", "output": "output_dir", "mirror": "mirror_dir"}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m docling_benchmark", description="文書解析の方式の比較検証")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="方式ごとに worker を起動して比較する")
    run.add_argument("--config", default="configs/benchmark.yaml")
    run.add_argument("--run-id", help="同じ ID の run を再開する")
    run.add_argument("--methods", nargs="+", choices=METHODS)
    for name in _PATHS:
        run.add_argument(f"--{name.replace('_', '-')}")
    run.add_argument("--set", action="append", default=[], dest="overrides", metavar="区分.キー=値")
    evaluate = commands.add_parser("evaluate", help="指標を再計算する")
    evaluate.add_argument("--run", required=True)
    evaluate.add_argument("--ground-truth", required=True)
    report = commands.add_parser("report", help="report/report.html を作り直す（先に evaluate する）")
    report.add_argument("--run", required=True)
    worker = commands.add_parser("worker", help="内部用: 1方式を処理する")
    worker.add_argument("--run", required=True)
    worker.add_argument("--method", required=True, choices=METHODS)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        if args.command == "worker":
            return runner.run_worker(Path(args.run), args.method)
        if args.command == "evaluate":
            evaluate_run(Path(args.run), Path(args.ground_truth))
            return 0
        if args.command == "report":
            if not (Path(args.run) / "eval" / "summary.csv").is_file():
                raise ConfigError(f"先に evaluate してください: {args.run}")
            print(write_report(args.run))
            return 0
        config = load_config(Path(args.config), args.overrides)
        for name, key in _PATHS.items():
            if getattr(args, name) is not None:
                config["benchmark"][key] = getattr(args, name)
        if args.methods:
            config["benchmark"]["methods"] = args.methods
        return runner.run(config, args.run_id)
    except ConfigError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 2
