"""GitHub API를 읽는 도우미. 겹침 검사와 자동화 스크립트(scripts/automation)가 같이 쓴다.

표준 라이브러리만 쓴다. 읽기(GET)만 한다. 시험에서는 GitHub 자리에 가짜를 끼운다.
"""

import json
import os
import re
import urllib.error
import urllib.request

SHA = re.compile(r"^[0-9a-f]{40,64}$")


class ApiError(Exception):
    """GitHub API가 실패했다. 메시지에는 경로와 상태 코드만 담는다. 토큰은 담지 않는다."""


class GitHub:
    def __init__(self, token="", api_url=""):
        self.token = token
        self.api_url = (api_url or os.environ.get("GITHUB_API_URL") or "https://api.github.com").rstrip("/")

    def get(self, path):
        request = urllib.request.Request(self.api_url + path, method="GET")
        request.add_header("Accept", "application/vnd.github+json")
        request.add_header("User-Agent", "mandatepay-automation")
        if self.token:
            request.add_header("Authorization", "Bearer " + self.token)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            raise ApiError(f"GET {path} -> {err.code}") from err
        except (urllib.error.URLError, OSError, ValueError) as err:
            raise ApiError(f"GET {path} -> {type(err).__name__}") from err

    def get_all(self, path, max_pages=30):
        """목록을 100개씩 끝까지 읽는다. (목록, 끝까지 읽었는지)를 돌려준다."""
        items = []
        joiner = "&" if "?" in path else "?"
        for page in range(1, max_pages + 1):
            chunk = self.get(f"{path}{joiner}per_page=100&page={page}")
            if not isinstance(chunk, list):
                raise ApiError(f"GET {path} -> 목록이 아닌 응답")
            items.extend(chunk)
            if len(chunk) < 100:
                return items, True
        return items, False


def read_event():
    """GitHub Actions가 넘겨준 이벤트 내용. 없으면 빈 묶음."""
    path = os.environ.get("GITHUB_EVENT_PATH", "")
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def changed_paths(files):
    """PR이나 비교 결과의 파일 목록에서 경로를 모은다. 이름을 바꾼 파일은 옛 이름도 넣는다."""
    paths = set()
    for item in files or []:
        if not isinstance(item, dict):
            continue
        for key in ("filename", "previous_filename"):
            value = item.get(key)
            if isinstance(value, str) and value:
                paths.add(value)
    return paths


def pr_paths(github, repo, number):
    """PR 하나가 고친 경로. 목록을 끝까지 못 읽었으면 None."""
    files, complete = github.get_all(f"/repos/{repo}/pulls/{int(number)}/files")
    return changed_paths(files) if complete else None


def from_fork(pr, repo):
    """이 저장소 밖(포크)에서 온 PR인가. 알 수 없으면 포크로 본다."""
    head_repo = ((pr.get("head") or {}).get("repo") or {}).get("full_name") if isinstance(pr, dict) else None
    return head_repo != repo


def clean(text, limit):
    """남이 쓴 글(PR 제목, 브랜치 이름)을 한 줄로 만든다. 제어 문자와 백틱을 빼고 길이를 자른다."""
    text = "".join(ch if ch.isprintable() else " " for ch in str(text or ""))
    text = " ".join(text.replace("`", "'").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def escape_command(text):
    """실행 기록에 적을 때 워크플로 명령으로 읽히지 않게 한다."""
    return str(text).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def say(kind, message):
    """GitHub Actions 안에서는 notice, warning, error로, 밖에서는 그냥 적는다."""
    if os.environ.get("GITHUB_ACTIONS") == "true" and kind in ("notice", "warning", "error"):
        print(f"::{kind}::{escape_command(message)}")
    else:
        print(f"  {escape_command(message)}")


def write_summary(lines):
    path = os.environ.get("GITHUB_STEP_SUMMARY", "")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    except OSError:
        pass
