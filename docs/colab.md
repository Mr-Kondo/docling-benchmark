# Colab での実行

GPU は T4 を使います。A100 などの上位の GPU は使いません。
コンピューティング ユニットの残高があるアカウントでは、T4 でも消費します（今回の計測は約1.0）。無料枠では確かめていません。
使い終わったら、必ずランタイムを止めます。

## ブラウザーで使う

1. Colab で Notebook を開く。
   - README の「Colab で開く」リンクから開く。「ファイル → ノートブックを開く → GitHub」で選ぶか、
     `notebooks/benchmark.ipynb` をアップロードしてもよい。
     非公開のコピーは「プライベート リポジトリも含める」を選ぶ。
2. 非公開のコピーを使うときだけ、token を登録する（公開リポジトリには要らない）。
   - GitHub で fine-grained token を作る。対象はそのリポジトリだけ、権限は Contents の Read-only だけにする。
   - 左の鍵のアイコン（Secrets）に `GITHUB_TOKEN` の名前で登録し、この Notebook からの読み取りを許可する。
     token を Notebook や出力に書かない。
   - 条件のセルの `REPO` を、そのリポジトリにする。
3. 「ランタイム → ランタイムのタイプを変更」で T4 GPU を選ぶ。
4. 条件のセルを確認し、上から順に実行する。
5. 終わったら「ランタイム → ランタイムを接続解除して削除」を選ぶ。

### Drive

条件の `USE_DRIVE` を選ぶと、Drive を接続します（同意の操作が必要です）。

- 結果は `DRIVE_DIR/runs/<run ID>/` に、ページごとに写す。セッションが切れたら、同じ `RUN_ID` と条件で再開できる。
- 自分の文書は `DRIVE_DIR/input/` に置く。正解があれば `input/gt/<文書名>.json` に置く。
  文書は `/content/input` に複製して使う。

機密の文書を使うときは、Drive の共有設定を確認してください。

## コマンドラインから使う（Colab CLI）

公式の [google-colab-cli](https://github.com/googlecolab/google-colab-cli)（版 0.8.1）を使います。
初回の認証は、ブラウザーで行います。

```bash
uv tool install google-colab-cli
```

いまのコミットを `git bundle` にまとめ、T4 のセッションに置いて実行します。GitHub の token は使いません。
手元の成果物は、Git の対象外の `feedback/` に置きます。

```bash
mkdir -p feedback
```

```bash
git bundle create feedback/docling-benchmark.bundle HEAD --branches
```

```bash
colab new -s db --gpu T4
```

```bash
colab upload feedback/docling-benchmark.bundle /content/docling-benchmark.bundle -s db
```

```bash
colab exec -s db -f notebooks/benchmark.ipynb --timeout 1800
```

```bash
colab download /content/run.zip feedback/run.zip -s db
```

```bash
colab stop -s db
```

- Notebook は、bundle の `HEAD` のコミットを実行する（`REF` は使わない）。
  コードを直したら、bundle を作り直して upload し、もう一度 `exec` する。
- 条件を変えるときは、Notebook の「条件」のセルの値を書き換える。
- `--timeout` は、出力が無いまま待つ秒数の上限である（既定は30秒）。
- `colab exec` の出力（`*_output.ipynb`）は Git に入れない。
- `colab exec` では、Secrets、Drive の同意、ipywidgets の操作は確かめられない。
