"""실제 외부 요청 없이 검토 시작, 집계, 사용량, 라벨을 확인한다."""

from contextlib import redirect_stdout
from copy import deepcopy
from datetime import datetime, timezone
from io import StringIO
from itertools import permutations
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "automation"))
import review_dispatch
from review_dispatch import POLICY, ApiError, claim, refresh, render, signal, snapshot, suspected, targets
from review_collector import (FIRST, PROOF, SLOTS, digest, event_body, marker, owner,
                              receipt, review_body, start_body, validate)
from review_gate import LABEL

REPO = "test/repo"
HEAD = "a" * 64
BASE = "b" * 64
PR = {"number": 9, "user": {"login": "bob"}, "state": "open", "body": "Closes #5",
      "base": {"ref": "main", "sha": BASE}, "changed_files": 1, "labels": [],
      "head": {"ref": "topic", "sha": HEAD, "repo": {"full_name": REPO}}}
RUN = {"id": 40, "head_sha": HEAD, "head_branch": "topic", "event": "pull_request",
       "head_repository": {"full_name": REPO}, "path": ".github/workflows/checks.yml",
       "pull_requests": [{"number": 9, "base": {"sha": BASE}}],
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
        self.issues = {i: {"number": i, "title": "작업", "body": "조건", "labels": []}
                       for i in (5, 7)}

    def get(self, path):
        if path == "/user":
            return {"login": self.login}
        if "/actions/workflows/checks.yml/runs?" in path:
            return {"workflow_runs": self.runs}
        if path == "/repos/test/repo/pulls/9":
            return deepcopy(self.pr)
        if path.startswith("/repos/test/repo/issues/"):
            return deepcopy(self.issues[int(path.rsplit("/", 1)[1])])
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
        # 가짜 PR과 판정을 실제 Actions 실행 요약에 기록하지 않는다.
        env = patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": ""})
        env.start()
        self.addCleanup(env.stop)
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
        self.api.post("test/comments", "POST", {"body": start_body(REPO, snapshot(*self.args)[0], self.p, "A")})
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
        pr = snapshot(*self.args)[0]
        for body in (start_body(REPO, pr, self.p, "B"), review_body(pr, self.p, "B", 5, OK)):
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
        self.assertEqual(self.gate()["state"], "CHECKS_PENDING")
        self.assertFalse(self.gate()["votes"])
        self.api.runs.append(dict(RUN, id=41, pull_requests=[{"number": 9, "base": {"sha": "c" * 64}}]))
        self.assertEqual(self.gate()["state"], "STAGE_1")
        self.api.pr["base"]["sha"] = BASE
        self.api.runs.pop()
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

    def test_relink_resets_all(self):
        self.approve()
        self.api.pr["body"] = "Closes #7"
        self.assertEqual(self.gate()["votes"], {})

    def test_changed_acceptance(self):
        self.approve()
        self.api.issues[5]["body"] = "새 조건"
        self.assertEqual(self.gate()["state"], "STAGE_1")

    def test_markdown_examples_not_links(self):
        self.api.pr["body"] = "~~~\nCloses #5\n~~~\n<!--\nFixes #7\n-->\n    Resolves #7"
        self.assertEqual(self.gate()["state"], "NO_ISSUE")

    def test_interrupted(self):
        start = self.start(FIRST[0])
        self.assertEqual(self.gate()["running"], {FIRST[0]: {"start": start, "last": 1, "seen": start}})
        self.assertNotIn(FIRST[0], self.gate()["tasks"])

    def test_blind_claim(self):
        self.vote(FIRST[0])
        ctx = claim(*self.args, FIRST[1], self.api.post)["context"]
        self.assertNotIn("승인", json.dumps(ctx, ensure_ascii=False))

    def test_evidence_json(self):
        proof = dict(OK["proof"], 증거="기록\n\n```json\n{\"status\":\"ok\"}\n```")
        self.vote(FIRST[0], dict(OK, proof=proof))
        self.assertEqual(self.gate()["votes"], {FIRST[0]: "승인"})

    def test_usage_across_policy(self):
        self.vote(FIRST[0], dict(OK, usage={"input_tokens": 700}))
        self.p["version"] += 1
        r = self.gate()
        self.assertFalse(r["votes"])
        self.assertEqual(r["pr_usage"]["total"]["input_tokens"]["sum"], 700)

    def test_base_ci_stale(self):
        self.api.pr["base"]["sha"] = "d" * 64
        self.assertEqual(self.gate()["state"], "CHECKS_PENDING")
        self.assertFalse(self.gate()["tasks"])

    def test_blocked_issue(self):
        self.api.issues[5]["labels"] = [{"name": "blocked"}]
        self.assertFalse(self.gate()["tasks"])

    def test_examples_mixed_with_real_links(self):
        self.api.pr["body"] = ("````md\r\nCloses #8\r\n```\r\nFixes #8\r\n````\r\n"
                               "> Closes #8\n\tCloses #8\nCloses\n#8\n<!-- Fixes #8 -->\n"
                               "Closes #7\nResolves #5\nfixes #5\n~~~\nFixes #8")
        ctx = snapshot(*self.args)[2]
        self.assertEqual([x.split("/")[-1] for x in ctx["issues"]], ["5", "7"])

    def test_unrelated_edit_and_issue_reorder(self):
        self.api.pr["body"] += "\nFixes #7"
        self.approve()
        self.api.pr["body"] = "Closes #7\n기록 갱신\nCloses #5"
        self.api.issues[5]["updated_at"] = "다른 댓글"
        self.assertEqual(self.gate()["state"], "UNANIMOUS")
        self.api.issues[7]["title"] = "새 목표"
        r = refresh(*self.args, True, self.api.post)["report"]
        self.assertFalse(r["votes"])
        self.assertEqual(self.api.pr["labels"], [])

    def test_issue_identity_and_race(self):
        get = self.api.get
        def racing(path):
            item = get(path)
            if path.endswith("/issues/5"):
                self.api.issues[5]["body"] += "변경"
            return item
        self.api.get = racing
        with self.assertRaisesRegex(ValueError, "조회 중"):
            self.start(FIRST[0])
        self.assertFalse(self.api.posts)
        self.api.get = get
        self.api.issues[5]["pull_request"] = {}
        with self.assertRaises(ApiError):
            self.gate()

    def test_claim_races_with_issue_edit(self):
        def racing(*args):
            self.api.issues[5]["body"] += "변경"
            return self.api.post(*args)
        with self.assertRaisesRegex(ValueError, "선점 실패"):
            claim(*self.args, FIRST[0], racing)
        self.assertFalse(self.gate()["starts"])

    def test_heartbeat_is_not_a_timeout_release(self):
        slot = FIRST[0]
        start = self.start(slot)
        self.api.log[-1].update(created_at="2026-01-01T00:00:00Z", updated_at="2026-01-01T00:00:00Z")
        now = datetime(2026, 1, 1, 0, 1, tzinfo=timezone.utc)
        self.assertEqual(suspected(self.gate(), 60, now), [slot])
        self.assertNotIn(slot, self.gate()["tasks"])
        with self.assertRaises(ValueError):
            suspected(self.gate(), 0, now)
        signal(*self.args, slot, start, "heartbeat", post=self.api.post)
        self.api.log[-1].update(created_at="2026-01-01T00:00:59Z", updated_at="2026-01-01T00:00:59Z")
        self.assertFalse(suspected(self.gate(), 60, now))
        with self.assertRaises(ValueError):
            signal(*self.args, slot, start, "stopped", post=self.api.post)
        self.assertEqual(len(self.api.posts), 2)

    def test_stop_is_bound_to_login_and_start(self):
        slot = FIRST[0]
        start = self.start(slot)
        self.api.login = "alice"
        with self.assertRaisesRegex(ValueError, "계정"):
            signal(*self.args, slot, start, "stopped", True, self.api.post)
        self.api.post("test/comments", "POST", {"body": event_body(slot, "stopped", start)})
        self.api.login = "carol"
        self.api.post("test/comments", "POST", {"body": event_body(slot, "stopped", start)})
        self.api.log[-1]["updated_at"] = 2
        self.assertNotIn(slot, self.gate()["tasks"])
        with self.assertRaises(ValueError):
            signal(*self.args, slot, 99, "stopped", True, self.api.post)
        self.assertEqual(self.gate()["starts"][slot], start)

    def test_recovery_retry_and_late_result(self):
        slot = FIRST[0]
        with tempfile.TemporaryDirectory() as d:
            old = claim(*self.args, slot, self.api.post, Path(d))["start"]
            late = render(*self.args, slot, old, dict(NO, usage={"calls": 1}))
            signal(*self.args, slot, old, "stopped", True, self.api.post)
            with self.assertRaises(ValueError):
                signal(*self.args, slot, old, "stopped", True, self.api.post)
            new = claim(*self.args, slot, self.api.post, Path(d))["start"]
            self.assertEqual(len(list(Path(d).iterdir())), 2)
            self.assertNotEqual(old, new)
            with self.assertRaises(ValueError):
                render(*self.args, slot, old, OK)
            self.api.post("test/comments", "POST", {"body": event_body(slot, "stopped", old)})
            self.api.post("test/comments", "POST", {"body": late})
            with self.assertRaises(ValueError):
                self.start(slot)
            result = render(*self.args, slot, new, dict(OK, usage={"calls": 2}))
            self.api.post("test/comments", "POST", {"body": result})
        self.assertEqual(self.gate()["votes"], {slot: "승인"})
        self.assertEqual(self.gate()["pr_usage"]["total"]["calls"]["sum"], 3)
        self.vote(FIRST[1])
        refresh(*self.args, True, self.api.post)
        self.vote("A")
        self.vote("C")
        self.assertEqual(self.gate()["state"], "UNANIMOUS")

    def test_retry_race_earliest_only(self):
        slot = FIRST[0]
        start = self.start(slot)
        signal(*self.args, slot, start, "stopped", True, self.api.post)
        self.api.post("test/comments", "POST", {"body": self.api.log[0]["body"]})
        self.assertIn(slot, self.gate()["tasks"])
        def raced(*args):
            self.api.post(*args)
            return self.api.post(*args)
        with self.assertRaises(ValueError):
            claim(*self.args, slot, raced)
        self.assertEqual(self.gate()["starts"][slot], 4)
        self.assertEqual(self.gate()["pr_usage"]["total"]["sessions"], 2)

    def test_result_precedes_recovery(self):
        slot = FIRST[0]
        start = self.start(slot)
        result = render(*self.args, slot, start, NO)
        def raced(*args):
            self.api.post("test/comments", "POST", {"body": result})
            return self.api.post(*args)
        with self.assertRaises(ValueError):
            signal(*self.args, slot, start, "stopped", True, raced)
        self.assertEqual(self.gate()["state"], "REJECTED")
        self.assertFalse(self.gate()["tasks"])

    def test_render_after_peer_rejection(self):
        first = self.start(FIRST[0])
        self.vote(FIRST[1], NO)
        with self.assertRaises(ValueError):
            render(*self.args, FIRST[0], first, OK)

    def test_blind_second_retains_history(self):
        self.vote(FIRST[0], NO)
        self.api.issues[5]["body"] += "교정"
        self.first()
        self.vote("A")
        last = self.api.log[-1]["id"]
        self.api.login = "carol"
        ctx = claim(*self.args, "C", self.api.post)["context"]
        rows = ctx["history"]["entries"]
        self.assertIn([2, "반려"], rows)
        self.assertNotIn(last, [r[0] for r in rows])
        self.assertEqual(sum(r[1] == "승인" for r in rows), 2)
        self.assertEqual(ctx["history"]["raw_chars"], sum(len(c["body"]) for c in self.api.log
                                                          if c["id"] != last and c["body"].startswith("[AI")))

    def test_multiline_json_with_findings_and_crlf(self):
        proof = dict(NO["proof"], 증거="🧪\r\n\r\n```json\r\n{}\r\n```\r\n\r\n**검색** 본문\n\n```json\n[]\n```")
        self.vote(FIRST[0], dict(NO, proof=proof))
        c = self.api.log[-1]
        c["body"] = c["body"].replace("\n", "\r\n") + "\r\n"
        self.assertEqual(self.gate()["state"], "REJECTED")
        self.assertEqual(self.gate()["findings"], {"F-1": [2]})

    def test_corruption_never_approves(self):
        self.vote(FIRST[0])
        c = self.api.log[-1]
        body = c["body"]
        for bad in (body[:-1], body + "\n\n```json\n[]\n```", body.replace("**검색**", "**증거**"),
                    body.replace('"start": 1', '"start": true'), body.replace('"sizes": [', '"sizes": [0, '),
                    body.replace('"version": 1', '"version": 1, "version": 1')):
            with self.subTest(fragment=bad[-10:]):
                c["body"] = bad
                self.assertEqual(self.gate()["state"], "REVIEW_NEEDED")
                self.assertFalse(self.gate()["votes"])

    def test_old_receipt_counts_once_never_votes(self):
        slot = FIRST[0]
        def old(data):
            return marker(data).replace("mp-review-v2", "mp-review-v1")
        start = old(dict(slot=slot, key=digest([REPO, 9, BASE, HEAD, self.p, slot]), head=HEAD, base=BASE))
        self.api.post("test/comments", "POST", {"body": start + "\n검토 시작"})
        meta = old(dict(slot=slot, start=1, head=HEAD, base=BASE, version=1, usage={"calls": 3}, ids=[]))
        result = review_body(PR, self.p, slot, 1, OK).split("\n\n")
        result[1] = meta
        for _ in range(2):
            self.api.post("test/comments", "POST", {"body": "\n\n".join(result)})
        self.p["version"] = 2
        self.vote(slot, dict(OK, usage={"calls": 0}))
        self.assertEqual(self.gate()["pr_usage"]["total"]["calls"], {"measured": 2, "sum": 3})
        self.assertEqual(self.gate()["usage"]["total"]["calls"], {"measured": 1, "sum": 0})
        self.assertEqual(self.gate()["votes"], {slot: "승인"})

    def test_usage_survives_bot_name_change(self):
        self.vote(FIRST[0], dict(OK, usage={"calls": 2}))
        self.p["reviewers"][FIRST[0]]["name"] = "새 봇"
        self.p["version"] += 1
        self.assertEqual(self.gate()["pr_usage"]["total"]["calls"]["sum"], 2)
        self.assertFalse(self.gate()["votes"])

    def test_latest_ci_base_fallback(self):
        run = self.api.runs[0]
        run["pull_requests"] = []
        self.assertFalse(self.gate()["tasks"])
        run["display_title"] = f"기본 검사 PR #9 base {BASE}"
        self.assertEqual(set(self.gate()["tasks"]), set(FIRST))
        run["pull_requests"] = [{"number": 8, "base": {"sha": BASE}}]
        self.assertFalse(self.gate()["tasks"])
        run["pull_requests"][0]["number"] = 9
        run["display_title"] = f"기본 검사 PR #9 base {HEAD}"
        self.assertFalse(self.gate()["tasks"])

    def test_trigger_targets(self):
        self.assertEqual(targets(self.api, REPO, {"issue": {"number": 5}, "action": "edited"}), [9])
        self.assertEqual(targets(self.api, REPO, {"issue": {"number": 7}, "action": "edited"}), [])
        self.assertEqual(targets(self.api, REPO, {"workflow_run": dict(RUN, head_sha=BASE)}), [])
        self.assertEqual(targets(self.api, REPO, {"workflow_run": dict(RUN, head_repository=None)}), [])

    def test_label_never_replaces_four_votes(self):
        self.approve()
        self.api.pr["labels"] = []
        self.assertEqual(self.gate()["state"], "WAIT_LABEL")
        self.assertEqual(refresh(*self.args, True, self.api.post)["report"]["state"], "UNANIMOUS")

    def test_html_examples_are_not_requirements(self):
        self.api.pr["body"] = "<PRE class='log'>\nCloses #5\n</PRE>\n<code>\nCloses #7\n</code>"
        self.assertEqual(self.gate()["state"], "NO_ISSUE")

    def test_fresh_heartbeat_cancels_stale_recovery(self):
        slot = FIRST[0]
        start = self.start(slot)
        def racing(*args):
            self.api.post("test/comments", "POST", {"body": event_body(slot, "heartbeat", start)})
            return self.api.post(*args)
        with self.assertRaisesRegex(ValueError, "실행 상태"):
            signal(*self.args, slot, start, "stopped", True, racing)
        self.assertNotIn(slot, self.gate()["tasks"])
        signal(*self.args, slot, start, "stopped", True, self.api.post)
        self.assertIn(slot, self.gate()["tasks"])

    def test_damaged_start_never_billed(self):
        slot = FIRST[0]
        self.vote(slot, dict(OK, usage={"calls": 7}))
        c = self.api.log[0]
        key = receipt(REPO, snapshot(*self.args)[0], self.p, slot)["key"]
        c["body"] = c["body"].replace(key, "0" * 64)
        self.assertFalse(self.gate()["votes"])
        self.assertIsNone(self.gate()["pr_usage"]["total"]["calls"]["sum"])

    def test_all_two_stage_orders(self):
        # 단계별 두 실행의 시작과 판정을 섞는다. 각 판정은 자기 시작 뒤에만 온다.
        orders = [seq for seq in permutations("abAB") if seq.index("a") < seq.index("A")
                  and seq.index("b") < seq.index("B")]
        count = 0
        for author, second in (("alice", ("B", "C")), ("bob", ("A", "C"))):
            for one in orders:
                for two in orders:
                    api = Fake()
                    api.pr["user"]["login"] = author
                    args = (api, REPO, 9, self.p)
                    starts = {}
                    for pair, order in ((FIRST, one), (second, two)):
                        for op in order:
                            slot = pair["ab".index(op.lower())]
                            api.login = owner(self.p, slot)
                            if op.islower():
                                starts[slot] = claim(*args, slot, api.post)["start"]
                            else:
                                body = render(*args, slot, starts[slot], OK)
                                api.post("test/comments", "POST", {"body": body})
                        report = refresh(*args, True, api.post)["report"]
                        self.assertEqual(report["state"], "STAGE_2" if pair == FIRST else "UNANIMOUS")
                    self.assertEqual(set(report["votes"]), set(FIRST + second))
                    self.assertEqual(report["pr_usage"]["total"]["sessions"], 4)
                    count += 1
        self.assertEqual(count, 72)

    def test_cli_round_trip(self):
        # 실제 인자, JSON 입출력, 홈 디렉터리 선점과 Actions 진입점을 쓴다.
        def gh(args, **kwargs):
            self.assertEqual(args[:5], ["gh", "api", "--hostname", "github.com", "--method"])
            answer = self.api.post(args[6], args[5], json.loads(kwargs["input"]))
            return type("Completed", (), {"returncode": 0, "stdout": json.dumps(answer)})

        def cli(*args):
            stream = StringIO()
            with patch.object(sys, "argv", ["review_dispatch.py", "--pr", "9", *args]), \
                    patch.object(sys, "stdin", StringIO(json.dumps(OK))), redirect_stdout(stream):
                review_dispatch.main()
            return stream.getvalue().strip()

        env = {"GH_TOKEN": "test", "GITHUB_REPOSITORY": REPO, "GITHUB_REF": "refs/heads/main"}
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, env, clear=True), \
                patch.object(Path, "home", return_value=Path(d)), \
                patch.object(review_dispatch, "POLICY", Path(d) / "policy.json"), \
                patch.object(review_dispatch, "GitHub", return_value=self.api), \
                patch.object(review_dispatch, "read_event", return_value={"workflow_run": RUN}), \
                patch.object(review_dispatch.subprocess, "run", side_effect=gh):
            review_dispatch.POLICY.write_text(json.dumps(self.p), encoding="utf-8")
            slot = FIRST[0]
            old = str(json.loads(cli("--claim", slot))["start"])
            cli("--heartbeat", slot, "--start", old)
            self.api.log[-1].update(created_at="2001-01-01T00:00:00Z", updated_at="2001-01-01T00:00:00Z")
            self.assertEqual(json.loads(cli("--stale-after", "10"))["report"]["suspected"], [slot])
            cli("--recover", slot, "--start", old, "--confirm-stopped")
            for target in FIRST + ("A", "C"):
                self.api.login = owner(self.p, target)
                current = json.loads(cli("--claim", target))
                body = cli("--render", target, "--start", str(current["start"]))
                self.api.post("test/comments", "POST", {"body": body})
                if target == FIRST[1]:
                    self.assertEqual(cli("--actions"), "PR #9 STAGE_2")
            self.assertEqual(cli("--actions"), "PR #9 UNANIMOUS")
            self.assertEqual(len(json.loads(cli())["report"]["votes"]), 4)
            self.assertFalse(any("merge" in path for path, _ in self.api.posts))

    def test_actions_summary_separates_usage(self):
        self.vote(FIRST[0], dict(OK, usage={"calls": 2}))
        self.p["version"] += 1
        with tempfile.TemporaryDirectory() as d:
            summary = Path(d) / "summary"
            with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}):
                refresh(*self.args, True, self.api.post)
            text = summary.read_text(encoding="utf-8")
            data = json.loads(text.split("```json\n")[1].splitlines()[0])
            self.assertIsNone(data["usage"]["calls"]["sum"])
            self.assertEqual(data["pr_usage"]["calls"]["sum"], 2)
            self.assertNotIn("각 세션의 시험 기록", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
