#!/usr/bin/env python3
"""설정 파일과 양식이 깨지지 않았는지 본다.

1. JSON, YAML 파일이 읽히는가.
2. 라벨 목록(.github/labels.json)의 모양.
3. 이슈 양식(.github/ISSUE_TEMPLATE/*.yml): GitHub이 양식을 버리는 실수가 없는가.
   양식이 깨지면 GitHub은 알리지 않고 그 양식만 목록에서 뺀다.
4. 워크플로(.github/workflows): 읽히는가. pull_request_target을 쓰지 않는가. workflow_run은 정해 둔 파일에서만 쓰고
   이름으로 가리킨 워크플로가 있는가. 비밀값이나 쓰기 권한을 쥐고 도는 파일이 PR의 코드를 받거나 남이 만든 액션을 쓰지 않는가.
5. 꼭 있어야 하는 파일과, 도구별 연결 파일이 AGENTS.md를 가리키는가.
6. 이름에 줄바꿈이나 제어 문자가 든 파일이 없는가.
7. 겹침 검사의 규칙 파일(.github/conflict-rules.json)의 모양.

YAML은 python3의 yaml 모듈로 읽고, 없으면 ruby로 읽는다.

쓰는 법: python3 scripts/ci/check_config.py [검사할 폴더]
"""

import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import Report, list_files, read_text, repo_root  # noqa: E402
from check_overlap import RULES_FILE, validate_rules  # noqa: E402

try:
    import yaml  # type: ignore
except ImportError:
    yaml = None

FORM_TYPES = {"markdown", "textarea", "input", "dropdown", "checkboxes"}
REQUIRED_FILES = [
    "AGENTS.md", "README.md", "SETUP.md", "CLAUDE.md", "GEMINI.md",
    ".github/copilot-instructions.md", ".github/pull_request_template.md",
]
# pull_request_target은 어느 워크플로에서도 쓰지 않는다. GitHub가 2026-12-02부터 공개 저장소에서 기본으로 막아서
# 실행이 시작도 못 하고 실패로 끝난다. 막히기 전에도 남이 보낸 PR의 코드가 저장소 비밀값을 볼 수 있는 길이었다.
BANNED_TRIGGERS = ("pull_request_target",)
# workflow_run은 main의 워크플로로 돌고 저장소 비밀값을 볼 수 있다. 아래 파일에서만 쓴다.
WORKFLOW_RUN_ALLOWED = {".github/workflows/conflict-alert.yml", ".github/workflows/review-gate.yml"}
# 비밀값이나 쓰기 권한을 쥐고 도는 파일과, 그 파일에 들어가면 안 되는 말. PR이나 브랜치의 코드를 받아 돌리면
# 그 코드가 비밀값과 권한을 쓴다. 그래서 그 코드를 가리키는 말을 담지 않고, 남이 만든 액션도 쓰지 않는다.
PR_CODE_WORDS = (
    "refs/pull/", "head.sha", "head_sha", "head_commit", "head.ref", "head_ref", "GITHUB_HEAD_REF",
    "merge_commit_sha", "head.repo",
)
GUARDED = {
    ".github/workflows/review-gate.yml": PR_CODE_WORDS + ("GITHUB_SHA", "github.sha"),
    ".github/workflows/conflict-alert.yml": PR_CODE_WORDS,
    # 이 파일은 pull_request로 돈다. 거기서 GITHUB_SHA는 PR을 합쳐 본 커밋이라 그것도 PR의 코드다.
    ".github/workflows/auto-merge.yml": PR_CODE_WORDS + ("GITHUB_SHA", "github.sha"),
}
RUBY_LOADER = (
    "require 'yaml'; require 'json'; "
    "puts JSON.generate(YAML.safe_load(STDIN.read, aliases: true))"
)


class YamlError(Exception):
    pass


def load_yaml(text):
    """YAML을 읽는다. `on`처럼 참/거짓으로 읽히는 키는 "true"/"false" 글자로 맞춘다."""
    if yaml is not None:
        try:
            return normalize(yaml.safe_load(text))
        except yaml.YAMLError as err:
            mark = getattr(err, "problem_mark", None)
            raise YamlError(f"{mark.line + 1}번째 줄 근처" if mark else "문법 오류") from err
    try:
        done = subprocess.run(
            ["ruby", "-e", RUBY_LOADER], input=text, capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as err:
        raise YamlError("YAML을 읽을 도구가 없다 (python3의 yaml 모듈이나 ruby가 필요하다)") from err
    if done.returncode != 0:
        raise YamlError("문법 오류")
    return normalize(json.loads(done.stdout))


def normalize(value):
    if isinstance(value, dict):
        return {("true" if k is True else "false" if k is False else k): normalize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [normalize(v) for v in value]
    return value


def is_text(value):
    return isinstance(value, str) and value.strip() != ""


def check_labels(report, name, data):
    if not isinstance(data, list):
        report.error(name, 0, "라벨 목록은 배열이어야 한다.")
        return set()
    seen = set()
    for index, label in enumerate(data, 1):
        if not isinstance(label, dict) or not is_text(label.get("name")):
            report.error(name, 0, f"{index}번째 라벨에 name이 없다.")
            continue
        key = label["name"].lower()
        if key in seen:
            report.error(name, 0, f"{index}번째 라벨의 이름이 앞의 라벨과 같다.")
        seen.add(key)
        if not re.fullmatch(r"[0-9a-fA-F]{6}", str(label.get("color", ""))):
            report.error(name, 0, f"{index}번째 라벨의 color는 # 없이 16진수 여섯 자리로 적는다.")
        if not isinstance(label.get("description", ""), str):
            report.error(name, 0, f"{index}번째 라벨의 description은 글자여야 한다.")
    return seen


def check_form(report, name, data, known_labels):
    if not isinstance(data, dict):
        report.error(name, 0, "이슈 양식의 맨 위는 키와 값의 묶음이어야 한다.")
        return
    for key in ("true", "false"):
        if key in data:
            report.error(name, 0, "맨 위 키가 참/거짓으로 읽힌다 (yes, no, on, off 등). 따옴표로 감싼다.")
    for key in ("name", "description"):
        if not is_text(data.get(key)):
            report.error(name, 0, f"맨 위에 {key}이(가) 없거나 비어 있다.")
    for label in data.get("labels") or []:
        if known_labels and str(label).lower() not in known_labels:
            report.error(name, 0, f"양식이 붙이려는 라벨 '{label}'이(가) .github/labels.json에 없다.")
    body = data.get("body")
    if not isinstance(body, list) or not body:
        report.error(name, 0, "body가 없거나 비어 있다.")
        return
    ids, labels, has_input = {}, {}, False
    for index, block in enumerate(body, 1):
        where = f"body {index}번째"
        if not isinstance(block, dict) or "type" not in block:
            report.error(name, 0, f"{where}: type이 없다.")
            continue
        kind = block["type"]
        attrs = block.get("attributes") if isinstance(block.get("attributes"), dict) else {}
        if kind not in FORM_TYPES:
            report.error(name, 0, f"{where}: type '{kind}'은(는) 쓸 수 없다. {sorted(FORM_TYPES)} 가운데 하나다.")
            continue
        if kind == "markdown":
            if not is_text(attrs.get("value")):
                report.error(name, 0, f"{where}: markdown에는 attributes.value가 있어야 한다.")
            continue
        has_input = True
        block_id = block.get("id")
        if block_id is not None:
            if not re.fullmatch(r"[A-Za-z0-9_-]+", str(block_id)):
                report.error(name, 0, f"{where}: id에는 영문, 숫자, -, _만 쓴다.")
            if block_id in ids:
                report.error(name, 0, f"{where}: id '{block_id}'이(가) {ids[block_id]}번째와 같다.")
            ids[block_id] = index
        label = attrs.get("label")
        if not is_text(label):
            report.error(name, 0, f"{where}: attributes.label이 없거나 글자가 아니다.")
        else:
            if "password" in label.lower():
                report.error(name, 0, f"{where}: label에 password라는 말은 쓸 수 없다.")
            labels.setdefault(label.strip(), []).append((index, block_id))
        if kind in ("dropdown", "checkboxes"):
            options = attrs.get("options")
            if not isinstance(options, list) or not options:
                report.error(name, 0, f"{where}: options가 없거나 비어 있다.")
                continue
            texts = []
            for option in options:
                if kind == "checkboxes":
                    option = option.get("label") if isinstance(option, dict) else None
                if not is_text(option):
                    report.error(name, 0, f"{where}: options의 값은 글자여야 한다. yes, true 같은 값은 따옴표로 감싼다.")
                    continue
                if kind == "dropdown" and option.strip().lower() == "none":
                    report.error(name, 0, f"{where}: dropdown의 options에 none은 넣을 수 없다.")
                texts.append(option.strip())
            if len(texts) != len(set(texts)):
                report.error(name, 0, f"{where}: options에 같은 값이 두 번 있다.")
    if not has_input:
        report.error(name, 0, "입력 칸이 하나도 없다. markdown 말고 다른 type이 하나는 있어야 한다.")
    for label, uses in labels.items():
        if len(uses) > 1 and not any(block_id for _, block_id in uses):
            report.error(name, 0, f"label '{label}'이(가) 여러 번 나온다. 다르게 적거나 id를 붙인다.")


def check_workflow(report, name, data, text=""):
    if not isinstance(data, dict):
        report.error(name, 0, "워크플로의 맨 위는 키와 값의 묶음이어야 한다.")
        return
    triggers = data.get("on", data.get("true"))
    if triggers is None:
        report.error(name, 0, "on이 없다.")
    names = [triggers] if isinstance(triggers, str) else list(triggers or [])
    for trigger in BANNED_TRIGGERS:
        if trigger in names:
            report.error(
                name, 0,
                f"{trigger}은 쓰지 않는다. GitHub가 공개 저장소에서 기본으로 막아서 실행이 시작도 못 하고 실패로 끝난다.",
            )
    if "workflow_run" in names and name not in WORKFLOW_RUN_ALLOWED:
        report.error(
            name, 0,
            "workflow_run은 정해 둔 파일에서만 쓴다. main의 워크플로로 돌면서 저장소 비밀값을 볼 수 있는 이벤트다.",
        )
    guarded = name in GUARDED
    for word in GUARDED.get(name, ()):
        if word in text:
            report.error(name, 0, f"비밀값이나 쓰기 권한을 쥐고 도는 파일에 PR의 코드를 가리키는 말 '{word}'이(가) 있다.")
    jobs = data.get("jobs")
    if not isinstance(jobs, dict) or not jobs:
        report.error(name, 0, "jobs가 없거나 비어 있다.")
        return
    for job_name, job in jobs.items():
        if not isinstance(job, dict):
            report.error(name, 0, f"jobs.{job_name}의 모양이 잘못됐다.")
            continue
        if "uses" not in job and ("runs-on" not in job or not isinstance(job.get("steps"), list)):
            report.error(name, 0, f"jobs.{job_name}에 runs-on이나 steps가 없다.")
        steps = job.get("steps") if isinstance(job.get("steps"), list) else []
        if guarded and ("uses" in job or any(isinstance(step, dict) and "uses" in step for step in steps)):
            report.error(name, 0, f"jobs.{job_name}: 비밀값이나 쓰기 권한을 쥐고 도는 파일에서는 액션(uses)을 쓰지 않는다.")


def workflow_run_targets(data):
    """워크플로가 workflow_run으로 따라 도는 워크플로의 이름들."""
    triggers = data.get("on", data.get("true")) if isinstance(data, dict) else None
    spec = triggers.get("workflow_run") if isinstance(triggers, dict) else None
    targets = spec.get("workflows") if isinstance(spec, dict) else None
    return [str(target) for target in targets] if isinstance(targets, list) else []


def check_workflow_links(report, workflows):
    """workflow_run은 이름으로 이어진다. 가리킨 이름의 워크플로가 없으면 조용히 돌지 않는다."""
    known = {str(data.get("name")) for data in workflows.values() if isinstance(data, dict) and data.get("name")}
    for name, data in workflows.items():
        triggers = data.get("on", data.get("true")) if isinstance(data, dict) else None
        if isinstance(triggers, dict) and "workflow_run" in triggers and not workflow_run_targets(data):
            report.error(name, 0, "workflow_run에 따라 돌 워크플로의 이름(workflows)이 없다.")
        for target in workflow_run_targets(data):
            if target not in known:
                report.error(name, 0, f"workflow_run이 가리키는 워크플로 '{target}'이(가) 없다. 그 파일의 name과 같아야 한다.")


def first_line(text):
    return next((line.strip() for line in (text or "").splitlines() if line.strip()), "")


def main():
    root = repo_root(sys.argv)
    report = Report()
    odd = []
    files = list_files(root, odd)
    parsed = {}
    texts = {}
    for name in odd:
        report.error("파일 이름", 0, f"이름에 줄바꿈이나 제어 문자가 든 파일이 있다: {name!r}")

    for name in files:
        lower = name.lower()
        if not lower.endswith((".json", ".yml", ".yaml")):
            continue
        text = read_text(os.path.join(root, name))
        if text is None:
            continue
        texts[name] = text
        if lower.endswith(".json"):
            try:
                parsed[name] = json.loads(text)
            except ValueError as err:
                report.error(name, getattr(err, "lineno", 0), "JSON으로 읽히지 않는다.")
        else:
            try:
                parsed[name] = load_yaml(text)
            except YamlError as err:
                report.error(name, 0, f"YAML로 읽히지 않는다: {err}")

    known_labels = set()
    if ".github/labels.json" in parsed:
        known_labels = check_labels(report, ".github/labels.json", parsed[".github/labels.json"])

    workflows = {}
    for name, data in parsed.items():
        lower = name.lower()
        if lower.startswith(".github/issue_template/") and not lower.endswith(".json"):
            if os.path.basename(lower) not in ("config.yml", "config.yaml"):
                check_form(report, name, data, known_labels)
        elif lower.startswith(".github/workflows/") and not lower.endswith(".json"):
            check_workflow(report, name, data, texts.get(name, ""))
            workflows[name] = data
    check_workflow_links(report, workflows)

    if RULES_FILE in parsed:
        for problem in validate_rules(parsed[RULES_FILE]):
            report.error(RULES_FILE, 0, problem)

    for name in REQUIRED_FILES:
        if name not in files:
            report.error(name, 0, "있어야 하는 파일이 없다.")
    if "CLAUDE.md" in files and first_line(read_text(os.path.join(root, "CLAUDE.md"))) != "@AGENTS.md":
        report.error("CLAUDE.md", 1, "첫 줄은 @AGENTS.md 여야 한다. 그래야 Claude Code가 공통 규칙을 읽는다.")
    if "GEMINI.md" in files and first_line(read_text(os.path.join(root, "GEMINI.md"))) != "@./AGENTS.md":
        report.error("GEMINI.md", 1, "첫 줄은 @./AGENTS.md 여야 한다. 그래야 Gemini CLI가 공통 규칙을 읽는다.")
    copilot = ".github/copilot-instructions.md"
    if copilot in files and "AGENTS.md" not in (read_text(os.path.join(root, copilot)) or ""):
        report.error(copilot, 0, "AGENTS.md를 가리키는 말이 없다.")

    report.finish("설정 파일과 양식")


if __name__ == "__main__":
    main()
