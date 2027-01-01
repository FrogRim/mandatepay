"""검토에 필요한 원본 주소와 댓글 색인만 만든다. 작성자의 설명을 증거로 요약하지 않는다."""

import json
import re

ISSUE = re.compile(r"^\s*(?:Closes|Fixes|Resolves)\s+#([1-9]\d{0,9})\s*$", re.I | re.M)
HEADER = re.compile(
    r"\[AI 리뷰: ([^\]\r\n]{1,60})\] 담당: @([\w-]+) \| 검토 커밋: ([a-f0-9]{7})"
    r" \| 판정: (승인|반려|검토 불가)"
)


def issue_ids(pr):
    return sorted(set(int(x) for x in ISSUE.findall(pr.get("body") or "")))


def comment_index(comments):
    rows = []
    raw = 0
    for c in comments:
        body = c.get("body") or ""
        raw += len(body)
        header = HEADER.fullmatch(body.partition("\n")[0].rstrip("\r"))
        # 표시용이다. 이 값은 승인을 판단하는 데 쓰지 않는다.
        rows.append([c["id"], header[4] if header else "기타"])
    size = len(json.dumps(rows, ensure_ascii=False, separators=(",", ":")))
    return {"entries": rows, "raw_chars": raw, "index_chars": size}


def build(repo, pr, paths, comments, run):
    root = "https://github.com/" + repo
    link = f"{root}/pull/{pr['number']}"
    head, base = pr["head"]["sha"], pr["base"]["sha"]
    sources = ["AGENTS.md", "docs/agents/reviewer.md", "docs/payment-flow.md", "docs/decisions/"]
    return {
        "pr": link, "head": head, "base": base, "files": sorted(paths),
        "issues": [f"{root}/issues/{n}" for n in issue_ids(pr)],
        "diff": f"{root}/compare/{base}...{head}",
        "rules": [f"{root}/blob/{base}/{path}" if not path.endswith("/")
                  else f"{root}/tree/{base}/{path}" for path in sources],
        "checks": link + "/checks", "ci_run": run.get("id"),
        "comment_prefix": link + "#issuecomment-",
        "history": comment_index(comments),
    }
