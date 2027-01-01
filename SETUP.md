# 시작하기

이 저장소에 처음 온 팀원과 AI가 볼 순서를 모았다. 프로젝트 설명은 `README.md`에 있다.

## 처음 왔다면

1. AI의 첫 답변에서 내 역할, 연결 상태와 다음 설정을 확인한다. 안내가 없으면 [시작 진단](docs/connect-your-ai.md#시작-진단)을 따른다.
2. `AGENTS.md`를 읽는다. AI와 사람이 같이 따르는 규칙이 들어 있다.
3. 일은 이슈로 시작한다. "작업" 양식에 목표, 제외 범위, 합격 기준, 바꿀 파일 범위, 남길 증거를 적는다.
4. PR을 올리기 전에 `bash scripts/ci/run-all.sh`로 기본 검사를 돌린다. 같은 검사가 PR마다 GitHub에서도 돈다.
5. 팀이 정해야 하는 것을 만나면 "결정 요청" 양식으로 이슈를 연다.

팀이 아직 정하지 않은 것은 `AGENTS.md` 5절에 모아 뒀다.

## 폴더

| 위치 | 내용 |
|---|---|
| `README.md` | 프로젝트 설명, 성과와 ROI |
| `SETUP.md` | 이 문서. 처음 온 사람이 볼 순서와 폴더 안내 |
| `AGENTS.md` | 모든 AI가 읽는 공통 규칙 |
| `CLAUDE.md`, `GEMINI.md`, `.github/copilot-instructions.md` | 도구별 연결 파일. 내용은 `AGENTS.md`에 있다 |
| `docs/payment-flow.md` | 결제 상태표와 결정 이유 |
| `docs/decisions/` | 결정 기록 |
| `docs/connect-your-ai.md` | 내 AI 연결하기 |
| `docs/owner-setup.md` | 저장소 주인이 한 번 하는 일 |
| `docs/team-tools.md` | GitHub, Notion, Discord를 쓰는 법 |
| `docs/automation.md` | 충돌 알림, 겹침 검사, 자동 병합. 켜는 순서와 한계 |
| `docs/assets/` | 로고 이미지 |
| `.github/` | 이슈와 PR 양식, 라벨 목록, 겹침 검사의 규칙 파일, 워크플로 (기본 검사, Notion 작업일지, 충돌 알림과 브랜치 push 신호, 겹침 검사, 자동 병합) |
| `scripts/admin/` | 라벨과 main 규칙을 거는 스크립트 |
| `scripts/ci/` | 기본 검사. 비밀값 모양, 문서 링크, 설정 파일과 양식, 셸 스크립트를 본다. 겹침 검사도 여기 있다 |
| `scripts/automation/` | 시작 진단, 독립 리뷰 집계, 충돌 알림과 자동 병합 확인 |

## 공개 저장소

이슈, PR, 리뷰 대화까지 누구나 본다. 이름, 이메일, 키, 웹훅 주소, 실제 결제 정보는 올리지 않는다.
