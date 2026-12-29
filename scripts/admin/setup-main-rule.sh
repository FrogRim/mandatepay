#!/usr/bin/env bash
# 기본 브랜치(main)에 규칙(ruleset)을 건다.
#
# 늘 넣는 것: PR로만 바꾸기, 강제 push 막기, 브랜치 삭제 막기. 규칙에서 빠지는 사람은 넣지 않는다.
# 팀이 정해서 넣는 값은 기본값이 없다. 하나라도 빠지면 아무것도 바꾸지 않고 멈춘다.
#
# 쓰는 법:
#   REQUIRED_APPROVALS=<0~10> DISMISS_STALE=<true|false> LAST_PUSH_APPROVAL=<true|false> \
#   RESOLVE_THREADS=<true|false> MERGE_METHODS=<merge,squash,rebase 중 하나 이상> \
#   [STATUS_CHECKS="검사 이름 1,검사 이름 2" STRICT_CHECKS=<true|false>] \
#   bash scripts/admin/setup-main-rule.sh <주인 아이디>/<저장소 이름>
#
# DRY_RUN=1 을 붙이면 보낼 내용만 출력하고 보내지 않는다.
# 필요한 것: gh (저장소 관리자 계정으로 로그인), jq
# 뼈대를 main에 올린 다음에 실행한다.

set -euo pipefail

RULESET_NAME="main-protection"

REPO="${1:-}"
if [[ -z "$REPO" || "$REPO" != */* ]]; then
  echo "쓰는 법: bash $0 <주인 아이디>/<저장소 이름>" >&2
  exit 2
fi

command -v jq >/dev/null 2>&1 || { echo "jq 이(가) 필요하다" >&2; exit 2; }

missing=()
for var in REQUIRED_APPROVALS DISMISS_STALE LAST_PUSH_APPROVAL RESOLVE_THREADS MERGE_METHODS; do
  [[ -n "${!var:-}" ]] || missing+=("$var")
done
if ((${#missing[@]} > 0)); then
  echo "팀이 정한 값이 빠졌다: ${missing[*]}" >&2
  echo "docs/owner-setup.md 4절의 표를 채운 뒤 다시 실행한다." >&2
  exit 2
fi

is_bool() { [[ "$1" == "true" || "$1" == "false" ]]; }

[[ "$REQUIRED_APPROVALS" =~ ^([0-9]|10)$ ]] || { echo "REQUIRED_APPROVALS 는 0~10" >&2; exit 2; }
for var in DISMISS_STALE LAST_PUSH_APPROVAL RESOLVE_THREADS; do
  is_bool "${!var}" || { echo "$var 는 true 또는 false" >&2; exit 2; }
done

IFS=',' read -r -a methods <<<"$MERGE_METHODS"
for m in "${methods[@]}"; do
  [[ "$m" == "merge" || "$m" == "squash" || "$m" == "rebase" ]] ||
    { echo "MERGE_METHODS 는 merge, squash, rebase 중에서 쉼표로 적는다" >&2; exit 2; }
done
methods_json="$(printf '%s\n' "${methods[@]}" | jq -R . | jq -s .)"

rules="$(jq -n \
  --argjson approvals "$REQUIRED_APPROVALS" \
  --argjson dismiss "$DISMISS_STALE" \
  --argjson lastpush "$LAST_PUSH_APPROVAL" \
  --argjson threads "$RESOLVE_THREADS" \
  --argjson methods "$methods_json" \
  '[
    {
      type: "pull_request",
      parameters: {
        required_approving_review_count: $approvals,
        dismiss_stale_reviews_on_push: $dismiss,
        require_code_owner_review: false,
        require_last_push_approval: $lastpush,
        required_review_thread_resolution: $threads,
        allowed_merge_methods: $methods
      }
    },
    { type: "non_fast_forward" },
    { type: "deletion" }
  ]')"

if [[ -n "${STATUS_CHECKS:-}" ]]; then
  is_bool "${STRICT_CHECKS:-}" || { echo "STATUS_CHECKS 를 넣으면 STRICT_CHECKS 도 true 또는 false 로 넣는다" >&2; exit 2; }
  IFS=',' read -r -a checks <<<"$STATUS_CHECKS"
  checks_json="$(printf '%s\n' "${checks[@]}" | jq -R '{context: .}' | jq -s .)"
  rules="$(jq -n --argjson rules "$rules" --argjson checks "$checks_json" --argjson strict "$STRICT_CHECKS" \
    '$rules + [{
      type: "required_status_checks",
      parameters: {
        strict_required_status_checks_policy: $strict,
        required_status_checks: $checks
      }
    }]')"
fi

body="$(jq -n --arg name "$RULESET_NAME" --argjson rules "$rules" \
  '{
    name: $name,
    target: "branch",
    enforcement: "active",
    conditions: { ref_name: { include: ["~DEFAULT_BRANCH"], exclude: [] } },
    rules: $rules
  }')"

if [[ "${DRY_RUN:-}" == "1" ]]; then
  echo "$body"
  exit 0
fi

command -v gh >/dev/null 2>&1 || { echo "gh 이(가) 필요하다" >&2; exit 2; }

existing="$(gh api "repos/$REPO/rulesets" --jq ".[] | select(.name == \"$RULESET_NAME\") | .id" | head -n 1)"

if [[ -n "$existing" ]]; then
  echo "$body" | gh api -X PUT "repos/$REPO/rulesets/$existing" --input - >/dev/null
  echo "고침: $RULESET_NAME (id $existing)"
else
  echo "$body" | gh api -X POST "repos/$REPO/rulesets" --input - >/dev/null
  echo "만듦: $RULESET_NAME"
fi
