# 토스증권 Open API 연동 설계

작성일: 2026-12-05 · 근거: [`docs/toss-openapi-notes.md`](toss-openapi-notes.md), 공식 문서 `overview.md`, `latest/openapi.json` (2026-12-05 기준)

> 이 문서는 "어떻게 붙일지"를 정합니다. 필드 이름과 enum 값은 구현할 때마다 `openapi.json`에서 다시 확인합니다. 아래에서 **(스펙 확인 필요)** 표시는 공식 개요 문서에 정의가 없어 추정으로 적은 부분입니다.

## 1. 핵심 원칙

1. **기본값은 실주문 없음.** 아무 설정도 하지 않으면 프로그램은 드라이런으로 돌고, 주문 API(`POST /api/v1/orders` 등)는 한 번도 호출되지 않습니다.
2. **조회와 주문을 코드에서 분리.** 시세·잔고 조회는 모든 모드에서 실제 API를 쓰고, 주문만 모드에 따라 갈아 끼웁니다(`Broker` 인터페이스).
3. **토큰은 하나, 호출 창구도 하나.** 토큰이 클라이언트당 1개만 유효하므로 국내·해외 데스크가 같은 프로세스 안의 같은 `TossClient`를 공유합니다.
4. **실패하면 멈춘다.** 상태를 모르는 주문(타임아웃 등)이 생기면 새 주문을 내지 않고 먼저 조회로 상태를 맞춥니다.
5. **표준 라이브러리 우선.** 기존 `scripts/toss_connection_test.py`처럼 Python 3.9+ 표준 라이브러리만으로 시작하고, 필요해질 때만 패키지를 추가합니다.

## 2. 외부 제약 (설계에 영향을 주는 것)

| 제약 | 설계 반영 |
|---|---|
| 모의투자(샌드박스) 환경 없음, 예시 키도 `tsck_live_` | 자체 드라이런·페이퍼 모드를 만든다 (5장) |
| 새 토큰 발급 시 이전 토큰 즉시 무효(`token-revoked`), 리프레시 토큰 없음, `expires_in` 예시 86400초 | 토큰 관리자 1개, 파일 캐시 + 파일 잠금 (3.2) |
| 허용 IP에서만 호출 가능(`ip-not-allowed`) | 고정 공인 IP의 PC/서버에서만 실행. 403이면 즉시 중단하고 알림 |
| 초당 호출 한도가 API 그룹별로 다름, 예고 없이 바뀔 수 있음 | 그룹별 토큰 버킷 + 응답 헤더로 보정 (4장) |
| 같은 종목 반대 방향 미체결 주문 있으면 409 | 주문 전 미체결 확인, 반대 주문은 취소 후 진행 |
| 미국 주식 자동환전 없음, 소수점은 금액 주문만(정규장, 종료 1시간 전까지) | 미국 주문 전 USD 매수가능금액 확인, 금액 주문 시간 검사 |
| 1억원 이상 주문은 `confirmHighValueOrder=true` 필요, 최대 30억원 | 프로그램은 이 플래그를 절대 자동으로 켜지 않음. 1회 주문 한도를 훨씬 낮게 설정 |
| 소액 주문 수백 건 반복 시 어뷰징 제한 가능 | 일일 주문 건수 상한 (6.4) |
| 레버리지·인버스 ETF는 앱에서 사전 요건 완료 필요(`prerequisite-required`) | 인버스 ETF 쓰는 에이전트(Livermore)는 실전 전 수동 확인 체크리스트에 포함 |
| API 데이터 제3자 배포 금지 | 실데이터가 들어간 `data/`, `logs/`, 대시보드 JSON은 커밋·공유하지 않음 (`.gitignore` 유지) |

## 3. 인증

### 3.1 흐름
1. `.env`에서 `TOSS_CLIENT_ID`, `TOSS_CLIENT_SECRET`, `TOSS_ACCOUNT_SEQ`를 읽는다.
2. `POST /oauth2/token` (`application/x-www-form-urlencoded`, `grant_type=client_credentials`)으로 `access_token`, `expires_in`을 받는다.
3. 이후 모든 호출에 `Authorization: Bearer ...`, 계좌·자산·주문·조건주문에는 `X-Tossinvest-Account: {accountSeq}`를 붙인다. JSON 본문은 `Content-Type: application/json`.

### 3.2 토큰 관리자 (`TokenManager`)
- 토큰을 `.token` 파일(이미 `.gitignore`의 `*.token`)에 `access_token`, `issued_at`, `expires_at`과 함께 저장한다. 프로그램을 다시 켜도 기존 토큰을 재사용해 불필요한 재발급(=다른 프로세스 토큰 무효화)을 피한다.
- 만료 10분 전이거나, `401 expired-token`을 받으면 재발급한다.
- `401 token-revoked`: 다른 곳(연결 시험 스크립트, 두 번째 프로세스)이 새 토큰을 받은 것. 캐시 파일을 다시 읽어 더 새 토큰이 있으면 그걸 쓰고, 없으면 1회 재발급 후 재시도한다. 1분 안에 두 번 이상 반복되면 "토큰 경쟁"으로 보고 중단·알림.
- 재발급은 파일 잠금으로 직렬화해 동시에 두 번 발급하지 않는다.
- 연결 시험 스크립트도 같은 `TokenManager`를 쓰도록 바꿔, 시험 한 번에 운용 중인 봇 토큰이 죽는 일을 막는다.

### 3.3 비밀 정보
- 키와 토큰은 로그에 남기지 않는다(헤더 마스킹). 계좌번호는 끝 4자리만 표시.

## 4. HTTP 클라이언트와 요청 한도

### 4.1 `TossClient`
- `request(method, path, group, params=None, json=None, account=False)` 하나로 모든 호출을 처리한다.
- 모든 응답의 `X-Request-Id`를 로그에 남긴다(에러 envelope의 `error.requestId`와 같음, 문의 시 필요).
- 타임아웃 10초. 응답 본문의 에러는 `TossApiError(status, code, message, request_id, data)`로 변환.

### 4.2 그룹별 토큰 버킷
공식 한도(초당)에서 안전 여유를 두고 시작합니다. 버킷은 `X-RateLimit-Limit`/`Remaining`/`Reset` 헤더를 보고 매 응답마다 보정합니다.

| 그룹 | 공식 한도 | 우리 설정 | 쓰는 곳 |
|---|---|---|---|
| AUTH | 5 | 1 | 토큰 발급 |
| MARKET_DATA | 15 | 10 | 현재가·호가·체결 |
| MARKET_DATA_CHART | 20 | 10 | 캔들 |
| MARKET_INFO | 3 | 2 | 장 운영 시간 등 |
| ACCOUNT | 1 | 1 | 계좌 목록 |
| ASSET | 5 | 3 | 보유·매수가능금액·판매가능수량 |
| ORDER | 10 | 3 | 주문 생성·정정·취소 |
| ORDER_INFO | 6 (09:00~09:10 KST는 3) | 3 (해당 시간 2) | 주문 조회 |
| ORDER_HISTORY | 5 | 2 | 주문 내역 |
| CONDITIONAL_ORDER | 5 | 2 | 조건주문 |

엔드포인트 → 그룹 매핑은 코드에 표로 두고, `openapi.json`에서 확인되는 대로 고칩니다 **(스펙 확인 필요: 각 경로의 그룹 소속)**.

### 4.3 429 처리
`Retry-After`만큼 기다린 뒤 지수 백오프(1s → 2s → 4s, 지터 포함), 최대 3회. 주문(POST)은 4.4 규칙을 따른다.

### 4.4 재시도 규칙
| 상황 | 조회(GET) | 주문(POST) |
|---|---|---|
| 429, 500 `maintenance`, 연결 실패(요청이 서버에 안 감이 확실) | 백오프 재시도 | 같은 `clientOrderId`로 재시도 |
| 타임아웃·응답 유실(서버 도달 여부 모름) | 재시도 | **재시도 금지.** 주문 조회로 상태 확인 후 결정 (6.3) |
| 400, 404, 409, 422 | 재시도 안 함 | 재시도 안 함 |

## 5. 실행 모드 (드라이런 기본)

| 모드 | 시세·잔고 | 주문 | 용도 |
|---|---|---|---|
| `dryrun` (기본) | 실제 API | 호출 안 함. "냈을 주문"만 로그·JSON에 기록 | 신호와 주문 생성 로직 점검 |
| `paper` | 실제 API | 호출 안 함. 가상 계좌에서 현재가·호가로 체결을 흉내 내고 손익 기록 | 실전 전 몇 주 성과 검증, 대시보드 연결 |
| `live` | 실제 API | 실제 주문 | 소액부터 단계적 |

### 5.1 `live`로 들어가는 조건 (전부 만족해야 함)
1. `.env`의 `TRADING_MODE=live`
2. 실행 인자 `--live`
3. `.env`의 `LIVE_MAX_ORDER_KRW`(1회 주문 상한)와 `LIVE_MAX_DAILY_ORDERS`(일일 건수 상한)가 설정됨
4. 시작 시 콘솔에 계좌(끝 4자리)·모드·한도를 출력하고 5초 대기 후 시작

하나라도 빠지면 `dryrun`으로 떨어지고 경고를 출력한다. 즉 실수로 켜도 주문이 나가지 않는다.

### 5.2 킬 스위치
- 프로젝트 폴더에 `STOP` 파일이 있으면 새 주문을 내지 않는다(조회와 기존 주문 취소만 허용).
- 일일 손실이 설정값(`DAILY_LOSS_LIMIT_PCT`)을 넘거나 펀드 총자산이 시작 대비 -50%(대시보드의 중단선)에 닿으면 자동으로 `STOP` 파일을 만든다.

### 5.3 `Broker` 인터페이스
```python
class Broker(Protocol):
    def place(self, req: OrderRequest) -> OrderResult: ...
    def modify(self, order_id: str, price: Decimal, qty: Decimal) -> OrderResult: ...
    def cancel(self, order_id: str) -> OrderResult: ...
    def get(self, order_id: str) -> OrderResult: ...
    def open_orders(self) -> list[OrderResult]: ...
```
구현: `DryRunBroker`, `PaperBroker`, `LiveBroker`. 전략·리스크 코드는 어떤 구현인지 모른다. `LiveBroker`만 `TossClient`의 주문 경로를 호출하며, 생성자는 5.1 조건을 다시 검사한다.

## 6. 주문

### 6.1 주문 요청 모델
- `symbol`, `side`(`BUY`/`SELL`), `orderType`(`LIMIT`/`MARKET`), `price`(지정가), `quantity` 또는 `orderAmount`(미국 금액 주문), `clientOrderId`.
- 그 밖의 필드 이름(시장 구분, 유효기간 등)은 **(스펙 확인 필요)**. 1단계 구현 때 `openapi.json`의 `POST /api/v1/orders` 스키마를 그대로 옮겨 `OrderRequest`를 확정한다.
- `confirmHighValueOrder`는 항상 보내지 않는다(=1억원 이상 주문은 서버에서 거절되게 둔다).

### 6.2 주문 전 점검 (리스크 게이트)
순서대로 검사하고, 하나라도 실패하면 주문하지 않고 이유를 기록한다.
1. 킬 스위치·모드 확인
2. 장 운영 시간 (`/api/v1/market-calendar/KR|US`, 하루 1회 캐시). 미국 금액 주문은 정규장 시작~종료 1시간 전
3. 1회 주문 금액 ≤ `LIVE_MAX_ORDER_KRW`, 당일 주문 건수 ≤ `LIVE_MAX_DAILY_ORDERS`
4. 매수: `/api/v1/buying-power` (미국은 USD 기준), 매도: `/api/v1/sellable-quantity`
5. 같은 종목 반대 방향 미체결 주문 → 있으면 먼저 취소하고 취소 확인 후 진행
6. 지정가가 상/하한가 범위 안인지 (현재가 기준 사전 검사, 최종 판정은 서버 `price-out-of-range`)

### 6.3 멱등성과 상태 맞추기
- `clientOrderId = {날짜}-{에이전트}-{종목}-{신호순번}` 처럼 **신호에서 결정적으로** 만든다. 같은 신호를 다시 처리해도 같은 ID → 10분 안 재요청은 서버가 중복을 막는다.
- 주문 POST가 타임아웃되면 재전송하지 않고, `GET /api/v1/orders`에서 해당 `clientOrderId`를 찾는다 **(스펙 확인 필요: clientOrderId로 조회 가능한지)**. 찾으면 그 상태를 쓰고, 없으면 10분 안이므로 같은 ID로 1회 재전송.
- 409 `request-in-progress`: 같은 ID 처리 중 → 잠시 후 조회. 422 `idempotency-key-conflict`: 같은 ID에 다른 내용 → 버그로 보고 중단.

### 6.4 체결 추적
- 주문 후 `GET /api/v1/orders/{id}`를 ORDER_INFO 한도 안에서 폴링(1초 → 2초 → 5초 간격)해 체결·부분체결·거부를 기록한다.
- 이후 단계에서 WebSocket(`wss://openapi-ws.tossinvest.com/ws/v1`) 체결 알림으로 대체 검토. 연결은 계정당 2개뿐이므로 시세용 1, 주문용 1로 나눈다.
- 장 마감 후 `GET /api/v1/orders`로 당일 주문을 전부 다시 받아 로컬 기록과 대조한다.

### 6.5 손절·익절
- 손절은 가능하면 조건주문(OCO, `POST /api/v1/conditional-orders`)으로 서버에 걸어 둔다. PC가 꺼져도 동작한다.
- 이건 실주문이므로 `live`에서만 사용. `dryrun`/`paper`에서는 로컬에서 같은 조건을 흉내 낸다.

## 7. 시세 조회

| 용도 | 호출 | 메모 |
|---|---|---|
| 현재가 | `GET /api/v1/prices?symbols=...` | 한 번에 최대 200종목. 에이전트들의 관심 종목을 모아 한 번에 조회 |
| 호가·체결 | `/api/v1/orderbook`, `/api/v1/trades` | 지정가 결정, 페이퍼 체결 흉내에 사용 |
| 캔들 | `GET /api/v1/candles?symbol=&interval=1d|1m&count=200&before=` | 다음 페이지는 응답의 `nextBefore`를 `before`로. `+`는 `%2B`로 인코딩. `adjusted` 기본 true |
| 지수 캔들 | `/api/v1/market-indicators/{symbol}/candles` | Livermore(지수 20일선) 판단 |
| 환율 | `/api/v1/exchange-rate` | 원화 환산 총자산 |

- 일봉은 `data/candles/{symbol}_1d.csv`에 쌓고 매일 증분만 받는다. 백테스트도 이 캐시를 쓴다.
- 1분봉은 국내 2022-11-23, 미국 2021-12-01 이후만 있다. 상장폐지 종목이 없으므로 백테스트 결과에 생존 편향이 있다는 점을 리포트에 표시한다.

## 8. 잔고 조회

- `GET /api/v1/accounts` (ACCOUNT 1회/초, 시작 시 1회만): `accountSeq` 확인.
- `GET /api/v1/holdings`: 보유 종목·수량·평가금액. 장중 1분 간격, 주문 체결 직후 1회.
- `buying-power`, `sellable-quantity`: 주문 직전에만.
- 펀드 → 에이전트 배분은 API에 없는 개념이므로 로컬 원장(`data/ledger.json`)에서 관리한다. 매일 장 마감 후 원장 합계와 실제 `holdings`를 대조하고, 어긋나면 그날 새 주문을 막고 알림.
- 장 마감 후 대시보드용 JSON(`dashboard/index.html`에 적힌 `agents`/`events` 형식)을 `data/`에 저장한다.

## 9. 에러 처리 표

| HTTP / 코드 | 의미 | 처리 |
|---|---|---|
| 401 `expired-token` | 만료 | 재발급 후 1회 재시도 |
| 401 `token-revoked` | 다른 곳에서 새 토큰 발급 | 3.2 규칙 |
| 401 `invalid-token`, `login-user-not-found` | 키·계정 문제 | 중단, 알림 |
| 403 `ip-not-allowed`, `forbidden`, `edge-blocked` | IP 미등록·차단 | 중단, 알림 (재시도 무의미) |
| 400 `account-header-required` | 헤더 누락 | 버그. 중단 |
| 400 `invalid-request`, `unsupported-*` | 잘못된 요청 | 해당 주문 건만 실패 처리, 로그 |
| 404 `*-not-found` | 종목·주문 없음 | 해당 건만 실패 처리 |
| 409 `opposite-pending-order-exists` | 반대 미체결 | 6.2-5로 정리 후 다음 주기에 재시도 |
| 409 `already-filled/canceled/modified/rejected/processing` | 이미 상태 바뀜 | 주문 조회로 상태 맞춤 |
| 409 `request-in-progress` | 같은 clientOrderId 처리 중 | 잠시 후 조회 |
| 422 `insufficient-buying-power`, `insufficient-sellable-quantity` | 돈·수량 부족 | 해당 건 취소, 원장 대조 플래그 |
| 422 `order-hours-closed`, `amount-order-outside-regular-hours` | 시간 외 | 해당 건 취소, 장 시간 캐시 갱신 |
| 422 `prerequisite-required`, `investor-exchange-not-integrated`, `account-restricted`, `stock-restricted` | 앱에서 사람이 해야 할 설정 | 해당 에이전트 정지, 알림 |
| 422 `order-limit-exceeded`, `max-order-amount-exceeded` | 한도 초과 | 해당 건 취소, 알림 |
| 422 `idempotency-key-conflict` | ID 재사용 버그 | 중단 |
| 429 | 한도 초과 | 4.3 |
| 500 `maintenance` | 점검 | 길게 백오프(1분), 주문 보류 |
| 500 `internal-error` | 서버 오류 | 조회는 재시도, 주문은 6.3 상태 확인 |

"중단"은 새 주문을 막고(킬 스위치) 프로세스는 조회·로그를 계속하는 상태를 뜻합니다.

## 10. 코드 구조 제안

```
trader/
  config.py        # .env 읽기, 모드 결정(5.1)
  client.py        # TossClient, TossApiError, 재시도(4.4)
  auth.py          # TokenManager(3.2)
  ratelimit.py     # 그룹별 토큰 버킷(4.2)
  market.py        # 시세·캔들·장 시간·환율 + 캔들 캐시
  account.py       # 계좌·보유·매수가능·판매가능
  orders.py        # OrderRequest/OrderResult, clientOrderId 생성
  brokers/         # dryrun.py, paper.py, live.py
  risk.py          # 리스크 게이트(6.2), 킬 스위치(5.2)
  ledger.py        # 에이전트별 원장, 대사, 대시보드 JSON
scripts/
  toss_connection_test.py  # TokenManager 사용하도록 수정
tests/             # 실제 API 없이 도는 단위 테스트 (가짜 응답)
```

## 11. 구현 단계 (작게, 하나씩)

각 단계는 PR 하나 크기이고, 실제 주문은 11단계 전까지 나가지 않습니다.

1. **스펙 고정**: `openapi.json`에서 주문·조회·보유 스키마와 엔드포인트별 한도 그룹을 뽑아 `docs/`에 표로 정리. 이 문서의 "(스펙 확인 필요)"를 모두 해소.
2. **설정과 모드**: `config.py` + `.env.example`에 `TOSS_ACCOUNT_SEQ`, `TRADING_MODE=dryrun`, 한도 값 추가. 기본값이 dryrun인지 테스트.
3. **클라이언트 뼈대**: `TossClient`, `TossApiError`, `X-Request-Id` 로그. 가짜 서버 응답으로 단위 테스트.
4. **토큰 관리자**: 파일 캐시·잠금·`token-revoked` 처리. 연결 시험 스크립트를 이것으로 교체.
5. **요청 한도**: 그룹별 토큰 버킷, 429 백오프. 테스트로 초당 호출 수 검증.
6. **시세·캔들 캐시**: `market.py`, 일봉 증분 저장. 실제로 관심 종목 일봉을 받아 CSV 생성 확인.
7. **잔고 조회**: `account.py`. 시작 시 계좌·보유를 출력하는 `scripts/show_account.py`.
8. **주문 모델 + DryRunBroker**: `OrderRequest`, `clientOrderId`, 리스크 게이트. "냈을 주문"을 로그로만 남김.
9. **PaperBroker + 원장**: 가상 체결, 에이전트별 원장, 장 마감 대시보드 JSON 저장.
10. **페이퍼 운용 기간**: 전략 1~2개를 2주 이상 `paper`로 돌리며 로그·대사 문제 수정.
11. **LiveBroker (소액)**: 5.1 조건, 상태 맞추기(6.3), 체결 추적(6.4). 국내 1종목·1주 지정가로 첫 실주문, 사람이 앱에서 확인.
12. **조건주문 손절**: OCO로 서버 손절 걸기.
13. **WebSocket 전환 검토**: 시세·체결 폴링을 WebSocket으로 대체할지 결정.

## 12. 실전 전 사람이 확인할 것

- [ ] 허용 IP에 실행 PC/서버의 고정 공인 IP 등록
- [ ] 앱 거래소 설정이 통합(SOR)
- [ ] 인버스 ETF 사전 요건(교육·위험 고지) 완료
- [ ] 미국 주문용 달러 환전
- [ ] `LIVE_MAX_ORDER_KRW`, `LIVE_MAX_DAILY_ORDERS`, `DAILY_LOSS_LIMIT_PCT` 값 결정

## 13. 열린 질문

- 실행 환경: 집 PC(전원·IP 유지) vs 고정 IP 클라우드 서버. 토큰 1개 제약 때문에 한 곳에서만 돌려야 함.
- 알림 채널(이메일, 텔레그램 등) 선택.
- `paper` 기간과 실전 전환 기준(예: 기준선 대비 성과, 대사 오류 0건).
