"""검토에 필요한 원본 주소와 댓글 색인만 만든다. 작성자의 설명을 증거로 요약하지 않는다."""

import hashlib
import json
import re

ISSUE = re.compile(r" {0,3}(?:Closes|Fixes|Resolves)[ \t]+#([1-9][0-9]{0,9})[ \t]*", re.I)
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
HEADER = re.compile(
    r"\[AI 리뷰: ([^\]\r\n]{1,60})\] 담당: @([\w-]+) \| 검토 커밋: ([a-f0-9]{7})"
    r" \| 판정: (승인|반려|검토 불가)"
)


def issue_ids(pr):
    """본문에 독립된 지시 줄만 연결한다. 닫히지 않은 예시는 끝까지 제외한다."""
    ids = set()
    fence = None
    html = None
    for line in (pr.get("body") or "").splitlines():
        if fence:
            if re.fullmatch(r" {0,3}" + fence[0] + "{%d,}" % len(fence) + r"[ \t]*", line):
                fence = None
            continue
        match = FENCE.match(line)
        if not html and match:
            fence = match[1]
            continue
        tokens = re.findall(r"<!--|-->|</?(?:pre|code)\b[^>]*>", line.lower())
        if html or tokens:
            for token in tokens:
                if html:
                    if token == html:
                        html = None
                elif token == "<!--":
                    html = "-->"
                elif token.startswith(("<pre", "<code")):
                    html = "</pre>" if token.startswith("<pre") else "</code>"
            continue
        link = ISSUE.fullmatch(line)
        if link:
            ids.add(int(link[1]))
    return sorted(ids)


def requirements(issues):
    rows = [(i["number"], i["title"], i["body"]) for i in issues]
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def comment_index(comments):
    rows = []
    raw = 0
    for c in comments:
        body = c.get("body") or ""
        if body.startswith(("<!-- mp-review-v1 ", "<!-- mp-review-v2 ")):
            continue
        raw += len(body)
        header = HEADER.fullmatch(body.partition("\n")[0].rstrip("\r"))
        # 표시용이다. 이 값은 승인을 판단하는 데 쓰지 않는다.
        rows.append([c["id"], header[4] if header else "기타"])
    size = len(json.dumps(rows, ensure_ascii=False, separators=(",", ":")))
    return {"entries": rows, "raw_chars": raw, "index_chars": size}


def build(repo, pr, paths, comments, run, hidden):
    root = "https://github.com/" + repo
    link = f"{root}/pull/{pr['number']}"
    head, base = pr["head"]["sha"], pr["base"]["sha"]
    sources = ["AGENTS.md", "docs/agents/reviewer.md", "docs/payment-flow.md", "docs/decisions/"]
    return {
        "pr": link, "requirements": pr["requirements"], "head": head, "base": base, "files": sorted(paths),
        "issues": [f"{root}/issues/{n}" for n in issue_ids(pr)],
        "diff": f"{root}/compare/{base}...{head}",
        "rules": [f"{root}/blob/{base}/{path}" if not path.endswith("/")
                  else f"{root}/tree/{base}/{path}" for path in sources],
        "checks": link + "/checks", "ci_run": run.get("id"),
        "comment_prefix": link + "#issuecomment-",
        "history": comment_index(c for c in comments if c["id"] not in hidden),
    }
