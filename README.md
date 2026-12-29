# MandatePay

AI 에이전트가 사람 대신 결제를 요청할 때 권한, 예산, 승인을 확인하고, 장애가 나도 청구와 원장이 어긋나지 않게 하는 결제 시스템을 만드는 팀 프로젝트다. 모의 결제사만 쓴다.

## 지금 단계

설계. 제품 코드는 아직 없다. 팀이 정하지 않은 것은 `AGENTS.md` 5절에 모아 뒀다.

## 처음 왔다면

1. `docs/connect-your-ai.md`를 따라 내 AI를 연결한다.
2. `AGENTS.md`를 읽는다. AI와 사람이 같이 따르는 규칙이다.
3. 일은 이슈로 시작한다. "작업" 양식에 목표, 제외 범위, 합격 기준을 적는다.
4. 팀이 정해야 하는 것을 만나면 "결정 요청" 양식으로 이슈를 연다.

## 폴더

| 위치 | 내용 |
|---|---|
| `AGENTS.md` | 모든 AI가 읽는 공통 규칙 |
| `CLAUDE.md`, `GEMINI.md`, `.github/copilot-instructions.md` | 도구별 연결 파일. 내용은 `AGENTS.md`에 있다 |
| `docs/payment-flow.md` | 결제 상태표와 결정 이유 |
| `docs/decisions/` | 결정 기록 |
| `docs/connect-your-ai.md` | 내 AI 연결하기 |
| `docs/owner-setup.md` | 저장소 주인이 한 번 하는 일 |
| `docs/team-tools.md` | GitHub, Notion, Discord를 쓰는 법 |
| `.github/` | 이슈와 PR 양식, 라벨 목록 |
| `scripts/admin/` | 라벨과 main 규칙을 거는 스크립트 |

## 공개 저장소

이슈, PR, 리뷰 대화까지 누구나 본다. 이름, 이메일, 키, 웹훅 주소, 실제 결제 정보는 올리지 않는다.
