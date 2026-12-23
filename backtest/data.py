"""국내 주식·ETF 일봉 (백테스트용, 네이버 금융 차트 서버의 수정주가, 종목당 최근 3000거래일).

상장폐지 종목도 폐지 전까지의 시세가 제공된다. 실전 매매는 토스증권 API 캔들을 쓴다.
"""
import json
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

CACHE = Path(__file__).resolve().parent.parent / "data" / "kr_daily"
URL = "https://fchart.stock.naver.com/sise.nhn?"
BENCHMARK = "069500"


def _fetch(code: str):
    q = urllib.parse.urlencode({"symbol": code, "timeframe": "day", "count": 3000, "requestType": 0})
    req = urllib.request.Request(URL + q, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        text = r.read().decode("euc-kr", errors="replace")
    name = re.search(r'name="([^"]*)"', text)
    rows = [x.split("|") for x in re.findall(r'<item data="([^"]+)"', text)]
    df = pd.DataFrame(rows, columns=["Date", "Open", "High", "Low", "Close", "Volume"])
    df["Date"] = pd.to_datetime(df["Date"])
    df = df.set_index("Date").apply(pd.to_numeric, errors="coerce")
    return (name.group(1) if name else ""), df


def download(codes, refresh=False, workers=6):
    CACHE.mkdir(parents=True, exist_ok=True)
    nf = CACHE / "_names.json"
    names = json.loads(nf.read_text()) if nf.exists() else {}

    def one(code):
        f = CACHE / f"{code}.csv"
        if f.exists() and not refresh and code in names:
            return code, None
        try:
            name, df = _fetch(code)
            df.to_csv(f)
            return code, name
        except Exception as e:
            return code, e

    with ThreadPoolExecutor(workers) as ex:
        for code, res in ex.map(one, codes):
            if isinstance(res, Exception):
                print(f"  받기 실패 {code}: {res}")
            elif res is not None:
                names[code] = res
    nf.write_text(json.dumps(names, ensure_ascii=False, indent=0))
    return names


def names():
    return json.loads((CACHE / "_names.json").read_text())


class Market:
    """날짜 x 종목 행렬. 거래가 없던 날(상장 전·거래정지·상장폐지 후)은 NaN."""

    def __init__(self, codes, start="2014-10-01", min_rows=250):
        frames = {}
        for c in codes:
            f = CACHE / f"{c}.csv"
            if not f.exists():
                continue
            df = pd.read_csv(f, index_col=0, parse_dates=True)
            df = df[(df["Open"] > 0) & (df["Close"] > 0) & (df["Volume"] > 0)]
            if len(df) >= min_rows:
                frames[c] = df
        cal = pd.read_csv(CACHE / f"{BENCHMARK}.csv", index_col=0, parse_dates=True).index
        cal = cal[cal >= start]
        self.dates, self.syms = cal, list(frames)
        self.col = {s: j for j, s in enumerate(self.syms)}
        get = lambda k: pd.DataFrame({s: frames[s][k] for s in self.syms}).reindex(cal)
        self.O, self.H, self.L, self.C, self.V = (get(k) for k in ("Open", "High", "Low", "Close", "Volume"))
        self.Cf = self.C.ffill()  # 지표 계산·평가용 (마지막 종가 유지)
        valid = self.C.notna().to_numpy()
        n = len(cal)
        self.last_valid = np.where(valid.any(0), n - 1 - valid[::-1].argmax(0), -1)
        self.eligible = pd.DataFrame(True, index=cal, columns=self.syms)

    def liquidity_filter(self, top=100, window=60):
        """전일까지의 60일 평균 거래대금 상위 top 종목만 신규 매수 대상 (시점별 유니버스)."""
        tv = (self.C * self.V).rolling(window, min_periods=window // 2).mean().shift(1)
        self.eligible = tv.rank(axis=1, ascending=False) <= top
        return self
