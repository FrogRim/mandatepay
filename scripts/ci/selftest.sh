#!/usr/bin/env bash
# 검사가 실제로 잡는지 본다. 저장소를 임시 폴더에 복사해 일부러 망가뜨리고, 검사가 걸리는지 확인한다.
# 망가뜨리지 않은 복사본은 통과해야 한다.
#
# 여기서 쓰는 가짜 비밀값은 실행할 때 조각을 이어 붙여 만든다. 이 파일에 통째로 적어 두면
# 비밀값 검사가 이 파일에서 걸리기 때문이다. 모두 지어낸 값이고 어디에도 쓰이지 않는다.
#
# 쓰는 법: bash scripts/ci/selftest.sh

set -uo pipefail
export PYTHONDONTWRITEBYTECODE=1

here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT

good="$work/good"
mkdir -p "$good"
(
  cd "$root" || exit 2
  if git rev-parse --show-toplevel >/dev/null 2>&1; then
    git ls-files -z --cached --others --exclude-standard
  else
    find . -name .git -prune -o -type f -print0
  fi
) | while IFS= read -r -d '' name; do
  name="${name#./}"
  [[ -f "$root/$name" ]] || continue
  mkdir -p "$good/$(dirname "$name")"
  cp "$root/$name" "$good/$name"
done

pass=0
fail=0
note() { printf '  %s %s\n' "$1" "$2"; }

fresh() {
  rm -rf -- "$work/case"
  cp -R "$good" "$work/case"
}

# expect_fail <설명> <검사 명령...> : 검사가 걸려야 한다. 출력에 SECRET 값이 그대로 나오면 안 된다.
expect_fail() {
  local what="$1"
  shift
  local out
  if out="$("$@" "$work/case" 2>&1)"; then
    fail=$((fail + 1))
    note "못 잡음:" "$what"
  elif [[ -n "${SECRET:-}" && "$out" == *"$SECRET"* ]]; then
    fail=$((fail + 1))
    note "값을 출력함:" "$what"
  else
    pass=$((pass + 1))
  fi
  SECRET=""
}

expect_pass() {
  local what="$1"
  shift
  if "$@" "$work/good" >/dev/null 2>&1; then
    pass=$((pass + 1))
  else
    fail=$((fail + 1))
    note "멀쩡한데 걸림:" "$what"
  fi
}

python="${PYTHON:-python3}"
secrets=("$python" "$here/check_secrets.py")
links=("$python" "$here/check_links.py")
config=("$python" "$here/check_config.py")
shell=(bash "$here/check_shell.sh")

fill() { printf "%${2}s" '' | tr ' ' "$1"; }

expect_pass "비밀값 검사" "${secrets[@]}"
expect_pass "링크 검사" "${links[@]}"
expect_pass "설정 검사" "${config[@]}"
expect_pass "셸 검사" "${shell[@]}"

# 비밀값과 개인 정보
fresh; SECRET="gh""p_$(fill a 36)"; printf 'token: %s\n' "$SECRET" > "$work/case/docs/leak.md"
expect_fail "GitHub 토큰 모양" "${secrets[@]}"

fresh; SECRET="disc""ord.com/api/web""hooks/123456789012345678/$(fill b 40)"; printf 'https://%s\n' "$SECRET" > "$work/case/docs/leak.md"
expect_fail "Discord 웹훅 주소" "${secrets[@]}"

fresh; SECRET="nt""n_$(fill c 30)"; printf '%s\n' "$SECRET" > "$work/case/notes.txt"
expect_fail "Notion 토큰 모양" "${secrets[@]}"

fresh; printf -- '-----BEGIN %s KEY-----\n' "RSA PRIVATE" > "$work/case/notes.txt"
expect_fail "개인 키 블록" "${secrets[@]}"

fresh; SECRET="tester""@""mailhost.co.kr"; printf '문의: %s\n' "$SECRET" > "$work/case/docs/leak.md"
expect_fail "이메일 주소" "${secrets[@]}"

fresh; SECRET="0""10-1234-5678"; printf '연락처 %s\n' "$SECRET" > "$work/case/docs/leak.md"
expect_fail "휴대전화 번호 모양" "${secrets[@]}"

fresh; printf 'A=1\n' > "$work/case/.env"
expect_fail ".env 파일" "${secrets[@]}"

# 사람을 가리키지 않는 주소는 걸리지 않아야 한다
fresh; printf '%s\n' "12345+someone@users.noreply.github.com" "user@example.com" > "$work/case/docs/ok.md"
if "${secrets[@]}" "$work/case" >/dev/null 2>&1; then pass=$((pass + 1)); else fail=$((fail + 1)); note "멀쩡한데 걸림:" "noreply와 example 주소"; fi

# 링크와 절 참조
fresh; printf '[없는 문서](docs/no-such-file.md)\n' > "$work/case/docs/broken.md"
expect_fail "없는 파일로 가는 링크" "${links[@]}"

fresh; printf '[없는 제목](../AGENTS.md#no-such-heading)\n' > "$work/case/docs/broken.md"
expect_fail "없는 제목으로 가는 링크" "${links[@]}"

fresh; printf 'AGENTS.md 99절을 본다.\n' > "$work/case/docs/broken.md"
expect_fail "없는 절 번호" "${links[@]}"

# 설정 파일과 양식
fresh; printf '[{"name": "a", "color": "ffffff"},\n' > "$work/case/.github/labels.json"
expect_fail "깨진 JSON" "${config[@]}"

fresh; printf 'name: x\ndescription: y\nbody:\n  - type: input\n    id: same\n    attributes:\n      label: 하나\n  - type: input\n    id: same\n    attributes:\n      label: 둘\n' > "$work/case/.github/ISSUE_TEMPLATE/dup.yml"
expect_fail "이슈 양식의 같은 id" "${config[@]}"

fresh; printf 'name: x\ndescription: y\nlabels: ["no-such-label"]\nbody:\n  - type: input\n    attributes:\n      label: 하나\n' > "$work/case/.github/ISSUE_TEMPLATE/label.yml"
expect_fail "없는 라벨을 붙이는 양식" "${config[@]}"

fresh; printf 'name: x\ndescription: y\nbody:\n  - type: markdown\n    attributes:\n      value: 글만 있다\n' > "$work/case/.github/ISSUE_TEMPLATE/empty.yml"
expect_fail "입력 칸이 없는 양식" "${config[@]}"

fresh; printf 'name: x\non: pull_request_target\njobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo hi\n' > "$work/case/.github/workflows/bad.yml"
expect_fail "pull_request_target" "${config[@]}"

fresh; printf 'name: x\non: pull_request_target\njobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo hi\n' > "$work/case/.github/workflows/conflict-alert.yml"
expect_fail "전에 허용했던 파일의 pull_request_target" "${config[@]}"

fresh; printf '      - run: git fetch origin "refs/pull/1/merge"\n' >> "$work/case/.github/workflows/conflict-alert.yml"
expect_fail "비밀값을 쓰는 워크플로가 PR의 코드를 받음" "${config[@]}"

fresh; printf '      - uses: someone/some-action@v1\n' >> "$work/case/.github/workflows/auto-merge.yml"
expect_fail "쓰기 권한을 쓰는 워크플로가 남의 액션을 씀" "${config[@]}"

fresh
# 아래 줄의 $GITHUB_SHA는 글자 그대로 적으려는 것이다.
# shellcheck disable=SC2016
printf '      - run: git fetch origin "$GITHUB_SHA"\n' >> "$work/case/.github/workflows/auto-merge.yml"
expect_fail "쓰기 권한을 쓰는 워크플로가 PR을 합쳐 본 커밋을 받음" "${config[@]}"

fresh; printf 'name: x\non:\n  workflow_run:\n    workflows: [branch-push]\n    types: [requested]\njobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo hi\n' > "$work/case/.github/workflows/bad.yml"
expect_fail "정해 두지 않은 파일의 workflow_run" "${config[@]}"

fresh; sed -i.bak 's/^name: branch-push$/name: renamed/' "$work/case/.github/workflows/branch-push.yml"; rm -f "$work/case/.github/workflows/branch-push.yml.bak"
expect_fail "workflow_run이 가리키는 워크플로의 이름이 바뀜" "${config[@]}"

fresh; printf 'name: x\non: push\njobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n   - run: echo hi\n' > "$work/case/.github/workflows/bad.yml"
expect_fail "깨진 YAML" "${config[@]}"

fresh; printf '{"shared": [{"id": "A B", "paths": ["../x"]}], "groups": []}\n' > "$work/case/.github/conflict-rules.json"
expect_fail "모양이 틀린 겹침 규칙" "${config[@]}"

fresh; printf '{"shared": []}\n' > "$work/case/.github/conflict-rules.json"
expect_fail "groups가 없는 겹침 규칙" "${config[@]}"

fresh; printf '# 다른 내용\n' > "$work/case/CLAUDE.md"
expect_fail "연결 파일이 AGENTS.md를 안 가리킴" "${config[@]}"

fresh; rm -f -- "$work/case/AGENTS.md"
expect_fail "AGENTS.md가 없음" "${config[@]}"

fresh; printf 'x\n' > "$work/case/docs/$(printf 'a\nb').md"
expect_fail "이름에 줄바꿈이 든 파일" "${config[@]}"

# 셸 스크립트
fresh; mkdir -p "$work/case/scripts"; printf 'if true; then\n  echo 닫지 않음\n' > "$work/case/scripts/bad.sh"
expect_fail "셸 문법 오류" "${shell[@]}"

if ((fail > 0)); then
  echo "검사가 실제로 잡는지: ${fail}건이 기대와 다름 (맞은 것 ${pass}건)"
  exit 1
fi
echo "검사가 실제로 잡는지: ${pass}건 모두 기대대로"
