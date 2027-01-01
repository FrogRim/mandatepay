"""최신 PR 한 건의 검토 이력을 재생한다. GitHub 승인이나 병합을 대신하지 않는다."""

from context_builder import HEADER, issue_ids
from review_collector import FIRST, ROLES, digest, owner, parse, receipt, receipt_key, validate
from usage_metrics import accounting, summarize

LABEL = "1차-통과"


def evaluate(repo, pr, policy, comments, ci_ok):
    validate(policy)
    author = pr["user"]["login"].lower()
    second = [s for s in ROLES if owner(policy, s).lower() != author]
    active = list(FIRST) + second
    head, base = pr["head"]["sha"], pr["base"]["sha"]
    events = [(c, parse(c, policy)) for c in sorted(comments, key=lambda x: x["id"])
              if c["user"]["login"].lower() != author]

    def legacy_key(row):
        return digest([repo, pr["number"], row["base"], row["head"],
                       dict(policy, version=row["version"]), row["slot"]])

    history = accounting(events, legacy_key, lambda row: receipt_key(repo, pr["number"], row))
    starts, votes, findings, running, released = {}, {}, {}, {}, {}
    invalid, retired, current, hidden = set(), set(), set(), set()
    passed = False
    for c, row in events:
        cid = c["id"]
        if not row:
            # 등록된 검토자의 현 커밋 판정이 해석되지 않으면 성공으로 넘기지 않는다.
            line = (c.get("body") or "").split("\n", 1)[0].rstrip("\r")
            header = HEADER.fullmatch(line)
            if header and header[3] == head[:7]:
                for s in active:
                    bot = policy["reviewers"][s]
                    if bot and c["user"]["login"].lower() == bot["login"].lower():
                        invalid.add(cid)
            continue
        slot, event = row["slot"], row["event"]
        if slot not in active or row.get("legacy") or not policy["reviewers"][slot]:
            continue
        original = c["updated_at"] == c["created_at"]
        if event in ("heartbeat", "stopped"):
            if not original or slot not in running or row["start"] != starts[slot]:
                continue
            if event == "heartbeat":
                running[slot].update(last=c["created_at"], seen=cid)
            elif row["seen"] == running[slot]["seen"]:
                retired.add(starts[slot])
                released[slot] = starts.pop(slot)
                del running[slot]
            continue
        if (row["head"] != head or row["base"] != base or row["version"] != policy["version"]
                or row["requirements"] != pr["requirements"]):
            continue
        if event == "start":
            if slot in second and not passed:
                continue
            retry = released.get(slot)
            if row != receipt(repo, pr, policy, slot, retry):
                continue
            if not original:
                invalid.add(cid)
            elif slot not in starts:
                starts[slot] = cid
                running[slot] = {"start": cid, "last": c["created_at"], "seen": cid}
                current.add(cid)
            continue
        # 같은 단계의 판정과 취소된 실행은 다음 검토 입력에서 빼되 공개 기록은 보존한다.
        if row["start"] in retired or slot in (second if passed else FIRST):
            hidden.add(cid)
        if row["start"] in retired:
            continue
        if (not original or row["start"] != starts.get(slot) or slot in votes
                or row["name"] != policy["reviewers"][slot]["name"]):
            invalid.add(cid)
            continue
        del running[slot]
        votes[slot] = row["verdict"]
        for fid in row["ids"]:
            findings.setdefault(fid, []).append(cid)
        if not passed and all(votes.get(s) == "승인" for s in FIRST):
            passed = True
            hidden.clear()

    report = {"starts": starts, "running": running, "released": released,
              "votes": votes, "findings": findings, "invalid": sorted(invalid),
              "usage": summarize({k: history[k] for k in current if k in history}),
              "tasks": {}, "first_pass": False, "pr_usage": summarize(history)}

    def finish(state):
        return dict(report, state=state), hidden

    if author == owner(policy, "C").lower():
        return finish("C_AUTHOR_DECISION")
    if len(second) != 2 or pr["state"] != "open" or pr["base"]["ref"] != "main":
        return finish("NOT_ELIGIBLE")
    if not issue_ids(pr):
        return finish("NO_ISSUE")
    if pr["blocked"]:
        return finish("BLOCKED")
    if not ci_ok:
        return finish("CHECKS_PENDING")
    if "반려" in votes.values():
        return finish("REJECTED")
    if invalid or "검토 불가" in votes.values():
        return finish("REVIEW_NEEDED")
    report["first_pass"] = passed
    pending = second if passed else FIRST
    if passed and LABEL not in {x["name"] for x in pr["labels"]}:
        return finish("WAIT_LABEL")
    if all(votes.get(s) == "승인" for s in active):
        return finish("UNANIMOUS")
    if any(not policy["reviewers"][s] for s in pending):
        return finish("UNREGISTERED")
    report["tasks"] = {s: receipt(repo, pr, policy, s, released.get(s))["key"]
                       for s in pending if s not in starts}
    return finish("STAGE_2" if passed else "STAGE_1")
