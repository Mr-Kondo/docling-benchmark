# 001 比較検証基盤の設計

> Issue・PR の番号とコミット ID は、公開前のリポジトリ（非公開の控え）のものです。

## 要点

- 方式ごとに別プロセスで順に実行し、1ページを実行・保存・再開の単位にする。
- どの方式の出力も `DoclingDocument` から1つの共通形式に変換し、同じ指標で評価する。
- Notebook は条件を渡して CLI を起動し、結果ファイルを読んで表示するだけ。
- 判断の理由は `benchmark-adr.md`、テストは `benchmark-test-cases.md` にある。

## 目的

要求定義（`../../requirement-definition-document/001-requirements.md`）の FR-01〜11 を満たす実現方法を定める。
外から確認できる振る舞いも、ここで定める。

## アプローチ

### 全体構成

```mermaid
flowchart LR
  GH[(GitHub)] -->|clone / pull| COLAB
  subgraph COLAB[Google Colab]
    NB[benchmark.ipynb<br/>条件入力・表示] -->|subprocess| CLI[run_benchmark.py]
    CLI -->|A、B、C の順に起動| W[worker]
    W --> RUN[(run ディレクトリ)]
    RUN --> EV[evaluate] --> RP[report]
    NB -->|読むだけ| RUN
  end
  RUN -->|ページごとにコピー| DRIVE[(Google Drive)]
```

### パッケージ構成

```text
src/docling_benchmark/
├── cli.py             run / worker / evaluate / report
├── config.py          YAML の読込・上書き・ハッシュ
├── inputs.py          入力の列挙、ハッシュ、ページ数、画像化
├── runner.py          親プロセスと worker、記録、再開、ミラー
├── environment.py     環境・モデル情報、メモリ計測
├── records.py         成果物の検査（再開・評価・表示で共有。標準ライブラリだけ）
├── normalization.py   DoclingDocument → 共通形式
├── pipelines/         base、docling_standard(B)、granite_v2(A)、hybrid(C)
├── evaluation/        text、structure、aggregate
└── visualization/     overlay、report、viewer
scripts/  run_benchmark.py  generate_report.py  make_dataset.py  setup_colab.sh
configs/  benchmark.yaml  granite_v2.yaml  docling.yaml  hybrid.yaml
data/     dev/（しきい値の確認用）  eval/（評価用）。PDF・画像と gt/*.json
notebooks/benchmark.ipynb
```

`docling`、`transformers`、`torch` は、方式の `load()` の中で import する。
それ以外のモジュールと単体テストは、ML ライブラリなしで動く。

`visualization/` は、Notebook のカーネル（venv の外）でも動かす。
import してよいのは、標準ライブラリと Colab の既定の版（`ipywidgets`、`pandas`、`plotly`、`pillow`）だけにする。
表示の API は、`ipywidgets` 7.7（Colab の版）にあるものを使う。

### 依存の分け方

| 区分              | 内容                                                                                                            | 使う場所                |
| ----------------- | --------------------------------------------------------------------------------------------------------------- | ----------------------- |
| 本体              | `docling-core`、`pypdfium2`、`pillow`、`pyyaml`、`rapidfuzz`、`apted`、`pandas`（<3）、`plotly`（<6）、`psutil` | どこでも                |
| `ml`（extra）     | `docling[easyocr]`、`transformers`、`torch`、`torchvision`、`accelerate`                                        | Colab、手元の結合テスト |
| `dev`（グループ） | `pytest`、`ruff`、`reportlab`、`matplotlib-fontja`、`ipywidgets`（7.7）                                         | 開発、CI                |

CI は `ml` を入れない。`torch` の取得（数 GB）を避け、単体テストが ML なしで動くことを確かめる。
`pandas` と `plotly` は、Colab のカーネルと同じメジャー版に抑える。

### CLI

| コマンド                                                          | 動作                                           |
| ----------------------------------------------------------------- | ---------------------------------------------- |
| `python -m docling_benchmark run --config configs/benchmark.yaml` | 方式ごとに worker を起動し、評価と報告まで行う |
| `... run --run-id ID`                                             | 同じ ID の実行を再開する                       |
| `... evaluate --run DIR --ground-truth DIR`                       | 指標を再計算する                               |
| `... report --run DIR`                                            | `report/report.html` を作り直す                |
| `... worker --run DIR --method M`                                 | 内部用                                         |

`run` の主な引数は、`--methods`、`--input`、`--ground-truth`、`--output`、`--mirror`。
そのほかの設定は `--set 区分.キー=値` で上書きする（例: `--set granite_v2.dpi=200`）。
深いキー（`hybrid.rules.overlap.max_iou=0.6`）も指定でき、値は YAML として読む。
`scripts/run_benchmark.py` は `run`、`scripts/generate_report.py` は `report` を呼ぶだけ。
`--run-id` は再開専用で、対象が手元とミラーのどちらにも無ければ終了コード2にする。

終了コードは、次の順に決める。

- 2: 設定・入力・正解の誤り、再開の条件の違い、同じ run の二重起動。該当する処理は始めない。
- 1: 失敗か未実行のページがある。
- 0: それ以外（`unsupported` だけのページを含む）。

run ID は英数字と `._-` だけを使い、`.` では始めない。

入力は、次のように列挙する。

- 入力フォルダーの直下だけを見る。対象は `.pdf`、`.png`、`.jpg`、`.jpeg`、`.tif`、`.tiff`。
- ほかのファイルは、1ページの `unsupported` として全方式に記録する。開けない PDF は、名前を示して終了コード2。
- `doc_id` は、拡張子を除いたファイル名を NFC にそろえた値。同じ値になるファイルがあれば終了コード2。
- 複数フレームの TIFF は、フレーム数をページ数にする。

### 設定

| ファイル          | 主なキー（初期値）                                                                                                                                                               |
| ----------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `benchmark.yaml`  | `methods`、`input_dir`、`ground_truth_dir`、`output_dir`(feedback/runs)、`mirror_dir`、`repetitions`(1)、`warmup`(true)、`max_attempts`(2)、`page_timeout_s`(900)                |
| `granite_v2.yaml` | `model_size`(500m)、`revisions`(サイズごとの commit)、`dtype`(auto)、`device`(auto)、`dpi`(144)、`fine_route`(auto)、`max_new_tokens`(null)                                      |
| `docling.yaml`    | `ocr_engine`(easyocr)、`ocr_languages`([ja, en])、`ocr_model_dir`、`force_full_page_ocr`(false)、`table_mode`(accurate)、`layout_revision`、`tableformer_commit`、`device`(auto) |
| `hybrid.yaml`     | `rules`（後述）、`accept`（後述）                                                                                                                                                |

- 未知のキーと方式名は、エラーにする（打ち間違いを黙って無視しない）。
- モデルの版（`revisions`、`layout_revision`、`tableformer_commit`）は、40桁の commit だけを受け付ける（参照が移ると、再開で重みが混ざる）。
- 数値は有限で 0 以上、割合と確信度は 1 以下、件数・DPI・時間・`max_new_tokens` は正にする。文字列の一覧は空にしない。
- `--config` と同じフォルダーの `granite_v2.yaml`、`docling.yaml`、`hybrid.yaml` も読み、ファイル名を区分名にする。
- `dtype: auto` は、CUDA で BF16 をハードウェア対応していれば bfloat16、それ以外は float32。`float16` も指定できる。
- V2 のプリセットは bfloat16 を指定する。実効の dtype は、`TransformersVlmEngineOptions(torch_dtype=...)` で必ず渡す。
- `dpi` は A のページ画像の縮尺（`vlm_options.scale = dpi / 72`）。B は Docling の内部設定で画像化する。
- `fine_route` は 500M だけに適用する。
- `max_new_tokens` が null のときは、プリセットの値（500M は 8192、2B は 16384）を使う。
- `ocr_engine` を `tesseract` にするときの言語は `jpn`、`eng`。MVP の実機確認はしない。
- `page_timeout_s` は打ち切りの目安で、厳密な上限ではない。
  - A では生成の `max_time`、B では `document_timeout` に渡す。C では呼び出しごとに適用する。
  - A の打ち切りの判定は、下の「方式の共通インターフェース」に定める。
  - 応答が無くなった worker は利用者が止める。再開では失敗1回と数える。
- 固定するモデルの commit は、`../../records/001-phase0-research.md` の表にある。

`hybrid.yaml` の形は次のとおり。

```yaml
rules:
  b_failed: { enabled: true }
  sparse_text: { enabled: true, max_chars: 20, min_ink_ratio: 0.01 }
  garbled_text: { enabled: true, max_ratio: 0.02 }
  table_inconsistent: { enabled: true, max_empty_cell_ratio: 0.5 }
  overlap: { enabled: true, max_iou: 0.5 }
  low_confidence: { enabled: true, min_mean_score: 0.8 }
  no_text_layer: { enabled: true }
blank: { max_ink_ratio: 0.0005 }
accept:
  min_char_ratio: 0.5
  max_garbled_ratio: 0.02
  repeat: { max_unit: 50, min_repeats: 10, min_chars: 100 }
```

### 方式の共通インターフェース

```python
class Method(Protocol):
    name: str                      # "granite_v2" | "docling" | "hybrid"
    def load(self) -> None: ...    # モデル読込（initialize_pipeline まで）。読込時間を別に計る
    def warmup(self, path: Path, page_no: int) -> None: ...
    def convert_page(self, path: Path, page_no: int) -> PageOutput: ...
    def describe(self) -> dict: ...  # モデル ID、revision、dtype、実効デバイスなど
```

`PageOutput` は次を持つ。

- `status`、`document`（DoclingDocument）、`raw`（原出力）、`errors`、`warnings`。
- `info`（停止理由、信頼度、判定、区間時間）。
- `common`（任意）。無ければ、runner が `document` から共通形式を作る。

方式の追加は、このインターフェースを実装して `pipelines/__init__.py` の辞書に登録する。

- A: `VlmPipeline` と `granite_docling_v2_500m` / `_2b` プリセットを使い、Transformers エンジンに固定する。OCR とレイアウトモデルは使わない。
  - PDF と画像の両方の形式に `VlmPipeline` を登録する（画像の既定は標準パイプライン）。
  - 原出力は `predictions.vlm_response.text`（DocLang）。停止理由も残す。
  - 複製した `model_spec.extra_generation_config` に、`max_time` と `extra_processor_kwargs.fine_route` を足す。
  - ページごとの経路の判定は Docling が捨てるので、設定だけを記録する。
- B: 標準の PDF / 画像パイプライン（テキスト抽出、OCR、レイアウト、表構造）。原出力は DoclingDocument JSON。
  - レイアウトモデルは `layout_revision` で固定する。信頼度は `result.confidence.pages` から取る。
- どちらも `page_range=(n, n)` で1ページずつ変換する。
- 画像ファイルは、元のファイルのまま各方式に渡す（EXIF の向きと DPI は Docling が扱う）。
  - 表示用の PNG は、EXIF の向きを適用して `images/` に作る。
  - DPI 情報の無い画像は 72 DPI とみなされるので、警告を残す。

状態は、A と B で共通の関数が次の順に決める。

1. 例外は `failed`。扱えない入力は `unsupported`。
2. 変換が成功なら `ok`（白紙のページで要素が0件でもよい）。
3. 一部成功で、要素が1件以上あれば `partial`。停止理由とエラーを警告に残す。
4. 変換の失敗（要素があっても）と、一部成功で要素が0件は `failed`。原出力と停止理由は残す。

A は、原出力に閉じた `<doclang>` 〜 `</doclang>` が無いときに打ち切りとする（固定版のパーサーと同じ条件）。
打ち切りは、変換が成功でも一部成功として扱う。
停止理由が明示されていれば残す。`unspecified` で時間上限に達していれば、「打ち切り疑い（timeout）」と記録する。
閉じた出力は、時間を超えていても打ち切りにしない。
閉じていない DocLang は空の文書になるので、打ち切りの多くは `failed` になる。

### ハイブリッド（C1: ページ単位）

```mermaid
flowchart TD
  B[B で解析] --> Q{品質判定}
  Q -- 問題なし --> TB[B を採用]
  Q -- 問題あり --> A[A で再解析] --> K{整合性検査}
  K -- 合格 --> TA[A を採用]
  K -- 不合格か失敗 --> TB2[B を残し理由を記録]
```

C は `load()` で B と A の両方を読み込み、暖機は両方を1回ずつ行う。

| 規則                 | 発火条件（初期値）                                                                                       |
| -------------------- | -------------------------------------------------------------------------------------------------------- |
| `b_failed`           | B が `failed` か `partial`                                                                               |
| `sparse_text`        | 文字数 20 未満で、ページの暗い画素の割合が 0.01 以上                                                     |
| `garbled_text`       | 異常文字の割合が 2% 超                                                                                   |
| `table_inconsistent` | 表の空セル率が 50% 超、またはセルが重なるか格子の外に出る                                                |
| `overlap`            | 要素の組で IoU 0.5 超                                                                                    |
| `low_confidence`     | Docling のページ信頼度 `mean_score` が 0.8 未満（欠損と NaN は無視）                                     |
| `no_text_layer`      | B の `parse_score` が NaN（文字層が無い。[dev の確認](../../records/004-dev-thresholds.md)で有効にした） |

B が `ok` で要素が0件、暗い画素の割合が 0.0005 未満のページ（白紙）は、どの規則も発火させない。

数え方は次のとおり。

- 文字数は、要素の text と表のセルの text を合わせ、空白（`str.isspace`）を除いて数える。異常文字も、この残りから数える。
- 異常文字は、U+FFFD、私用領域、制御文字（改行とタブを除く）、`(cid:N)`。`(cid:N)` は、分子と分母の両方で1文字と数える。
- 暗い画素は、72 DPI の画像（画像入力は原寸）でグレー値が 200 未満の画素。
- 空セル率は、表ごとの「text が空のセル数 ÷ セル数」。重なりと範囲外は、行・列と結合数で調べる。セルが0件の表は発火させる。

整合性検査は次のとおり。

- A が `ok`、打ち切りなし、異常文字が基準内。
- A の本文の末尾が反復でない。1〜50文字の同じ並びが10回以上続き、100文字以上なら不合格。
- B が `failed` でなければ、A の文字数が B の50%以上。B の文字数は、異常文字を除いて数える。

失敗の扱いは次のとおり。

- A の読込に失敗したら、C は読込の失敗にする（B の結果は B の方式に残る）。
- A の推論が例外や OOM で失敗したら、B を採用して理由を記録する。
  - `raises_on_error=False` では OOM も失敗の状態で返るので状態で判定し、次のページの前に `torch.cuda.empty_cache()` を呼ぶ。
- プロセスが強制終了したページは、失敗1回と数える（B の結果は B の run に残る）。
- C のページの状態は、採用した結果の状態にする。A と B の両方が使えなければ `failed`。

そのほかの決まり。

- 信頼度は認識精度ではない。手元の試行では、`mean_score` はスキャンの誤りを示さなかった。
- `data/dev` で誤発火と未発火を確認する。`no_text_layer` の有効・無効としきい値は、`data/eval` の実行前に固定する。
  - 後で変えるときも dev だけで決め直し、eval は新しい run で取り直す。
- 採用元は、ページと各要素の `source` に記録する。
- 判定ログは、発火した規則、信号の値、不採用の理由、区間時間を持つ。
- C の時間は、B + 判定 + A + 統合の合計。
- 再解析率は「A を呼び出したページ ÷ 全ページ」、採用率は「A を採用したページ ÷ 呼び出したページ」。呼び出し、成功、採用の件数も出す。

### 共通形式（schema_version 1）

```json
{
  "schema_version": 1,
  "doc_id": "quote_ja",
  "page_no": 1,
  "method": "docling",
  "page": { "width": 595.28, "height": 841.89 },
  "coordinate_system": "relative_top_left",
  "elements": [
    {
      "type": "table",
      "text": "",
      "bbox": [0.08, 0.14, 0.86, 0.23],
      "order": 2,
      "level": 1,
      "source": "docling",
      "table": {
        "num_rows": 4,
        "num_cols": 5,
        "cells": [
          {
            "row": 0,
            "col": 0,
            "row_span": 1,
            "col_span": 1,
            "text": "品番",
            "header": true
          }
        ]
      }
    }
  ],
  "warnings": []
}
```

- `type` の値は次のとおり。
  - 見出しと本文: `title`、`section_header`、`text`、`list_item`、`footnote`、`caption`。
  - 図表など: `table`、`picture`、`formula`、`code`。
  - 版面: `page_header`、`page_footer`、`other`。
- `bbox` は、ページに対する 0〜1 の相対値（左上原点、`[左, 上, 右, 下]`）。無ければ `null`。
- 箇条書きの `marker` は、本文の先頭に付ける（同じ記号で始まる場合は付けない）。正解にも記号を含める。
- 本文とヘッダー・フッターの両方、画像内の文字も含める。
  - `iterate_items` は、`BODY` と `FURNITURE` のレイヤー、画像の中を指定して呼ぶ（既定は `BODY` だけ）。
  - 座標は `to_top_left_origin` してから相対値にする。ページ番号は `doc.pages` の鍵を読む。
- 表と図の `captions` と `footnotes` は、上端が親の上端より上なら親の直前に置く。ほかは親とその中の要素の直後に置く。bbox が無ければ元の順にする。
- 表は、どのセルも覆わない格子の位置を、空の 1×1 のセルで埋める。正解にも同じ処理をする。空セル率は、埋めた後のセルで数える。
- `formula` の `text` が空なら `orig` を使う。
- `RichTableCell` の `ref` の下の要素は、独立の要素にしない。セルの text が空なら、それらの text を空白でつないで入れる。

### run ディレクトリ

```text
<output>/<run_id>/
├── run.json                 条件の記録（下の「再現性」）
├── lock                     二重起動を防ぐ
├── pip-freeze.txt
├── inputs/                  開始時に複製した入力
├── logs/<method>.log
├── pages/<method>/<doc>/p001_r1.json     状態・時間・メモリ・判定・成果物の一覧
├── raw/<method>/<doc>/p001.*             DocLang / DoclingDocument
├── common/<method>/<doc>/p001.json
├── export/<method>/<doc>/p001.md, .html  保存用（表示には埋め込まない）
├── images/<doc>/p001.png
├── eval/pages.csv, summary.csv
└── report/report.html
```

- ファイルは一時名で書いてから改名する（中断で壊れた「成功」が残らないようにする）。
- 出力は反復1回目だけ保存する。2回目以降は時間とメモリを記録し、本文（N の後）が1回目と違えば警告を残す。

ページは、次の順に保存する。

1. 開始の記録を書く（状態 `running` と `attempts`）。
2. 原出力、共通形式、エクスポートを書く。
3. 最後に完了の記録を書く（状態と、成果物の一覧・SHA-256）。

再開とミラーからの復元では、一覧の成果物がすべてあり、ハッシュが一致するページだけを完了とする。
反復1回目の `ok` と `partial` は、そのページの原出力と共通形式が一覧に無ければ完了にしない。
成果物の解決先（リンクをたどった先）が run の外なら、完了にしない。
評価と表示でも同じ照合をし、一致しないか読めない `ok`・`partial` は失敗に数える。失敗したページの本文は表示しない。
精度は反復1回目の状態と出力を使い、1回目が失敗したページは未評価にする。

### 再開と状態

| `status`      | 意味                                                         | 再開時                                      |
| ------------- | ------------------------------------------------------------ | ------------------------------------------- |
| `ok`          | 成功（白紙の読取を含む）                                     | 飛ばす                                      |
| `partial`     | 一部のエラーがあり、要素が1件以上ある                        | 飛ばす                                      |
| `unsupported` | その方式が扱えない入力                                       | 飛ばす                                      |
| `failed`      | 例外、OOM、変換の失敗、一部成功で要素が0件、プロセス異常終了 | `attempts < max_attempts` なら再実行        |
| `running`     | 実行中のまま残った（異常終了の跡）                           | 開始時に数えた1回を失敗とし、上限まで再実行 |

- 同じ run は、`fcntl.flock` のロックで二重に起動させない。worker は親のロックを受け継ぎ、親だけが止まっても worker が残る間は再開を断る。1つの run ID は1台の VM で使う。
- 開始時に入力を `inputs/` に複製し、SHA-256 を `run.json` に記録する。全方式と再開は、この複製を読む。
- 再開は、条件が同じ run だけ。違いがあれば表示してエラーにする。条件は次のとおりで、設定は下の分だけを比べる。
  - 出力を変える設定: `granite_v2`、`docling`（`ocr_model_dir` を除く）、`hybrid`、`repetitions`、`warmup`、`page_timeout_s`。
  - 入力の SHA-256、パッケージのソース（`src/` の `*.py`）のハッシュ。
  - GPU 名と、主要パッケージ（`docling`、`docling-core`、`transformers`、`torch`、`torchvision`、`easyocr`、`pypdfium2`、`pillow`）の版。
  - 各方式の `describe()`（モデルの版、dtype、実効デバイス、OCR の重み、TableFormer の commit）。
- パス、`methods`、`max_attempts` は、変えても再開できる。
- `run.json` は親が作る。再開では、変えてよい設定だけを更新してから worker を起動する。worker は設定を読み、`describe()` を足す。
  - 親は、worker の終了後に `run.json` を読み直す。
- worker は、開始時に複製の SHA-256 を、読込の後に `describe()` を `run.json` と照合する。違えばページを処理せず、終了コード2にする。
  - `describe()` は、その方式を初めて読み込めた時点で `run.json` へ記録し、次の起動から照合する。
- 読めない記録と、成果物が欠けたページは、失敗1回と数える。
- `--mirror` は、`run.json` と `inputs/` を含む新規と変更のファイルだけを、成果物、記録の順にコピーする（`lock` は除く）。書けないときは、警告を残して続ける。
- 手元に run が無く、ミラーにあれば、戻してから再開する。モデルのキャッシュは Drive に置かない。
  - ミラーは外部の保存先なので、リンクと run の外を指す名前は拒み、別の場所へ写してから改名する。
  - 手元の run でも、外を指すリンクになった入力は worker が読まず、ミラーに写さない。
- worker が落ちても、他の方式は続ける。
- 読込に失敗した方式は、今回処理するはずのページと反復を `failed`（理由は読込の失敗）にする。成功済みの記録は変えない。
- 処理するページが無い方式は、モデルを読み込まず、暖機もしない。

### 計測

- 方式ごとに別プロセスで、モデル読込時間（`load_s`）、暖機、ページの処理時間を分ける。C の `load_s` は両モデルを含む。
- 暖機は最初のページを1回変換し、記録は別にする。
- 読込の前後で、モデルキャッシュ（Hugging Face と OCR の重み）の増分を記録する。
- ページの時間は、`ok` と `partial` の反復の中央値を使う。
- CUDA では `torch.cuda.synchronize()` の後に時計を止める。
- VRAM は、ページごとに `reset_peak_memory_stats` し、`max_memory_allocated` / `reserved` を取る。CUDA 以外は未計測（`null`）。
- RAM は、worker プロセスの RSS を 50 ms ごとに標本化した最大値。

### 再現性（`run.json`）

次を記録する。

- `run_id`、作成時刻、有効な設定とハッシュ。
- 入力の SHA-256 とページ数。`requirements-colab.txt` のハッシュ（無ければ `null`）。
- Git の commit と dirty、パッケージのソースのハッシュ。
- Python、OS、torch、CUDA、GPU、主要パッケージの版。
- 各方式の `describe()`（モデル ID、revision、dtype、実効デバイス、OCR 設定）。
- OCR の重みの SHA-256。
- TableFormer の解決した commit（固定タグ v2.3.0）。想定値と違えば、読込の失敗にする。

評価の出力には、正解の SHA-256 と評価規則の版を残す。

### 評価（規則の版 2）

版 2（2026-12-27）は、負の符号を区別し、数値の途中の一致を除く（PR #8 のレビュー指摘と効果検証レビュー）。
Colab の実測は、版 2 で再計算しても同じ値だった。

正解は、文書ごとの `gt/<doc_id>.json`。無い文書は、精度を「未評価」にする。
次を検査し、誤った正解はエラー（終了コード2）にする。

- `schema_version`、`doc_id` と `page_no` の一意性、入力の文書とのページ番号の過不足。
- `type` の値、表のセルが格子に収まること、bbox の範囲と順序。
- `category` と `variant` は `all` 以外の文字列（`all` は集計の合計に使う）。
- `doc_id` はファイル名と一致させる。入力に無い文書の正解は読み飛ばす。
- 正解の順は、ヘッダー、本文（段組は左の段から）、フッター。題は見た目の位置、図の中の文字は図の直後に置く。
- 画像になった表も `table` にする。

```json
{
  "schema_version": 1,
  "doc_id": "quote_ja",
  "lang": "ja",
  "category": "quotation",
  "variant": "digital",
  "source": "scripts/make_dataset.py seed=1",
  "pages": [
    {
      "page_no": 1,
      "elements": [
        {
          "type": "section_header",
          "text": "御見積書",
          "bbox": [0.08, 0.05, 0.2, 0.07],
          "table": null
        }
      ],
      "fields": [{ "key": "合計", "value": "56,400" }]
    }
  ]
}
```

文字の正規化 N は、次の順。

1. NFKC。続けて、波ダッシュ（U+301C）を `~` に、マイナス（U+2212）を `-` に置き換える。
2. ゼロ幅文字の除去。
3. 空白の連続を1つにする。
4. 日本語の文字に接する空白を除く。

本文は、要素の順に text を改行でつなぐ。表のセルは（行、列）の順に、各1回だけ空白でつなぐ。
トークンは、日本語・中国語の1文字ずつと、それ以外の空白区切りの語。
数値と項目は、N の後に桁区切りのカンマ（直後がちょうど3桁の数字）を除き、負の符号をそろえてから比べる。
負の符号は、数字の直前の △ と ▲、および数字の前の「-」とする。
ただし、英数字や % の直後（日付、型番）の「-」は区切りとする。
数字とかな漢字1〜2字に、空白を挟まず続く「-」も区切りとする（9時30分-17時、500円-1万円、30分-1時間）。
空白の有無は、N で日本語の隣の空白を詰める前に見る。表の列の「10,000円 -500円」は空白があるので符号になる。
数字の無い日本語の語に直接続く「-」は符号とみなす（内線-123 のような区切りには対応しない）。
空白の無い「2025年-1,500円」は範囲とみなす。
値の照合は、数値の途中では一致としない。数字で始まる値は、直前が数字、負の符号、「数字と小数点」でない位置で一致とする。
数字で終わる値は、直後が数字や「小数点と数字」でない位置で一致とする。
「-¥1,500」と括弧書きの「(1,500)」は、負の数として扱わない。
分母は指標ごとに見る。分母が 0 の指標は「未評価」にする。正解が空でも出力があれば、誤生成は数える。

| 指標               | 定義                                                                         |
| ------------------ | ---------------------------------------------------------------------------- |
| CER                | N した文字列の編集距離 ÷ 正解の文字数                                        |
| WER                | トークン列の編集距離 ÷ 正解のトークン数                                      |
| 欠落率 / 誤生成率  | トークンの多重集合の差 ÷ 正解（欠落）/ 出力（誤生成）のトークン数            |
| 数値の P / R / F1  | 数値（`-?\d+(\.\d+)?`）の多重集合                                            |
| 項目の値の再現率   | 正解の値が出力の本文にある割合                                               |
| 項目の対応の再現率 | キーと値が同じ行にある割合（下の「同じ行」）                                 |
| 表: TEDS           | PubTabNet の定義（table、tr、td の木）。対応の無い正解の表は 0               |
| 表: セル F1        | 位置（行、列、結合数）と N 後の文字が一致するセルの F1                       |
| 表の検出 P / R     | 対応した表の数 ÷ 予測の表の数（適合率）、÷ 正解の表の数（再現率）            |
| レイアウト         | IoU ≥ 0.5 の組の、検出 F1（種類を問わない）、分類 F1（種類も同じ）、平均 IoU |
| 読み順の一致率     | 対応した要素の組のうち、順序が一致する組の割合。対応が2件未満なら未評価      |

- 同じ行: 要素内を改行で区切った行、表の同じ行、または横に並ぶ2要素。2要素は、どちらも1行の要素で、縦の重なりが高いほうの高さの半分以上のとき。
- TEDS の木: tr は格子の行、td は開始行のセルを列の順に並べ、`colspan` と `rowspan` を持つ。`thead` は使わない。
- TEDS の td のコスト: 結合数が違えば 1、同じなら内容の文字編集距離を長いほうの長さで割る（両方が空なら 0）。
- 表の対応は、IoU 0.5 以上の組を大きい順に1対1にする（bbox が無ければ出現順）。
- 表の適合率は予測の表があるページで、再現率、TEDS、セル F1 は正解の表があるページで計算する。
  - 対応の無い正解の表の TEDS とセル F1 は 0。
- どの対応も、同点は出現順にする。
- レイアウトの対応は IoU の大きい順に1対1。bbox の無い予測の要素は、誤検出に数える。
- 読み順の対応は `rapidfuzz.fuzz.ratio` の大きい順に1対1（70 以上）。表はセルをつないだ文字列を使う。

集計は、方式 × 文書の種類 × 変種（デジタル / スキャン）、方式 × 変種、方式ごとの全体。

- 反復は1回目の出力を評価する。`partial` は平均に含める。
- CER と WER は 1 を超えることがあるので、平均と中央値の両方を出す。
- 指標が出たページだけの平均と、`ok`・`partial`・`failed`・`unsupported`・未実行・評価できた件数を並べる。
- 成功率は「(`ok` + `partial`) ÷ 全ページ」と「`ok` ÷ 全ページ」の両方を出す。
- 方式を比べるために、全方式が `ok` か `partial` で正解のある共通ページの平均も出す（全体と変種ごと）。
  - 各指標は、そのうち定義できるページで平均する（1方式だけの誤検出も残る）。
- 失敗を 0 点に置き換えない。
- 欠落率と誤生成率は、日本語では同じ文字の入れ替わりを数え落とす。報告にこの限界を書く。
- 性能は、読込時間、ページ時間の中央値と平均、スループット、ピーク VRAM・RAM。C は再解析率と採用率も出す。

### データセット

`scripts/make_dataset.py` が、乱数の種を固定して PDF・画像と正解を同時に作る。
字形は IPAex ゴシック（`matplotlib-fontja` 同梱、IPA フォントライセンス）。

| 区分 | 文書                                                                                               | 目的           |
| ---- | -------------------------------------------------------------------------------------------------- | -------------- |
| eval | 見積書（日）、技術仕様書（日、2ページ）、2段組の論文（英）、図と手順のマニュアル（日）、帳票（日） | 仕様の文書種別 |
| eval | 上の各文書のスキャン版（画像だけの PDF。150 DPI、中の劣化）                                        | 低品質スキャン |
| dev  | 別内容の請求書（英）と報告書（日）のデジタル版と、劣化3段階のスキャン版                            | しきい値の確認 |

eval には、結合セル、罫線の無い表、段組をまたぐ図、画像になった表を入れる。方式の差が出るかを確かめる。
傾きを付けたページは、正解の bbox の4隅にも同じ変換をかけ、外接矩形（0〜1 に切り詰め）にする。
スキャンの劣化は3段階にする。

- 弱: 回転0.7度、ノイズ σ12、JPEG 品質45。
- 中: 回転1.5度、ぼかし0.8、ノイズ σ25、JPEG 品質30（eval はこれ）。
- 強: 回転2.5度、ぼかし1.2、ノイズ σ40、JPEG 品質15。

eval は12ページ、dev は8ページ。これは仕様の「動作確認」より上の規模で、「予備評価（30〜50ページ）」には届かない。
結論の強さは、この規模に限る。

### 表示

- `viewer.py`: 文書とページを選ぶ ipywidgets と、原本・A・B・C の列を出す。
- 各列には、要素枠を描いた画像、本文、表、正解との差分（`difflib`）、判定ログを出す。
- `report.py`: 集計表、Plotly の指標・時間・メモリのグラフ、精度と時間の散布図、失敗と再解析率。
- 実測でない値は「未計測」と書く。
- 文書から来た文字（本文、ファイル名、差分の見出し、グラフのラベル）は、すべて HTML エスケープする。
- `export_to_html` の出力は、表示に直接埋め込まない。

### Colab

1. 条件のセル（リポジトリ、ref、入力、正解、方式、モデルサイズ、DPI、OCR 言語、反復回数、再開する run ID、Drive の利用）。
2. 環境確認（`nvidia-smi`、Python、torch）。
3. 取得・更新: GitHub から取る場合は、毎回 `origin` を指定のリポジトリにしてから `ref` を取る。
   - 先に認証なしで読めるかを試し、公開のリポジトリは Secret を読まずに取る。認証情報の補助と askpass は使わず、継承した `GITHUB_TOKEN` と `GIT_ASKPASS` は渡さない（利用者自身の `.netrc` などはそのまま）。
   - GitHub の認証が要る場合だけ、Colab の Secret `GITHUB_TOKEN` を `GIT_ASKPASS` で渡す。askpass は github.com の password の問いにだけ答える。URL や `.git/config` には残さず、失敗しても環境から消す。起動の失敗の例外も引き継がない（環境変数の写しを持つ）。
   - redirect、サブモジュールの再帰 fetch、git の Trace2 の記録は止める。オプションに見える `REF` は受け付けない。通信やプロキシの失敗では、Secret を読まずに止まる。
   - git の設定で URL が書き換わる（`url.*.insteadOf`）ときは、トークンを渡さずに止める。clone の途中で読み直される設定にも備え、通信する git には同じ URL への最長一致の置き換えを指定する。更新するかどうかは書き換える前の URL で判定し、上書き前の URL は表示しない。
   - `git bundle` を置いた場合は、Secret を使わず bundle から取る。
4. `scripts/setup_colab.sh`: `uv venv --seed --system-site-packages` で `/content/venv`（システムの torch を利用）を作る。固定版を入れ、import と CUDA を確かめる。
5. Drive の接続（任意。既定はオフ）。入力は `/content` に複製して使い、結果は `--mirror` で Drive に残す。
6. CLI の実行とログ表示。CLI は `/content/venv/bin/python` で動かす。
7. 集計・グラフ・ページの比較表示。Notebook のカーネルで、`src` を `sys.path` に足して読む。

setup が失敗したとき、実行の終了コードが 0・1 以外のとき、報告の出力行（`report: <パス>`）が無いときは、そのセルで止める（古い報告を表示しない）。

`setup_colab.sh` は、`requirements-colab.txt` を `--no-deps` で入れ、本体も `--no-deps -e` で別に入れる。
`requirements-colab.txt` は次で作り、`uv.lock` との一致は CI で確かめる。

```bash
uv export --frozen --no-dev --extra ml --no-emit-project --prune torch --prune torchvision --no-header \
  -o requirements-colab.txt
```

`colab exec` からの実行では、Secrets、Drive の同意、ipywidgets を確かめられない。

- CLI の経路: `git bundle` を `colab upload` して clone し（commit は保たれる）、結果は `colab download` で回収する。
  - `colab exec` には長い `--timeout` を渡す（使う版の `--help` で確かめる）。
- ブラウザーの経路: Secrets、Drive、比較表示は利用者が確かめ、結果を分けて記録する。

非公開のコピーで使う `GITHUB_TOKEN` は、そのリポジトリの読み取りだけを許す fine-grained token にする。

### 安全

- 秘密情報は Git・ログ・`run.json` に書かない。`run.json` に環境変数は入れない。
- モデルは固定した revision を使い、`trust_remote_code` は使わない。
- 入力ディレクトリの外を指すリンクは読まない。
- `colab exec` の出力 Notebook（`*_output.ipynb`）は Git に入れない。Git の Notebook は出力を空にし、CI で確かめる。
- 文書の中身は run ディレクトリと Drive にだけ置く。
