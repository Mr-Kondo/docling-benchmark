# docling-benchmark

Granite Docling V2、Docling 標準パイプライン、両者のハイブリッドを、同じ入力・正解・指標で比べる実験基盤です。
Google Colab の T4 を想定しています。処理は Python にまとめ、条件の指定と結果の表示は Notebook で行います。

| 方式 | 名前         | 内容                                                             |
| ---- | ------------ | ---------------------------------------------------------------- |
| A    | `granite_v2` | Granite Docling V2（500M。2B に切り替え可）がページ全体を読む    |
| B    | `docling`    | Docling の標準パイプライン（heron レイアウト、TableFormer、OCR） |
| C    | `hybrid`     | B の結果を品質で判定し、問題のあるページだけ A で再解析する      |

関連リンク: [Docling](https://github.com/docling-project/docling)、Granite Docling V2（[500M](https://huggingface.co/ibm-granite/granite-docling-v2-500m)、[2B](https://huggingface.co/ibm-granite/granite-docling-v2-2b)）

## Colab で使う

[`notebooks/benchmark.ipynb`](notebooks/benchmark.ipynb) を使います。詳しい手順は [docs/colab.md](docs/colab.md) にまとめています。

[Colab で開く](https://colab.research.google.com/github/Mr-Kondo/docling-benchmark/blob/main/notebooks/benchmark.ipynb)

公開リポジトリの取得に token は要りません。非公開のコピーを使う場合は、Colab の Secrets に `GITHUB_TOKEN` を登録し、この Notebook からの読み取りを許可してください（手順は [docs/colab.md](docs/colab.md)）。

## 実測結果（T4）

合成データ12ページ（`eval`。デジタル6、走査6）の結果です（CER と秒/ページは平均）。条件と全指標は [records/006](works/records/006-colab-results.md)、方式の選び方は [records/007](works/records/007-extension-decision.md) にまとめています。

| 方式 | CER（デジタル） | CER（走査） | 秒/ページ | VRAM の割当ピーク |
| ---- | --------------- | ----------- | --------- | ----------------- |
| A    | 0.011           | 0.018       | 11.4      | 2404 MiB          |
| B    | 0.174           | 0.578       | 1.3       | 1661 MiB          |
| C    | 0.174           | 0.018       | 7.1       | 3745 MiB          |

- 走査ページは A の方が正確でした。デジタルページは B の方が速く、表の指標も少し高めですが、2段組などでは読み順を誤ることがあります。そのためデジタル全体の CER は A より高くなっています。
- 今回のデータでは、C は走査ページだけで A を呼び出しました。
- 変換時間だけの試算では、デジタルページが全体の約15%を超えると C が A より速くなります（モデルの読み込み時間を除き、デジタルページで A を呼ばない前提です）。

## 手元で使う

Python 3.13 と [uv](https://docs.astral.sh/uv/) が必要です。

```bash
uv sync --extra ml
```

```bash
uv run python scripts/run_benchmark.py --input data/dev --ground-truth data/dev/gt
```

初回はモデル（V2 500M、レイアウト、TableFormer、EasyOCR）を取得します。

Mac では `device` の既定値（`auto`）が MPS を選びます。MPS での動作は確かめていないため、CPU を指定してください（V2 は1ページあたり約10秒です）。

```bash
uv run python scripts/run_benchmark.py --input data/dev --ground-truth data/dev/gt --set docling.device=cpu --set granite_v2.device=cpu
```

`--methods docling` のように指定すると、実行する方式を絞れます。

### 指標の再計算と報告

指標の再計算と HTML レポートの作成は、次のコマンドで行います。

```bash
uv run python -m docling_benchmark evaluate --run feedback/runs/<run ID> --ground-truth data/dev/gt
```

```bash
uv run python scripts/generate_report.py --run feedback/runs/<run ID>
```

## 入力と正解

- 入力はフォルダー直下の PDF、PNG、JPEG、TIFF です。ファイル名（拡張子を除く）が文書の ID になります。
- 正解データは `<文書 ID>.json` です。形式は `data/eval/gt/` の例を参照してください。正解が無い文書は解析だけ行います。
- `data/eval` と `data/dev` は、`scripts/make_dataset.py`（`--seed 1`）で作る合成データです。しきい値の調整は `dev` だけで行い、`eval` は比較にだけ使います。

## 出力

`feedback/runs/<run ID>/` に次のファイルを保存します。

| 場所                         | 内容                                                        |
| ---------------------------- | ----------------------------------------------------------- |
| `run.json`                   | 条件、コミット ID、モデルの revision、版、GPU、読み込み時間 |
| `pages/<方式>/<文書>/`       | ページごとの状態、時間、メモリ、警告、C の判定ログ          |
| `raw/`、`common/`、`export/` | 原出力、共通形式、Markdown と HTML                          |
| `eval/`                      | ページ別の指標（`pages.csv`）と集計（`summary.csv`）        |
| `report/report.html`         | 集計表（全体、デジタルと走査別）、グラフ、失敗の一覧        |
| `logs/`                      | 方式ごとの実行ログ                                          |

ページの状態は `ok`、`partial`、`failed`、`unsupported`（未対応の形式）の4種類で、評価の無いページとは分けて数えます。
同じ `--run-id` と条件で実行すると、終わっていないページだけを処理します。

## 設定

[`configs/`](configs/) の YAML を使います。`--set 区分.キー=値` で上書きできます。

```bash
uv run python scripts/run_benchmark.py --methods granite_v2 --set granite_v2.model_size=2b
```

`granite_v2.dtype` の既定は `auto`（BF16 に対応する GPU は `bfloat16`、他は `float32`）です。
T4 で 2B に `float16` を指定した1回の試行では、出力がすべて `!` になり失敗しました（[実測](works/records/006-colab-results.md)）。

## 開発

```bash
uv run ruff check
```

```bash
uv run pytest
```

実モデルの結合テストは `RUN_MODEL_TESTS=1` を付けて実行します。
仕様、設計、計画、記録は [`works/`](works/README.md) にまとめています。

## 制限

- 2B は T4 で1ページだけ確認しました。
- Notebook のブラウザー操作（Secrets、Drive、ipywidgets の操作）は未確認です。
- 評価データは小規模な合成文書（`eval` 12ページ）です。結果を実際の業務文書に当てはめるには、追加の評価が必要です。
- Colab の T4 は BF16 に対応していないため、既定は `float32` です。
- 方式 A の速度と精度は、ページ描画の DPI（既定 144）によって変わります。
- Tesseract への切り替え（`docling.ocr_engine=tesseract`）は実機で未確認です。

## ライセンス

コード、文書、`data/` の合成データは Apache License 2.0 です（[LICENSE](LICENSE)）。PDF に埋め込んだ IPAex ゴシックには、IPA フォントライセンス v1.0 が適用されます。

実行時に取得するモデルとライブラリには、それぞれのライセンスが適用されます。

- Granite Docling V2（500M・2B）とレイアウトモデル heron: Apache-2.0
- TableFormer（docling-models）: CDLA-Permissive-2.0
- Docling: MIT
- EasyOCR: Apache-2.0
