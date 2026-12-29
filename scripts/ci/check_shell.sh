#!/usr/bin/env bash
# 셸 스크립트의 문법을 본다. shellcheck가 깔려 있으면 그것도 돌린다 (경고 이상만).
#
# 쓰는 법: bash scripts/ci/check_shell.sh [검사할 폴더]

set -uo pipefail

root="${1:-$(cd "$(dirname "$0")/../.." && pwd)}"
cd "$root" || exit 2

files=()
if git rev-parse --show-toplevel >/dev/null 2>&1 && [[ "$(git rev-parse --show-toplevel)" == "$(pwd -P)" ]]; then
  while IFS= read -r -d '' name; do
    [[ -f "$name" && "$name" != *[[:cntrl:]]* ]] && files+=("$name")
  done < <(git ls-files -z --cached --others --exclude-standard -- '*.sh')
else
  while IFS= read -r -d '' name; do
    [[ "$name" != *[[:cntrl:]]* ]] && files+=("${name#./}")
  done < <(find . -name .git -prune -o -type f -name '*.sh' -print0)
fi

if ((${#files[@]} == 0)); then
  echo "셸 스크립트: 볼 파일이 없음"
  exit 0
fi

failed=0
for name in "${files[@]}"; do
  if ! bash -n "$name" 2>/dev/null; then
    failed=$((failed + 1))
    if [[ "${GITHUB_ACTIONS:-}" == "true" ]]; then
      echo "::error file=${name//[$'\n\r',:%]/_}::bash 문법 오류가 있다. bash -n 으로 확인한다."
    else
      echo "  걸림 ${name//[$'\n\r']/_}: bash 문법 오류가 있다. bash -n 으로 확인한다."
    fi
  fi
done

if command -v shellcheck >/dev/null 2>&1; then
  # 출력의 줄마다 앞에 "| "를 붙인다. 파일 이름이나 내용이 실행 기록의 명령으로 읽히지 않게 한다.
  if ! shellcheck --severity=warning -- "${files[@]}" 2>&1 | sed 's/^/| /'; then
    failed=$((failed + 1))
  fi
else
  echo "  shellcheck가 없어서 문법만 봤다."
fi

if ((failed > 0)); then
  echo "셸 스크립트: 걸림"
  exit 1
fi
echo "셸 스크립트: 걸린 것 없음 (${#files[@]}개)"
