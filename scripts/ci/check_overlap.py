#!/usr/bin/env python3
"""겹침 검사. 이 PR이 열려 있는 다른 PR과 같은 파일을 고치는지 본다.

AGENTS.md 3절의 "바꿀 파일이 다른 열린 이슈와 겹치지 않는다"를 PR에서 기계로 한 번 더 본다.
같은 파일을 두 PR이 고치면 먼저 합쳐진 쪽 때문에 나머지에서 충돌이 나기 쉽다.

기본 동작: 같은 브랜치로 가는 열린 PR 가운데 같은 파일을 고치는 것이 있으면 걸린다.
포크에서 온 PR과는 견주지 않는다. 이 저장소 안의 브랜치에서 연 PR끼리만 본다.
규칙 파일(.github/conflict-rules.json)로 두 가지를 바꾼다.
- shared: 여러 PR이 같이 고쳐도 되는 파일. 겹쳐도 알리기만 한다.
- groups: 파일이 달라도 같이 고치면 안 되는 묶음. 한 묶음 안의 파일을 두 PR이 나눠 고치면 걸린다.
규칙을 더하는 법은 docs/automation.md 2절에 있다.

기본 검사(run-all.sh)에는 들어가지 않는다. GitHub에 물어봐야 해서 네트워크가 필요하다.

쓰는 법:
  GitHub Actions의 PR 실행 안에서: python3 scripts/ci/check_overlap.py
  내 컴퓨터에서: python3 scripts/ci/check_overlap.py --repo <주인 아이디>/<저장소 이름> --pr <PR 번호>
공개 저장소는 토큰 없이도 읽힌다. GITHUB_TOKEN이 있으면 그 토큰으로 읽는다.
"""

import argparse
import json
import os
import re
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import Report  # noqa: E402
from _github import ApiError, GitHub, changed_paths, clean, from_fork, read_event, say  # noqa: E402

RULES_FILE = ".github/conflict-rules.json"
RULE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,49}$")


def glob_to_regex(pattern):
    """경로 무늬를 정규식으로 바꾼다. **는 폴더를 넘어, *와 ?는 폴더 안에서만 맞춘다."""
    out, i = [], 0
    while i < len(pattern):
        ch = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif ch == "*":
            out.append("[^/]*")
            i += 1
        elif ch == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(ch))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def validate_rules(data):
    """규칙 파일의 모양을 본다. 잘못된 곳을 글로 돌려준다. 빈 목록이면 문제없다."""
    problems = []
    if not isinstance(data, dict):
        return ["맨 위는 키와 값의 묶음이어야 한다."]
    for key in data:
        if key not in ("about", "shared", "groups"):
            problems.append(f"모르는 키 '{key}'이(가) 있다. about, shared, groups만 쓴다.")
    seen = set()
    for section in ("shared", "groups"):
        rules = data.get(section)
        if not isinstance(rules, list):
            problems.append(f"{section}은(는) 배열이어야 한다. 규칙이 없으면 []로 둔다.")
            continue
        for index, rule in enumerate(rules, 1):
            where = f"{section} {index}번째"
            if not isinstance(rule, dict):
                problems.append(f"{where}: 키와 값의 묶음이어야 한다.")
                continue
            rule_id = rule.get("id")
            if not isinstance(rule_id, str) or not RULE_ID.match(rule_id):
                problems.append(f"{where}: id는 영문 소문자, 숫자, -로 50자까지 적는다.")
            elif rule_id in seen:
                problems.append(f"{where}: id '{rule_id}'이(가) 앞의 규칙과 같다.")
            else:
                seen.add(rule_id)
            for key in ("reason", "from"):
                if not isinstance(rule.get(key), str) or not rule[key].strip():
                    problems.append(f"{where}: {key}이(가) 없거나 비어 있다.")
            paths = rule.get("paths")
            if not isinstance(paths, list) or not paths:
                problems.append(f"{where}: paths가 없거나 비어 있다.")
                continue
            for path in paths:
                if not isinstance(path, str) or not path.strip():
                    problems.append(f"{where}: paths의 값은 글자여야 한다.")
                elif path.startswith("/") or ".." in path.split("/") or "\\" in path:
                    problems.append(f"{where}: 경로는 저장소 맨 위 기준으로 적는다. /로 시작하거나 ..과 \\를 쓰지 않는다.")
                elif path.strip("*/") == "":
                    problems.append(f"{where}: 저장소 전체를 가리키는 무늬는 쓰지 않는다.")
            for key in rule:
                if key not in ("id", "paths", "reason", "from"):
                    problems.append(f"{where}: 모르는 키 '{key}'이(가) 있다.")
    return problems


def load_rules(root):
    """규칙 파일을 읽는다. 파일이 없으면 빈 규칙이다. 모양이 틀리면 ValueError."""
    path = os.path.join(root, RULES_FILE)
    if not os.path.isfile(path):
        return {"shared": [], "groups": []}
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    problems = validate_rules(data)
    if problems:
        raise ValueError("; ".join(problems))
    return data


def _matcher(rule):
    patterns = [glob_to_regex(p) for p in rule["paths"]]
    return lambda path: any(p.match(path) for p in patterns)


def find_overlaps(my_paths, others, rules):
    """겹치는 곳을 찾는다.

    others: [(PR 번호, 그 PR이 고친 경로 모음)]
    돌려주는 것: (걸린 것, 알리기만 할 것). 각각 (경로, 글)의 목록이다.
    """
    shared = [(rule["id"], _matcher(rule)) for rule in rules.get("shared", [])]
    groups = [(rule["id"], _matcher(rule)) for rule in rules.get("groups", [])]
    errors, notices = [], []
    for number, their_paths in others:
        same = sorted(my_paths & their_paths)
        for path in same:
            rule_id = next((rid for rid, match in shared if match(path)), None)
            if rule_id:
                notices.append((path, f"PR #{number}도 이 파일을 고친다. 규칙 '{rule_id}'에 따라 같이 고쳐도 된다."))
            else:
                errors.append((path, f"PR #{number}도 이 파일을 고친다. 어느 쪽을 먼저 합칠지 정한다."))
        for rule_id, match in groups:
            mine = sorted(p for p in my_paths if match(p))
            theirs = sorted(p for p in their_paths if match(p))
            if mine and theirs and not (set(mine) & set(theirs)):
                errors.append((
                    mine[0],
                    f"규칙 '{rule_id}'의 묶음을 PR #{number}와 나눠 고친다. "
                    f"이 PR은 {mine[0]}, PR #{number}는 {clean(theirs[0], 120)}. 어느 쪽을 먼저 합칠지 정한다.",
                ))
    return errors, notices


def open_prs(github, repo, base):
    query = urllib.parse.urlencode({"state": "open", "base": base})
    prs, _ = github.get_all(f"/repos/{repo}/pulls?{query}")
    return prs


def run(github, repo, number, root, report):
    """검사를 돌린다. 볼 수 없어서 건너뛴 PR 번호의 목록을 돌려준다."""
    rules = load_rules(root)
    mine = github.get(f"/repos/{repo}/pulls/{int(number)}")
    base = (mine.get("base") or {}).get("ref") or ""
    my_files, complete = github.get_all(f"/repos/{repo}/pulls/{int(number)}/files")
    my_paths = changed_paths(my_files)
    skipped = [] if complete else [int(number)]
    others = []
    for pr in open_prs(github, repo, base):
        other = pr.get("number")
        if not isinstance(other, int) or other == int(number):
            continue
        if from_fork(pr, repo):
            continue  # 밖에서 누구나 열 수 있는 PR 때문에 팀의 검사가 걸리지 않게 한다.
        files, complete = github.get_all(f"/repos/{repo}/pulls/{other}/files")
        if not complete:
            skipped.append(other)
        others.append((other, changed_paths(files)))
    errors, notices = find_overlaps(my_paths, others, rules)
    for path, message in notices:
        say("notice", f"{clean(path, 200)}: {message}")
    for path, message in errors:
        report.error(clean(path, 200), 0, message)
    print(f"이 PR이 고친 파일 {len(my_paths)}개를 열린 다른 PR {len(others)}건과 견줬다.")
    return skipped


def main():
    parser = argparse.ArgumentParser(description="열린 다른 PR과 같은 파일을 고치는지 본다.")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--pr", type=int, default=0)
    parser.add_argument("--root", default=os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
    args = parser.parse_args()

    number = args.pr or (read_event().get("pull_request") or {}).get("number") or 0
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repo) or not isinstance(number, int) or number <= 0:
        print("저장소와 PR 번호가 필요하다. --repo <주인 아이디>/<저장소 이름> --pr <번호>", file=sys.stderr)
        sys.exit(2)

    report = Report()
    try:
        skipped = run(GitHub(os.environ.get("GITHUB_TOKEN", "")), args.repo, number, args.root, report)
    except ValueError as err:
        report.error(RULES_FILE, 0, f"규칙 파일을 읽지 못했다: {err}")
        skipped = []
    except ApiError as err:
        say("error", f"GitHub에서 PR 목록을 읽지 못했다 ({err}). 겹치는지 확인하지 못했다.")
        sys.exit(1)
    if skipped:
        say("warning", "파일이 너무 많아 끝까지 읽지 못한 PR이 있다: " + ", ".join(f"#{n}" for n in skipped))
    report.finish("겹침 검사")


if __name__ == "__main__":
    main()
