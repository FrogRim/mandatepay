"""기본 검사들이 같이 쓰는 도우미. 표준 라이브러리만 쓴다."""

import os
import subprocess
import sys

BINARY_EXT = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".pdf", ".zip", ".gz",
    ".woff", ".woff2", ".ttf", ".otf", ".mp4", ".mov", ".jar", ".class",
}


def repo_root(argv):
    """검사할 폴더. 인자가 없으면 이 스크립트가 든 저장소의 맨 위."""
    if len(argv) > 1:
        return os.path.abspath(argv[1])
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def _odd(name):
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in name)


def list_files(root, odd=None):
    """검사할 파일 목록(저장소 맨 위 기준 경로). git 저장소면 git이 아는 파일만 본다.

    이름에 줄바꿈 같은 제어 문자가 든 파일은 목록에서 빼고, odd를 주면 거기에 담는다.
    """
    names = _list_files(root)
    if odd is not None:
        odd.extend(n for n in names if _odd(n))
    return [n for n in names if not _odd(n)]


def _list_files(root):
    try:
        top = subprocess.run(
            ["git", "-C", root, "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        if os.path.realpath(top) == os.path.realpath(root):
            out = subprocess.run(
                ["git", "-C", root, "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                capture_output=True, check=True,
            ).stdout
            names = [n.decode("utf-8", "surrogateescape") for n in out.split(b"\0") if n]
            return sorted(n for n in set(names) if os.path.isfile(os.path.join(root, n)))
    except (OSError, subprocess.CalledProcessError):
        pass
    found = []
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in files:
            found.append(os.path.relpath(os.path.join(base, name), root).replace(os.sep, "/"))
    return sorted(found)


def read_text(path):
    """글 파일이면 내용을, 아니면 None을 돌려준다."""
    if os.path.splitext(path)[1].lower() in BINARY_EXT:
        return None
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except OSError:
        return None
    if b"\0" in raw[:8192]:
        return None
    return raw.decode("utf-8", "replace")


def _escape(text, prop=False):
    text = str(text).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    if prop:
        text = text.replace(":", "%3A").replace(",", "%2C")
    return text


class Report:
    """걸린 것을 모아 출력한다. GitHub Actions 안에서는 파일 옆에 표시되게 적는다."""

    def __init__(self):
        self.count = 0
        self.on_github = os.environ.get("GITHUB_ACTIONS") == "true"

    def error(self, path, line, message):
        self.count += 1
        where = path if not line else f"{path}:{line}"
        if self.on_github:
            props = f"file={_escape(path, True)}"
            if line:
                props += f",line={int(line)}"
            print(f"::error {props}::{_escape(message)}")
        else:
            safe = _escape(f"{where}: {message}")
            print(f"  걸림 {safe}")

    def finish(self, name):
        if self.count:
            print(f"{name}: {self.count}건 걸림")
            sys.exit(1)
        print(f"{name}: 걸린 것 없음")
