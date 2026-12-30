#!/usr/bin/env python3
"""자동 병합을 걸어도 되는지 본다. 걸어도 되면 다음 단계가 `gh pr merge --auto`로 건다.

GitHub의 자동 병합은 "꼭 받아야 하는 승인"과 "꼭 통과해야 하는 검사"만 기다린다.
main에 그런 규칙이 없으면 기다릴 것이 없어서 리뷰 없이 바로 합쳐진다.
그래서 아래를 모두 채울 때만 건다. 하나라도 빠지면 걸지 않고 실패로 끝난다.

1. 저장소 변수 AUTO_MERGE가 true다. (기본은 꺼짐)
2. 저장소 변수 AUTO_MERGE_METHOD가 merge, squash, rebase 가운데 하나다. 기본값은 없다. 팀이 정한 병합 방식을 넣는다.
3. PR이 가는 브랜치에 걸린 규칙(ruleset)이 승인을 1건 이상 요구한다.
4. 그 규칙이 새 커밋이 올라오면 앞선 승인을 무효로 한다. 승인 뒤에 올라온 커밋이 리뷰 없이 합쳐지지 않게 한다.
5. 그 규칙이 통과해야 하는 검사를 하나 이상 요구한다. 없으면 검사가 실패해도 합쳐진다.
6. 규칙이 병합 방식을 정해 뒀으면 AUTO_MERGE_METHOD가 그 안에 있다.
7. 저장소 설정에서 자동 병합 허용이 켜져 있다. (읽을 수 있을 때만 본다)

Draft PR, 포크에서 온 PR, 이미 자동 병합이 걸린 PR에는 걸지 않는다. 실패로 치지 않고 건너뛴다.

.github/workflows/auto-merge.yml이 이 파일을 돌린다. 켜는 순서는 docs/automation.md 3절에 있다.
규칙은 ruleset만 읽는다. 예전 방식(branch protection)으로 건 규칙은 읽지 못해서 걸지 않는다.
"""

import os
import re
import sys
import urllib.parse

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ci"))
from _github import ApiError, GitHub, read_event, say  # noqa: E402

METHODS = ("merge", "squash", "rebase")


def summarize_rules(rules):
    """브랜치에 걸린 규칙을 모아 본다. 여러 ruleset이 걸려 있으면 모두 같이 적용된다."""
    found = {"approvals": 0, "dismiss_stale": False, "checks": [], "methods": None, "pull_request": False}
    for rule in rules if isinstance(rules, list) else []:
        if not isinstance(rule, dict):
            continue
        params = rule.get("parameters") if isinstance(rule.get("parameters"), dict) else {}
        if rule.get("type") == "pull_request":
            found["pull_request"] = True
            count = params.get("required_approving_review_count")
            if isinstance(count, int) and not isinstance(count, bool):
                found["approvals"] = max(found["approvals"], count)
            if params.get("dismiss_stale_reviews_on_push") is True:
                found["dismiss_stale"] = True
            allowed = params.get("allowed_merge_methods")
            if isinstance(allowed, list):
                allowed = {str(m) for m in allowed}
                found["methods"] = allowed if found["methods"] is None else found["methods"] & allowed
        elif rule.get("type") == "required_status_checks":
            for check in params.get("required_status_checks") or []:
                if isinstance(check, dict) and isinstance(check.get("context"), str):
                    found["checks"].append(check["context"])
    return found


def problems(rules, method, allow_auto_merge=None):
    """걸면 안 되는 이유를 모은다. 빈 목록이면 걸어도 된다."""
    out = []
    if method not in METHODS:
        out.append("저장소 변수 AUTO_MERGE_METHOD가 없거나 merge, squash, rebase 가운데 하나가 아니다.")
    found = summarize_rules(rules)
    if not found["pull_request"]:
        out.append("이 브랜치에 PR 승인을 요구하는 규칙(ruleset)이 없다. 지금 걸면 리뷰 없이 합쳐진다.")
    else:
        if found["approvals"] < 1:
            out.append("규칙이 요구하는 승인 수가 0이다. 지금 걸면 리뷰 없이 합쳐진다.")
        if not found["dismiss_stale"]:
            out.append("규칙에 '새 커밋이 올라오면 앞선 승인을 무효로 한다'가 꺼져 있다. 승인 뒤에 올라온 커밋이 리뷰 없이 합쳐질 수 있다.")
        if found["methods"] is not None and method in METHODS and method not in found["methods"]:
            out.append("AUTO_MERGE_METHOD가 규칙이 허용한 병합 방식에 없다.")
    if not found["checks"]:
        out.append("규칙에 통과해야 하는 검사가 없다. 지금 걸면 검사가 실패해도 합쳐진다.")
    if allow_auto_merge is False:
        out.append("저장소 설정에서 자동 병합 허용(Allow auto-merge)이 꺼져 있다.")
    return out


def skip_reason(pr, repo):
    """이 PR에 걸지 않고 넘어갈 이유. 없으면 빈 글."""
    if not isinstance(pr, dict) or not isinstance(pr.get("number"), int):
        return "PR 정보가 없다."
    if pr.get("state") != "open":
        return "열려 있는 PR이 아니다."
    if pr.get("draft"):
        return "Draft PR이다. Ready for review로 바뀌면 그때 본다."
    head_repo = ((pr.get("head") or {}).get("repo") or {}).get("full_name")
    if head_repo != repo:
        return "이 저장소 밖(포크)에서 온 PR이다."
    if pr.get("auto_merge"):
        return "이미 자동 병합이 걸려 있다."
    return ""


def write_output(values):
    path = os.environ.get("GITHUB_OUTPUT", "")
    lines = [f"{key}={value}" for key, value in values.items()]
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    else:
        print("\n".join(lines))


def main():
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        print("GITHUB_REPOSITORY가 필요하다.", file=sys.stderr)
        return 2
    if os.environ.get("AUTO_MERGE", "") != "true":
        print("자동 병합은 꺼져 있다 (저장소 변수 AUTO_MERGE가 true가 아니다). 아무것도 하지 않는다.")
        write_output({"enable": "false"})
        return 0

    pr = read_event().get("pull_request")
    reason = skip_reason(pr, repo)
    if reason:
        say("notice", f"자동 병합을 걸지 않았다: {reason}")
        write_output({"enable": "false"})
        return 0

    method = os.environ.get("AUTO_MERGE_METHOD", "").strip().lower()
    base = str((pr.get("base") or {}).get("ref") or "")
    github = GitHub(os.environ.get("GITHUB_TOKEN", ""))
    try:
        rules = github.get(f"/repos/{repo}/rules/branches/{urllib.parse.quote(base, safe='/')}")
        allow = github.get(f"/repos/{repo}").get("allow_auto_merge")
    except ApiError as err:
        say("error", f"브랜치 규칙을 읽지 못했다 ({err}). 자동 병합을 걸지 않았다.")
        write_output({"enable": "false"})
        return 1

    found = problems(rules, method, allow if isinstance(allow, bool) else None)
    if found:
        for line in found:
            say("error", line)
        say("error", "자동 병합을 걸지 않았다. 켜는 순서는 docs/automation.md 3절에 있다.")
        write_output({"enable": "false"})
        return 1

    print(f"PR #{pr['number']}에 자동 병합을 건다. 병합 방식: {method}")
    write_output({"enable": "true", "number": str(pr["number"]), "method": method})
    return 0


if __name__ == "__main__":
    sys.exit(main())
