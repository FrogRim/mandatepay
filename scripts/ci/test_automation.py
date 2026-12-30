#!/usr/bin/env python3
"""겹침 검사, 충돌 알림, 자동 병합 확인이 기대대로 판단하는지 본다.

GitHub와 Discord에는 가지 않는다. GitHub 자리에는 정해 둔 답을 주는 가짜를 끼우고,
Discord 자리에는 이 컴퓨터 안에서만 듣는 가짜 서버를 띄운다.
끝에서는 충돌 알림 스크립트를 통째로 돌린다. 그때도 GitHub 자리에는 이 컴퓨터 안의 가짜 서버가 선다.
가짜 웹훅 주소는 실행할 때 조각을 이어 붙여 만든다. 통째로 적어 두면 비밀값 검사가 이 파일에서 걸린다.

쓰는 법: python3 scripts/ci/test_automation.py
"""

import contextlib
import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "automation"))
sys.dont_write_bytecode = True

import auto_merge_guard as guard  # noqa: E402
import check_overlap as overlap  # noqa: E402
import conflict_alert as alert  # noqa: E402
from _github import ApiError, changed_paths, clean, from_fork  # noqa: E402

REPO = "someone/repo"
FAKE_HOOK = "https://disc" + "ord.com/api/web" + "hooks/" + "1" * 18 + "/" + "a" * 40

passed, failed = 0, []


def check(name, condition):
    global passed
    if condition:
        passed += 1
    else:
        failed.append(name)


class FakeGitHub:
    """정해 둔 답만 주는 GitHub. 같은 경로에 답을 여러 개 주면 부를 때마다 다음 답을 준다."""

    def __init__(self, answers):
        self.answers = {key: list(value) if isinstance(value, tuple) else [value] for key, value in answers.items()}
        self.calls = []

    def get(self, path):
        self.calls.append(path)
        if path not in self.answers:
            raise ApiError(f"GET {path} -> 404")
        queue = self.answers[path]
        return queue.pop(0) if len(queue) > 1 else queue[0]

    def get_all(self, path, max_pages=30):
        data = self.get(path)
        if isinstance(data, dict) and "incomplete" in data:
            return data["incomplete"], False
        return data, True


def files(*names):
    return [{"filename": name} for name in names]


def pr(number, mergeable=True, title="제목", base="main", **extra):
    data = {
        "number": number, "state": "open", "mergeable": mergeable, "title": title, "draft": False,
        "user": {"login": "someone"}, "head": {"ref": f"work-{number}", "repo": {"full_name": REPO}},
        "base": {"ref": base},
    }
    data.update(extra)
    return data


OPEN = f"/repos/{REPO}/pulls?state=open&base=main"


# 1. 경로 무늬
for pattern, path, expected in [
    ("docs/**", "docs/a/b.md", True),
    ("docs/*.md", "docs/a.md", True),
    ("docs/*.md", "docs/a/b.md", False),
    ("*.md", "README.md", True),
    ("*.md", "docs/a.md", False),
    ("**/*.sql", "db/migrations/001.sql", True),
    ("**/*.sql", "001.sql", True),
    ("db/migrations/", "db/migrations/001.sql", False),
    ("src/a?.py", "src/ab.py", True),
    ("src/a?.py", "src/a/b.py", False),
    ("a.b", "axb", False),
]:
    check(f"무늬 {pattern} / {path}", bool(overlap.glob_to_regex(pattern).match(path)) is expected)

# 2. 규칙 파일의 모양
good = {"about": "x", "shared": [], "groups": [{"id": "db", "paths": ["db/**"], "reason": "이유", "from": "PR #1"}]}
check("멀쩡한 규칙", overlap.validate_rules(good) == [])
for name, bad in [
    ("묶음이 아님", []),
    ("shared가 없음", {"groups": []}),
    ("모르는 키", {"shared": [], "groups": [], "extra": 1}),
    ("id가 없음", {"shared": [{"paths": ["a"], "reason": "r", "from": "f"}], "groups": []}),
    ("id가 겹침", {"shared": [{"id": "a", "paths": ["a"], "reason": "r", "from": "f"}],
               "groups": [{"id": "a", "paths": ["b"], "reason": "r", "from": "f"}]}),
    ("이유가 없음", {"shared": [{"id": "a", "paths": ["a"], "from": "f"}], "groups": []}),
    ("paths가 비었음", {"shared": [{"id": "a", "paths": [], "reason": "r", "from": "f"}], "groups": []}),
    ("저장소 밖 경로", {"shared": [{"id": "a", "paths": ["../x"], "reason": "r", "from": "f"}], "groups": []}),
    ("저장소 전체", {"shared": [{"id": "a", "paths": ["**"], "reason": "r", "from": "f"}], "groups": []}),
]:
    check(f"틀린 규칙: {name}", overlap.validate_rules(bad) != [])

# 3. 겹침 찾기
none = {"shared": [], "groups": []}
errors, notices = overlap.find_overlaps({"a.md", "b.md"}, [(7, {"c.md"})], none)
check("겹치지 않음", errors == [] and notices == [])
errors, notices = overlap.find_overlaps({"a.md", "b.md"}, [(7, {"b.md"}), (8, {"a.md", "b.md"})], none)
check("같은 파일", len(errors) == 3 and "PR #7" in errors[0][1] and notices == [])
errors, notices = overlap.find_overlaps(changed_paths([{"filename": "new.md", "previous_filename": "old.md"}]), [(7, {"old.md"})], none)
check("이름을 바꾼 파일의 옛 이름", len(errors) == 1 and errors[0][0] == "old.md")
shared = {"shared": [{"id": "ai-list", "paths": ["docs/list.md"]}], "groups": []}
errors, notices = overlap.find_overlaps({"docs/list.md", "x.py"}, [(7, {"docs/list.md", "x.py"})], shared)
check("같이 고쳐도 되는 파일은 알리기만", len(errors) == 1 and errors[0][0] == "x.py" and len(notices) == 1)
groups = {"shared": [], "groups": [{"id": "migrations", "paths": ["db/migrations/**"]}]}
errors, notices = overlap.find_overlaps({"db/migrations/002_a.sql"}, [(7, {"db/migrations/002_b.sql"}), (8, {"docs/a.md"})], groups)
check("묶음을 나눠 고침", len(errors) == 1 and "migrations" in errors[0][1] and "PR #7" in errors[0][1])

# 4. 겹침 검사를 처음부터 끝까지 (가짜 GitHub)
github = FakeGitHub({
    f"/repos/{REPO}/pulls/5": pr(5),
    f"/repos/{REPO}/pulls/5/files": files("AGENTS.md", "docs/a.md"),
    OPEN: [pr(5), pr(6), pr(7)],
    f"/repos/{REPO}/pulls/6/files": files("docs/a.md"),
    f"/repos/{REPO}/pulls/7/files": files("README.md"),
})


class Collect:
    def __init__(self):
        self.items = []

    def error(self, path, line, message):
        self.items.append((path, message))


report = Collect()
with contextlib.redirect_stdout(io.StringIO()):
    skipped = overlap.run(github, REPO, 5, os.path.join(HERE, "no-such-folder"), report)
check("검사 전체: 겹친 PR만 걸림", [p for p, _ in report.items] == ["docs/a.md"] and "PR #6" in report.items[0][1])
check("검사 전체: 자기 자신과는 견주지 않음", f"/repos/{REPO}/pulls/5/files" in github.calls and skipped == [])
forked = FakeGitHub({
    f"/repos/{REPO}/pulls/5": pr(5),
    f"/repos/{REPO}/pulls/5/files": files("docs/a.md"),
    OPEN: [pr(5), pr(6, head={"ref": "x", "repo": {"full_name": "outsider/repo"}}), pr(7, head={"ref": "y", "repo": None})],
    f"/repos/{REPO}/pulls/6/files": files("docs/a.md"),
    f"/repos/{REPO}/pulls/7/files": files("docs/a.md"),
})
report = Collect()
with contextlib.redirect_stdout(io.StringIO()):
    overlap.run(forked, REPO, 5, os.path.join(HERE, "no-such-folder"), report)
check("검사 전체: 포크에서 온 PR과는 견주지 않음", report.items == [] and f"/repos/{REPO}/pulls/6/files" not in forked.calls)

# 5. 충돌 찾기
quiet = lambda seconds: None  # noqa: E731


def branch_push(branch="work-5", event="push", head_repo=REPO):
    """branch-push 워크플로의 실행이 생겼을 때 충돌 알림이 받는 이벤트."""
    return {"workflow_run": {"event": event, "head_branch": branch, "head_repository": {"full_name": head_repo}}}


def by_branch(branch):
    return f"/repos/{REPO}/pulls?" + urllib.parse.urlencode({"state": "open", "head": f"someone:{branch}"})


github = FakeGitHub({by_branch("work-5"): [pr(5)], f"/repos/{REPO}/pulls/5": pr(5, mergeable=False)})
conflicts, unknown, looked = alert.find_conflicts(github, REPO, "workflow_run", branch_push(), sleep=quiet)
check("브랜치 push: 그 브랜치에서 연 PR의 충돌", [c["number"] for c in conflicts] == [5] and unknown == [] and looked == 1)
github = FakeGitHub({by_branch("work-5"): [pr(5)], f"/repos/{REPO}/pulls/5": pr(5, mergeable=True)})
conflicts, unknown, _ = alert.find_conflicts(github, REPO, "workflow_run", branch_push(), sleep=quiet)
check("브랜치 push: 충돌 없음", conflicts == [] and unknown == [])
github = FakeGitHub({
    by_branch("work-5"): [pr(5)],
    f"/repos/{REPO}/pulls/5": (pr(5, mergeable=None), pr(5, mergeable=None), pr(5, mergeable=False)),
})
conflicts, unknown, _ = alert.find_conflicts(github, REPO, "workflow_run", branch_push(), sleep=quiet)
check("아직 계산 중이면 다시 읽음", [c["number"] for c in conflicts] == [5] and len(github.calls) == 4)
github = FakeGitHub({by_branch("work-5"): [pr(5)], f"/repos/{REPO}/pulls/5": pr(5, mergeable=None)})
conflicts, unknown, _ = alert.find_conflicts(github, REPO, "workflow_run", branch_push(), sleep=quiet)
check("끝내 계산이 안 되면 확인 못 함", conflicts == [] and unknown == [5] and len(github.calls) == 7)
github = FakeGitHub({by_branch("work-5"): [pr(5)], f"/repos/{REPO}/pulls/5": pr(5, mergeable=None, state="closed")})
conflicts, unknown, _ = alert.find_conflicts(github, REPO, "workflow_run", branch_push(), sleep=quiet)
check("닫힌 PR은 넘어감", conflicts == [] and unknown == [])

naps = []
github = FakeGitHub({by_branch("work-5"): ([], [], [pr(5)]), f"/repos/{REPO}/pulls/5": pr(5, mergeable=False)})
conflicts, _, looked = alert.find_conflicts(github, REPO, "workflow_run", branch_push(), sleep=naps.append)
check("브랜치 push: push 직후에 연 PR을 기다렸다가 봄", [c["number"] for c in conflicts] == [5] and looked == 1 and len(naps) == 2)
naps = []
github = FakeGitHub({by_branch("work-5"): []})
conflicts, unknown, looked = alert.find_conflicts(github, REPO, "workflow_run", branch_push(), sleep=naps.append)
check("브랜치 push: 끝내 PR이 없으면 0건", conflicts == [] and unknown == [] and looked == 0)
check("브랜치 push: 정해 둔 횟수만 읽고 그 사이에만 쉼", len(github.calls) == alert.BRANCH_TRIES and len(naps) == alert.BRANCH_TRIES - 1)
check("브랜치 push: 기다리는 시간이 5분쯤", 240 <= sum(naps) <= 360)
for name, event in [
    ("push가 아닌 실행", branch_push(event="pull_request")),
    ("다른 저장소의 실행", branch_push(head_repo="outsider/repo")),
    ("저장소 정보가 없음", {"workflow_run": {"event": "push", "head_branch": "work-5", "head_repository": None}}),
    ("브랜치 이름이 없음", branch_push(branch="")),
    ("브랜치 이름이 글자가 아님", branch_push(branch=["work-5"])),
    ("내용이 없는 이벤트", {}),
]:
    github = FakeGitHub({})
    conflicts, unknown, looked = alert.find_conflicts(github, REPO, "workflow_run", event, sleep=quiet)
    check(f"브랜치 push: {name}은(는) 보지 않음", (conflicts, unknown, looked) == ([], [], 0) and github.calls == [])
odd = "feat/a b&state=closed#x"
github = FakeGitHub({by_branch(odd): [pr(5, head={"ref": odd, "repo": {"full_name": REPO}})], f"/repos/{REPO}/pulls/5": pr(5, mergeable=False)})
conflicts, _, _ = alert.find_conflicts(github, REPO, "workflow_run", branch_push(branch=odd), sleep=quiet)
check("브랜치 push: 이름의 특수 문자는 주소에서 풀어 적음", [c["number"] for c in conflicts] == [5] and "&state=closed" not in github.calls[0])
github = FakeGitHub({by_branch("work-5"): [pr(6), pr(7, head={"ref": "work-5", "repo": {"full_name": "outsider/repo"}})]})
conflicts, _, looked = alert.find_conflicts(github, REPO, "workflow_run", branch_push(), sleep=quiet)
check("브랜치 push: 다른 브랜치나 포크의 PR이 섞여 와도 세지 않음", conflicts == [] and looked == 0)

before, after = "a" * 40, "b" * 40
push = {"ref": "refs/heads/main", "before": before, "after": after, "repository": {"default_branch": "main"}}
answers = {
    OPEN: [pr(5), pr(6), pr(7)],
    f"/repos/{REPO}/pulls/5": pr(5, mergeable=False),
    f"/repos/{REPO}/pulls/6": pr(6, mergeable=False),
    f"/repos/{REPO}/pulls/7": pr(7, mergeable=True),
    f"/repos/{REPO}/pulls/5/files": files("docs/a.md"),
    f"/repos/{REPO}/pulls/6/files": files("README.md"),
    f"/repos/{REPO}/compare/{before}...{after}": {"files": files("docs/a.md", "AGENTS.md")},
}
conflicts, unknown, looked = alert.find_conflicts(FakeGitHub(answers), REPO, "push", push, sleep=quiet)
check("main push: 방금 들어간 파일과 겹치는 충돌만", [c["number"] for c in conflicts] == [5] and looked == 3)
without_compare = {k: v for k, v in answers.items() if "/compare/" not in k}
conflicts, _, _ = alert.find_conflicts(FakeGitHub(without_compare), REPO, "push", push, sleep=quiet)
check("main push: 들어간 파일을 모르면 충돌 전부", [c["number"] for c in conflicts] == [5, 6])
many = dict(answers)
many[f"/repos/{REPO}/compare/{before}...{after}"] = {"files": files(*[f"f{i}" for i in range(300)])}
conflicts, _, _ = alert.find_conflicts(FakeGitHub(many), REPO, "push", push, sleep=quiet)
check("main push: 파일 목록이 잘렸으면 충돌 전부", [c["number"] for c in conflicts] == [5, 6])
zero = dict(push, before="0" * 40)
conflicts, _, _ = alert.find_conflicts(FakeGitHub(without_compare), REPO, "push", zero, sleep=quiet)
check("main push: 이전 커밋이 없으면 충돌 전부", [c["number"] for c in conflicts] == [5, 6])
renamed = dict(answers)
renamed[f"/repos/{REPO}/compare/{before}...{after}"] = {"files": [{"filename": "docs/new.md", "previous_filename": "README.md"}]}
conflicts, _, _ = alert.find_conflicts(FakeGitHub(renamed), REPO, "push", push, sleep=quiet)
check("main push: 이름을 바꾼 파일의 옛 이름도 견줌", [c["number"] for c in conflicts] == [6])
conflicts, _, looked = alert.find_conflicts(FakeGitHub(answers), REPO, "workflow_dispatch", {"repository": {"default_branch": "main"}}, sleep=quiet)
check("손으로 돌리면 충돌 전부", [c["number"] for c in conflicts] == [5, 6] and looked == 3)

# 6. Discord에 보낼 글
nasty = pr(9, mergeable=False, title="고침 `x`\n@everyone <@123> ::error::" + "가" * 200)
message = alert.build_message([nasty], "https://github.com", REPO)
check("글: 줄바꿈과 백틱이 빠짐", "\n@everyone" not in message and "`x`" not in message)
check("글: 제목이 잘림", "가" * 100 not in message)
check("글: PR 주소가 들어감", f"https://github.com/{REPO}/pull/9" in message)
long_message = alert.build_message([pr(n, mergeable=False, title="제목" * 40) for n in range(1, 60)], "https://github.com", REPO)
check("글: 2000자를 넘지 않음", len(long_message) <= 2000 and "그 밖에" in long_message)

# 7. 웹훅 주소 다루기
check("주소: 멀쩡함", alert.webhook_url(FAKE_HOOK) == (FAKE_HOOK, ""))
url, note = alert.webhook_url(" " + FAKE_HOOK + "/github\n")
check("주소: 끝의 /github를 뺌", url == FAKE_HOOK and "/github" in note and FAKE_HOOK not in note)
url, note = alert.webhook_url("")
check("주소: 없음", url is None and "없어서" in note)
for name, bad in [
    ("다른 사이트", "https://example.com/api/web" + "hooks/1/abc"),
    ("http", FAKE_HOOK.replace("https://", "http://")),
    ("뒤에 다른 것이 붙음", FAKE_HOOK + "?wait=true&x=\"\nurl = \"https://example.com"),
    ("토큰이 없음", FAKE_HOOK.rsplit("/", 1)[0]),
]:
    url, note = alert.webhook_url(bad)
    check(f"주소: {name}은(는) 보내지 않음", url is None and bad not in note)

# 8. 실제로 보내 보기 (이 컴퓨터 안의 가짜 서버로)
received = []


class Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        received.append((self.path, self.headers.get("Content-Type"), body))
        self.send_response(404 if "missing" in self.path else 204)
        self.end_headers()

    def log_message(self, *args):
        pass


if shutil.which("curl"):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    local = f"http://127.0.0.1:{server.server_address[1]}/api/web" + "hooks/1/"
    env = dict(os.environ, NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
    code = alert.send(local + "ok", message, env=env)
    sent = json.loads(received[-1][2].decode("utf-8")) if received else {}
    check("보내기: 받은 쪽이 204를 주면 성공", code == 204)
    check("보내기: 글과 호출 금지 설정이 그대로 감", sent.get("content") == message and sent.get("allowed_mentions") == {"parse": []})
    check("보내기: JSON으로 감", bool(received) and received[-1][1] == "application/json")
    check("보내기: 없는 웹훅이면 실패 코드를 돌려줌", alert.send(local + "missing", "x", env=env) == 404)
    server.shutdown()
    server.server_close()
    check("보내기: 닿지 않으면 0", alert.send(local + "ok", "x", env=env) == 0)
else:
    print("  curl이 없어서 보내기 시험 5건은 건너뛰었다.")

# 9. 자동 병합을 걸어도 되는지
pull_request = {"type": "pull_request", "parameters": {
    "required_approving_review_count": 2, "dismiss_stale_reviews_on_push": True,
    "allowed_merge_methods": ["squash", "merge"],
}}
status_checks = {"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": "기본 검사"}]}}
check("확인: 조건을 다 채움", guard.problems([pull_request, status_checks], "squash", True) == [])
check("확인: 규칙이 없음", len(guard.problems([], "squash", True)) == 2)
check("확인: 승인 규칙이 없음", any("리뷰 없이" in p for p in guard.problems([status_checks], "squash", True)))
check("확인: 검사 규칙이 없음", any("검사가 실패해도" in p for p in guard.problems([pull_request], "squash", True)))
zero_approvals = {"type": "pull_request", "parameters": dict(pull_request["parameters"], required_approving_review_count=0)}
check("확인: 승인 수가 0", len(guard.problems([zero_approvals, status_checks], "squash", True)) == 1)
keep_stale = {"type": "pull_request", "parameters": dict(pull_request["parameters"], dismiss_stale_reviews_on_push=False)}
check("확인: 새 커밋에도 승인이 남음", len(guard.problems([keep_stale, status_checks], "squash", True)) == 1)
check("확인: 허용하지 않은 병합 방식", len(guard.problems([pull_request, status_checks], "rebase", True)) == 1)
check("확인: 병합 방식이 없음", len(guard.problems([pull_request, status_checks], "", True)) == 1)
check("확인: 저장소 설정이 꺼짐", len(guard.problems([pull_request, status_checks], "squash", False)) == 1)
check("확인: 저장소 설정을 못 읽으면 그 항목은 넘어감", guard.problems([pull_request, status_checks], "squash", None) == [])
two_rulesets = [keep_stale, zero_approvals, status_checks]
check("확인: 규칙이 여럿이면 합쳐서 봄", len(guard.problems(two_rulesets, "squash", True)) == 0)
check("확인: 이상한 응답", len(guard.problems({"message": "Not Found"}, "squash", True)) == 2)
check("건너뜀: Draft", "Draft" in guard.skip_reason(pr(5, draft=True), REPO))
check("건너뜀: 포크", "포크" in guard.skip_reason(pr(5, head={"ref": "x", "repo": {"full_name": "other/repo"}}), REPO))
check("건너뜀: 닫힘", guard.skip_reason(pr(5, state="closed"), REPO) != "")
check("건너뜀: 이미 걸려 있음", "이미" in guard.skip_reason(pr(5, auto_merge={"merge_method": "squash"}), REPO))
check("건너뜀: 걸려 있지 않음", guard.skip_reason(pr(5, auto_merge=None), REPO) == "")
check("건너뜀: 해당 없음", guard.skip_reason(pr(5), REPO) == "")

# 10. 남이 쓴 글 다듬기, 포크 가리기
check("포크: 같은 저장소", from_fork(pr(5), REPO) is False)
check("포크: 다른 저장소", from_fork(pr(5, head={"ref": "x", "repo": {"full_name": "outsider/repo"}}), REPO) is True)
check("포크: 지워진 저장소", from_fork(pr(5, head={"ref": "x", "repo": None}), REPO) is True)
check("다듬기: 제어 문자", clean("a\x00b\tc\nd", 50) == "a b c d")
check("다듬기: 길이", len(clean("가" * 100, 10)) == 10)

# 11. 브랜치 push에서 충돌 알림을 처음부터 끝까지 (이 컴퓨터 안의 가짜 GitHub로)
ODD = "feat/a b"
ODD_PR = {"title": "결제 흐름", "head": {"ref": ODD, "repo": {"full_name": REPO}}}
asked = []


class Api(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        asked.append(self.path)
        parts = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(parts.query)
        body = None
        if parts.path == f"/repos/{REPO}/pulls" and query.get("head") == [f"someone:{ODD}"] and query.get("state") == ["open"]:
            body = [pr(5, **ODD_PR)]
        elif parts.path == f"/repos/{REPO}/pulls/5":
            body = pr(5, mergeable=False, **ODD_PR)
        data = json.dumps(body if body is not None else {"message": "Not Found"}).encode("utf-8")
        self.send_response(404 if body is None else 200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def run_alert(event, api_url):
    """충돌 알림 스크립트를 따로 띄워 돌린다. Discord로는 보내지 않게 한다. (끝난 코드, 출력)을 돌려준다."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "event.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(event, handle)
        # 바깥의 GITHUB_ 값과 웹훅 주소는 넘기지 않는다. 진짜 실행 요약에 쓰거나 진짜로 보내는 일이 없게 한다.
        env = {key: value for key, value in os.environ.items() if not key.startswith(("GITHUB_", "DISCORD_"))}
        env.update(
            GITHUB_REPOSITORY=REPO, GITHUB_EVENT_NAME="workflow_run", GITHUB_EVENT_PATH=path, GITHUB_API_URL=api_url,
            DRY_RUN="1", NO_PROXY="127.0.0.1", no_proxy="127.0.0.1", PYTHONDONTWRITEBYTECODE="1",
        )
        script = os.path.join(HERE, "..", "automation", "conflict_alert.py")
        done = subprocess.run([sys.executable, script], env=env, capture_output=True, text=True, timeout=120, check=False)
    return done.returncode, done.stdout + done.stderr


api = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Api)
threading.Thread(target=api.serve_forever, daemon=True).start()
api_url = f"http://127.0.0.1:{api.server_address[1]}"
code, out = run_alert(branch_push(branch=ODD), api_url)
check("통째로: 브랜치 push에서 충돌을 찾고 보낼 글을 만듦", code == 0 and "DRY_RUN" in out and "#5" in out and "결제 흐름" in out)
check("통째로: 그 브랜치의 PR 목록과 그 PR만 읽음", len(asked) == 2 and asked[1] == f"/repos/{REPO}/pulls/5")
first = urllib.parse.urlsplit(asked[0]) if asked else urllib.parse.urlsplit("")
check(
    "통째로: 브랜치 이름이 주소의 값 하나로만 들어감",
    first.path == f"/repos/{REPO}/pulls"
    and urllib.parse.parse_qs(first.query) == {"state": ["open"], "head": [f"someone:{ODD}"], "per_page": ["100"], "page": ["1"]},
)
asked.clear()
code, out = run_alert(branch_push(branch=ODD, event="pull_request"), api_url)
check("통째로: push가 아닌 실행이면 GitHub에 묻지 않고 끝남", code == 0 and asked == [] and "볼 것이 없다" in out)
asked.clear()
code, out = run_alert(branch_push(branch="gone"), api_url)
check("통째로: GitHub가 실패하면 실패로 끝남", code == 1 and len(asked) == 1 and "읽지 못했다" in out)
api.shutdown()
api.server_close()

if failed:
    print(f"자동화 스크립트 시험: {len(failed)}건이 기대와 다름 (맞은 것 {passed}건)")
    for name in failed:
        print(f"  기대와 다름: {name}")
    sys.exit(1)
print(f"자동화 스크립트 시험: {passed}건 모두 기대대로")
