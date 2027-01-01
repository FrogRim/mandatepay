"""검토 시작과 결과를 GitHub가 부여한 작성 계정 및 댓글 번호로 잇는다."""

import hashlib
import json
import re

from context_builder import HEADER
from usage_metrics import valid_usage

FIRST = ("first-1", "first-2")
ROLES = ("A", "B", "C")
SLOTS = FIRST + ROLES
LEGACY = "<!-- mp-review-v1 "
PREFIX = "<!-- mp-review-v2 "
EVENTS = {"start": "검토 시작", "heartbeat": "검토 진행", "stopped": "실행 종료 확인"}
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


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def receipt_key(repo, number, row):
    return digest([repo, number, row["base"], row["head"], row["rules"], row["version"],
                   row["slot"], row["requirements"], row["retry_of"]])


def receipt(repo, pr, policy, slot, retry_of=None):
    row = {"event": "start", "slot": slot, "retry_of": retry_of,
           "version": policy["version"], "requirements": pr["requirements"], "rules": digest(policy),
           "head": pr["head"]["sha"], "base": pr["base"]["sha"]}
    return dict(row, key=receipt_key(repo, pr["number"], row))


def marker(data):
    return PREFIX + json.dumps(data, ensure_ascii=False, sort_keys=True) + " -->"


def start_body(repo, pr, policy, slot, retry_of=None):
    return marker(receipt(repo, pr, policy, slot, retry_of)) + "\n" + EVENTS["start"]


def event_body(slot, event, start, seen=None):
    data = {"event": event, "slot": slot, "start": start}
    if event == "stopped":
        data["seen"] = start if seen is None else seen
    return marker(data) + "\n" + EVENTS[event]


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
    texts = [proof[k].replace("\r\n", "\n").replace("\r", "\n").strip() for k in PROOF]
    head = pr["head"]["sha"]
    header = f"[AI 리뷰: {bot['name']}] 담당: @{owner(policy, slot)} | 검토 커밋: {head[:7]} | 판정: {verdict}"
    meta = marker({"requirements": pr.get("requirements"), "sizes": list(map(len, texts)),
                   "start": start, "head": head, "base": pr["base"]["sha"],
                   "version": policy["version"], "slot": slot, "usage": usage,
                   "ids": [f["id"] for f in findings]})
    lines = [header, meta] + [f"**{k}** {text}" for k, text in zip(PROOF, texts)]
    if findings:
        lines.append(json.dumps(findings, ensure_ascii=False, indent=2))
        lines[-1] = "```json\n" + lines[-1] + "\n```"
    return "\n\n".join(lines)


def positive(value):
    return type(value) is int and value > 0


def read_proof(text, sizes):
    # 각 증거에 코드 블록과 다른 소제목이 들어갈 수 있다. 정해 둔 길이만 읽는다.
    if not isinstance(sizes, list) or len(sizes) != len(PROOF):
        raise ValueError("증거 길이 오류")
    proof = {}
    for key, size in zip(PROOF, sizes):
        tag = f"**{key}** "
        if not positive(size) or not text.startswith(tag):
            raise ValueError("증거 형식 오류")
        proof[key] = text[len(tag):len(tag) + size]
        text = text[len(tag) + size:]
        if key != PROOF[-1]:
            if not text.startswith("\n\n"):
                raise ValueError("증거 구분 오류")
            text = text[2:]
    return proof, text


def parse(comment, policy):
    """내용, 작성 계정, 양식을 확인한다. 현재 작업과의 일치는 집계할 때 확인한다."""
    body = (comment.get("body") or "").replace("\r\n", "\n").rstrip("\n")
    header = HEADER.fullmatch(body.partition("\n")[0])
    blocks = body.split("\n\n", 2) if header else [body.partition("\n")[0]]
    line = blocks[1] if header and len(blocks) == 3 else blocks[0]
    prefix = LEGACY if line.startswith(LEGACY) else PREFIX
    if not line.startswith(prefix) or not line.endswith(" -->"):
        return None
    try:
        data = json.loads(line[len(prefix):-4])
        slot = data["slot"]
        if slot not in SLOTS or comment["user"]["login"].lower() != owner(policy, slot).lower():
            return None
        legacy = prefix == LEGACY
        if not legacy and line != marker(data):
            return None
        if not header and data.get("event") in ("heartbeat", "stopped"):
            if (not legacy and positive(data["start"]) and positive(data.get("seen", data["start"]))
                    and body == event_body(slot, data["event"], data["start"], data.get("seen"))):
                return data
            return None
        if not all(re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", data[x]) for x in ("base", "head")):
            return None
        if not legacy and (not positive(data["version"]) or
                           not re.fullmatch("[a-f0-9]{64}", data["requirements"])):
            return None
        if not header:
            if not re.fullmatch("[a-f0-9]{64}", data["key"]):
                return None
            if legacy:
                if set(data) == {"key", "head", "base", "slot"} and body == line + "\n검토 시작":
                    return dict(data, event="start", legacy=True)
                return None
            if (set(data) == {"event", "slot", "retry_of", "key", "head", "base", "requirements", "version", "rules"}
                    and re.fullmatch("[a-f0-9]{64}", data["rules"])
                    and data["event"] == "start" and body == line + "\n" + EVENTS["start"]
                    and (data["retry_of"] is None or positive(data["retry_of"]))):
                return data
            return None
        if (not positive(data["start"]) or not positive(data["version"])
                or header[2] != owner(policy, slot) or header[3] != data["head"][:7]
                or not valid_usage(data["usage"])):
            return None
        if legacy:
            # v1은 사용량 대조 전용이다. 승인 근거로 사용하지 않는다.
            if set(data) != {"slot", "start", "version", "head", "base", "usage", "ids"}:
                return None
            if any(not re.search(r"^\*\*" + k + r"\*\* \S", blocks[2], re.M) for k in PROOF):
                return None
        else:
            proof, tail = read_proof(blocks[2], data["sizes"])
            findings = []
            if tail:
                if not tail.startswith("\n\n```json\n") or not tail.endswith("\n```"):
                    return None
                findings = json.loads(tail[len("\n\n```json\n"):-4])
            # 다시 직렬화해 헤더, 구조, 결함 번호와 증거가 모두 일치하는지 확인한다.
            result = dict(verdict=header[4], usage=data["usage"], proof=proof, findings=findings)
            pr = {"head": {"sha": data["head"]}, "base": {"sha": data["base"]},
                  "requirements": data["requirements"]}
            source = dict(policy, version=data["version"], reviewers={slot: {"name": header[1]}})
            if body != review_body(pr, source, slot, data["start"], result):
                return None
        return dict(data, event="result", verdict=header[4], name=header[1], legacy=legacy)
    except (ValueError, TypeError, KeyError, IndexError, RecursionError):
        return None
