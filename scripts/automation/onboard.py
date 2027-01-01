"""첫 세션에서 계정, 업무와 리뷰 배정을 읽기 전용으로 대조한다. 표준 라이브러리만 쓴다."""

import argparse
import json
import os
import re
import subprocess
import sys

REPO = "FrogRim/mandatepay"
POLICY = ".github/review-policy.json"
TABLE = "docs/connect-your-ai.md"
JOBS = {"A": "에이전트와 결제 요청 API", "B": "결제 서버와 DB, 동시성", "C": "인프라와 테스트, 모의 결제사"}
FIRST = ("first-1", "first-2")
LOGIN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}")
ACCESS = {"push": "push 권한 있음", "read": "읽기 전용", "unknown": "저장소 권한 미확인"}
CONNECTION = {"listed": "연결 표에 있음", "missing": "연결 표에 없음",
              "mismatch": "게시 계정 불일치", "unknown": "현재 AI 미확인"}
SEAT = {"empty": "미배정", "other": "다른 AI", "assigned": "이 AI", "unknown": "배정 있음"}
HELP = {
    "git": "공식 저장소의 origin/main과 Git 설치를 확인한다. PR의 시작 스크립트는 실행하지 않는다.",
    "config": "AGENTS.md, 연결 표와 배정표가 맞는지 저장소 주인에게 확인한다.",
    "cli": "GitHub CLI(gh)를 설치하거나 연결된 GitHub 도구로 본인 계정을 확인한다.",
    "auth": "본인 터미널에서 gh auth login --hostname github.com 으로 로그인한다.",
    "network": "GitHub 응답을 확인하지 못했다. 네트워크와 gh auth status를 본인 터미널에서 확인한다.",
    "account": "개인 GitHub 계정으로 전환한다. 앱이나 봇 계정을 담당자로 추정하지 않는다.",
    "owner": "GitHub 계정을 확인한다. 팀 담당표 등록은 저장소 주인과 협의한다.",
    "read": "저장소 초대를 수락했는지 확인한다. 쓰기가 필요하면 주인에게 권한을 요청한다.",
    "access": "저장소 접근 권한과 GitHub 앱의 저장소 선택을 확인한다.",
    "ai": "사용 중인 AI와 게시 계정을 docs/connect-your-ai.md 6절에서 확인한다.",
    "register": "담당자와 연결을 확인하고 이슈와 PR로 docs/connect-your-ai.md 6절에 등록한다.",
    "identity": "실제 게시 계정과 연결 표를 담당자와 대조한다. 확인 전 판정하지 않는다.",
    "review": "자동 리뷰를 맡을 때만 팀과 배정표 등록을 협의한다. docs/review-pipeline.md 1절을 따른다.",
    "token": "리뷰 실행기에만 담당자 인증 환경 변수를 설정한다. 값은 대화나 파일에 넣지 않는다.",
    "check": "리뷰 전 docs/review-pipeline.md 2절에서 해당 PR의 배정 가능 여부를 조회한다.",
    "c": "C가 올린 PR의 1차 담당은 미정이다. 자기 판정은 금지한다.",
}


class Unavailable(Exception):
    """외부 명령의 원문에는 개인 정보가 있을 수 있어 안내 코드만 전달한다."""


def run(args):
    try:
        return subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=5,
                              env=dict(os.environ, GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1",
                                       GH_PAGER="cat", GH_DEBUG=""))
    except FileNotFoundError:
        raise Unavailable("cli" if args[0] == "gh" else "git") from None
    except (OSError, subprocess.TimeoutExpired):
        raise Unavailable("network" if args[0] == "gh" else "git") from None


def git(*args):
    p = run(["git", "--no-replace-objects", *args])
    if p.returncode:
        raise Unavailable("git")
    return p.stdout.decode("utf-8").strip()


def main_files():
    # 조회 대상은 로컬 origin/main의 한 커밋이다. 현재 작업 트리의 PR 변경은 사용하지 않는다.
    url = git("remote", "get-url", "origin")
    if not re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
                        + REPO + r"(?:\.git)?/?", url, re.I):
        raise Unavailable("git")
    sha = git("rev-parse", "--verify", "refs/remotes/origin/main^{commit}")
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha):
        raise Unavailable("git")
    return {path: git("show", f"{sha}:{path}") for path in ("AGENTS.md", POLICY, TABLE)}


def github(path):
    # gh의 현재 자격 증명을 그대로 쓴다. 토큰을 명령 인자나 출력에 싣지 않는다.
    fields = {"/user": "{login,type}", "/repos/" + REPO: "{full_name,permissions}"}
    p = run(["gh", "api", "--hostname", "github.com", "--method", "GET", path, "--jq", fields[path]])
    if p.returncode:
        error = p.stderr.lower()
        if b"gh auth login" in error or b"http 401" in error or b"bad credentials" in error:
            raise Unavailable("auth")
        raise Unavailable("network")
    try:
        data = json.loads(p.stdout)
    except (ValueError, RecursionError):
        raise Unavailable("network") from None
    if not isinstance(data, dict):
        raise Unavailable("network")
    return data


def settings(files):
    """맡은 업무는 AGENTS.md, 계정과 자리는 배정표, 연결 기록은 안내 표에서 확인한다."""
    policy = json.loads(files[POLICY])
    owners, reviewers = policy["owners"], policy["reviewers"]
    members = re.findall(r"^\| ([ABC]) \| @([\w-]+) \|", files["AGENTS.md"], re.M)
    if (len(members) != 3 or dict(members) != owners or set(owners) != set(JOBS)
            or len({v.lower() for v in owners.values()}) != 3 or not all(LOGIN.fullmatch(v) for v in owners.values())
            or set(reviewers) != set(FIRST).union(JOBS) or type(policy["version"]) is not int
            or policy["version"] < 1):
        raise ValueError
    names = set()
    for seat, bot in reviewers.items():
        if bot is None:
            continue
        login = owners["C" if seat in FIRST else seat].lower()
        if (bot["login"].lower() != login or not bot["name"].strip()
                or not re.fullmatch(r"[\w .-]{1,60}", bot["name"]) or (login, bot["name"].casefold()) in names):
            raise ValueError
        names.add((login, bot["name"].casefold()))
    table = files[TABLE].split("## 6. 연결된 AI\n", 1)[1].split("\n## ", 1)[0]
    rows = [line for line in table.splitlines() if line.startswith("|")]
    if len(rows) < 2 or "담당 GitHub 아이디" not in rows[0]:
        raise ValueError
    records = {}
    for row in rows[2:]:
        name, _, _, owner, visible = [cell.strip() for cell in row.strip("|").split("|")]
        key = (owner.casefold(), name.casefold())
        if key in records or not name or not owner.startswith("@") or not LOGIN.fullmatch(owner[1:]):
            raise ValueError
        records[key] = visible.casefold()
    return owners, reviewers, records


def diagnose(ai, files, get):
    result = dict(account=None, role=None, access="unknown", connection="unknown", slots={}, steps=[])
    steps = result["steps"]
    try:
        owners, reviewers, records = settings(files)
    except (TypeError, AttributeError, KeyError, IndexError, ValueError, RecursionError):
        steps.append("config")
        return result
    try:
        user = get("/user")
    except Unavailable as exc:
        steps.append(exc.args[0])
        return result
    login = user.get("login")
    if user.get("type") != "User" or not isinstance(login, str) or not LOGIN.fullmatch(login):
        steps.append("account")
        return result
    role = next((k for k, v in owners.items() if v.lower() == login.lower()), None)
    if role is None:
        steps.append("owner")
        return result
    result.update(account=owners[role], role=role)
    try:
        repo = get("/repos/" + REPO)
        if repo.get("full_name") == REPO and isinstance(repo.get("permissions"), dict):
            push = repo["permissions"].get("push")
            if type(push) is bool:
                result["access"] = "push" if push else "read"
    except Unavailable as exc:
        steps.append(exc.args[0])
    if result["access"] != "push":
        steps.append("read" if result["access"] == "read" else "access")

    actor = "@" + login.lower()
    if ai:
        visible = records.get((actor, ai.casefold()))
        result["connection"] = "missing" if visible is None else "listed" if visible == actor else "mismatch"
    if result["connection"] != "listed":
        steps.append({"missing": "register", "mismatch": "identity", "unknown": "ai"}[result["connection"]])
    for seat in (FIRST if role == "C" else ()) + (role,):
        bot = reviewers[seat]
        state = "empty" if bot is None else "unknown"
        if bot and ai:
            state = "assigned" if bot["name"].casefold() == ai.casefold() else "other"
        result["slots"][seat] = state
    if "assigned" in result["slots"].values():
        if result["connection"] != "listed":
            if "identity" not in steps:
                steps.append("identity")
        elif result["access"] == "push":
            steps.append("check" if os.getenv("GH_TOKEN") or os.getenv("GITHUB_TOKEN") else "token")
    elif ai and "empty" in result["slots"].values():
        steps.append("review")
    if role == "C":
        steps.append("c")
    return result


def summary(report):
    role = report["role"]
    who = f"@{report['account']} / {role} {JOBS[role]}" if role else "담당 미확인"
    lines = [f"[mandatepay 시작] {who} / {ACCESS[report['access']]}"]
    if role:
        slots = ", ".join(f"{k} {SEAT[v]}" for k, v in report["slots"].items())
        lines.append(f"AI {CONNECTION[report['connection']]} / {slots}")
    lines.extend(HELP[s] for s in report["steps"])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--ai", help="연결 표의 AI 이름")
    parser.add_argument("--hook", action="store_true", help="AI 세션 시작 응답")
    parser.add_argument("--json", action="store_true", help="진단 결과를 JSON으로 출력")
    args = parser.parse_args()
    try:
        files = main_files()
    except (Unavailable, UnicodeError):
        files = {}
    if files:
        report = diagnose(args.ai, files, github)
    else:
        report = dict(account=None, role=None, access="unknown", connection="unknown", slots={}, steps=["git"])
    text = summary(report)
    if args.hook:
        if args.ai == "GitHub Copilot":
            print(json.dumps({"additionalContext": text}))
        else:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}))
    elif args.json:
        print(json.dumps(report))
    else:
        print(text)


if __name__ == "__main__":
    main()
