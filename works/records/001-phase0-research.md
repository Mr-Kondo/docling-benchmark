# 001 Phase 0 調査記録（2026-12-27）

## 要点

- Docling 2.159.2 に `granite_docling_v2_500m` / `_2b` のプリセットがある。手元の Mac（CPU、float32）で A と B が日本語の表を読めた。
- Colab は Python 3.13.18、torch 2.14.1+cu130、transformers 5.24.1。Docling は入っていない。
- 公式の Colab CLI（`googlecolab/google-colab-cli` 0.8.1）で、T4 の割当とスクリプト実行ができる。認証は利用者の操作が必要。

## 版と revision

| 対象                          | 版 / commit                                | 確認先                        |
| ----------------------------- | ------------------------------------------ | ----------------------------- |
| docling / docling-core        | 2.159.2 / 2.110.0                          | PyPI                          |
| docling-ibm-models            | 4.0.6                                      | PyPI                          |
| transformers（採用）          | 5.24.1（V2 は 5.23.0 以上が必要）          | モデルカード                  |
| granite-docling-v2-500m       | `5c755096c2bda47ca448794fb842f758dd959a58` | Hugging Face API              |
| granite-docling-v2-2b         | `1188de9c73d1944d15bbd03ea8691fffe9d1ac09` | Hugging Face API              |
| docling-layout-heron          | `8f39ad3c0b4c58e9c2d2c84a38465abf757272d8` | Hugging Face API              |
| docling-models（TableFormer） | `fc0f2d45e2218ea24bce5045f58a389aed16dc23` | タグ v2.3.0、手元のキャッシュ |

## Granite Docling V2 の要点

- 出力は DocLang（要素の種類・位置・順序を持つ XML）。`docling-core` の `DocLangDocDeserializer` で `DoclingDocument` になる。
- 500M は 0.54B パラメータ、重み 1.15GB。2B は 5.4GB。Apache-2.0。
- 密なページ用の「fine route」（タイルあたり 256 トークン）がある。プリセットでは無効で、`extra_processor_kwargs` の `fine_route="auto"` で有効になる。
- プリセットの `max_new_tokens` は 500M が 8192、2B が 16384。dtype の指定は bfloat16。

## 手元の試行（使い捨て、`feedback/spike/`）

日本語の見積書（見出し、本文、結合セルのある表）を1ページ作り、A（revision 固定、float32、CPU）と B（EasyOCR ja/en）を実行した。

| 方式 | 状態    | 読込     | 変換   | 備考                                         |
| ---- | ------- | -------- | ------ | -------------------------------------------- |
| B    | success | 105.2 秒 | 2.5 秒 | 読込はモデルの取得を含む。`ocr_score` は NaN |
| A    | success | 66.7 秒  | 5.8 秒 | 読込はモデルの取得を含む。信頼度は NaN       |

- 本文と表は両方とも正しかった。結合セル（合計の4列）も両方で表現された。
- bbox の原点が違う（A は左上、B は左下）。共通形式で左上原点にそろえる。
- 1ページの試行で、速度や精度の比較には使えない。

## 確認していないこと

- T4 での読込・推論時間、dtype、VRAM。
- `fine_route="auto"` が実際に密なページで切り替わること。
- 画像入力での座標、Tesseract への切替。

## 出典

- [Granite Docling V2 500M モデルカード](https://huggingface.co/ibm-granite/granite-docling-v2-500m)
- [Docling の V2 500M の例](https://github.com/docling-project/docling/blob/v2.159.2/docs/examples/granite_docling_v2_500m.py)
- [Colab の現行パッケージ一覧](https://github.com/googlecolab/backend-info)
- [Colab CLI](https://github.com/googlecolab/google-colab-cli)
