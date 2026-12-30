# 결제 서버(B 파트) API 규격과 DB 설계 초안

> 제안이다. 팀이 정한 내용이 아니다. 구현 기준은 `docs/payment-flow.md`와 `docs/decisions`에 옮겨 적은 것만이다.

작업자 A는 에이전트 쪽(권한 맡기기, 결제 요청), B는 결제 서버와 DB, C는 대조와 장애 재현을 맡는다고 가정했다. 역할 분담은 아직 미정이다(`AGENTS.md` 5절).

B는 결제 요청 하나를 받아 권한 확인, 예산 선점, 청구, 원장 기록까지 처리한다. 결제사의 답이 없으면 예산을 풀지 않고 결과를 확인하는 것이 이 설계의 핵심이다.

## 팀이 정할 것

| 번호 | 정할 것 | 제안 | 다른 후보와 버린 이유 | 함께 정할 사람 |
| --- | --- | --- | --- | --- |
| 1 | 청구했는데 답이 없을 때 | `UNKNOWN`으로 두고 예산을 잡아 둔 채 결제사에 조회한다 | 바로 실패 처리하고 예산을 푼다: 이미 청구됐다면 예산을 넘겨 쓴다 | C, 모의 결제사 담당 |
| 2 | 같은 요청을 알아보는 기준 | 에이전트가 만든 멱등키로 판단하고, 같은 주문의 이중 결제도 막는다 | 금액과 가게가 같으면 중복으로 본다: 정상적인 재구매까지 막힌다 | A |
| 3 | 동시에 예산을 쓸 때 초과 방지 | 예산 행을 먼저 잠그고(`FOR UPDATE`) 확인과 차감을 한 트랜잭션에서 한다 | 버전 번호로 충돌을 찾는다: 같은 예산에 요청이 몰리면 재시도가 늘어난다 | B가 제안, 팀 확인 |
| 4 | 권한 규칙을 두는 곳 | A가 API로 등록하고 B의 DB에 저장한다 | 결제마다 A에게 묻는다: A가 멈추면 결제도 멈춘다 | A |
| 5 | 원장 형식 | 확정된 지출만 한 줄씩 쌓는다 | 차변과 대변을 나누는 복식부기: 환불과 정산이 생기면 유리하지만 첫 버전에는 크다 | C |
| 6 | 모의 결제사 담당과 API | 아래 "모의 결제사에 필요한 것"을 요구 사항으로 삼는다 | B가 직접 만든다: 빠르지만 같은 오해가 양쪽에 들어갈 수 있다 | FrogRim, C |
| 7 | B의 기술 | Java, Spring Boot, MySQL 8.4 | 저장소에 적힌 후보는 Kotlin + Spring Boot, TypeScript + NestJS다 | FrogRim |

## 맡은 범위와 연결 지점

B는 권한 확인, 예산 선점, 청구, 원장 기록을 맡는다. 다른 파트의 DB를 직접 읽지 않고 API로만 주고받는다.

| 상대 | B가 받는 것 | B가 주는 것 |
| --- | --- | --- |
| A (에이전트) | 예산과 권한 규칙 등록, 결제 요청 | 결제 상태와 거절 이유 |
| 모의 결제사 | 청구 결과, 조회 결과 | 청구 요청, 조회 요청 |
| C (대조, 장애 재현) | 끊을 지점 지정 | 원장 목록, 아직 확인 중인 결제 목록 |

첫 버전은 원화만 다루고 금액은 원 단위 정수로 적는다. 환불, 부분 취소, 예산 증액, 토스페이먼츠 연동은 넣지 않는다. 저장소 규칙이 모의 결제사만 허용하므로 결제사 호출은 `PaymentProvider` 인터페이스 뒤에 둔다.

## 결제 상태

상태는 여섯 가지다. `SUCCEEDED`, `FAILED`, `REJECTED`가 최종 상태이고, 최종 상태는 다시 바뀌지 않는다.

```mermaid
flowchart TD
  REQ["결제 요청<br/>권한과 예산을 확인"] -->|확인 실패| REJECTED["REJECTED<br/>예산 변화 없음"]
  REQ -->|통과| RESERVED["RESERVED<br/>예산을 잡아 둠"]
  RESERVED -->|청구 직전에 저장| CHARGING["CHARGING<br/>청구를 보내는 중"]
  CHARGING -->|승인| SUCCEEDED["SUCCEEDED<br/>지출 확정, 원장 기록"]
  CHARGING -->|거절| FAILED["FAILED<br/>잡아 둔 예산 반환"]
  CHARGING -->|답 없음| UNKNOWN["UNKNOWN<br/>예산을 잡은 채 조회"]
  UNKNOWN -->|조회 결과 승인| SUCCEEDED
  UNKNOWN -->|조회 결과 거절| FAILED
```

아래 금액은 한도 10,000원인 예산에서 7,000원을 결제하는 예다.

| 상태 | 뜻 | 가용 / 선점 / 지출 | 원장 | A에게 보이는 뜻 |
| --- | --- | --- | --- | --- |
| `REJECTED` | 권한이나 예산 확인에서 막혔다 | 10,000 / 0 / 0 | 없음 | 거절됨 |
| `RESERVED` | 예산을 잡았고 청구는 보내지 않았다 | 3,000 / 7,000 / 0 | 없음 | 처리 중 |
| `CHARGING` | 청구를 보냈거나 보내기 직전이다 | 3,000 / 7,000 / 0 | 없음 | 처리 중 |
| `UNKNOWN` | 청구 결과를 모른다 | 3,000 / 7,000 / 0 | 없음 | 결과 확인 중 |
| `SUCCEEDED` | 결제사가 승인했다 | 3,000 / 0 / 7,000 | 1줄 | 결제 완료 |
| `FAILED` | 결제사가 거절했다 | 10,000 / 0 / 0 | 없음 | 결제 실패 |

### 처리 순서

결제사를 부르는 동안에는 DB 트랜잭션을 열어 두지 않는다. 느린 응답 하나가 예산 행을 계속 잠그면 다른 결제가 모두 기다리기 때문이다.

1. **트랜잭션 1:** 요청 형식·인증과 권한 소유자를 확인하고, 기존 멱등키를 먼저 확인한다. 유효한 권한의 새 키 요청은 권한 행, 예산 행 순서로 잠근 뒤 같은 주문의 중복을 선점 가능 여부보다 먼저 판정한다. 주문이 중복되면 409로 끝내고, 새 주문이면 예산이 충분할 때만 선점하여 `RESERVED`로 커밋한다. 이때 `next_check_at`은 지금부터 30초 뒤로 넣는다. 자세한 순서는 아래에 있다.
2. **트랜잭션 2:** `RESERVED`를 `CHARGING`으로 바꾸고 `next_check_at`을 다시 30초 뒤로 넣는다. 바꾸는 데 성공한 한 곳만 청구를 보낸다.
3. **트랜잭션 밖:** 결제사에 청구한다. 결제사 멱등키로 `paymentId`를 쓴다.
4. **트랜잭션 3:** 승인이면 선점을 지출로 옮기고, 원장을 쓰고, `SUCCEEDED`로 바꾼다. 세 가지는 함께 저장되거나 함께 취소된다. 거절이면 선점을 풀고 `FAILED`로 바꾼다. 답이 없으면 `CHARGING`일 때만 `UNKNOWN`으로 바꾸고 `next_check_at`을 5초 뒤로 넣는다.

## API 규격

| 쓰는 쪽 | 메서드와 주소 | 하는 일 |
| --- | --- | --- |
| A | `PUT /v1/budgets/{budgetId}` | 예산 등록 |
| A | `PUT /v1/mandates/{mandateId}` | 권한 규칙 등록 |
| A | `POST /v1/mandates/{mandateId}/revoke` | 권한 취소 |
| A | `POST /v1/payments` | 결제 요청 |
| A, C | `GET /v1/payments/{paymentId}` | 결제 한 건 조회 |
| A, C | `GET /v1/budgets/{budgetId}` | 가용, 선점, 지출 조회 |
| C | `GET /v1/ledger-entries` | 원장 목록 |
| C | `GET /v1/payments?status=UNKNOWN` | 상태별 결제 목록 |

시각은 UTC의 ISO 8601 형식이다. ID는 40자 이하 문자열이고 대소문자를 구분한다.

### A가 규칙을 등록할 때

`PUT /v1/budgets/bud_1`

```json
{ "limitAmount": 10000, "currency": "KRW" }
```

`PUT /v1/mandates/man_1`

```json
{
  "agentId": "agent_1",
  "budgetId": "bud_1",
  "merchantId": "store_a",
  "maxPaymentAmount": 10000,
  "expiresAt": "2027-01-31T15:00:00Z"
}
```

예산과 권한을 나눈 이유는 여러 에이전트가 예산 하나를 같이 쓰기 때문이다. 같은 내용을 다시 보내면 200, 같은 ID로 다른 내용을 보내면 409를 준다. 규칙을 바꾸려면 취소하고 새로 등록한다.

### A가 결제를 요청할 때

`POST /v1/payments`, 헤더 `Idempotency-Key: 7f3c-order-1001`

```json
{
  "mandateId": "man_1",
  "merchantId": "store_a",
  "orderId": "order-1001",
  "amount": 7000,
  "currency": "KRW"
}
```

응답은 결제 조회와 같은 모양이다.

```json
{
  "paymentId": "pay_01",
  "status": "SUCCEEDED",
  "failureCode": null,
  "mandateId": "man_1",
  "budgetId": "bud_1",
  "merchantId": "store_a",
  "orderId": "order-1001",
  "amount": 7000,
  "currency": "KRW",
  "providerChargeId": "chg_01",
  "reviewRequired": false,
  "createdAt": "2027-01-10T03:00:00.000000Z",
  "updatedAt": "2027-01-10T03:00:00.420000Z"
}
```

HTTP 코드는 요청을 처리했는지를, `status`는 결제 결과를 나타낸다. A는 200을 받아도 `status`를 꼭 봐야 한다.

| HTTP | 언제 | A가 할 일 |
| --- | --- | --- |
| 200 | `SUCCEEDED`, `FAILED`, `REJECTED`로 끝났다 | `status`에 따라 처리한다 |
| 202 | `RESERVED`, `CHARGING`, `UNKNOWN`이다 | 새로 결제하지 말고 `GET`으로 다시 조회한다 |
| 400 | 형식이 틀렸거나 멱등키가 없다 | 요청을 고친다 |
| 404 | 권한이 없거나 이 에이전트의 권한이 아니다 | `mandateId`를 확인한다 |
| 409 | 멱등키를 다른 내용에 다시 썼거나, 같은 주문이 이미 진행 중이거나 완료됐다 | 새 키로 다시 보내지 않는다 |
| 5xx, 응답 없음 | 서버나 통신 장애 | **같은 멱등키**로 다시 보낸다 |

400, 404, 409는 결제를 만들지 않고 `{"code": "...", "message": "..."}`를 준다. 409의 `code`는 `IDEMPOTENCY_KEY_REUSED` 또는 `ORDER_ALREADY_ACTIVE`다.

`failureCode`는 다음 중 하나다.

- `REJECTED`: `MANDATE_EXPIRED`, `MANDATE_REVOKED`, `MERCHANT_NOT_ALLOWED`, `PAYMENT_LIMIT_EXCEEDED`, `BUDGET_EXCEEDED`
- `FAILED`: `PROVIDER_DECLINED`

### C가 대조할 때

`GET /v1/ledger-entries?from=...&to=...&cursor=...&limit=100`

```json
{
  "entries": [
    {
      "entryId": 1,
      "entryType": "SPEND",
      "paymentId": "pay_01",
      "budgetId": "bud_1",
      "merchantId": "store_a",
      "amount": 7000,
      "currency": "KRW",
      "providerChargeId": "chg_01",
      "createdAt": "2027-01-10T03:00:00.420000Z"
    }
  ],
  "nextCursor": null
}
```

- 결제사 영수증과는 `providerChargeId`로 잇고 금액을 비교한다.
- 영수증만 있고 원장이 없으면 결제 상태를 먼저 본다. `CHARGING`이나 `UNKNOWN`이면 불일치가 아니라 "확인 중"이다.
- 대조 범위의 끝(`to`)은 지금보다 1분 이상 앞으로 잡는다. 막 저장되는 중인 줄을 빠뜨리지 않기 위해서다.

### 모의 결제사에 필요한 것

| 메서드와 주소 | 하는 일 |
| --- | --- |
| `POST /charges` (헤더 `Idempotency-Key: {paymentId}`) | 청구하고 `APPROVED` 또는 `DECLINED`를 준다 |
| `GET /charges?paymentId={paymentId}` | 청구 결과를 준다. 받은 적이 없으면 404 |
| `GET /receipts?from=...&to=...` | C가 대조할 영수증 목록 |

청구 요청에는 `paymentId`, `merchantId`, `amount`, `currency`를 넣는다. 청구 응답에는 `chargeId`, `status`, `amount`, `approvedAt`, `declineCode`가 있어야 한다.

이 설계는 다음 세 가지가 지켜져야 성립한다.

1. 같은 멱등키로 몇 번을 보내도 한 번만 청구하고 처음 결과를 다시 준다.
2. 응답을 보내기 전에 영수증을 먼저 저장한다.
3. 조회 API는 끊어 둔 청구 응답과 별개로 동작한다.

## DB 테이블

테이블은 다섯 개다. 예산 초과, 중복 결제, 원장 수정은 코드가 틀려도 DB 제약이 한 번 더 막는다.

| 테이블 | 담는 것 | DB가 막는 것 |
| --- | --- | --- |
| `budgets` | 한도, 선점, 지출 | 선점과 지출의 합이 한도를 넘는 것 |
| `mandates` | 에이전트별 권한 규칙 | 없는 예산을 가리키는 것 |
| `payments` | 결제 한 건의 현재 상태 | 같은 멱등키, 같은 주문의 이중 결제, 끝나지 않은 결제가 복구 대상에서 빠지는 것 |
| `payment_events` | 상태가 바뀐 기록 | 없는 결제를 가리키는 것 |
| `ledger_entries` | 확정된 지출 | 같은 결제를 두 번 적는 것, 수정과 삭제 |

가용 금액은 따로 저장하지 않고 `한도 - 선점 - 지출`로 계산한다. 문자 비교는 `utf8mb4_bin`을 쓴다. MySQL 기본 설정은 멱등키 `Key`와 `key`를 같은 값으로 보기 때문이다.

### 예산과 권한

```sql
CREATE TABLE budgets (
  id              VARCHAR(40)  NOT NULL PRIMARY KEY,
  limit_amount    BIGINT       NOT NULL,
  reserved_amount BIGINT       NOT NULL DEFAULT 0,
  spent_amount    BIGINT       NOT NULL DEFAULT 0,
  created_at      DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  CONSTRAINT ck_budget CHECK (
    limit_amount >= 0 AND reserved_amount >= 0 AND spent_amount >= 0
    AND reserved_amount + spent_amount <= limit_amount)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE mandates (
  id                 VARCHAR(40) NOT NULL PRIMARY KEY,
  agent_id           VARCHAR(40) NOT NULL,
  budget_id          VARCHAR(40) NOT NULL,
  merchant_id        VARCHAR(40) NOT NULL,
  max_payment_amount BIGINT      NOT NULL,
  expires_at         DATETIME(6) NOT NULL,
  revoked_at         DATETIME(6) NULL,
  created_at         DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  CONSTRAINT fk_mandate_budget FOREIGN KEY (budget_id) REFERENCES budgets (id),
  CONSTRAINT ck_mandate_amount CHECK (max_payment_amount > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
```

### 결제

`active_order_id`는 거절되거나 실패한 결제에서만 비워진다. 그래서 실패한 주문은 새 키로 다시 결제할 수 있고, 진행 중이거나 완료된 주문은 다시 결제할 수 없다.

```sql
CREATE TABLE payments (
  id                 VARCHAR(40)  NOT NULL PRIMARY KEY,
  agent_id           VARCHAR(40)  NOT NULL,
  idempotency_key    VARCHAR(80)  NOT NULL,
  request_hash       CHAR(64)     NOT NULL,
  mandate_id         VARCHAR(40)  NOT NULL,
  budget_id          VARCHAR(40)  NOT NULL,
  merchant_id        VARCHAR(40)  NOT NULL,
  order_id           VARCHAR(80)  NOT NULL,
  amount             BIGINT       NOT NULL,
  status             VARCHAR(20)  NOT NULL,
  failure_code       VARCHAR(40)  NULL,
  provider_charge_id VARCHAR(80)  NULL,
  check_count        INT          NOT NULL DEFAULT 0,
  next_check_at      DATETIME(6)  NULL,
  review_required    BOOLEAN      NOT NULL DEFAULT FALSE,
  created_at         DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at         DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
                                  ON UPDATE CURRENT_TIMESTAMP(6),
  active_order_id    VARCHAR(80)  AS (
    CASE WHEN status IN ('REJECTED', 'FAILED') THEN NULL ELSE order_id END) STORED,
  CONSTRAINT uk_payment_key    UNIQUE (agent_id, idempotency_key),
  CONSTRAINT uk_payment_order  UNIQUE (merchant_id, active_order_id),
  CONSTRAINT uk_payment_charge UNIQUE (provider_charge_id),
  CONSTRAINT fk_payment_mandate FOREIGN KEY (mandate_id) REFERENCES mandates (id),
  CONSTRAINT fk_payment_budget  FOREIGN KEY (budget_id)  REFERENCES budgets (id),
  CONSTRAINT ck_payment_amount CHECK (amount > 0),
  CONSTRAINT ck_payment_status CHECK (status IN
    ('REJECTED', 'RESERVED', 'CHARGING', 'UNKNOWN', 'SUCCEEDED', 'FAILED')),
  CONSTRAINT ck_payment_next_check CHECK (
    status IN ('REJECTED', 'SUCCEEDED', 'FAILED')
    OR next_check_at IS NOT NULL OR review_required),
  KEY ix_payment_recovery (next_check_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE payment_events (
  id          BIGINT       NOT NULL AUTO_INCREMENT PRIMARY KEY,
  payment_id  VARCHAR(40)  NOT NULL,
  event_type  VARCHAR(30)  NOT NULL,
  from_status VARCHAR(20)  NULL,
  to_status   VARCHAR(20)  NOT NULL,
  detail      VARCHAR(500) NULL,
  created_at  DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  CONSTRAINT fk_event_payment FOREIGN KEY (payment_id) REFERENCES payments (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
```

### 원장

```sql
CREATE TABLE ledger_entries (
  id                 BIGINT      NOT NULL AUTO_INCREMENT PRIMARY KEY,
  payment_id         VARCHAR(40) NOT NULL,
  budget_id          VARCHAR(40) NOT NULL,
  merchant_id        VARCHAR(40) NOT NULL,
  entry_type         VARCHAR(20) NOT NULL,
  amount             BIGINT      NOT NULL,
  provider_charge_id VARCHAR(80) NOT NULL,
  created_at         DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  CONSTRAINT uk_ledger_payment UNIQUE (payment_id, entry_type),
  CONSTRAINT uk_ledger_charge  UNIQUE (provider_charge_id, entry_type),
  CONSTRAINT fk_ledger_payment FOREIGN KEY (payment_id) REFERENCES payments (id),
  CONSTRAINT ck_ledger_type    CHECK (entry_type IN ('SPEND')),
  CONSTRAINT ck_ledger_amount  CHECK (amount > 0),
  KEY ix_ledger_created (created_at, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TRIGGER ledger_no_update BEFORE UPDATE ON ledger_entries FOR EACH ROW
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'ledger_entries is append-only';
CREATE TRIGGER ledger_no_delete BEFORE DELETE ON ledger_entries FOR EACH ROW
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'ledger_entries is append-only';
```

## 어려운 상황을 처리하는 방법

### 청구했는데 답이 없을 때

결제사가 `DECLINED`라고 분명히 답했을 때만 예산을 푼다. 시간 초과, 연결 끊김, 5xx는 모두 "모른다"로 본다.

1. 상태를 `UNKNOWN`으로 바꾸고 A에게 202를 준다. 예산은 잡아 둔다.
2. 복구 작업이 `paymentId`로 결제사에 조회한다.
3. 승인이면 `SUCCEEDED`, 거절이면 `FAILED`로 끝낸다.
4. 결제사가 받은 적이 없다고 하면 **같은 멱등키로** 다시 청구한다. 처음 보낸 요청이 늦게 도착할 수 있어서 예산은 풀지 않는다.
5. 정한 횟수까지 확인하지 못하면 `review_required`를 켜고 사람이 본다. 예산은 계속 잡아 둔다.

승인 금액이 요청 금액과 다르거나 결제사가 4xx를 줘도 `UNKNOWN`으로 두고 `review_required`를 켠다.

응답 대기 3초, 재확인 간격 5초, 30초, 2분, 10분, 1시간은 출발점으로 잡은 추정값이다. 측정한 뒤 바꾼다.

### 서버가 중간에 멈췄을 때

`next_check_at`이 지난 결제를 복구 작업이 주기적으로 찾는다. `FOR UPDATE SKIP LOCKED`로 가져와 다음 확인 시각을 미루고 커밋한 뒤 결제사를 부른다. `SKIP LOCKED`는 이 짧은 트랜잭션 동안만 겹침을 막는다. 결제사 호출이 다음 확인 시각보다 길어지면 다른 복구 작업이 같은 결제를 또 잡을 수 있다. 그래도 청구는 결제사 멱등키가, 원장과 예산은 확정할 때의 상태 조건이 한 번만 반영되게 한다.

끝나지 않은 상태를 저장하는 트랜잭션은 `next_check_at`도 함께 넣는다. 빠뜨리면 복구 작업이 그 결제를 영영 찾지 못하므로 `ck_payment_next_check` 제약이 저장을 거부한다. 최종 상태가 되면 `NULL`로 비우고, `review_required`를 켠 결제는 사람이 보므로 비워도 된다.

| 저장하는 상태 | `next_check_at` | 이유 |
| --- | --- | --- |
| `RESERVED`, `CHARGING` | 30초 뒤 | 살아 있는 요청의 응답 대기(3초)보다 길어야 한다 |
| `UNKNOWN` | 확인 횟수에 따라 5초, 30초, 2분, 10분, 1시간 뒤 | 처음에는 빨리, 갈수록 드물게 확인한다 |

| 멈춘 상태 | 확실한 것 | 복구 작업이 하는 일 |
| --- | --- | --- |
| `RESERVED` | 청구를 보내지 않았다 | `CHARGING`으로 바꾼 뒤 청구한다 |
| `CHARGING` | 청구 여부를 모른다 | `UNKNOWN`으로 바꾸고 조회한다 |
| `UNKNOWN` | 청구 여부를 모른다 | 조회한다 |

### 같은 요청이 두 번 올 때

- A는 "이 물건을 사겠다"는 결정마다 멱등키를 하나 만들고, 다시 보낼 때 같은 키를 쓴다.
- `request_hash`는 요청을 읽은 뒤의 값으로 만든다. `[mandateId, merchantId, orderId, amount, currency]`를 이 순서의 공백 없는 JSON 배열로 적고 UTF-8로 SHA-256을 구한다. 그래서 A가 보낸 JSON의 필드 순서나 공백이 달라도 같은 내용으로 본다. 어떤 필드를 넣을지는 A와 함께 확정한다.
- 키가 같고 내용(`request_hash`)도 같으면 새로 결제하지 않고 기존 결제의 현재 상태를 준다. 이 확인은 권한 확인보다 먼저 한다.
- 키가 같은데 내용이 다르면 409를 준다.
- 에이전트가 실수로 새 키를 만들어도, 같은 가게의 같은 `orderId`가 진행 중이거나 완료됐으면 409를 준다.
- 동시에 들어와 `UNIQUE` 제약에 걸린 쪽은 트랜잭션을 되돌리고, 새 트랜잭션에서 먼저 자신의 멱등키를 확인한다. 같은 키면 위의 기존 결과/내용 불일치 규칙을 적용한다. 새 키이고 같은 주문이 계속 진행 중이거나 완료됐으면 `ORDER_ALREADY_ACTIVE`로 409를 준다. 충돌 뒤 기존 주문이 확정적으로 실패해 활성 주문이 없어졌다면 같은 키로 요청 판단을 다시 시작한다.

### 여러 에이전트가 같은 예산을 쓸 때

모든 트랜잭션은 **권한, 예산, 결제** 순서로 잠근다. 필요 없는 단계는 건너뛰되 순서는 바꾸지 않는다.

유효한 권한으로 새 키를 보낸 요청에서는, 예산이 부족해도 이미 진행 중이거나 완료된 주문을 `REJECTED`로 저장해서는 안 된다. `REJECTED`의 `active_order_id`는 `NULL`이라 주문 고유 제약을 우회하기 때문이다. 예산 부족을 판단하기 전에 같은 트랜잭션에서 주문 키를 획득한다. 인증·권한 소유자 확인 실패는 기존 404 규칙을 유지한다. 다른 권한 거절과 주문 중복이 동시에 성립할 때의 응답 우선순위는 A와 확정한다.

다음은 순서를 보여 주는 의사 SQL이다. 예산을 잠근 뒤 주문 키를 먼저 확인하는 임시 `RESERVED` 행은 트랜잭션 안에서만 존재한다. 가용 금액이 부족하면 같은 트랜잭션에서 `REJECTED`로 바꾸며, 임시 상태로 커밋하거나 청구하지 않는다. 기존 주문이 활성 상태면 예산과 무관하게 `uk_payment_order`가 INSERT를 거부한다. 예산이 서로 다른 권한의 동시 요청도 이 고유 제약으로 중복을 판단한다.

```sql
START TRANSACTION;
SELECT * FROM mandates WHERE id = ? FOR SHARE;
SELECT * FROM budgets  WHERE id = ? FOR UPDATE;
INSERT INTO payments (..., status, next_check_at)
VALUES (..., 'RESERVED', NOW(6) + INTERVAL 30 SECOND);
```

이 INSERT가 고유 제약에 걸리면 전부 롤백하고 위의 멱등키·주문 충돌 규칙에 따라 응답한다. 성공했으면 잠긴 예산의 가용 금액을 확인한다. 충분할 때만 `reserved_amount`를 늘린다. 부족할 때는 방금 넣은 행을 `REJECTED`, `failure_code`를 `BUDGET_EXCEEDED`, `next_check_at`을 `NULL`로 바꾼다. 그 후에만 커밋한다. 동일 트랜잭션 안에서 결제 상태와 예산 선점이 함께 확정되고, 커밋된 `RESERVED`에서만 청구를 시작한다.

예산 행을 잠그기 전에 결제를 먼저 `INSERT`하면 교착 상태가 생긴다. `payments`의 외래 키가 예산 행에 공유 잠금을 걸고, 여러 요청이 그 잠금을 쥔 채 서로를 기다리기 때문이다. 아래의 기존 실험은 그 잠금 순서를 비교한 결과다. 주문 키 획득 순서가 수정된 제안에서의 MySQL 동시성·교착 상태는 다시 측정해야 한다.

결과를 확정할 때는 상태를 조건으로 건다. 바뀐 행이 0개면 다른 쪽이 먼저 끝낸 것이므로 되돌린다.

```sql
UPDATE payments SET status = 'SUCCEEDED', provider_charge_id = ?, next_check_at = NULL
 WHERE id = ? AND status IN ('CHARGING', 'UNKNOWN');
```

### C가 통신을 끊을 지점

테스트 프로필에서만 켜지는 스위치를 둔다. 운영용 이미지에서는 켤 수 없게 한다.

| 이름 | 끊는 곳 | 만드는 쪽 | 기대하는 결과 |
| --- | --- | --- | --- |
| `AFTER_RESERVE` | 예산을 잡은 직후, 청구 전 | B | 복구 뒤 청구 1건, 원장 1줄 |
| `DROP_CHARGE_REPLY` | 결제사가 영수증을 남긴 뒤 응답 | 모의 결제사 | `UNKNOWN`을 거쳐 청구 1건, 원장 1줄 |
| `BEFORE_LEDGER_COMMIT` | 승인을 받은 뒤, 원장 저장 전 | B | 복구 뒤 청구 1건, 원장 1줄 |

## 확인한 것과 확인하지 못한 것

### 실행해서 확인한 것

위 SQL로 MySQL 8.4.13에 테이블을 만들고, 트랜잭션을 흉내 낸 프로시저를 동시에 실행했다. 예산 한도는 10,000원이고 상황마다 3회 돌렸다. 서버 중단은 상태만 그 시점으로 만들어 흉내 냈고, 결제사는 멱등키가 기본 키인 테이블로 대신했다. Java 코드로 확인한 것은 아니다. 실행 스크립트는 PR #6 댓글에 있다.

| 상황 | 매번 나온 결과 |
| --- | --- |
| 서로 다른 결제 30건이 7,000원씩 동시에 요청 | 1건 선점, 29건 거절, 교착 상태 0건 |
| 같은 상황에서 결제를 먼저 `INSERT`하는 순서 | 초과는 없지만 30건 중 25건에서 27건이 교착 상태로 실패 |
| 같은 멱등키로 30건 동시 요청 | 결제 1건 |
| 새 멱등키, 같은 주문으로 30건 동시 요청 | 결제 1건 |
| 확정, 중복 요청, 새 요청 35건을 섞어서 동시 실행 | 선점 2,000원, 지출 7,000원, 원장 1줄, 교착 상태 0건 |
| 예산을 잡은 직후 중단, 복구 작업 10개가 동시에 시작 | 영수증 1건, 원장 1줄, 지출 7,000원 |
| 승인 뒤 원장 저장 전 중단, 복구 작업 10개가 동시에 시작 | 영수증 1건, 원장 1줄, 지출 7,000원 |
| 복구 작업 10개와 늦게 온 원래 응답 10개가 겹침 | 영수증 1건, 원장 1줄, 지출 7,000원 |

끝나지 않은 결제의 `next_check_at`을 비우기, 원장 줄을 수정하거나 삭제하기, 선점 금액을 한도보다 크게 바꾸기는 DB가 거부했다.

### 주문 중복 반례 보완

앞의 수정 전 SQL 실행 수치는 기존 순서에서 얻은 값이며, 새 주문 키 획득 순서의 MySQL 실측 결과가 아니다. 문서에서 기존 주문 `o1`의 7,000원 결제로 예산 가용액이 3,000원이 된 경우를 대조했다. 각 행은 별도 상태에서 시작한다.

| 기존 결제 | 요청 | 기대 응답 | 가용 / 선점 / 지출 변화 |
| --- | --- | --- | --- |
| `SUCCEEDED`, 원장 1줄 | 새 키로 같은 주문 7,000원 | 409, 새 결제 없음 | 3,000 / 0 / 7,000 그대로 |
| `UNKNOWN`, 영수증 1건 | 새 키로 같은 주문 7,000원 | 409, 새 결제 없음 | 3,000 / 7,000 / 0 그대로 |
| `UNKNOWN` | 새 키로 같은 주문 2,000원 | 409, 새 결제 없음 | 3,000 / 7,000 / 0 그대로 |
| `SUCCEEDED` | 새 주문 7,000원 | 200 `REJECTED`, 예산 부족 | 3,000 / 0 / 7,000 그대로 |
| `FAILED`로 끝난 주문 | 같은 주문 새 키, 충분한 예산 | 1건만 선점 가능 | 금액만큼 선점 증가 |

SQLite에서 생성 열과 고유 제약을 옮긴 독립적인 순서 모델로 수정 전후를 비교했다. 네 활성 상태(`RESERVED`, `CHARGING`, `UNKNOWN`, `SUCCEEDED`) 각각에서 부족한 예산의 중복 요청은 수정 전 `REJECTED` 행 1개, 수정 후 409 및 새 행 0개였다. 충분한 예산의 중복 4건, 새 주문의 부족한 예산, 최종 실패 및 거절 주문 재시도도 확인해 수정 후 11/11개 반례가 통과했다. MySQL 잠금 및 동시성·HTTP 응답을 실제 실행한 결과는 아니다.

### 문서로만 따라가 본 것

실행하지 않았다. 승인 직후 응답이 끊기는 경우를 7,000원 결제로 한 단계씩 짚었다.

| 순서 | 사건 | 상태 | 가용 / 선점 / 지출 | 영수증 | 원장 |
| --- | --- | --- | --- | --- | --- |
| 1 | 예산을 잡는다 | `RESERVED` | 3,000 / 7,000 / 0 | 0건 | 0줄 |
| 2 | 청구를 보낸다 | `CHARGING` | 3,000 / 7,000 / 0 | 0건 | 0줄 |
| 3 | 결제사가 승인하고 응답이 끊긴다 | `UNKNOWN` | 3,000 / 7,000 / 0 | 1건 | 0줄 |
| 4 | A가 같은 키로 다시 요청한다 | `UNKNOWN` | 3,000 / 7,000 / 0 | 1건 | 0줄 |
| 5 | 복구 작업이 조회해 승인을 확인한다 | `SUCCEEDED` | 3,000 / 0 / 7,000 | 1건 | 1줄 |

복구 작업이 살아 있는 요청보다 먼저 움직이는 경우도 짚었다. 응답이 30초 넘게 늦어 두 쪽이 같은 결제를 다루는 상황이다.

| 순서 | 사건 | 상태 | 가용 / 선점 / 지출 | 영수증 | 원장 |
| --- | --- | --- | --- | --- | --- |
| 1 | 청구를 보냈고 결제사가 아직 처리하지 않았다 | `CHARGING` | 3,000 / 7,000 / 0 | 0건 | 0줄 |
| 2 | 복구 작업이 `UNKNOWN`으로 바꾸고 조회한다. 받은 적이 없다는 답이 온다 | `UNKNOWN` | 3,000 / 7,000 / 0 | 0건 | 0줄 |
| 3 | 복구 작업이 같은 멱등키로 다시 청구해 승인된다 | `UNKNOWN` | 3,000 / 7,000 / 0 | 1건 | 0줄 |
| 4 | 처음 보낸 청구가 늦게 도착한다. 결제사는 처음 결과를 다시 준다 | `UNKNOWN` | 3,000 / 7,000 / 0 | 1건 | 0줄 |
| 5 | 두 쪽이 모두 확정을 시도하고 먼저 잠근 쪽만 성공한다 | `SUCCEEDED` | 3,000 / 0 / 7,000 | 1건 | 1줄 |
| 6 | 늦은 쪽은 바뀐 행이 0개라 되돌린다 | `SUCCEEDED` | 3,000 / 0 / 7,000 | 1건 | 1줄 |

### 아직 확인하지 못한 것

- 실제 서버와 모의 결제사에서 통신을 끊거나 서버를 멈춘 뒤의 복구. 위 결과는 SQL로 흉내 낸 것이다.
- 처리량과 응답 시간. 예산 하나에 요청이 몰리면 차례로 처리되므로 측정이 필요하다.

## 상대에게 물어볼 것

**A에게**

- [ ] 에이전트가 누구인지 어떻게 증명하는가? 이 초안은 인증된 `agentId`를 받는다고 가정했고 인증 방식은 정하지 않았다.
- [ ] 모든 결제 요청에 가게가 발급한 `orderId`를 넣을 수 있는가?
- [ ] `request_hash`에 넣을 필드가 `mandateId`, `merchantId`, `orderId`, `amount`, `currency`로 충분한가?
- [ ] 응답을 못 받고 새 키로 보내 `ORDER_ALREADY_ACTIVE`를 받으면 기존 결제를 어떻게 찾는가? 후보는 같은 에이전트의 결제일 때만 409에 `paymentId`를 넣는 것이다. 다른 에이전트의 결제라면 있다는 사실만 알린다.
- [ ] 청구 직전에 권한이 취소되면 멈춰야 하는가? 이 초안은 요청을 받은 시점의 권한만 본다.

**C에게**

- [ ] 원장 목록의 항목만으로 영수증과 비교할 수 있는가?
- [ ] 끊을 지점 세 곳으로 충분한가?

**FrogRim에게**

- [ ] 모의 결제사는 누가 만드는가?
- [ ] B를 Java로 만들고 저장소에 Docker와 GitHub Actions 설정을 추가해도 되는가?
- [ ] 프론트에 토스페이먼츠를 쓴다는 계획과 "모의 결제사만 쓴다"는 규칙 중 어느 쪽을 따르는가?
