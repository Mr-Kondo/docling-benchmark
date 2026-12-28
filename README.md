# docling-benchmark

Granite Docling V2、Docling の標準パイプライン、両者のハイブリッドを、同じ入力・正解・指標で比べるための実験環境です。
Google Colab の T4 GPU を想定しています。処理は Python にまとめ、条件の指定と結果の表示は Notebook で行います。

| 方式 | 名前         | 内容                                                                            |
| ---- | ------------ | ------------------------------------------------------------------------------- |
| A    | `granite_v2` | Granite Docling V2（既定 500M、2B に切り替え可）がページ全体を読む              |
| B    | `docling`    | Docling の標準パイプライン（レイアウト解析の heron、表解析の TableFormer、OCR） |
| C    | `hybrid`     | B の結果を品質で判定し、問題のあるページだけ A で再解析する                     |

関連リンク: [Docling](https://github.com/docling-project/docling)、Granite Docling V2（[500M](https://huggingface.co/ibm-granite/granite-docling-v2-500m)、[2B](https://huggingface.co/ibm-granite/granite-docling-v2-2b)）

## Colab で使う

[`notebooks/benchmark.ipynb`](notebooks/benchmark.ipynb) を使います。詳しい手順は [docs/colab.md](docs/colab.md) にまとめています。

[Colab で開く](https://colab.research.google.com/github/Mr-Kondo/docling-benchmark/blob/main/notebooks/benchmark.ipynb)

このリポジトリは公開しているため、取得に token は要りません。非公開のコピーを使う場合は、Colab の Secrets に `GITHUB_TOKEN` を登録し、この Notebook からの読み取りを許可してください（手順は [docs/colab.md](docs/colab.md)）。

## 実測結果（T4）

合成データ12ページ（`eval`）での結果です。内訳はデジタル6ページ（文字データを持つ PDF）と、スキャン6ページ（ページを画像にして傾きやノイズを加えた PDF）です。条件と全指標は [records/006](works/records/006-colab-results.md)、方式の選び方は [records/007](works/records/007-extension-decision.md) にまとめています。

CER（文字誤り率）は、認識結果を正解の文字列へ直すのに必要な編集（挿入・削除・置換）の文字数を、正解の文字数で割った値です。空白や全角・半角などをそろえ、ページの文字を読み順につないでから比べるため、読み順の違いも誤りに数えます。0 が誤りなしで、小さいほど正確です。余分な文字が多いと 1 を超えることもあります。

表の CER と秒/ページは平均値です。VRAM（GPU メモリ）の割当ピークは、PyTorch が割り当てた量の最大値です。

| 方式 | CER（デジタル） | CER（スキャン） | 秒/ページ | VRAM の割当ピーク |
| ---- | --------------- | --------------- | --------- | ----------------- |
| A    | 0.011           | 0.018           | 11.4      | 2404 MiB          |
| B    | 0.174           | 0.578           | 1.3       | 1661 MiB          |
| C    | 0.174           | 0.018           | 7.1       | 3745 MiB          |

- スキャンページは A の方が正確でした。デジタルページは B の方が速く、表の読み取り精度も少し高いですが、2段組などでは読み順を誤ることがあります。B のデジタルの CER（0.174）はほぼこの読み順の誤りが原因で、文字の欠落率と誤生成率はどちらも 0.001 です。
- 今回のデータでは、C はスキャンページだけで A を呼び出しました。
- 変換時間だけの試算では、デジタルページが全体の約15%を超えると C が A より速くなります。モデルの読み込み時間を除き、デジタルページでは A を呼ばない前提です。

## 手元で使う

Python 3.13 と [uv](https://docs.astral.sh/uv/) が必要です。

```bash
uv sync --extra ml
```

```bash
uv run python scripts/run_benchmark.py --input data/dev --ground-truth data/dev/gt
```

初回はモデル（Granite Docling V2 500M、レイアウト解析モデル、TableFormer、EasyOCR）を取得します。

Mac では `device` の既定値（`auto`）が MPS（Mac の GPU を使う仕組み）を選びます。MPS での動作は確かめていないため、CPU を指定してください。CPU では Granite Docling V2 が1ページあたり約10秒かかります。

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
- `data/eval` と `data/dev` は、`scripts/make_dataset.py`（`--seed 1`）で作る合成データです。C の判定に使うしきい値の調整は `dev` だけで行い、`eval` は比較にだけ使います。

## 出力

`feedback/runs/<run ID>/` に次のファイルを保存します。

| 場所                         | 内容                                                                                 |
| ---------------------------- | ------------------------------------------------------------------------------------ |
| `run.json`                   | 条件、コミット ID、モデルの revision、Python や主要ライブラリの版、GPU、読み込み時間 |
| `pages/<方式>/<文書>/`       | ページごとの状態、時間、メモリ、警告、C の判定ログ                                   |
| `raw/`、`common/`、`export/` | 元の出力、共通形式、Markdown と HTML                                                 |
| `eval/`                      | ページ別の指標（`pages.csv`）と集計（`summary.csv`）                                 |
| `report/report.html`         | 集計表（全体、デジタルとスキャン別）、グラフ、失敗の一覧                             |
| `logs/`                      | 方式ごとの実行ログ                                                                   |

ページの状態は `ok`、`partial`、`failed`、`unsupported`（未対応の形式）の4種類で、評価の無いページとは分けて数えます。
同じ `--run-id` と条件で実行すると、終わっていないページだけを処理します。

## 設定

[`configs/`](configs/) の YAML を使います。`--set 区分.キー=値` で上書きできます。

```bash
uv run python scripts/run_benchmark.py --methods granite_v2 --set granite_v2.model_size=2b
```

`granite_v2.dtype`（計算に使う数値の型）の既定は `auto` です。BF16 に対応する NVIDIA の GPU（CUDA）では `bfloat16`、Mac の GPU を含むそれ以外では `float32` を選びます。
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
- 方式 A の速度と精度は、ページを画像にする解像度（DPI、既定 144）によって変わります。
- Tesseract への切り替え（`docling.ocr_engine=tesseract`）は実機で未確認です。

## ライセンス

コード、文書、`data/` の合成データは Apache License 2.0 です（[LICENSE](LICENSE)）。PDF に埋め込んだ IPAex ゴシックには、IPA フォントライセンス v1.0 が適用されます。

実行時に取得するモデルとライブラリには、それぞれのライセンスが適用されます。

- Granite Docling V2（500M・2B）とレイアウトモデル heron: Apache-2.0
- TableFormer（docling-models）: CDLA-Permissive-2.0
- Docling: MIT
- EasyOCR: Apache-2.0
