#!/usr/bin/env python3
"""충돌 알림. 열린 PR 가운데 그대로는 합칠 수 없게 된 것을 찾아 Discord로 알린다.

GitHub에는 "충돌이 났다"는 이벤트가 없다. 그래서 아래 때에 PR의 mergeable 값을 직접 읽는다.
- PR의 브랜치에 push가 올 때: 그 브랜치에서 연 PR을 본다. push 직후에 PR을 여는 경우를 보려고 PR이 없으면 잠깐 기다린다.
  이 저장소 안의 브랜치만 본다. branch-push.yml의 실행이 생기면 workflow_run으로 이 스크립트가 돈다.
- main에 push될 때(다른 PR이 합쳐졌을 때): 열린 PR을 모두 보고, 방금 들어간 변경과 같은 파일을 고친 PR만 알린다.
  방금 들어간 변경의 파일 목록을 알 수 없으면 충돌이 난 PR을 모두 알린다.
- Actions 탭에서 손으로 돌릴 때: 충돌이 난 PR을 모두 알린다.

.github/workflows/conflict-alert.yml이 이 파일을 돌린다. 켜는 법과 한계는 docs/automation.md 1절에 있다.

읽는 값 (환경 변수):
  GITHUB_REPOSITORY, GITHUB_EVENT_NAME, GITHUB_EVENT_PATH: GitHub Actions가 넣어 준다.
  GITHUB_TOKEN: PR을 읽는 토큰. 읽기 권한이면 된다.
  DISCORD_WEBHOOK_URL: Discord 웹훅 주소. 저장소 비밀값으로 넣는다. 없으면 찾기만 하고 알리지 않는다.
  DRY_RUN=1: Discord로 보내지 않고 보낼 글만 출력한다.

웹훅 주소는 어디에도 출력하지 않는다. 실행 기록을 누구나 보기 때문이다.
PR 제목과 브랜치 이름은 남이 쓴 글이라 글자로만 다룬다. Discord에서 누구도 호출되지 않게 보낸다.
포크에서 온 PR의 충돌은 실행 기록에만 남기고 Discord로는 알리지 않는다.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ci"))
from _github import (  # noqa: E402
    SHA, ApiError, GitHub, changed_paths, clean, from_fork, pr_paths, read_event, say, write_summary,
)

WEBHOOK = re.compile(r"^https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/(?:v[0-9]+/)?webhooks/[0-9]+/[A-Za-z0-9_-]+$")
MESSAGE_LIMIT = 1900  # Discord는 글 하나에 2000자까지 받는다.
COMPARE_FILE_LIMIT = 300  # 비교 결과는 파일을 300개까지만 준다. 그 이상이면 목록을 믿지 않는다.
BRANCH_TRIES = 21  # 브랜치에 push가 온 뒤, 그 브랜치에서 연 PR이 보일 때까지 읽는 횟수.
BRANCH_WAIT = 15.0  # 그 사이에 쉬는 시간(초). 스물한 번이면 5분쯤 기다린다. PR이 보이면 바로 멈춘다.


def mergeable(github, repo, number, tries=6, wait=5.0, sleep=time.sleep):
    """PR 하나를 읽는다. (PR 정보, 합칠 수 있는지)를 돌려준다.

    합칠 수 있는지는 True, False, None 가운데 하나다. GitHub는 이 값을 뒤에서 계산하고,
    아직 못 했으면 null을 준다. 그때는 잠깐 기다렸다가 다시 읽는다. 끝내 못 받으면 None이다.
    """
    pr = {}
    for attempt in range(tries):
        pr = github.get(f"/repos/{repo}/pulls/{int(number)}")
        if pr.get("state") != "open" or pr.get("mergeable") is not None:
            break
        if attempt < tries - 1:
            sleep(wait)
    if pr.get("state") != "open":
        return pr, True
    value = pr.get("mergeable")
    return pr, value if isinstance(value, bool) else None


def pushed_paths(github, repo, event):
    """main에 방금 들어간 변경이 고친 경로. 알 수 없으면 None."""
    before, after = str(event.get("before") or ""), str(event.get("after") or "")
    if not SHA.match(before) or not SHA.match(after) or set(before) == {"0"}:
        return None
    try:
        data = github.get(f"/repos/{repo}/compare/{before}...{after}")
    except ApiError:
        return None
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, list) or len(files) >= COMPARE_FILE_LIMIT:
        return None
    return changed_paths(files)


def pushed_branch(repo, event):
    """workflow_run 이벤트에서 push가 온 브랜치의 이름을 꺼낸다. 볼 것이 아니면 None.

    이 저장소 안의 브랜치에 온 push만 본다. 브랜치 이름은 남이 지은 글이라 GitHub에 묻는 데만 쓴다.
    """
    run = event.get("workflow_run")
    if not isinstance(run, dict) or run.get("event") != "push":
        return None
    if ((run.get("head_repository") or {}).get("full_name")) != repo:
        return None
    branch = run.get("head_branch")
    return branch if isinstance(branch, str) and branch else None


def branch_pulls(github, repo, branch, tries=BRANCH_TRIES, wait=BRANCH_WAIT, sleep=time.sleep):
    """이 저장소의 그 브랜치에서 연 PR의 번호. 없으면 잠깐씩 기다리며 다시 읽는다. 끝내 없으면 빈 목록."""
    owner = repo.split("/", 1)[0]
    query = urllib.parse.urlencode({"state": "open", "head": f"{owner}:{branch}"})
    for attempt in range(tries):
        prs, _ = github.get_all(f"/repos/{repo}/pulls?{query}")
        numbers = [
            pr.get("number") for pr in prs
            if isinstance(pr, dict) and (pr.get("head") or {}).get("ref") == branch and not from_fork(pr, repo)
        ]
        if numbers:
            return numbers
        if attempt < tries - 1:
            sleep(wait)
    return []


def find_conflicts(github, repo, event_name, event, sleep=time.sleep):
    """충돌이 난 PR을 찾는다. (충돌 난 PR 목록, 확인하지 못한 PR 번호, 본 PR 수)를 돌려준다."""
    pushed = None
    if event_name == "workflow_run":
        branch = pushed_branch(repo, event)
        numbers = branch_pulls(github, repo, branch, sleep=sleep) if branch else []
    else:
        branch = (event.get("repository") or {}).get("default_branch") or "main"
        if event_name == "push":
            ref = str(event.get("ref") or "")
            branch = ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else branch
            pushed = pushed_paths(github, repo, event)
        query = urllib.parse.urlencode({"state": "open", "base": branch})
        prs, _ = github.get_all(f"/repos/{repo}/pulls?{query}")
        numbers = [pr.get("number") for pr in prs]
    numbers = [n for n in numbers if isinstance(n, int) and n > 0]

    conflicts, unknown = [], []
    for number in numbers:
        pr, ok = mergeable(github, repo, number, sleep=sleep)
        if ok is None:
            unknown.append(number)
            continue
        if ok:
            continue
        if pushed is not None:
            try:
                paths = pr_paths(github, repo, number)
            except ApiError:
                paths = None
            if paths is not None and not (paths & pushed):
                continue  # 이번 push와 상관없이 전부터 충돌이던 PR이다. 다시 알리지 않는다.
        conflicts.append(pr)
    return conflicts, unknown, len(numbers)


def describe(pr, server, repo):
    number = int(pr.get("number") or 0)
    title = clean(pr.get("title"), 80)
    author = clean((pr.get("user") or {}).get("login"), 40)
    branch = clean((pr.get("head") or {}).get("ref"), 60)
    base = clean((pr.get("base") or {}).get("ref"), 60)
    return f"- #{number} `{title}` 작성 {author}, `{branch}` → `{base}`\n  {server}/{repo}/pull/{number}"


def build_message(conflicts, server, repo):
    """Discord에 보낼 글. 2000자를 넘지 않게 자른다."""
    head = "충돌이 난 PR이 있다. 이대로는 합칠 수 없다."
    tail = '푸는 순서는 AGENTS.md 3절 "충돌이 났을 때"에 있다.'
    lines, used = [], len(head) + len(tail) + 2
    for index, pr in enumerate(conflicts):
        line = describe(pr, server, repo)
        if used + len(line) + 1 > MESSAGE_LIMIT - 20:
            lines.append(f"- 그 밖에 {len(conflicts) - index}건")
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join([head, *lines, tail])


def webhook_url(raw):
    """비밀값에서 웹훅 주소를 꺼낸다. (주소, 알릴 말)을 돌려준다. 주소가 없거나 모양이 틀리면 주소는 None."""
    value = (raw or "").strip()
    if not value:
        return None, "DISCORD_WEBHOOK_URL 비밀값이 없어서 Discord로는 알리지 않았다. 넣는 법은 docs/automation.md 1절에 있다."
    note = ""
    for suffix in ("/github", "/slack"):
        if value.endswith(suffix):
            value = value[: -len(suffix)]
            note = f"DISCORD_WEBHOOK_URL 끝의 {suffix}는 빼고 보냈다. 이 알림에는 Discord에서 복사한 주소를 그대로 넣는다."
    if not WEBHOOK.match(value):
        return None, "DISCORD_WEBHOOK_URL이 Discord 웹훅 주소의 모양이 아니다. 값을 다시 넣는다. 보내지 않았다."
    return value, note


def send(url, content, env=None):
    """Discord 웹훅으로 글을 보낸다. HTTP 상태 코드를 돌려준다. 실패하면 0이나 그 코드다.

    주소는 curl의 인자로 넘기지 않고 표준 입력으로 넘긴다. curl의 오류 글도 출력하지 않는다.
    """
    if not shutil.which("curl"):
        return 0
    payload = {"content": content, "allowed_mentions": {"parse": []}}
    with tempfile.NamedTemporaryFile("w", suffix=".json", encoding="utf-8", delete=False) as handle:
        json.dump(payload, handle, ensure_ascii=False)
        body = handle.name
    try:
        done = subprocess.run(
            [
                "curl", "--silent", "--max-time", "20", "--retry", "2", "--config", "-",
                "--header", "Content-Type: application/json", "--data-binary", "@" + body,
                "--output", os.devnull, "--write-out", "%{http_code}",
            ],
            input=f'url = "{url}"\n', capture_output=True, text=True, timeout=120, env=env, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return 0
    finally:
        os.unlink(body)
    code = done.stdout.strip()[-3:]
    return int(code) if code.isdigit() else 0


def main():
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        print("GITHUB_REPOSITORY가 필요하다.", file=sys.stderr)
        return 2
    server = (os.environ.get("GITHUB_SERVER_URL") or "https://github.com").rstrip("/")
    event_name = os.environ.get("GITHUB_EVENT_NAME", "workflow_dispatch")
    github = GitHub(os.environ.get("GITHUB_TOKEN", ""))

    event = read_event()
    try:
        conflicts, unknown, looked = find_conflicts(github, repo, event_name, event)
    except ApiError as err:
        say("error", f"GitHub에서 PR을 읽지 못했다 ({err}). 충돌을 확인하지 못했다.")
        return 1

    outside = [pr for pr in conflicts if from_fork(pr, repo)]
    conflicts = [pr for pr in conflicts if not from_fork(pr, repo)]
    branch = pushed_branch(repo, event) if event_name == "workflow_run" else None
    if event_name == "workflow_run" and not branch:
        summary = ["이 저장소 안의 브랜치에 온 push만 본다. 이번 실행은 볼 것이 없다."]
    elif branch:
        summary = [
            f"`{clean(branch, 60)}` 브랜치에 push가 왔다. 이 브랜치에서 연 PR {looked}건을 봤다. "
            f"충돌 {len(conflicts)}건, 확인하지 못한 것 {len(unknown)}건."
        ]
    else:
        summary = [f"열린 PR {looked}건을 봤다. 충돌 {len(conflicts)}건, 확인하지 못한 것 {len(unknown)}건."]
    summary += [f"- 충돌: #{int(pr.get('number') or 0)} `{clean(pr.get('title'), 80)}`" for pr in conflicts]
    if outside:
        # 밖에서 누구나 열 수 있는 PR이 팀의 Discord에 글을 올리게 두지 않는다.
        text = ", ".join(f"#{int(pr.get('number') or 0)}" for pr in outside)
        summary.append(f"- 포크에서 온 PR의 충돌은 Discord로 알리지 않음: {text}")
    if unknown:
        text = ", ".join(f"#{n}" for n in unknown)
        summary.append(f"- GitHub가 합칠 수 있는지 계산을 끝내지 않아 확인하지 못함: {text}")
        say("warning", f"합칠 수 있는지 확인하지 못한 PR이 있다: {text}. Actions 탭에서 다시 돌리면 본다.")
    print(summary[0])
    write_summary(summary)
    if not conflicts:
        return 0

    message = build_message(conflicts, server, repo)
    if os.environ.get("DRY_RUN") == "1":
        print("DRY_RUN이라 보내지 않았다. 보낼 글:")
        print(message)
        return 0
    raw = os.environ.get("DISCORD_WEBHOOK_URL", "")
    url, note = webhook_url(raw)
    if url is None:
        # 값이 아예 없으면 꺼 둔 것으로 본다. 값이 있는데 모양이 틀리면 실패로 알린다.
        say("error" if raw.strip() else "notice", note)
        return 1 if raw.strip() else 0
    if note:
        say("notice", note)
    code = send(url, message)
    if 200 <= code < 300:
        print(f"Discord로 알렸다. 충돌 {len(conflicts)}건.")
        return 0
    say("error", f"Discord로 보내지 못했다 (HTTP {code}). 웹훅이 지워졌거나 주소가 바뀌었는지 본다.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
