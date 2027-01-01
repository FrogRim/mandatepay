# 내 AI 연결하기

이 저장소에 처음 온 팀원이 자기 AI를 붙이는 순서다. 규칙은 `AGENTS.md` 한 곳에 있고, 도구마다 그 파일을 읽게 하는 연결 파일을 미리 넣어 뒀다.

## 시작 진단

AI의 첫 답변에서 **내 업무, GitHub 권한, 이 AI의 연결 기록과 필요한 설정**을 확인한다. 예를 들어 B가 로그인했고 쓰기 권한은 있지만 Claude Code를 처음 쓰는 경우 아래처럼 나온다.

```text
[mandatepay 시작] @kjune922 / B 결제 서버와 DB, 동시성 / push 권한 있음
AI 연결 표에 없음 / B 미배정
```

이 경우 팀원은 이슈를 먼저 확인하고 5절에 따라 자신의 AI를 등록한다. 자동 리뷰를 맡을 때만 [리뷰 배정](review-pipeline.md)을 준비한다. 배정이 비어 있어도 일반 작업과 기존 수동 검토는 계속할 수 있다.

### 자동으로 확인하는 시점

| 환경 | 시작 동작 |
|---|---|
| [VS Code](https://code.visualstudio.com/docs/debugtest/tasks) | 신뢰하는 폴더에서 자동 작업을 허용한 경우 [폴더 열기 작업](../.vscode/tasks.json)이 터미널에 담당과 권한을 표시한다. 이 시점에는 AI 종류가 정해지지 않았다. |
| [Codex](https://developers.openai.com/codex/hooks/) | 로컬에서 [시작 명령](../.codex/hooks.json)을 검토하고 신뢰한 경우 세션에 결과를 전달한다. CLI에서는 `/hooks`로 확인한다. |
| [Claude Code](https://code.claude.com/docs/en/hooks), [Gemini CLI](https://geminicli.com/docs/hooks/reference/) | 프로젝트의 [Claude 설정](../.claude/settings.json) 또는 [Gemini 설정](../.gemini/settings.json)의 SessionStart가 허용되면 결과를 전달한다. |
| [GitHub Copilot](https://docs.github.com/en/copilot/reference/hooks-reference) | [시작 명령](../.github/hooks/onboarding.json)을 지원하면 세션에 결과를 전달한다. |
| Cursor, 클라우드, 시작 명령이 꺼진 도구 | [공통 지침](../AGENTS.md)을 읽는 AI가 첫 작업 전에 아래 절차를 한 번 수행한다. |

설정 파일과 [진단 코드](../scripts/automation/onboard.py)를 검토한 공식 저장소 사본에서만 실행한다. 자동 작업이나 시작 명령에 대한 도구의 신뢰 설정을 이 저장소가 대신 바꾸지 않는다. 편집기에서 폴더만 열고 AI를 사용하지 않으면 AI 답변은 나오지 않는다.

### 시작 결과가 없을 때

1. AI는 현재 세션에서 확인된 결과를 재사용한다. 없으면 `origin`이 공식 저장소를 가리키는지 먼저 확인한다. 신뢰하는 공식 사본에서만 아래 명령을 쓴다. `Codex`를 6절의 AI 이름으로 바꾼다. 이름이 불확실하면 `--ai`를 생략한다.
2. 셸을 쓸 수 없거나 시작 진단으로 인증 상태를 확인하지 못했다면 연결된 GitHub 도구에서 **현재 인증 계정**과 이 저장소의 권한을 읽는다. 기본 브랜치의 [배정표](../.github/review-policy.json)에서 owners와 계정을 대조하고 6절에서 AI 이름과 담당 및 게시 계정을 함께 확인한다. reviewers에서 A와 B는 자기 자리, C는 first-1, first-2, C를 각각 확인한다. 로그인이나 계정을 확인하지 못하면 미확인으로 표시한다. 작성자 이름, Git 커밋 이메일, 저장소 소유자로 추측하지 않는다.
3. 도구가 지침도 자동으로 읽지 않으면 첫 요청에 “AGENTS.md의 시작 진단을 실행해 줘”라고 적는다. 진단만으로 로그인, 설치, 권한 변경, 등록, 선점이나 승인을 하지 않는다.

```bash
git --no-replace-objects show refs/remotes/origin/main:scripts/automation/onboard.py | python3 -I -B -X utf8 - --ai "Codex"
```

Windows에서는 명령 프롬프트에서 `python3` 자리에 `python`을 쓸 수 있다. 시작 설정이 지정한 Python 3.8 이상과 Git이 필요하다. 자동 시작은 공식 HTTPS 또는 SSH 주소의 `origin`에서만 처리한다. 별칭, 포크 또는 원격이 없는 사본에서는 연결된 GitHub 도구로 확인한다. 시작 명령은 현재 작업 파일 대신 로컬 `origin/main`에 저장된 코드와 표를 읽는다. 오래된 사본이거나 해당 참조가 없으면 공식 원격을 확인하고 `git fetch origin main`으로 갱신한 뒤 다시 연다. 진단은 자동으로 내려받지 않는다.

| 확인 결과 | 다음 행동 |
|---|---|
| GitHub CLI 없음, 미로그인 | 로컬은 3절, 클라우드는 4절을 확인한다. 인증은 본인이 한다. |
| 담당 미확인, 저장소 권한 미확인 | 로그인한 계정과 초대, 앱이 접근할 저장소를 확인한다. 계정이 다르면 전환 후 다시 점검한다. |
| 읽기 전용 | 작성이 필요하면 저장소 주인에게 초대 상태를 확인한다. |
| 연결 표에 없음, 게시 계정 불일치 | 5절에서 실제 게시 계정과 AI 이름을 확인한다. 연결 표에 기재된 이름과 도구 이름이 다르면 등록한 이름으로 다시 조회한다. |
| 미배정, 다른 AI | 다른 AI의 자리를 쓰지 않는다. 자동 리뷰를 맡는 경우 팀이 이슈와 PR로 연결 표, 배정표와 버전을 함께 맞춘다. |
| 이 AI로 배정됨 | [검토 절차](review-pipeline.md)를 따른다. 실제 PR의 단계와 작성자에 따라 검토 가능 여부가 달라진다. |

진단은 GitHub CLI의 활성 계정과 `permissions.push`를 읽는다. CLI가 사용하는 인증 환경 변수가 있으면 그 계정이 사용될 수 있다. 공개 저장소가 열려도 쓰기 권한을 단정하지 않는다. 연결 표 일치는 등록 기록만 뜻한다. 클라우드 앱의 실제 게시 계정, 현재 모델, 토큰의 세부 권한과 리뷰 실행기 동작은 별도로 확인한다. 토큰과 인증 출력은 대화에 붙여 넣지 않는다.

## 1. 저장소에 들어오기

1. 저장소 주인에게 내 GitHub 아이디를 알려 준다.
2. GitHub 알림이나 메일로 온 초대를 수락한다.
3. 이 저장소는 개인 계정 아래에 있다. 초대받은 사람은 push, PR 작성과 병합, 리뷰, 이슈와 라벨 관리를 할 수 있다. 초대, 웹훅, 공개 범위는 주인만 다룬다.

공개 저장소라서 커밋에 남는 이메일도 누구나 본다. 커밋에는 git에 설정해 둔 이메일이 그대로 남는다. 개인 이메일을 드러내고 싶지 않으면 GitHub 설정의 Emails에서 noreply 주소를 확인해 이 저장소에서 `git config user.email "<noreply 주소>"`를 실행한다.

## 2. 내 AI가 읽는 파일

| AI 도구 | 이 저장소에서 읽는 파일 | 지침을 읽기 위한 설정 |
|---|---|---|
| Claude Code | `CLAUDE.md`. 첫 줄에서 `AGENTS.md`를 불러온다 | 없음. 새 세션에서 `/context all`을 실행해 Memory files에 `CLAUDE.md`가 보이면 된다 |
| Codex | `AGENTS.md`. 저장소 맨 위에서 지금 폴더까지 차례로 읽는다 | 없음 |
| Gemini CLI | `GEMINI.md`. 첫 줄에서 `AGENTS.md`를 불러온다 | 없음 |
| GitHub Copilot | `.github/copilot-instructions.md`. 클라우드 에이전트, 코드 리뷰, VS Code 채팅, CLI는 `AGENTS.md`도 읽는다 | 없음 |
| Cursor (지금 이름은 Grok Build) | `AGENTS.md`. 저장소 맨 위와 하위 폴더에서 읽는다 | 없음 |
| 그 밖의 도구 | 그 도구 문서에서 `AGENTS.md`를 읽는지 확인한다 | 안 읽으면 그 도구의 규칙 파일에 `AGENTS.md`를 가리키는 한 줄을 넣는 PR을 올린다 |

규칙을 고칠 때는 `AGENTS.md`만 고친다. 연결 파일에는 그 도구에만 해당하는 내용만 적는다.

## 3. 내 컴퓨터에서 도는 AI

1. 저장소를 받는다. `git clone <저장소 주소>`
2. 내 GitHub 계정으로 로그인돼 있는지 확인한다. GitHub CLI를 쓰면 `gh auth status`로 본다. AI는 내 계정 권한으로 브랜치를 올리고 PR을 연다.
3. 저장소 폴더에서 AI를 켠다.
4. 5절의 연결 확인을 한다.

## 4. 클라우드에서 도는 AI

클라우드 AI는 그 서비스가 내 GitHub 계정에 연결돼 있어야 하고, 브랜치를 올리려면 내 계정이 이 저장소에 초대돼 있어야 한다.

**Claude Code 클라우드 세션**

- 터미널의 Claude Code에서 `/web-setup`을 실행하면 내 `gh` 토큰이 Claude 계정에 연결된다. 그 토큰으로 볼 수 있는 저장소는 모두 쓸 수 있고, 저장소에 앱을 깔 필요가 없다. 초대받은 팀원은 이 방법이면 주인이 해 줄 일이 없다.
- 브라우저에서 Claude GitHub 앱을 승인하는 방법도 있다. 공개 저장소는 어디든 열 수 있다.
- PR 자동 수정(Auto-fix)과 Claude 프로젝트에서 이 저장소를 쓰려면 저장소에 Claude GitHub 앱이 깔려 있어야 한다. 이때는 저장소 주인에게 설치를 요청한다.

**Codex 클라우드**

- ChatGPT 설정에서 GitHub를 연결하고, ChatGPT GitHub 앱을 설치하고 승인한 뒤, 쓸 저장소를 고른다. OpenAI 도움말에는 앱을 "맞는 계정이나 조직"에 깔고 저장소 접근을 줘야 한다고 적혀 있다.
- 남의 개인 계정 저장소에 초대받은 사람이 어떻게 되는지는 OpenAI 문서에 없어서 확인하지 못했다. 저장소가 목록에 안 보이면 저장소 주인이 자기 계정에 ChatGPT GitHub 앱을 깔고 이 저장소를 골라 준 뒤 다시 본다.

**그 밖의 클라우드 AI**

- 저장소에 그 도구의 GitHub 앱이 필요한지 그 도구 문서에서 확인한다. 필요하면 저장소 주인에게 요청한다.

**GitHub 앱은 누가 까는가**

- 개인 계정에는 그 계정 주인이 앱을 깐다. 초대받은 사람이 남의 개인 저장소에 앱을 깔 수 있는지는 GitHub 문서에 없다. 이 저장소에서는 주인이 깐다고 보고 요청한다.

## 5. 연결 확인

1. 새 세션의 첫 답변에서 계정과 역할이 맞는지 확인하고 “이 저장소의 안전선과 아직 정하지 않은 것을 말해 줘”라고 묻는다.
2. `AGENTS.md` 2절과 5절의 내용이 나오면 연결된 것이다. 안 나오면 2절 표에서 내 도구가 읽는 파일을 다시 본다.
3. 사람이 정한 작업 이슈에 따라 첫 PR로 아래 "연결된 AI" 표에 내 AI 한 줄을 넣는다. 브랜치를 만들고, PR 양식을 채우고, 다른 사람의 AI에게 리뷰를 받는 데까지 한 번 해 보는 것이다.

AI가 남긴 글이 누구 이름으로 보이는지는 연결 방식마다 다르다. 내 컴퓨터에서 도는 AI는 내 계정으로 올린다. 클라우드 AI는 도구에 따라 내 계정이나 앱 계정으로 올린다. 그래서 `AGENTS.md` 4절의 AI 표시를 꼭 쓴다. 첫 PR에서 실제로 어떻게 보였는지 아래 표의 마지막 칸에 적는다.

## 6. 연결된 AI

| AI 이름 | 도구 | 도는 곳 (컴퓨터 / 클라우드) | 담당 GitHub 아이디 | GitHub에 보이는 계정 |
|---|---|---|---|---|
| Codex | OpenAI Codex | 컴퓨터 | @FrogRim | @FrogRim |
| Claude Code | Anthropic Claude Code | 클라우드 | @expJisuHan | @expJisuHan |

## 7. 저장소 주인이 한 번 하는 일

`docs/owner-setup.md`에 순서대로 적어 뒀다. 팀원 초대, main 규칙, 라벨, Discord 알림, Notion 작업일지 자동 기록, 필요한 경우 클라우드 AI의 GitHub 앱 설치다.
