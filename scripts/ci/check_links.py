#!/usr/bin/env python3
"""문서 안의 링크와 절 참조가 살아 있는지 본다.

1. Markdown 파일의 상대 링크와 그림: 가리키는 파일이 저장소에 있는가.
2. `파일.md#제목` 꼴의 링크: 그 제목이 그 파일에 있는가.
3. "AGENTS.md 5절"처럼 파일 이름 바로 뒤에 붙은 절 번호: 그 파일에 "## 5." 제목이 있는가.

바깥 주소(http, https, mailto)는 열어 보지 않는다. 파일 이름 없이 "5절"이라고만 쓴 곳도 보지 않는다.

쓰는 법: python3 scripts/ci/check_links.py [검사할 폴더]
"""

import os
import re
import sys
from urllib.parse import unquote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import Report, list_files, read_text, repo_root  # noqa: E402

FENCE = re.compile(r"^\s{0,3}(```|~~~)")
INLINE_CODE = re.compile(r"`[^`\n]*`")
MD_LINK = re.compile(r"!?\[(?:[^\]\\]|\\.)*\]\(\s*(<[^>\n]*>|[^)\s]+)(?:\s+\"[^\"]*\")?\s*\)")
HTML_LINK = re.compile(r"<(?:img|a)\b[^>]*?\b(?:src|href)\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE)
REF_DEF = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*<?([^\s>]+)>?")
SCHEME = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]*:|//)")
HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
HTML_ID = re.compile(r"\b(?:id|name)\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE)
NUMBERED = re.compile(r"^\s{0,3}##\s+([0-9]+)\.")
SECTION_REF = re.compile(
    r"(?P<file>[A-Za-z0-9_./-]*[A-Za-z0-9_-]+\.md)`?(?:의)?\s*"
    r"(?P<nums>[0-9]+절(?:(?:\s*(?:과|와|,|및)\s*)[0-9]+절)*)"
)


def strip_code(text):
    """코드 블록과 `코드`를 빈칸으로 바꾼다. 줄 번호는 그대로 둔다."""
    lines, fenced = [], None
    for line in text.splitlines():
        mark = FENCE.match(line)
        if mark and fenced is None:
            fenced = mark.group(1)
            lines.append("")
        elif mark and mark.group(1) == fenced:
            fenced = None
            lines.append("")
        elif fenced is not None:
            lines.append("")
        else:
            lines.append(line)
    return lines


def slug(title):
    title = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", title)
    title = re.sub(r"<[^>]+>", "", title)
    title = re.sub(r"[^\w\- ]", "", title.strip().lower())
    return title.replace(" ", "-")


def anchors(text):
    """GitHub이 제목에 붙이는 닻 이름을 흉내 낸다. 같은 제목이 또 나오면 -1, -2가 붙는다."""
    found, seen = set(), {}
    for line in strip_code(text):
        match = HEADING.match(line)
        if match:
            base = slug(match.group(2))
            count = seen.get(base, 0)
            seen[base] = count + 1
            found.add(base if count == 0 else f"{base}-{count}")
        for html in HTML_ID.finditer(line):
            found.add(html.group(1).lower())
    return found


def sections(text):
    return {int(m.group(1)) for line in strip_code(text) for m in [NUMBERED.match(line)] if m}


def resolve(root, source, target):
    """링크가 가리키는 파일의 저장소 기준 경로. 저장소 밖이면 None."""
    target = unquote(target)
    base = "" if target.startswith("/") else os.path.dirname(source)
    path = os.path.normpath(os.path.join(base, target.lstrip("/")))
    if path.startswith("..") or os.path.isabs(path):
        return None
    return path.replace(os.sep, "/")


def main():
    root = repo_root(sys.argv)
    report = Report()
    files = list_files(root)
    texts = {}

    def text_of(name):
        if name not in texts:
            texts[name] = read_text(os.path.join(root, name))
        return texts[name]

    for name in files:
        lower = name.lower()
        if not lower.endswith((".md", ".yml", ".yaml")):
            continue
        text = text_of(name)
        if text is None:
            continue
        is_md = lower.endswith(".md")
        plain_lines = strip_code(text) if is_md else text.splitlines()

        for number, line in enumerate(plain_lines, 1):
            # 3. 절 참조
            for ref in SECTION_REF.finditer(line):
                target = ref.group("file")
                from_top = target[2:] if target.startswith("./") else target.lstrip("/")
                candidates = [from_top]
                near = resolve(root, name, target)
                if near:
                    candidates.append(near)
                found = next((c for c in candidates if os.path.isfile(os.path.join(root, c))), None)
                if found is None:
                    continue  # 없는 파일 이름은 예시일 수 있어서 넘어간다
                have = sections(text_of(found) or "")
                for num in re.findall(r"[0-9]+", ref.group("nums")):
                    if int(num) not in have:
                        report.error(name, number, f"{found}에 {num}절이 없다. 절 번호가 바뀌었는지 본다.")

            if not is_md:
                continue
            # 1, 2. 링크
            bare = INLINE_CODE.sub("", line)
            targets = [m.group(1) for m in MD_LINK.finditer(bare)]
            targets += [m.group(1) for m in HTML_LINK.finditer(bare)]
            ref_def = REF_DEF.match(bare)
            if ref_def:
                targets.append(ref_def.group(1))
            for target in targets:
                target = target.strip("<>").strip()
                if not target or SCHEME.match(target):
                    continue
                path, _, fragment = target.partition("#")
                path = path.split("?", 1)[0]
                if path:
                    dest = resolve(root, name, path)
                    if dest is None or not os.path.exists(os.path.join(root, dest)):
                        report.error(name, number, "링크가 가리키는 파일이 저장소에 없다.")
                        continue
                else:
                    dest = name
                if fragment and dest.lower().endswith(".md") and os.path.isfile(os.path.join(root, dest)):
                    if unquote(fragment).lower() not in anchors(text_of(dest) or ""):
                        report.error(name, number, f"{dest}에 링크가 가리키는 제목이 없다.")
    report.finish("문서 링크와 절 참조")


if __name__ == "__main__":
    main()
