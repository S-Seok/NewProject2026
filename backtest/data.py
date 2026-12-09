"""국내 주식 일봉 데이터 (백테스트용, 네이버 금융 수정주가).

실전 매매에서는 토스증권 API 캔들을 쓰고, 이 모듈은 클라우드 백테스트에만 쓴다.
"""
from pathlib import Path

import pandas as pd

CACHE = Path(__file__).resolve().parent.parent / "data" / "kr_daily"

BENCHMARK = "069500"  # KODEX 200 (Buffett 기준선)

# 백테스트 유니버스: 현재 기준 유동성 큰 국내 대형·중형주.
# 주의: "지금 살아남은 대형주"라서 생존 편향이 있다 (결과가 실제보다 좋게 나올 수 있음).
UNIVERSE = {
    "005930": "삼성전자", "000660": "SK하이닉스", "005380": "현대차", "000270": "기아",
    "035420": "NAVER", "035720": "카카오", "051910": "LG화학", "006400": "삼성SDI",
    "005490": "POSCO홀딩스", "068270": "셀트리온", "105560": "KB금융", "055550": "신한지주",
    "086790": "하나금융지주", "012330": "현대모비스", "028260": "삼성물산", "066570": "LG전자",
    "003550": "LG", "034730": "SK", "096770": "SK이노베이션", "017670": "SK텔레콤",
    "030200": "KT", "032830": "삼성생명", "000810": "삼성화재", "009150": "삼성전기",
    "018260": "삼성에스디에스", "010130": "고려아연", "011170": "롯데케미칼", "009540": "HD한국조선해양",
    "010140": "삼성중공업", "042660": "한화오션", "012450": "한화에어로스페이스", "047810": "한국항공우주",
    "064350": "현대로템", "034020": "두산에너빌리티", "015760": "한국전력", "033780": "KT&G",
    "090430": "아모레퍼시픽", "097950": "CJ제일제당", "004020": "현대제철", "010950": "S-Oil",
    "011200": "HMM", "003670": "포스코퓨처엠", "086280": "현대글로비스", "024110": "기업은행",
    "138040": "메리츠금융지주", "036570": "엔씨소프트", "207940": "삼성바이오로직스", "128940": "한미약품",
    "000100": "유한양행", "086520": "에코프로", "196170": "알테오젠", "028300": "HLB",
    "263750": "펄어비스", "041510": "에스엠", "035900": "JYP Ent.", "058470": "리노공업",
    "039030": "이오테크닉스", "240810": "원익IPS",
}


def load(code: str, start: str = "2014-01-01", refresh: bool = False) -> pd.DataFrame:
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / f"{code}.csv"
    if f.exists() and not refresh:
        df = pd.read_csv(f, index_col=0, parse_dates=True)
    else:
        import FinanceDataReader as fdr

        df = fdr.DataReader(code, start)[["Open", "High", "Low", "Close", "Volume"]]
        df.to_csv(f)
    df = df[df.index >= start]
    # 거래정지 등으로 시가가 0인 날 제거
    return df[(df["Open"] > 0) & (df["Close"] > 0)]


def load_universe(start: str = "2014-01-01", refresh: bool = False) -> dict:
    out = {}
    for code in UNIVERSE:
        try:
            df = load(code, start, refresh)
            if len(df) > 300:
                out[code] = df
        except Exception as e:  # 네트워크·상장폐지 등
            print(f"  skip {code}: {e}")
    return out
