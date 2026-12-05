"""토스증권 Open API 연결 시험 (조회 전용, 주문은 절대 내지 않음).

실행: python scripts/toss_connection_test.py
필요: 프로젝트 폴더의 .env 파일에 TOSS_CLIENT_ID, TOSS_CLIENT_SECRET
외부 패키지 없이 Python 3.9+ 표준 라이브러리만 사용합니다.
"""
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://openapi.tossinvest.com"
ROOT = Path(__file__).resolve().parent.parent


def load_env():
    env_path = ROOT / ".env"
    if not env_path.exists():
        sys.exit(f"[실패] {env_path} 파일이 없습니다. .env.example 을 복사해 .env 로 만들고 키를 넣어 주세요.")
    env = {}
    for line in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("TOSS_CLIENT_ID", "TOSS_CLIENT_SECRET"):
        if not env.get(k):
            sys.exit(f"[실패] .env 에 {k} 값이 비어 있습니다.")
    return env


def call(method, path, token=None, params=None, form=None):
    url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
    data, headers = None, {"Accept": "application/json"}
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        try:
            body = json.loads(body)
        except ValueError:
            pass
        return e.code, body


def explain(status, body):
    text = json.dumps(body, ensure_ascii=False)
    hints = {
        "invalid_client": "client_id 또는 client_secret 이 틀렸습니다. 앞뒤 공백이 없는지 확인하세요.",
        "access_denied": "허용 IP 에 이 PC 의 공인 IP 가 등록되지 않았습니다. '내 IP' 를 다시 확인하세요.",
        "ip-not-allowed": "허용 IP 에 이 PC 의 공인 IP 가 등록되지 않았습니다. '내 IP' 를 다시 확인하세요.",
        "token-revoked": "다른 곳에서 새 토큰을 발급받아 이 토큰이 무효가 됐습니다. 다시 실행하세요.",
    }
    for key, msg in hints.items():
        if key in text:
            return f"{status} → {msg}"
    return f"{status} → {text[:300]}"


def main():
    env = load_env()
    print("1) 토큰 발급 ...", end=" ")
    st, body = call("POST", "/oauth2/token", form={
        "grant_type": "client_credentials",
        "client_id": env["TOSS_CLIENT_ID"],
        "client_secret": env["TOSS_CLIENT_SECRET"],
    })
    if st != 200 or "access_token" not in body:
        sys.exit("[실패] " + explain(st, body))
    token = body["access_token"]
    print(f"성공 (유효 {int(body.get('expires_in', 0)) // 3600}시간)")

    print("2) 계좌 목록 ...", end=" ")
    st, body = call("GET", "/api/v1/accounts", token)
    if st != 200:
        sys.exit("[실패] " + explain(st, body))
    accts = body.get("result", [])
    print(f"성공, {len(accts)}개")
    for a in accts:
        no = str(a.get("accountNo", ""))
        print(f"   - accountSeq={a.get('accountSeq')}  유형={a.get('accountType')}  번호=****{no[-4:]}")

    print("3) 현재가 (삼성전자 005930, Apple AAPL) ...", end=" ")
    st, body = call("GET", "/api/v1/prices", token, {"symbols": "005930,AAPL"})
    if st != 200:
        sys.exit("[실패] " + explain(st, body))
    print("성공")
    for p in body.get("result", []):
        print(f"   - {p.get('symbol')}: {p.get('lastPrice')} {p.get('currency')} ({p.get('timestamp')})")

    print("4) 일봉 5개 (005930) ...", end=" ")
    st, body = call("GET", "/api/v1/candles", token, {"symbol": "005930", "interval": "1d", "count": 5})
    if st != 200:
        sys.exit("[실패] " + explain(st, body))
    print("성공")
    for c in body.get("result", {}).get("candles", []):
        print(f"   - {c.get('timestamp', '')[:10]}  시가 {c.get('openPrice')}  종가 {c.get('closePrice')}  거래량 {c.get('volume')}")

    print("\n✅ 연결 시험 통과. 주문은 내지 않았습니다.")


if __name__ == "__main__":
    main()
