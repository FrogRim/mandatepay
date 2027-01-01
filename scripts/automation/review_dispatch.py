"""GitHub 원본을 조회하고, 작업을 선점한 실행기에만 새 세션의 입력을 준다."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "ci"))
from _github import ApiError, GitHub, changed_paths, from_fork, read_event, write_summary
from context_builder import build, issue_ids, requirements
from review_collector import FIRST, SLOTS, event_body, review_body, start_body
from review_gate import LABEL, evaluate

POLICY = HERE.parents[1] / ".github/review-policy.json"


def complete(api, path):
    rows, done = api.get_all(path)
    if not done:
        raise ApiError("목록이 잘려서 집계할 수 없다")
    return rows


def scope(api, root, pr):
    issues = []
    for n in issue_ids(pr):
        item = api.get(f"{root}/issues/{n}")
        if (item["number"] != n or "pull_request" in item or not isinstance(item["title"], str)
                or item["body"] is not None and not isinstance(item["body"], str)):
            raise ApiError("연결된 이슈 원본을 확인할 수 없다")
        issues.append(item)
    blocked = any(label["name"].lower() == "blocked" for obj in issues + [pr] for label in obj["labels"])
    return requirements(issues), blocked


def checks_passed(run, number, base):
    if run.get("status") != "completed" or run.get("conclusion") != "success":
        return False
    # 연결 정보가 비어도 실행 당시 기본 검사가 남긴 PR 번호와 기준 커밋을 대조할 수 있다.
    marker = f"기본 검사 PR #{number} base {base}"
    title = run.get("display_title", "")
    links = [p for p in run.get("pull_requests", []) if p["number"] == number]
    if title.startswith("기본 검사 PR #") and title != marker:
        return False
    if links:
        return any(p.get("base", {}).get("sha") == base for p in links)
    return not run.get("pull_requests") and title == marker


def snapshot(api, repo, number, policy):
    root = "/repos/" + repo
    path = f"{root}/pulls/{number}"
    pr = api.get(path)
    if from_fork(pr, repo) or pr["base"]["ref"] != "main" or pr["state"] != "open":
        raise ValueError("같은 저장소에서 main으로 열린 PR만 지원한다")
    head, base = pr["head"]["sha"], pr["base"]["sha"]
    if not all(re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", x) for x in (head, base)):
        raise ValueError("커밋 확인 실패")
    pr["requirements"], pr["blocked"] = scope(api, root, pr)
    files = complete(api, path + "/files")
    if len(files) != pr["changed_files"]:
        raise ApiError("변경 파일 수 불일치")
    comments = complete(api, f"{root}/issues/{number}/comments")
    runs = api.get(f"{root}/actions/workflows/checks.yml/runs?event=pull_request&head_sha={head}")
    checks = [r for r in runs["workflow_runs"] if r["head_sha"] == head
              and r["head_branch"] == pr["head"]["ref"] and r["event"] == "pull_request"
              and (r.get("head_repository") or {}).get("full_name") == repo
              and r["path"] == ".github/workflows/checks.yml"
              and (not r.get("pull_requests") or any(x["number"] == number for x in r["pull_requests"]))]
    run = max(checks, key=lambda x: x["id"], default={})
    ci_ok = checks_passed(run, number, base)
    report, hidden = evaluate(repo, pr, policy, comments, ci_ok)
    context = build(repo, pr, changed_paths(files), comments, run, hidden)
    latest = api.get(path)
    if (latest["state"] != "open" or latest["head"]["sha"] != head or latest["base"]["ref"] != "main"
            or latest["labels"] != pr["labels"] or latest["user"]["login"] != pr["user"]["login"]
            or scope(api, root, latest) != (pr["requirements"], pr["blocked"])
            or latest["base"]["sha"] != base or latest["body"] != pr["body"]):
        raise ValueError("조회 중 PR이 바뀌었다. 최신 상태로 다시 조회한다")
    return pr, report, context


def gh(path, method, payload):
    # 주소는 저장소와 정수 PR 번호 및 고정 라벨로만 만든다.
    proc = subprocess.run(["gh", "api", "--hostname", "github.com", "--method", method,
                           path, "--input", "-"], input=json.dumps(payload),
                          capture_output=True, text=True, timeout=45)
    if proc.returncode:
        raise ApiError("GitHub 쓰기 실패. 재시도 전에 PR 기록을 확인한다")
    return json.loads(proc.stdout or "null")


def verify_login(api, policy, slot):
    bot = policy["reviewers"][slot]
    if not bot or api.get("/user")["login"].lower() != bot["login"].lower():
        raise ValueError("담당 계정 불일치")


def claim(api, repo, number, policy, slot, post=gh, state_dir=None):
    pr, report, _ = snapshot(api, repo, number, policy)
    if slot not in report["tasks"]:
        raise ValueError("배정되지 않았거나 이미 시작한 작업이다")
    verify_login(api, policy, slot)
    body = start_body(repo, pr, policy, slot, report["released"].get(slot))
    # 같은 실행기의 여러 프로세스는 GitHub의 읽기 지연과 무관하게 하나만 통과한다.
    # 쓰기 결과를 모르면 자동으로 다시 시도하지 않는다.
    if state_dir is not None:
        state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock = state_dir / report["tasks"][slot]
        try:
            lock.touch(mode=0o600, exist_ok=False)
        except FileExistsError as exc:
            raise ValueError("이미 선점한 작업이다. PR 시작 번호를 확인한다") from exc
    receipt = post(f"repos/{repo}/issues/{number}/comments", "POST", {"body": body})
    # 동시에 시작한 경우 GitHub에 먼저 등록된 한 건만 호출한다.
    _, current, context = snapshot(api, repo, number, policy)
    if (current["starts"].get(slot) != receipt["id"] or slot in current["votes"]
            or current["state"] not in ("STAGE_1", "STAGE_2")):
        raise ValueError("선점 실패 또는 대상 변경. AI를 호출하지 않는다")
    return {"slot": slot, "start": receipt["id"], "context": context}


def running_session(api, repo, number, policy, slot, start):
    pr, report, _ = snapshot(api, repo, number, policy)
    if (report["state"] not in ("STAGE_1", "STAGE_2")
            or report["running"].get(slot, {}).get("start") != start):
        raise ValueError("현재 검토 기준의 열린 실행이 아니다")
    return pr, report["running"][slot]["seen"]


def signal(api, repo, number, policy, slot, start, event, confirm_stopped=False, post=gh):
    if event not in ("heartbeat", "stopped") or (event == "stopped") != confirm_stopped:
        raise ValueError("재배정 전 실제 종료를 확인한다")
    verify_login(api, policy, slot)
    _, seen = running_session(api, repo, number, policy, slot, start)
    body = event_body(slot, event, start, seen)
    posted = post(f"repos/{repo}/issues/{number}/comments", "POST", {"body": body})
    _, after, _ = snapshot(api, repo, number, policy)
    if (event == "stopped" and after["released"].get(slot) != start
            or event == "heartbeat" and after["running"].get(slot, {}).get("seen") != posted["id"]):
        raise ValueError("실행 상태가 바뀌었다. PR 기록을 확인한다")
    return {"slot": slot, "start": start, "event": event}


def suspected(report, seconds, now):
    if seconds <= 0:
        raise ValueError("경과 기준은 양수 초로 지정한다")
    return [slot for slot, row in report["running"].items()
            if (now - datetime.fromisoformat(row["last"].replace("Z", "+00:00"))).total_seconds() >= seconds]


def render(api, repo, number, policy, slot, start, result):
    pr, _ = running_session(api, repo, number, policy, slot, start)
    return review_body(pr, policy, slot, start, result)


def refresh(api, repo, number, policy, sync, post=gh):
    pr, report, context = snapshot(api, repo, number, policy)
    if sync and all(policy["reviewers"][s] for s in FIRST) and report["state"] not in (
            "C_AUTHOR_DECISION", "NOT_ELIGIBLE"):
        has_label = LABEL in {x["name"] for x in pr["labels"]}
        endpoint = f"repos/{repo}/issues/{number}/labels"
        if report["first_pass"] and not has_label:
            post(endpoint, "POST", {"labels": [LABEL]})
        elif not report["first_pass"] and has_label:
            from urllib.parse import quote
            post(endpoint + "/" + quote(LABEL), "DELETE", {})
        if has_label != report["first_pass"]:
            _, report, context = snapshot(api, repo, number, policy)
    usage = {key: report[key]["total"] for key in ("usage", "pr_usage")}
    history = context["history"]
    # 공개 요약에는 댓글 본문, 파일명, 외부 입력을 싣지 않는다.
    write_summary([f"### PR #{number} 검토 집계", "",
                   f"커밋 `{context['head']}` / 상태 `{report['state']}`",
                   f"승인 {list(report['votes'].values()).count('승인')}/4. 병합은 사람이 한다.",
                   "시작 가능 " + (", ".join(report["tasks"]) or "없음"),
                   f"입력 댓글 {history['raw_chars']}자 / 색인 {history['index_chars']}자",
                   "", "```json", json.dumps(usage), "```"])
    return {"report": report, "context": context}


def targets(api, repo, event):
    issue = event.get("issue", {})
    if "pull_request" in issue:
        return [issue["number"]]
    if issue and event.get("action") not in ("edited", "labeled", "unlabeled"):
        return []
    run = event.get("workflow_run")
    if run and (run["event"] != "pull_request" or (run.get("head_repository") or {}).get("full_name") != repo):
        return []
    # workflow_run에 PR 번호가 없을 수 있다. 같은 저장소의 열린 PR에서 대조한다.
    prs = complete(api, f"/repos/{repo}/pulls?state=open&base=main")
    return [p["number"] for p in prs if not from_fork(p, repo) and
            (not issue or issue["number"] in issue_ids(p)) and
            (not run or (p["head"]["ref"] == run["head_branch"] and p["head"]["sha"] == run["head_sha"]))]


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "FrogRim/mandatepay"))
    parser.add_argument("--pr", type=int)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--claim", choices=SLOTS)
    mode.add_argument("--render", choices=SLOTS)
    mode.add_argument("--heartbeat", choices=SLOTS)
    mode.add_argument("--recover", choices=SLOTS)
    parser.add_argument("--confirm-stopped", action="store_true")
    parser.add_argument("--stale-after", type=int, metavar="SECONDS")
    mode.add_argument("--actions", action="store_true")
    parser.add_argument("--start", type=int)
    args = parser.parse_args()
    repo = args.repo
    if not re.fullmatch(r"[\w-]+/[\w-][\w.-]*", repo) or (not args.actions and not args.pr):
        parser.error("저장소와 PR 번호를 확인한다")
    if bool(args.recover) != args.confirm_stopped:
        parser.error("--recover와 --confirm-stopped를 함께 지정한다")
    if bool(args.render or args.heartbeat or args.recover) != (args.start is not None):
        parser.error("--render, --heartbeat, --recover에만 --start를 함께 지정한다")
    if args.stale_after is not None and (args.claim or args.render or args.heartbeat or args.recover or args.actions):
        parser.error("--stale-after는 조회 전용이다")
    policy = json.loads(POLICY.read_text(encoding="utf-8"))
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN", "")
    api = GitHub(token, "https://api.github.com")
    if args.actions:
        if os.environ.get("GITHUB_REF") != "refs/heads/main":
            raise ValueError("main 실행만 허용한다")
        for n in targets(api, repo, read_event()):
            row = refresh(api, repo, int(n), policy, True)
            print(f"PR #{int(n)} {row['report']['state']}")
        return
    if (args.claim or args.recover or args.heartbeat) and not token:
        parser.error("담당자의 GH_TOKEN이 필요하다")
    if args.claim:
        data = claim(api, repo, args.pr, policy, args.claim,
                     state_dir=Path.home() / ".mandatepay" / "claims")
    elif args.heartbeat or args.recover:
        data = signal(api, repo, args.pr, policy, args.heartbeat or args.recover,
                      args.start, "heartbeat" if args.heartbeat else "stopped", args.confirm_stopped)
    elif args.render:
        print(render(api, repo, args.pr, policy, args.render, args.start, json.load(sys.stdin)))
        return
    else:
        data = refresh(api, repo, args.pr, policy, False)
        if args.stale_after is not None:
            data["report"]["suspected"] = suspected(data["report"], args.stale_after, datetime.now(timezone.utc))
    print(json.dumps(data, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    try:
        main()
    except (ApiError, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        print("검토 처리 중단:", str(exc) if isinstance(exc, (ApiError, ValueError))
              and not isinstance(exc, json.JSONDecodeError) else type(exc).__name__, file=sys.stderr)
        sys.exit(1)
