#!/usr/bin/env bash
# VERSION のタグとリリースを作る（.github/workflows/release.yml から呼ぶ）。
# タグは上書きせずに作ってから公開する。別のコミットを指すタグや、照会の失敗があれば止まる。作成済みなら何もしない。
set -euo pipefail

version=$(cat VERSION)
if [[ ! $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "VERSION は X.Y.Z の1行にしてください: '$version'" >&2
  exit 1
fi
tag="v$version"

# 注釈付きタグは、コミットを指す ^{} の行が後に出る。
tagged=$(git ls-remote --tags origin | awk -v ref="refs/tags/$tag" '$2 == ref || $2 == ref "^{}" { sha = $1 } END { print sha }')
if [[ -n $tagged && $tagged != "$GITHUB_SHA" ]]; then
  echo "タグ $tag は別のコミット $tagged を指しています。VERSION を上げてください。" >&2
  exit 1
fi

# 一覧の取得に成功し、無いと分かったときだけ作る（gh release view は照会の失敗を「release not found」と返すことがある）。
released=$(gh api --paginate "repos/{owner}/{repo}/releases" --jq ".[] | select(.tag_name == \"$tag\") | .tag_name")
if [[ -n $released ]]; then
  echo "$tag は作成済み"
  exit 0
fi

if [[ -z $tagged ]]; then
  # 照会の後に同じ名前のタグが作られていれば、ここで失敗する。
  gh api "repos/{owner}/{repo}/git/refs" -f ref="refs/tags/$tag" -f sha="$GITHUB_SHA" >/dev/null
fi
# タグが直前に消されても、--target があれば同じコミットに作られる。
gh release create "$tag" --verify-tag --target "$GITHUB_SHA" --title "$tag" --notes-file "docs/release-notes/$tag.md"
