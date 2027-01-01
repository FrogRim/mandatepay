#!/usr/bin/env bash
# 언어에 기대지 않는 기본 검사를 모두 돌린다. GitHub Actions의 "기본 검사"가 이 파일을 그대로 돌린다.
# 하나가 걸려도 나머지를 끝까지 돌리고, 걸린 것이 있으면 실패로 끝난다.
#
# 쓰는 법 (저장소 어디에서든): bash scripts/ci/run-all.sh
# 필요한 것: bash, git, python 3.8 이상. YAML을 읽는 데 python의 yaml 모듈이나 ruby 가운데 하나.

set -uo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
cd "$here/../.." || exit 2
export PYTHONDONTWRITEBYTECODE=1

# python3이 없고 python만 있는 컴퓨터(Windows의 Git Bash 등)도 있어서 둘 다 찾아본다.
PYTHON="${PYTHON:-}"
if [[ -z "$PYTHON" ]]; then
  for candidate in python3 python; do
    if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' >/dev/null 2>&1; then
      PYTHON="$candidate"
      break
    fi
  done
fi
if [[ -z "$PYTHON" ]]; then
  echo "python 3.8 이상이 필요하다." >&2
  exit 2
fi
export PYTHON

names=()
results=()

run() {
  local name="$1"
  shift
  echo "== $name"
  if "$@"; then
    results+=("통과")
  else
    results+=("걸림")
  fi
  names+=("$name")
  echo
}

run "비밀값과 개인 정보" "$PYTHON" "$here/check_secrets.py"
run "문서 링크와 절 참조" "$PYTHON" "$here/check_links.py"
run "설정 파일과 양식" "$PYTHON" "$here/check_config.py"
run "셸 스크립트" bash "$here/check_shell.sh"
run "검사가 실제로 잡는지" bash "$here/selftest.sh"
run "자동화 스크립트 시험" "$PYTHON" "$here/test_automation.py"

run "AI 시작 진단 시험" "$PYTHON" "$here/test_onboard.py"
run "독립 리뷰 집계 시험" "$PYTHON" "$here/test_review_pipeline.py"

failed=0
echo "== 결과"
for i in "${!names[@]}"; do
  echo "  ${results[$i]}  ${names[$i]}"
  [[ "${results[$i]}" == "통과" ]] || failed=1
done

if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  {
    echo "| 검사 | 결과 |"
    echo "|---|---|"
    for i in "${!names[@]}"; do
      echo "| ${names[$i]} | ${results[$i]} |"
    done
  } >> "$GITHUB_STEP_SUMMARY"
fi

exit "$failed"
