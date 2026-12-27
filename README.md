# docling-benchmark

Granite Docling V2、Docling 標準パイプライン、両者のハイブリッドを、同じ入力・正解・指標で比べる実験基盤です。
Google Colab の T4 を想定し、処理は Python、条件の指定と表示は Notebook で行います。

| 方式 | 名前         | 内容                                                             |
| ---- | ------------ | ---------------------------------------------------------------- |
| A    | `granite_v2` | Granite Docling V2（500M。2B に切り替え可）がページ全体を読む    |
| B    | `docling`    | Docling の標準パイプライン（heron レイアウト、TableFormer、OCR） |
| C    | `hybrid`     | B の結果を品質判定し、問題のあるページだけ A で再解析する        |

## Colab で使う

[`notebooks/benchmark.ipynb`](notebooks/benchmark.ipynb) を使います。手順は [docs/colab.md](docs/colab.md) にあります。

[Colab で開く](https://colab.research.google.com/github/Mr-Kondo/docling-benchmark/blob/main/notebooks/benchmark.ipynb)
（非公開リポジトリなので、Colab に GitHub の読み取りを許可します）

## 手元で使う

Python 3.13 と [uv](https://docs.astral.sh/uv/) が必要です。

```bash
uv sync --extra ml
```

```bash
uv run python scripts/run_benchmark.py --input data/dev --ground-truth data/dev/gt
```

初回はモデル（V2 500M、レイアウト、TableFormer、EasyOCR）を取得します。

Mac では `auto` が MPS を選びます。MPS は確かめていないので、CPU を指定してください（V2 は1ページ約10秒）。

```bash
uv run python scripts/run_benchmark.py --input data/dev --ground-truth data/dev/gt --set docling.device=cpu --set granite_v2.device=cpu
```

`--methods docling` のように、方式を絞れます。

### 指標の再計算と報告

```bash
uv run python -m docling_benchmark evaluate --run feedback/runs/<run ID> --ground-truth data/dev/gt
```

```bash
uv run python scripts/generate_report.py --run feedback/runs/<run ID>
```

## 入力と正解

- 入力は、フォルダー直下の PDF、PNG、JPEG、TIFF である。ファイル名（拡張子を除く）が文書の ID になる。
- 正解は `<文書 ID>.json` である。形式は `data/eval/gt/` の例を参照。正解の無い文書は解析だけする。
- `data/eval` と `data/dev` は、`scripts/make_dataset.py`（種 1）で作る合成データである。
  しきい値の調整は `dev` だけで行い、`eval` は比較にだけ使う。

## 出力

`feedback/runs/<run ID>/` に次を残します。

| 場所                         | 内容                                                      |
| ---------------------------- | --------------------------------------------------------- |
| `run.json`                   | 条件、コミット ID、モデルの revision、版、GPU、読込の時間 |
| `pages/<方式>/<文書>/`       | ページごとの状態、時間、メモリ、警告、C の判定ログ        |
| `raw/`、`common/`、`export/` | 原出力、共通形式、Markdown と HTML                        |
| `eval/`                      | ページ別の指標（`pages.csv`）と集計（`summary.csv`）      |
| `report/report.html`         | 集計表（全体、デジタルとスキャン別）、グラフ、失敗の一覧  |
| `logs/`                      | 方式ごとの実行ログ                                        |

ページの状態は `ok`、`partial`、`failed`、`unsupported`（未対応の形式）で、評価の無いページと分けて数えます。
同じ `--run-id` と条件で実行すると、終わっていないページだけを処理します。

## 設定

[`configs/`](configs/) の YAML を使います。`--set 区分.キー=値` で上書きできます。

```bash
uv run python scripts/run_benchmark.py --set granite_v2.model_size=2b --set granite_v2.dtype=float16
```

## 開発

```bash
uv run ruff check
```

```bash
uv run pytest
```

実モデルの結合テストは、`RUN_MODEL_TESTS=1` を付けて実行します。
仕様、設計、計画、記録は [`works/`](works/README.md) にあります。

## 制限

- Colab の T4 での比較と 2B モデルは、まだ実機で確かめていない。
- データは小さい合成文書である（eval 12ページ）。結果を実際の業務文書に当てはめるには、追加の評価が必要である。
- Colab の T4 は BF16 を使えないので、既定は float32 である。
- A の速度と精度は、ページの描画の DPI（既定 144）で変わる。
- Tesseract への切り替え（`docling.ocr_engine=tesseract`）は、実機で確かめていない。
