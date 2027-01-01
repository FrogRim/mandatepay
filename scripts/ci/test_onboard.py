"""시작 진단은 실제 팀 계정과 외부 서비스에 접근하지 않고 시험한다."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/automation"))
import onboard
from review_collector import validate

POLICY = ".github/review-policy.json"
TABLE = "docs/connect-your-ai.md"


class Onboarding(unittest.TestCase):
    def setUp(self):
        self.files = {name: (ROOT / name).read_text(encoding="utf-8")
                      for name in ("AGENTS.md", POLICY, TABLE)}
        self.policy = json.loads(self.files[POLICY])
        self.policy["reviewers"] = {s: None for s in self.policy["reviewers"]}
        self.files[TABLE] = """## 6. 연결된 AI

| AI 이름 | 도구 | 도는 곳 | 담당 GitHub 아이디 | GitHub에 보이는 계정 |
|---|---|---|---|---|
| Codex | OpenAI Codex | 컴퓨터 | @FrogRim | @FrogRim |

## 7. 다음 절
"""
        self.calls = []

    def check(self, login="FrogRim", ai="Codex", push=True):
        self.files[POLICY] = json.dumps(self.policy)

        def get(path):
            self.calls.append(path)
            if path == "/user":
                return {"login": login, "type": "User"}
            self.assertEqual(path, "/repos/FrogRim/mandatepay")
            return {"full_name": "FrogRim/mandatepay", "permissions": {"push": push}}
        return onboard.diagnose(ai, self.files, get)

    def test_roles_and_case(self):
        for role, login in self.policy["owners"].items():
            report = self.check(login.swapcase())
            self.assertEqual(report["role"], role)
            self.assertEqual(report["access"], "push")
            self.assertIn({"A": "요청", "B": "서버", "C": "테스트"}[role], onboard.summary(report))

    def test_ai_record_does_not_assign_seats(self):
        report = self.check()
        self.assertEqual(report["connection"], "listed")
        self.assertEqual(report["slots"], {"first-1": "empty", "first-2": "empty", "C": "empty"})
        self.assertEqual(self.check(ai="Claude Code")["connection"], "missing")
        self.assertEqual(self.check(ai=None)["connection"], "unknown")

    def test_account_outside_team(self):
        report = self.check("outsider")
        self.assertIsNone(report["role"])
        self.assertFalse(report["slots"])
        self.assertIn("담당", onboard.summary(report))

    def test_read_only_and_unknown_access(self):
        self.assertEqual(self.check(push=False)["access"], "read")
        self.assertEqual(self.check(push=None)["access"], "unknown")

    def test_approved_policy_and_roles_agree(self):
        files = {path: (ROOT / path).read_text(encoding="utf-8") for path in self.files}
        policy = json.loads(files[POLICY])
        validate(policy)
        onboard.settings(files)
        self.assertEqual(set(policy["owners"]), {"A", "B", "C"})

    def test_specific_ai_and_owner(self):
        self.assertEqual(self.check("kjune922")["slots"], {"B": "empty"})
        self.assertEqual(self.check("expJisuHan")["connection"], "missing")
        self.files[TABLE] = self.files[TABLE].replace("@FrogRim |\n", "@example-app |\n")
        self.assertEqual(self.check()["connection"], "mismatch")

    def test_three_c_seats(self):
        for slot, name in zip(("first-1", "first-2", "C"), ("first", "second", "Codex")):
            self.policy["reviewers"][slot] = {"login": "frogRIM", "name": name}
        with patch.dict(os.environ, {}, clear=True):
            report = self.check()
            self.assertEqual(report["slots"], {"first-1": "other", "first-2": "other", "C": "assigned"})
            self.assertIn("token", report["steps"])
            self.assertIn("자기 판정", onboard.summary(report))
            self.assertNotIn("check", self.check(push=False)["steps"])
            with patch.dict(os.environ, {"GH_TOKEN": "never-print-test-value"}):
                report = self.check()
                self.assertIn("check", report["steps"])
                self.assertNotIn("never-print-test-value", json.dumps(report) + onboard.summary(report))
                self.assertNotIn("check", self.check(ai="first")["steps"])

    def test_unknown_accounts_do_not_leak(self):
        for value in ("not-a-team-member", "bad\nprint-this", "not.an.id", "{}", None):
            report = self.check(value)
            self.assertIsNone(report["account"])
            if value:
                self.assertNotIn(value, onboard.summary(report))
        self.assertEqual(self.calls, ["/user"] * 5)
        report = onboard.diagnose("Codex", self.files, lambda _: {"login": "FrogRim", "type": "Bot"})
        self.assertIsNone(report["role"])

    def test_bad_policy_fails_before_connecting(self):
        for bad in ({"owners": {"A": "x"}}, {"reviewers": {}}, {"version": True}, {"owners": None}):
            files = dict(self.files)
            files[POLICY] = json.dumps(dict(self.policy, **bad))
            self.assertEqual(onboard.diagnose(None, files, self.fail)["steps"], ["config"])
        self.policy["reviewers"]["A"] = {"login": "FrogRim", "name": "Codex"}
        self.assertEqual(self.check()["steps"], ["config"])
        self.assertEqual(self.calls, [])

    def test_bad_team_documents(self):
        self.files["AGENTS.md"] = self.files["AGENTS.md"].replace("@FrogRim", "@someone")
        self.assertEqual(self.check()["steps"], ["config"])
        self.files["AGENTS.md"] = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.files[TABLE] = "no table"
        self.assertEqual(self.check()["steps"], ["config"])
        self.assertEqual(self.calls, [])

    def test_repeated_ai_names_do_not_select_a_seat(self):
        for slot in ("first-1", "C"):
            self.policy["reviewers"][slot] = dict(login="FrogRim", name="Codex")
        self.assertEqual(self.check()["steps"], ["config"])

    def test_gh_failures_never_return_raw_messages(self):
        private = "private-test-value"
        for event, expected in (
                (FileNotFoundError(), "cli"),
                (subprocess.TimeoutExpired("gh", 1), "network"),
                (subprocess.CompletedProcess([], 1, b"", b"HTTP 401 private-test-value"), "auth"),
                (subprocess.CompletedProcess([], 1, b"", b"gh auth login private-test-value"), "auth"),
                (subprocess.CompletedProcess([], 1, b"", b"HTTP 403 private-test-value"), "network"),
                (subprocess.CompletedProcess([], 0, b"private-test-value", b""), "network"),
                (subprocess.CompletedProcess([], 0, b"[]", b""), "network")):
            with patch.object(subprocess, "run", side_effect=[event]):
                report = onboard.diagnose("Codex", self.files, onboard.github)
                self.assertEqual(report["steps"], [expected])
                self.assertNotIn(private, json.dumps(report) + onboard.summary(report))

    def test_repository_query_failure_preserves_known_role(self):
        with patch.object(subprocess, "run", side_effect=[
                subprocess.CompletedProcess([], 0, b'{"login":"FrogRim","type":"User"}', b""),
                subprocess.TimeoutExpired("gh", 5)]) as run:
            report = onboard.diagnose("Codex", self.files, onboard.github)
        self.assertEqual((report["role"], report["access"]), ("C", "unknown"))
        self.assertIn("network", report["steps"])
        for call in run.call_args_list:
            self.assertEqual(call[0][0][:6], ["gh", "api", "--hostname", "github.com", "--method", "GET"])
            self.assertEqual(call[1]["stdin"], subprocess.DEVNULL)
            self.assertFalse(call[1].get("shell"))

    def test_wrong_origin_no_network(self):
        for url in ("https://github.com/other/mandatepay.git", "https://github.com/FrogRim/mandatepay.fake"):
            with patch.object(onboard, "git", return_value=url):
                with self.assertRaises(onboard.Unavailable):
                    onboard.main_files()


    def test_startup_files_link_to_shared_instructions(self):
        for path in ("CLAUDE.md", "GEMINI.md", ".github/copilot-instructions.md"):
            self.assertIn("AGENTS.md", (ROOT / path).read_text(encoding="utf-8"))
        self.assertIn("[mandatepay 시작]", self.files["AGENTS.md"])
        self.assertIn("onboard.py", (ROOT / TABLE).read_text(encoding="utf-8"))


class Launchers(unittest.TestCase):
    @staticmethod
    def config(path):
        return json.loads((ROOT / path).read_text(encoding="utf-8"))

    def commands(self):
        for path, ai in ((".codex/hooks.json", "Codex"), (".claude/settings.json", "Claude Code"),
                         (".gemini/settings.json", "Gemini CLI")):
            event, = self.config(path)["hooks"]["SessionStart"]
            if ai == "Gemini CLI":
                self.assertIn(event.get("matcher"), (None, "startup"))
            else:
                self.assertIn("startup", event["matcher"].split("|"))
            hook, = event["hooks"]
            self.assertEqual(hook["type"], "command")
            yield ai, hook["command"]
        hook, = self.config(".github/hooks/onboarding.json")["hooks"]["sessionStart"]
        yield "GitHub Copilot", hook["bash"]
        task, = self.config(".vscode/tasks.json")["tasks"]
        self.assertEqual(task["runOptions"]["runOn"], "folderOpen")
        self.assertEqual((task["command"], task["args"][0]), ("sh", "-c"))
        yield None, task["args"][1]

    def test_commands_only_use_main(self):
        for ai, command in self.commands():
            expected = ('git config --local --get remote.origin.url "^(https://github[.]com/|git@github[.]com:'
                        '|ssh://git@github[.]com/)FrogRim/mandatepay([.]git)?/?$" >/dev/null && '
                        "git --no-replace-objects show refs/remotes/origin/main:scripts/automation/onboard.py"
                        " | python3 -I -B -X utf8 -")
            if ai:
                expected += f' --ai "{ai}" --hook'
            self.assertEqual(command, expected)
        win = self.config(".vscode/tasks.json")["tasks"][0]["windows"]
        self.assertEqual(win["command"], "cmd.exe")
        self.assertIn("refs/remotes/origin/main:", win["args"][-1])

    @unittest.skipUnless(os.name == "posix" and shutil.which("python3"), "POSIX 시작 명령 시험")
    def test_pr_worktree_cannot_change_startup_report(self):
        self.test_commands_only_use_main()
        with tempfile.TemporaryDirectory(prefix="start test ") as d:
            root = Path(d)
            env = dict(PATH=d + os.pathsep + os.environ["PATH"], HOME=d, GIT_CONFIG_NOSYSTEM="1",
                       GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0", LC_ALL="C")

            def git(*args):
                return subprocess.check_output(["git", *args], cwd=root, env=env)

            git("init", "-q")
            git("remote", "add", "origin", "https://github.com/FrogRim/mandatepay.git")
            script = "scripts/automation/onboard.py"
            for path in (script, "AGENTS.md", POLICY, TABLE):
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / path, root / path)
            git("add", ".")
            git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "main")
            git("update-ref", "refs/remotes/origin/main", "HEAD")
            (root / script).write_text('raise RuntimeError("PR script executed")', encoding="utf-8")
            (root / POLICY).write_text("{}", encoding="utf-8")
            (root / "docs/json.py").write_text('raise RuntimeError("local import")', encoding="utf-8")
            fake = root / "gh"
            fake.write_text("""#!/bin/sh
case "$*" in
  'api --hostname github.com --method GET /user --jq {login,type}')
    echo '{"login":"FrogRim","type":"User"}' ;;
  'api --hostname github.com --method GET /repos/FrogRim/mandatepay --jq {full_name,permissions}')
    echo '{"full_name":"FrogRim/mandatepay","permissions":{"push":true}}' ;;
  *) exit 1 ;;
esac
""", encoding="utf-8")
            fake.chmod(0o700)
            before = git("status", "--porcelain", "-uall")
            for ai, command in self.commands():
                with self.subTest(ai=ai):
                    result = subprocess.run(["sh", "-c", command], env=env, cwd=root / "docs",
                                            input=b'{"prompt":"private-test-value"}', capture_output=True,
                                            check=True, timeout=15)
                    self.assertEqual(result.stderr, b"")
                    text = result.stdout.decode("utf-8")
                    if ai == "GitHub Copilot":
                        text = json.loads(text)["additionalContext"]
                    elif ai:
                        hook = json.loads(text)["hookSpecificOutput"]
                        self.assertEqual(hook["hookEventName"], "SessionStart")
                        text = hook["additionalContext"]
                    self.assertIn("@FrogRim / C", text)
                    self.assertIn("push 권한 있음", text)
                    self.assertNotIn("private-test-value", text)
            self.assertEqual(git("status", "--porcelain", "-uall"), before)
            git("remote", "set-url", "origin", "https://github.com/other/mandatepay.git")
            for ai, command in self.commands():
                with self.subTest(wrong_origin=ai):
                    result = subprocess.run(["sh", "-c", command], cwd=root, env=env,
                                            capture_output=True, timeout=15)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, b"")


if __name__ == "__main__":
    unittest.main(verbosity=2)
