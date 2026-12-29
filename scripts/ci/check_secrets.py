#!/usr/bin/env python3
"""비밀값과 개인 정보의 모양을 찾는다.

AGENTS.md 2절 4번을 기계로 한 번 더 본다. 찾은 글자는 출력하지 않는다.
공개 저장소는 실행 기록도 누구나 보기 때문이다. 파일과 줄 번호, 어떤 모양인지만 알린다.

모양으로만 찾는다. 사람 이름처럼 모양이 없는 것은 못 찾는다. 통과했다고 안전하다는 뜻은 아니다.

쓰는 법: python3 scripts/ci/check_secrets.py [검사할 폴더]
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import Report, list_files, read_text, repo_root  # noqa: E402

EMAIL = r"[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}"

PATTERNS = [
    ("개인 키 블록", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    ("GitHub 토큰 모양", r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})"),
    ("AWS 액세스 키 모양", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("Notion 토큰 모양", r"\b(?:ntn_[A-Za-z0-9]{20,}|secret_[A-Za-z0-9]{43})\b"),
    ("Discord 웹훅 주소", r"discord(?:app)?\.com/api/webhooks/[0-9]+/[A-Za-z0-9_-]+"),
    ("Slack 웹훅 주소나 토큰 모양", r"hooks\.slack\.com/services/[A-Za-z0-9/_-]+|\bxox[abeprs]-[A-Za-z0-9-]{10,}"),
    ("API 키 모양 (sk-)", r"\bsk-[A-Za-z0-9_-]{20,}"),
    ("Google API 키 모양", r"\bAIza[0-9A-Za-z_-]{35}\b"),
    ("결제사 운영 키 모양", r"\b(?:(?:sk|rk)_live_|live_[a-z]{2,3}_)[0-9A-Za-z]{16,}"),
    ("이메일 주소", EMAIL),
    ("휴대전화 번호 모양", r"(?<![0-9])01[016789][- .]?[0-9]{3,4}[- .]?[0-9]{4}(?![0-9])"),
]
COMPILED = [(name, re.compile(pattern)) for name, pattern in PATTERNS]

# 사람을 가리키지 않는 주소. 여기에 든 것은 이메일로 치지 않는다.
EMAIL_OK = re.compile(
    r"@(?:users\.noreply\.github\.com|(?:[A-Za-z0-9-]+\.)*example\.(?:com|org|net)"
    r"|(?:[A-Za-z0-9-]+\.)+(?:example|test|invalid|localhost))$"
    r"|^(?:git|noreply)@github\.com$",
    re.IGNORECASE,
)

SECRET_FILE_EXT = {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore"}
SECRET_FILE_NAME = {"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519"}
ENV_OK = {".env.example", ".env.sample", ".env.template"}


def secret_file(name):
    base = os.path.basename(name)
    if base == ".env" or (base.startswith(".env.") and base not in ENV_OK):
        return True
    return os.path.splitext(base)[1].lower() in SECRET_FILE_EXT or base in SECRET_FILE_NAME


def main():
    root = repo_root(sys.argv)
    report = Report()
    for name in list_files(root):
        if secret_file(name):
            report.error(name, 0, "비밀값을 담는 파일 이름이다. 저장소에 올리지 않는다.")
            continue
        text = read_text(os.path.join(root, name))
        if text is None:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            for label, pattern in COMPILED:
                for match in pattern.finditer(line):
                    if label == "이메일 주소" and EMAIL_OK.search(match.group(0)):
                        continue
                    report.error(name, number, f"{label}이(가) 있다. 지우고, 진짜 값이었다면 그 값을 폐기한다.")
                    break
    report.finish("비밀값과 개인 정보")


if __name__ == "__main__":
    main()
