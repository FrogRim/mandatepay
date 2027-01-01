"""검토 시작과 결과를 GitHub가 부여한 작성 계정 및 댓글 번호로 잇는다."""

import hashlib
import json
import re

from context_builder import HEADER
from usage_metrics import valid_usage

FIRST = ("first-1", "first-2")
ROLES = ("A", "B", "C")
SLOTS = FIRST + ROLES
PREFIX = "<!-- mp-review-v1 "
VERDICTS = ("승인", "반려", "검토 불가")
PROOF = ("반례", "증거", "검색", "미확인")


def owner(policy, slot):
    return policy["owners"]["C" if slot in FIRST else slot]


def validate(policy):
    people = policy["owners"]
    if set(people) != set(ROLES) or len({x.lower() for x in people.values()}) != 3:
        raise ValueError("담당 확인 필요")
    if type(policy["version"]) is not int or policy["version"] < 1:
        raise ValueError("검토 규칙 버전 오류")
    if set(policy["reviewers"]) != set(SLOTS):
        raise ValueError("리뷰 배정 오류")
    names = set()
    for slot, bot in policy["reviewers"].items():
        if bot is None:
            continue
        name, login = bot["name"], bot["login"].lower()
        if not re.fullmatch(r"[\w .-]{1,60}", name) or not name.strip():
            raise ValueError("AI 이름 오류")
        if login != owner(policy, slot).lower() or (login, name.casefold()) in names:
            raise ValueError("담당 계정 불일치 또는 중복 AI")
        names.add((login, name.casefold()))


def job_key(repo, pr, policy, slot):
    # 공개 식별자다. 인증은 댓글의 실제 작성 계정과 시작 기록으로 확인한다.
    fields = [repo, pr["number"], pr["base"]["sha"], pr["head"]["sha"], policy, slot]
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def marker(data):
    return PREFIX + json.dumps(data, ensure_ascii=False, sort_keys=True) + " -->"


def start_body(repo, pr, policy, slot):
    return marker({"slot": slot, "key": job_key(repo, pr, policy, slot),
                   "head": pr["head"]["sha"], "base": pr["base"]["sha"]}) + "\n검토 시작"


def review_body(pr, policy, slot, start, result):
    bot = policy["reviewers"][slot]
    verdict = result["verdict"]
    if verdict not in VERDICTS:
        raise ValueError("판정 오류")
    usage, findings = result.get("usage", {}), result.get("findings", [])
    if not valid_usage(usage) or not isinstance(findings, list):
        raise ValueError("측정 또는 결함 형식 오류")
    if verdict == "반려" and not findings:
        raise ValueError("반려 사유가 필요하다")
    for f in findings:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", f["id"]):
            raise ValueError("결함 번호 오류")
        for name in ("location", "expected", "actual"):
            if not isinstance(f[name], str) or not f[name].strip():
                raise ValueError("결함 근거가 비었다")
    if len(set(f["id"] for f in findings)) != len(findings):
        raise ValueError("결함 번호 중복")
    proof = result["proof"]
    if any(not isinstance(proof[k], str) or not proof[k].strip() for k in PROOF):
        raise ValueError("검토 증거가 비었다")
    head = pr["head"]["sha"]
    header = f"[AI 리뷰: {bot['name']}] 담당: @{owner(policy, slot)} | 검토 커밋: {head[:7]} | 판정: {verdict}"
    meta = marker({"start": start, "head": head, "base": pr["base"]["sha"],
                   "version": policy["version"], "slot": slot, "usage": usage,
                   "ids": [f["id"] for f in findings]})
    lines = [header, meta] + [f"**{k}** {proof[k].strip()}" for k in PROOF]
    if findings:
        lines.append(json.dumps(findings, ensure_ascii=False, indent=2))
        lines[-1] = "```json\n" + lines[-1] + "\n```"
    return "\n\n".join(lines)


def parse(comment, policy):
    """옛 양식은 색인에만 남긴다. 새 양식은 실제 작성자와 등록 계정이 같아야 한다."""
    body = (comment.get("body") or "").replace("\r\n", "\n")
    header = HEADER.fullmatch(body.partition("\n")[0])
    blocks = body.split("\n\n", 2) if header else [body.partition("\n")[0]]
    line = blocks[1] if header and len(blocks) == 3 else blocks[0]
    if not line.startswith(PREFIX) or not line.endswith(" -->"):
        return None
    try:
        data = json.loads(line[len(PREFIX):-4])
        slot = data["slot"]
        bot = policy["reviewers"].get(slot)
        if not bot or comment["user"]["login"].lower() != bot["login"].lower():
            return None
        if not header:
            return data if set(data) == {"key", "head", "base", "slot"} else None
        if (header[1] != bot["name"] or header[2] != owner(policy, slot)
                or type(data["start"]) is not int or header[3] != data["head"][:7]
                or not valid_usage(data["usage"])):
            return None
        evidence, _, raw = blocks[2].partition("\n\n```json\n")
        ids = data["ids"]
        if not isinstance(ids, list) or any(not isinstance(i, str) or not re.fullmatch(
                r"[A-Za-z0-9_-]{1,48}", i) for i in ids) or len(set(ids)) != len(ids):
            return None
        if any(not re.search(r"^\*\*" + k + r"\*\* [^\s]", evidence, re.M) for k in PROOF):
            return None
        findings = json.loads(raw[:-4]) if raw.endswith("\n```") else []
        if (header[4] == "반려" and not ids) or ids != [f["id"] for f in findings]:
            return None
        if any(not all(isinstance(f[k], str) and f[k].strip() for k in
                       ("id", "location", "expected", "actual")) for f in findings):
            return None
        return {"slot": slot, "start": data["start"], "verdict": header[4],
                "usage": data["usage"], "ids": ids, "head": data["head"],
                "base": data["base"], "version": data["version"]}
    except (ValueError, TypeError, KeyError, IndexError, RecursionError):
        return None
