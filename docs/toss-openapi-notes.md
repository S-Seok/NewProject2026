# 토스증권 Open API 요약 (설계용 메모)

출처: https://developers.tossinvest.com/llms.txt → https://openapi.tossinvest.com/openapi-docs/ (overview.md, faq.md, latest/openapi.json, latest/asyncapi.json). 2026-12-05 기준. 정확한 스펙은 항상 `openapi.json`을 기준으로 확인.

## 접속
- REST: `https://openapi.tossinvest.com`
- WebSocket: `wss://openapi-ws.tossinvest.com/ws/v1` (계정당 동시 연결 2개, 연결당 구독 100건, 60초마다 `PING`)
- 인증: `POST /oauth2/token` (OAuth 2.0 Client Credentials, `client_id`·`client_secret`)
- 계좌·주문 API는 `Authorization: Bearer ...` + `X-Tossinvest-Account: {accountSeq}`
- **허용 IP 등록 필수**: WTS 설정 > Open API > 허용 IP 관리. 등록 안 된 IP는 403 → 고정 공인 IP에서 실행해야 함
- **토큰은 클라이언트당 1개만 유효**: 새로 발급하면 이전 토큰 무효. 국내/해외 데스크가 토큰 하나를 공유해야 함
- 모의투자(샌드박스) 환경은 문서에 없음 → 자체 드라이런 모드 필요

## 주요 엔드포인트
| 용도 | 엔드포인트 |
|---|---|
| 캔들 (1분봉·일봉) | `GET /api/v1/candles` (호출당 최대 200개, `before`로 과거 페이지) |
| 현재가·호가·체결 | `GET /api/v1/prices`, `/orderbook`, `/trades` |
| 지수 캔들 | `GET /api/v1/market-indicators/{symbol}/candles` |
| 장 운영 시간 | `GET /api/v1/market-calendar/KR`, `/US` |
| 환율 | `GET /api/v1/exchange-rate` |
| 계좌·보유 | `GET /api/v1/accounts`, `/holdings` |
| 주문 생성·정정·취소 | `POST /api/v1/orders`, `/orders/{id}/modify`, `/orders/{id}/cancel` |
| 주문 조회 | `GET /api/v1/orders`, `/orders/{id}` |
| 매수 가능 금액·판매 가능 수량·수수료 | `GET /api/v1/buying-power`, `/sellable-quantity`, `/commissions` |
| 조건주문 (SINGLE·OCO·OTO) | `POST /api/v1/conditional-orders` 등 |

## 과거 데이터 (백테스트용)
- 일봉: 기간 제한 없음
- 1분봉: 국내 2022-11-23 이후, 미국 2021-12-01 이후
- 상장폐지 종목은 조회 불가 → 생존 편향 주의

## 호출 한도 (초당)
ORDER 10, ORDER_INFO 6 (09:00~09:10은 3), MARKET_DATA 15, MARKET_DATA_CHART 20, ACCOUNT 1, ASSET 5. 429 응답 시 `Retry-After`만큼 대기.

## 매매 시 주의
- 미국 주식: **자동환전 없음**. 달러가 미리 있어야 함
- 미국 소수점 매수는 금액 주문(`orderAmount`)만, 정규장 시작~종료 1시간 전까지
- 국내 주문은 앱의 거래소 설정이 **통합(SOR)**이어야 함
- 레버리지·인버스 ETF는 앱에서 사전 요건(교육·위험 고지 등)을 먼저 완료해야 함 (`prerequisite-required`)
- 같은 종목에 반대 방향 미체결 주문이 있으면 409
- 소액 주문을 짧은 시간에 수백 건 반복하면 어뷰징으로 매매 제한 가능
- `clientOrderId`를 넣으면 10분 안 재요청 시 중복 주문 방지
- 조건주문(OCO)은 서버에서 감시 → PC가 꺼져도 손절·익절이 동작함

## 데이터 이용 정책
API 데이터는 본인 매매 목적으로만 사용. 제3자 배포 금지 → 실데이터가 들어간 대시보드는 외부에 공유하지 않음.
