#!/usr/bin/env bash
# .github/labels.json 의 라벨을 저장소에 만든다.
# 이미 있는 라벨은 색과 설명만 맞춘다. 라벨을 지우지는 않는다.
#
# 쓰는 법: bash scripts/admin/setup-labels.sh <주인 아이디>/<저장소 이름>
# 필요한 것: gh (저장소에 쓰기 권한이 있는 계정으로 로그인), jq

set -euo pipefail

REPO="${1:-}"
if [[ -z "$REPO" || "$REPO" != */* ]]; then
  echo "쓰는 법: bash $0 <주인 아이디>/<저장소 이름>" >&2
  exit 2
fi

for tool in gh jq; do
  command -v "$tool" >/dev/null 2>&1 || { echo "$tool 이(가) 필요하다" >&2; exit 2; }
done

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
FILE="$ROOT/.github/labels.json"
[[ -f "$FILE" ]] || { echo "라벨 목록이 없다: $FILE" >&2; exit 2; }

count="$(jq 'length' "$FILE")"
for ((i = 0; i < count; i++)); do
  name="$(jq -r ".[$i].name" "$FILE")"
  color="$(jq -r ".[$i].color" "$FILE")"
  desc="$(jq -r ".[$i].description" "$FILE")"
  encoded="$(jq -rn --arg n "$name" '$n | @uri')"

  if gh api "repos/$REPO/labels/$encoded" >/dev/null 2>&1; then
    gh api -X PATCH "repos/$REPO/labels/$encoded" \
      -f color="$color" -f description="$desc" >/dev/null
    echo "맞춤: $name"
  else
    gh api -X POST "repos/$REPO/labels" \
      -f name="$name" -f color="$color" -f description="$desc" >/dev/null
    echo "만듦: $name"
  fi
done

echo "끝: 라벨 $count개"
