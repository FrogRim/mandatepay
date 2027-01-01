"""최신 PR 한 건의 검토 이력을 재생한다. GitHub 승인이나 병합을 대신하지 않는다."""

from context_builder import HEADER, issue_ids
from review_collector import FIRST, ROLES, job_key, owner, parse, validate
from usage_metrics import summarize

LABEL = "1차-통과"


def evaluate(repo, pr, policy, comments, ci_ok):
    validate(policy)
    author = pr["user"]["login"].lower()
    second = [s for s in ROLES if owner(policy, s).lower() != author]
    active = list(FIRST) + second
    keys = {s: job_key(repo, pr, policy, s) for s in active}
    head = pr["head"]["sha"]
    starts, votes, sessions, findings = {}, {}, {}, {}
    # 과거 커밋의 비용도 합산하되 그 판정은 현재 표에 넣지 않는다.
    history = {}
    receipts = {}
    invalid = set()
    passed_at = None
    for c in sorted(comments, key=lambda x: x["id"]):
        cid = c["id"]
        record = parse(c, policy)
        if not record:
            # 등록된 검토자의 현 커밋 판정이 해석되지 않으면 성공으로 넘기지 않는다.
            line = (c.get("body") or "").split("\n", 1)[0].rstrip("\r")
            header = HEADER.fullmatch(line)
            if header and header[3] == head[:7]:
                for s in active:
                    bot = policy["reviewers"][s]
                    if bot and c["user"]["login"].lower() == bot["login"].lower():
                        invalid.add(cid)
            continue
        slot = record["slot"]
        if slot not in active or c["user"]["login"].lower() == author:
            continue
        original = c["updated_at"] == c["created_at"]
        previous = {**pr, "base": {"sha": record["base"]}, "head": {"sha": record["head"]}}
        key = job_key(repo, previous, policy, slot)
        if "start" not in record:
            if original and record["key"] == key:
                receipts.setdefault(key, cid)
                history.setdefault(key, (slot, None))
            if (record.get("key") != keys[slot] or record.get("head") != head
                    or record.get("base") != pr["base"]["sha"]):
                continue
            if slot in second and passed_at is None:
                continue
            if not original:
                invalid.add(cid)
                continue
            starts.setdefault(slot, cid)
            sessions.setdefault(starts[slot], (slot, {}))
            continue
        if (original and record["version"] == policy["version"]
                and receipts.get(key) == record["start"] and history[key][1] is None):
            history[key] = (slot, record["usage"])
        if (record["head"] != head or record["base"] != pr["base"]["sha"]
                or record["version"] != policy["version"]):
            continue
        if not original or record["start"] != starts.get(slot):
            invalid.add(cid)
            continue
        if slot in votes:
            # 결과는 실행당 한 번만 받는다. 정정과 상충은 사람에게 보낸다.
            invalid.add(cid)
            continue
        sessions[record["start"]] = (slot, record["usage"])
        votes[slot] = record["verdict"]
        for fid in record["ids"]:
            findings.setdefault(fid, []).append(cid)
        if passed_at is None and all(votes.get(s) == "승인" for s in FIRST):
            passed_at = cid

    report = {"starts": starts, "votes": votes, "findings": findings, "invalid": sorted(invalid),
              "usage": summarize(sessions), "tasks": {}, "first_pass": False,
              "pr_usage": summarize({k: (s, u or {}) for k, (s, u) in history.items()})}

    def finish(state):
        return dict(report, state=state)

    if author == owner(policy, "C").lower():
        return finish("C_AUTHOR_DECISION")
    if len(second) != 2 or pr["state"] != "open" or pr["base"]["ref"] != "main":
        return finish("NOT_ELIGIBLE")
    if not issue_ids(pr):
        return finish("NO_ISSUE")
    if not ci_ok:
        return finish("CHECKS_PENDING")
    if "반려" in votes.values():
        return finish("REJECTED")
    if invalid or "검토 불가" in votes.values():
        return finish("REVIEW_NEEDED")
    report["first_pass"] = passed_at is not None
    pending = second if report["first_pass"] else FIRST
    if all(votes.get(s) == "승인" for s in active):
        return finish("UNANIMOUS")
    if any(not policy["reviewers"][s] for s in pending):
        return finish("UNREGISTERED")
    if report["first_pass"] and LABEL not in {x["name"] for x in pr["labels"]}:
        return finish("WAIT_LABEL")
    report["tasks"] = {s: keys[s] for s in pending if s not in starts}
    return finish("STAGE_2" if report["first_pass"] else "STAGE_1")
