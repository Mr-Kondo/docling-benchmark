#!/usr/bin/env bash
# VERSION のタグとリリースを作る（.github/workflows/release.yml から呼ぶ）。
# 別のコミットを指すタグや、照会の失敗があれば止まる。作成済みなら何もしない。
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

if error=$(gh release view "$tag" 2>&1 >/dev/null); then
  echo "$tag は作成済み"
elif [[ $error == *"release not found"* ]]; then
  gh release create "$tag" --target "$GITHUB_SHA" --title "$tag" --notes-file "docs/release-notes/$tag.md"
else
  echo "$error" >&2
  exit 1
fi
