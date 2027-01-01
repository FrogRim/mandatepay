"""시작 댓글과 결과를 조인한다. 호출 수와 토큰은 실행기가 실제 제공한 수치만 쓴다."""

FIELDS = ("calls", "input_tokens", "output_tokens", "elapsed_ms")


def valid_usage(values):
    return isinstance(values, dict) and all(
        k in FIELDS and (v is None or type(v) is int and 0 <= v < 2**63)
        for k, v in values.items()
    )


def summarize(sessions):
    # 한 PR의 커밋별 사용량을 보존한다. 누락된 측정치를 0으로 보고하지 않는다.
    def totals(rows):
        result = {"sessions": len(rows)}
        for field in FIELDS:
            known = [r[field] for r in rows if r.get(field) is not None]
            result[field] = {"measured": len(known), "sum": sum(known) if known else None}
        return result

    groups = {}
    for slot, usage in sessions.values():
        groups.setdefault(slot, []).append(usage)
    return {"total": totals([v for _, v in sessions.values()]),
            "by_slot": {k: totals(v) for k, v in groups.items()}}


def accounting(events, legacy_key, receipt_key):
    """실행 번호마다 첫 측정만 합산한다. 판정 유효성이나 현재 규칙 버전에 의존하지 않는다."""
    starts, measurements, seen = {}, {}, set()
    for comment, row in events:
        if not row or comment["updated_at"] != comment["created_at"]:
            continue
        cid = comment["id"]
        if row["event"] == "start" and row["key"] not in seen:
            if not row.get("legacy") and row["key"] != receipt_key(row):
                continue
            seen.add(row["key"])
            starts[cid] = row
        elif row["event"] == "result":
            receipt = starts.get(row["start"])
            if not receipt or any(row.get(k) != receipt.get(k) for k in
                                  ("slot", "head", "base", "requirements")):
                continue
            if receipt.get("legacy"):
                if not row["legacy"] or receipt["key"] != legacy_key(row):
                    continue
            elif receipt["version"] != row["version"]:
                continue
            measurements.setdefault(row["start"], row["usage"])
    return {cid: (row["slot"], measurements.get(cid, {})) for cid, row in starts.items()}
