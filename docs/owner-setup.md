# 저장소 주인이 한 번 하는 일

개인 계정 아래의 공개 저장소를 기준으로 적었다. 위에서부터 순서대로 한다. 팀이 정할 값은 비워 뒀다.

GitHub 쪽 내용은 2026-12-29에 GitHub 문서에서, 7절의 Notion 쪽 순서는 같은 날 Notion 개발자 문서에서 확인했다. 확인하지 못한 것은 그렇게 적었다.

## 0. 올리기 전에 볼 것

공개 저장소는 파일, 커밋 기록, 이슈, PR, 리뷰 대화를 누구나 본다. 한 번 올라간 커밋은 지워도 기록에 남을 수 있다.

- [ ] 이름, 이메일, 전화번호가 파일에 없다
- [ ] 키, 토큰, 웹훅 주소, 비밀번호가 없다
- [ ] 실제 결제 정보가 없다
- [ ] 비공개 문서로 가는 링크가 없다
- [ ] 커밋에 남는 이메일을 확인했다 (`git config user.email`)

## 1. 뼈대를 main에 올린다

main 규칙을 걸기 전에 올린다. 규칙을 건 뒤에는 PR로만 main을 바꾼다.

## 2. 팀원을 초대한다

저장소 Settings → Collaborators → Add people. 초대는 주인만 보낼 수 있다.

## 3. 라벨을 만든다

```bash
bash scripts/admin/setup-labels.sh <주인 아이디>/<저장소 이름>
```

`.github/labels.json`의 라벨을 만들고, 이미 있으면 색과 설명을 맞춘다. 지우는 일은 하지 않는다. GitHub CLI(`gh`)에 주인 계정으로 로그인돼 있어야 하고 `jq`가 있어야 한다.

"결정 요청" 이슈 양식은 `needs-human-decision` 라벨을 붙인다. 라벨이 없으면 붙지 않으니 양식을 쓰기 전에 이 단계를 끝낸다.

## 4. main 규칙을 건다

Rulesets는 공개 저장소면 무료 요금제에서도 쓸 수 있다. 저장소 관리자 권한이 있어야 만든다.

스크립트가 늘 넣는 것:

- main은 PR로만 바꾼다
- main에 강제 push를 막는다
- main 삭제를 막는다
- 규칙에서 빠지는 사람(bypass)은 넣지 않는다

팀이 정해서 넣는 값. 기본값이 없어서 빠뜨리면 스크립트가 멈춘다.

| 값 | 뜻 | 고를 수 있는 것 | 팀이 정한 값 |
|---|---|---|---|
| `REQUIRED_APPROVALS` | 병합에 필요한 승인 수. 저장소에 쓰기 권한이 있는 계정의 승인만 센다 | 0~10 | ______ |
| `DISMISS_STALE` | 새 커밋이 올라오면 앞선 승인을 무효로 한다 | true / false | ______ |
| `LAST_PUSH_APPROVAL` | 마지막으로 push한 사람 말고 다른 사람이 승인해야 한다 | true / false | ______ |
| `RESOLVE_THREADS` | 리뷰 대화가 모두 해결돼야 병합된다 | true / false | ______ |
| `MERGE_METHODS` | 허용할 병합 방식 | merge, squash, rebase 중 하나 이상 | ______ |
| `STATUS_CHECKS` | 꼭 통과해야 하는 자동 검사 이름 | 자동 검사가 생기면 그 이름. 지금은 비워 둔다 | ______ |
| `STRICT_CHECKS` | 자동 검사를 최신 main에 맞춘 상태에서 통과해야 한다 (`STATUS_CHECKS`를 넣을 때만) | true / false | ______ |

```bash
REQUIRED_APPROVALS=__ DISMISS_STALE=__ LAST_PUSH_APPROVAL=__ RESOLVE_THREADS=__ MERGE_METHODS=__ \
  bash scripts/admin/setup-main-rule.sh <주인 아이디>/<저장소 이름>
```

AI 리뷰 방식 후보와 승인 수의 관계. 세 사람이 각자 자기 계정으로 AI를 붙였을 때다.

| AGENTS.md 5절의 후보 | 승인 수로 옮기면 |
|---|---|
| 가. 두 AI가 모두 승인해야 통과 | 2 |
| 나. 반려 없이 한 건 이상 승인하면 통과 | 1 |
| 다. 두 AI가 모두 승인할 때만 자동 통과, 나머지는 사람 판단 | 2. 예외를 사람이 푸는 절차는 GitHub 설정 밖에서 정한다 |

알아 둘 점:

- AI가 주인의 계정으로 리뷰를 올리면 GitHub는 그 사람의 리뷰로 센다.
- 반려(Request changes)가 병합을 막는 범위는 관리자 권한이 있는 리뷰어의 경우만 문서에서 확인했다. 초대받은 팀원의 반려도 막는지는 첫 PR에서 직접 본다.
- 클라우드 AI가 앱 계정으로 올린 승인이 승인 수에 들어가는지는 확인하지 못했다. 첫 PR에서 직접 본다.
- GitHub 문서의 개인 저장소 권한 표에는 주인이 보호된 브랜치에서 승인 없이 병합할 수 있다고 적혀 있다. 이 스크립트가 만드는 ruleset에서도 그런지는 확인하지 못했다. 첫 PR에서 직접 본다.
- 자동 병합을 쓰기로 하면 저장소 설정에서 auto-merge 허용을 켠다. 이 설정은 주인만 바꾼다.
- 규칙을 바꿀 때는 저장소 Settings → Rules → Rulesets에서 고치거나, 지우고 스크립트를 다시 돌린다.

## 5. Discord 알림을 연결한다

웹훅 주소는 비밀이다. 이 주소를 아는 사람은 누구나 그 채널에 글을 올릴 수 있다. Discord에서 복사해 GitHub 설정 칸에 바로 붙여 넣고, 채팅, 이슈, 파일, AI에게는 붙여 넣지 않는다.

1. Discord: 서버 설정 → 연동(Integrations) → 웹후크 만들기 → 알림을 받을 채널을 고른다 → 웹후크 URL 복사
2. GitHub: 저장소 Settings → Webhooks → Add webhook
3. Payload URL 칸에 붙여 넣고 맨 끝에 `/github`를 덧붙인다
4. Content type을 `application/json`으로 고른다
5. 받을 이벤트를 고르고 Add webhook을 누른다

웹훅은 주인만 관리한다. Discord가 받아 주는 GitHub 이벤트는 다음과 같다: commit_comment, create, delete, fork, issue_comment, issues, member, public, pull_request, pull_request_review, pull_request_review_comment, push, release, watch, check_run, check_suite, discussion, discussion_comment.

| 팀이 정할 것 | 팀 작성란 |
|---|---|
| Discord로 받을 이벤트 | ______ |
| 알림 채널을 하나로 둘지 나눌지 (나누면 채널마다 웹후크를 하나씩 만들고 GitHub에도 하나씩 추가한다) | ______ |

## 6. 클라우드 AI의 GitHub 앱을 깐다 (쓰는 팀원이 있을 때)

팀원이 요청하면 그 AI의 GitHub 앱을 내 계정에 깔고 이 저장소만 고른다. 어떤 경우에 필요한지는 `docs/connect-your-ai.md` 4절에 있다.

## 7. Notion 작업일지 자동 기록을 켠다

`.github/workflows/notion-worklog.yml`은 이슈와 PR이 새로 열릴 때 Notion 작업일지에 한 줄을 추가한다. 아래 비밀값 두 개를 등록하기 전에는 아무것도 하지 않고 끝난다. 공개 저장소에서는 GitHub의 기본 실행기를 무료로 쓴다.

Notion 토큰은 비밀이다. 이 토큰을 가진 사람은 연결해 둔 페이지를 읽고 글을 넣을 수 있다. Notion에서 복사해 GitHub 비밀값 칸에 바로 붙여 넣고, 채팅, 이슈, 파일, AI에게는 붙여 넣지 않는다.

메뉴 이름은 영어 화면 기준이다.

1. Notion 개발자 포털의 Developer connections 탭에서 New connection을 누른다. 이름을 적고 Authentication method에서 API token을 고른 뒤 Create connection을 누른다. 워크스페이스 소유자만 만들 수 있다.
2. 그 연결의 Configuration 탭에서 읽기(Read content)와 추가(Insert content) 권한이 켜져 있는지 본다. 이 워크플로는 두 권한만 쓴다.
3. Notion에서 팀 공간 맨 위 페이지를 열고 오른쪽 위 ••• → Connections → + Add connection에서 방금 만든 연결을 고른다. 이 페이지 하나에만 연결한다.
4. Configuration 탭에서 API token을 복사한다.
5. GitHub 저장소 Settings → Secrets and variables → Actions → Secrets 탭 → New repository secret으로 두 개를 만든다.
   - `NOTION_TOKEN`: 복사한 API token
   - `NOTION_DATABASE_ID`: 작업일지 데이터베이스의 ID. 작업일지를 전체 페이지로 열었을 때 주소에서 `?` 앞에 나오는 32자리 영문과 숫자다.
6. 저장소 Actions 탭 → Notion 작업일지 → Run workflow를 누른다. 작업일지에 "연결 확인" 줄이 생기면 연결이 끝났다. 그 줄은 지워도 된다.

줄이 생기는 조건:

| 열린 것 | 조건 | 종류 칸 |
|---|---|---|
| 이슈 | 저장소 주인이나 초대받은 팀원이 열었을 때 | 이슈 |
| PR | 이 저장소 안의 브랜치에서 열었을 때 | 변경 |

- 제목, 날짜(한국 시간 기준), 종류, GitHub 링크를 채우고 줄에 컴퓨터 아이콘을 단다. 담당, 작성 AI, 포트폴리오 후보는 비워 둔다.
- 이슈나 PR의 본문을 줄 안에 옮긴다. 줄을 열면 나오는 페이지에 들어간다. 열릴 때의 본문이고, 나중에 GitHub에서 고쳐도 따라가지 않는다.
- 본문의 HTML 주석은 뺀다. 20,000자가 넘으면 거기서 자르고 끝에 잘렸다고 적는다. 본문이 비어 있으면 줄만 생긴다.
- Notion이 본문을 받아 주지 않으면 제목과 링크만 적고 실행 기록에 경고를 남긴다.
- 아이콘은 워크플로 파일 `env`의 `ROW_ICON`에서 바꾼다. 비우면 아이콘 없이 적는다.
- 열릴 때 한 번 적는다. 닫히거나 병합돼도 그 줄을 고치지 않는다.
- 포크에서 연 PR은 적히지 않는다. GitHub는 포크에서 시작된 실행에 비밀값을 넘기지 않는다.
- 같은 실행을 다시 돌리면 같은 줄이 하나 더 생긴다.
- Notion에서 칸 이름이나 종류 값을 바꾸면 워크플로 파일 위쪽의 `env`도 같이 바꾼다. 서로 다르면 실행이 실패로 끝난다.

알아 둘 점:

- GitHub 문서에 따르면 저장소에 쓰기 권한이 있는 사람은 저장소 비밀값을 읽을 수 있다. 그래서 연결은 팀 공간 페이지 하나에만 걸고, 권한도 읽기와 추가만 켠다.
- 이 방식을 쓴 이유: Notion 도움말에는 Notion의 GitHub 연동 데이터베이스가 Business 요금제부터라고 적혀 있다. 남이 만든 액션을 쓰면 토큰이 그 코드로 넘어가서 넣지 않았다. 워크플로는 `curl`과 `jq`만 쓴다.
- 확인한 범위: 워크플로 문법 검사(actionlint)를 통과했고, 가짜 이벤트와 가짜 Notion 응답으로 두 단계를 돌려 봤다. 2026-12-29에 6번대로 손으로 실행해 본문과 아이콘이 든 줄이 생기는 것을 봤다. 같은 날 실제 이슈 한 건과 PR 한 건으로도 줄이 생겼는데, 둘 다 본문과 아이콘을 넣기 전 버전이 돌았다.
- 아직 보지 못한 것: 실제 이슈나 PR의 본문이 자동으로 옮겨지는 것. 표, 그림, 접는 글이 Notion에서 어떻게 보이는지.
- 초대받은 팀원이 연 이슈가 실제로 적히는지는 팀원의 첫 이슈에서 본다. 적히지 않으면 Actions 실행 기록의 안내 문구에 GitHub가 준 값이 나온다.
- AI가 앱 계정으로 연 이슈는 적히지 않을 수 있다. 확인하지 못했다.
- 끄려면 비밀값 두 개를 지운다. 그러면 아무것도 하지 않고 끝난다.

## 8. 넣지 않은 것

- 자동 검사(CI): 언어와 프레임워크가 정해진 뒤에 만든다.
