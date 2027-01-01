"""실제 외부 요청 없이 검토 시작, 집계, 사용량, 라벨을 확인한다."""

from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "automation"))
from review_dispatch import POLICY, ApiError, claim, refresh, render, snapshot, targets
from review_collector import FIRST, PROOF, SLOTS, owner, review_body, start_body, validate
from review_gate import LABEL

REPO = "test/repo"
HEAD = "a" * 64
BASE = "b" * 64
PR = {"number": 9, "user": {"login": "bob"}, "state": "open", "body": "Closes #5",
      "base": {"ref": "main", "sha": BASE}, "changed_files": 1, "labels": [],
      "head": {"ref": "topic", "sha": HEAD, "repo": {"full_name": REPO}}}
RUN = {"id": 40, "head_sha": HEAD, "head_branch": "topic", "event": "pull_request",
       "head_repository": {"full_name": REPO}, "path": ".github/workflows/checks.yml",
       "status": "completed", "conclusion": "success"}
OK = {"verdict": "승인", "proof": {k: "각 세션의 시험 기록" for k in PROOF}}
NO = dict(OK, verdict="반려", findings=[
    {"id": "F-1", "location": "file:2", "expected": "409", "actual": "200"}])


class Fake:
    def __init__(self):
        self.pr, self.runs = deepcopy(PR), [deepcopy(RUN)]
        self.log, self.posts = [], []
        self.login = "carol"
        self.complete = True

    def get(self, path):
        if path == "/user":
            return {"login": self.login}
        if "/actions/workflows/checks.yml/runs?" in path:
            return {"workflow_runs": self.runs}
        if path == "/repos/test/repo/pulls/9":
            return deepcopy(self.pr)
        raise AssertionError(path)

    def get_all(self, path):
        if path.endswith("/files"):
            return [{"filename": "new", "previous_filename": "old"}], self.complete
        if path.endswith("/comments"):
            return list(self.log), self.complete
        if path.endswith("state=open&base=main"):
            return [self.pr], self.complete
        raise AssertionError(path)

    def post(self, path, method, data):
        self.posts.append((path, method))
        if path.endswith("/comments"):
            row = {"id": len(self.log)+1, "created_at": 1, "updated_at": 1,
                   "body": data["body"], "user": {"login": self.login}}
            self.log.append(row)
            return row
        if "/labels" in path:
            self.pr["labels"] = [{"name": LABEL}] if method == "POST" else []
            return []
        raise AssertionError(path)


class Pipeline(unittest.TestCase):
    def setUp(self):
        self.api = Fake()
        self.p = {"version": 1, "owners": {"A": "alice", "B": "bob", "C": "carol"},
                  "reviewers": {}}
        for slot in SLOTS:
            self.p["reviewers"][slot] = {"login": owner(self.p, slot), "name": "bot-" + slot}
        self.args = (self.api, REPO, 9, self.p)

    def gate(self):
        return snapshot(*self.args)[1]

    def start(self, slot):
        self.api.login = owner(self.p, slot)
        return claim(*self.args, slot, self.api.post)["start"]

    def vote(self, slot, result=OK):
        start = self.start(slot)
        body = render(*self.args, slot, start, result)
        self.api.post("test/comments", "POST", {"body": body})

    def first(self):
        for slot in FIRST:
            self.vote(slot)
        refresh(*self.args, True, self.api.post)

    def approve(self):
        self.first()
        self.vote("A")
        self.vote("C")

    def test_4_votes_and_no_merge(self):
        self.approve()
        self.assertEqual(self.gate()["state"], "UNANIMOUS")
        self.assertEqual(len(self.gate()["votes"]), 4)
        self.assertFalse(any("merge" in path for path, _ in self.api.posts))

    def test_config_and_missing_registration(self):
        validate(json.loads(POLICY.read_text(encoding="utf-8")))
        self.p["reviewers"]["first-1"] = None
        self.assertEqual(self.gate()["state"], "UNREGISTERED")
        self.assertFalse(self.gate()["tasks"])

    def test_same_ai_twice(self):
        self.p["reviewers"]["C"] = self.p["reviewers"]["first-1"]
        with self.assertRaises(ValueError):
            validate(self.p)

    def test_author_c_needs_decision(self):
        self.api.pr["user"]["login"] = "Carol"
        self.assertEqual(self.gate()["state"], "C_AUTHOR_DECISION")
        self.assertFalse(self.gate()["tasks"])

    def test_issue_required(self):
        self.api.pr["body"] = None
        self.assertEqual(self.gate()["state"], "NO_ISSUE")

    def test_claim_once(self):
        self.start(FIRST[0])
        with self.assertRaises(ValueError):
            self.start(FIRST[0])
        self.assertEqual(len(self.api.posts), 1)

    def test_local_lock_even_when_comment_is_not_visible(self):
        with tempfile.TemporaryDirectory() as d:
            claim(*self.args, FIRST[0], self.api.post, Path(d))
            self.api.log.clear()
            with self.assertRaisesRegex(ValueError, "이미 선점"):
                claim(*self.args, FIRST[0], self.api.post, Path(d))
            self.assertEqual(len(self.api.posts), 1)

    def test_usage_across_commits_not_votes(self):
        self.vote("first-1", dict(NO, usage={"calls": 3, "input_tokens": 70}))
        self.api.pr["head"]["sha"] = "c" * 64
        self.api.runs.append(dict(RUN, id=41, head_sha="c" * 64))
        self.vote("first-1", dict(OK, usage={"calls": 1, "input_tokens": 20}))
        result = self.gate()
        self.assertEqual(result["state"], "STAGE_1")
        self.assertEqual(result["votes"], {"first-1": "승인"})
        self.assertEqual(result["usage"]["total"]["calls"]["sum"], 1)
        self.assertEqual(result["pr_usage"]["total"]["calls"]["sum"], 4)
        self.assertEqual(result["pr_usage"]["total"]["input_tokens"]["sum"], 90)

    def test_unregistered_does_not_change_labels(self):
        self.api.pr["labels"] = [{"name": LABEL}]
        self.p["reviewers"]["first-2"] = None
        refresh(*self.args, True, self.api.post)
        self.assertEqual(self.api.posts, [])

    def test_label_not_changed_for_c(self):
        self.api.pr["labels"] = [{"name": LABEL}]
        self.api.pr["user"]["login"] = "carol"
        refresh(*self.args, True, self.api.post)
        self.assertEqual(self.api.posts, [])

    def test_concurrent_claim_loser(self):
        def raced(*args):
            self.api.post(*args)
            return self.api.post(*args)
        with self.assertRaises(ValueError):
            claim(*self.args, FIRST[0], raced)
        self.assertEqual(self.gate()["starts"], {FIRST[0]: 1})

    def test_no_early_second_stage_even_with_label(self):
        self.api.pr["labels"] = [{"name": LABEL}]
        with self.assertRaises(ValueError):
            self.start("A")
        self.api.login = "alice"
        self.api.post("test/comments", "POST", {"body": start_body(REPO, PR, self.p, "A")})
        self.first()
        self.assertNotIn("A", self.gate()["starts"])

    def test_label_is_not_a_vote(self):
        for s in FIRST:
            self.vote(s)
        self.assertEqual(self.gate()["state"], "WAIT_LABEL")
        self.assertFalse(self.gate()["tasks"])
        refresh(*self.args, True, self.api.post)
        self.assertEqual(set(self.gate()["tasks"]), {"A", "C"})

    def test_self_vote_never_counts(self):
        self.first()
        self.api.login = "bob"
        for body in (start_body(REPO, PR, self.p, "B"), review_body(PR, self.p, "B", 5, OK)):
            self.api.post("test/comments", "POST", {"body": body})
        self.assertEqual(set(self.gate()["votes"]), set(FIRST))

    def test_same_short_sha_new_commit(self):
        self.approve()
        self.api.pr["head"]["sha"] = HEAD[:-1] + "f"
        self.assertFalse(self.gate()["votes"])
        self.assertEqual(self.gate()["state"], "CHECKS_PENDING")
        self.api.runs.append(dict(RUN, id=41, head_sha=self.api.pr["head"]["sha"]))
        self.assertEqual(set(self.gate()["tasks"]), set(FIRST))

    def test_new_base_or_rules(self):
        self.approve()
        self.api.pr["base"]["sha"] = "c" * 64
        self.assertEqual(self.gate()["state"], "STAGE_1")
        self.api.pr["base"]["sha"] = BASE
        self.p["version"] += 1
        self.assertEqual(self.gate()["state"], "STAGE_1")

    def test_reject_invalidates_label(self):
        self.first()
        self.vote("C", NO)
        r = refresh(*self.args, True, self.api.post)["report"]
        self.assertEqual(r["state"], "REJECTED")
        self.assertEqual(r["findings"], {"F-1": [6]})
        self.assertEqual(self.api.pr["labels"], [])
        self.assertFalse(r["tasks"])

    def test_cannot_review(self):
        self.vote("first-1", dict(OK, verdict="검토 불가"))
        self.assertEqual(self.gate()["state"], "REVIEW_NEEDED")

    def test_wrong_account(self):
        self.api.login = "alice"
        with self.assertRaises(ValueError):
            claim(*self.args, FIRST[0], self.api.post)
        self.approve()
        self.api.log[-1]["user"]["login"] = "other"
        self.assertNotEqual(self.gate()["state"], "UNANIMOUS")

    def test_no_receipt_or_edited(self):
        self.approve()
        self.api.log[-1]["updated_at"] = 2
        self.assertEqual(self.gate()["state"], "REVIEW_NEEDED")
        self.api.log[-1]["updated_at"] = 1
        self.api.log.pop(-2)
        self.assertEqual(self.gate()["state"], "REVIEW_NEEDED")

    def test_corrupt_body_and_repeat(self):
        self.approve()
        self.api.log.append(dict(self.api.log[-1], id=10))
        self.assertEqual(self.gate()["state"], "REVIEW_NEEDED")
        self.api.log[-1]["body"] = self.api.log[-1]["body"].splitlines()[0]
        self.assertEqual(self.gate()["state"], "REVIEW_NEEDED")

    def test_proof_and_rejection_required(self):
        for bad in (dict(OK, verdict="반려"), dict(OK, proof=dict(OK["proof"], 검색=""))):
            with self.assertRaises(ValueError):
                review_body(PR, self.p, FIRST[0], 1, bad)

    def test_unknown_metrics_and_zero(self):
        self.vote("first-1", dict(OK, usage={"calls": 2, "output_tokens": 0, "elapsed_ms": 50}))
        self.vote("first-2", dict(OK, usage={"calls": 1, "output_tokens": None}))
        u = self.gate()["usage"]["total"]
        self.assertEqual(u["calls"], {"measured": 2, "sum": 3})
        self.assertEqual(u["output_tokens"], {"measured": 1, "sum": 0})
        self.assertIsNone(u["input_tokens"]["sum"])
        self.assertEqual(u["elapsed_ms"]["sum"], 50)

    def test_bad_counts(self):
        for n in (-1, 1.2, True, "2"):
            with self.assertRaises(ValueError):
                review_body(PR, self.p, "A", 1, dict(OK, usage={"calls": n}))

    def test_incomplete_api(self):
        self.api.complete = False
        with self.assertRaises(ApiError):
            self.gate()
        self.api.complete = True
        self.api.pr["changed_files"] = 2
        with self.assertRaises(ApiError):
            self.gate()

    def test_latest_ci_and_fork(self):
        self.api.runs.append(dict(RUN, id=41, conclusion="failure"))
        self.assertEqual(self.gate()["state"], "CHECKS_PENDING")
        self.api.pr["head"]["repo"] = None
        with self.assertRaises(ValueError):
            self.gate()

    def test_events(self):
        self.assertEqual(targets(self.api, REPO, {"issue": {"number": 7}}), [])
        self.assertEqual(targets(self.api, REPO, {"workflow_run": RUN}), [9])
        self.assertEqual(targets(self.api, REPO, {"workflow_run": dict(RUN, event="push")}), [])

    def test_context(self):
        self.api.post("test/comments", "POST", {"body": "긴 원문" * 200})
        ctx = snapshot(*self.args)[2]
        self.assertEqual(ctx["files"], ["new", "old"])
        self.assertEqual(ctx["issues"], ["https://github.com/test/repo/issues/5"])
        self.assertNotIn("긴 원문", json.dumps(ctx, ensure_ascii=False))
        self.assertLess(ctx["history"]["index_chars"], ctx["history"]["raw_chars"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
