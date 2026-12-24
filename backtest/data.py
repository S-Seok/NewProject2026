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


YCACHE = CACHE.parent / "yahoo_div"
YURL = "https://query1.finance.yahoo.com/v8/finance/chart/{}?period1=1230768000&period2=4102444800&interval=1d&events=div"


def download_dividends(codes, refresh=False, workers=4):
    """야후 파이낸스에서 종목별 배당(분배금) 기록을 받는다: [[배당락일, 주당금액, 그날 야후 종가], ...].
    상장폐지 종목은 제공되지 않는다 (빈 목록으로 저장)."""
    YCACHE.mkdir(parents=True, exist_ok=True)

    def one(code):
        f = YCACHE / f"{code}.json"
        if f.exists() and not refresh:
            return
        out = []
        for suffix in (".KS", ".KQ"):
            try:
                req = urllib.request.Request(YURL.format(code + suffix), headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    res = json.loads(r.read())["chart"]["result"][0]
            except Exception:
                continue
            ts = res.get("timestamp") or []
            close = dict(zip(ts, res["indicators"]["quote"][0]["close"])) if ts else {}
            day = lambda t: pd.Timestamp(t + 9 * 3600, unit="s").strftime("%Y-%m-%d")
            cl = {day(t): c for t, c in close.items() if c}
            for d in (res.get("events") or {}).get("dividends", {}).values():
                out.append([day(d["date"]), d["amount"], cl.get(day(d["date"]))])
            break
        f.write_text(json.dumps(sorted(out)))

    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(one, codes))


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
        self.D = self._dividends()
        bench = pd.read_csv(CACHE / f"{BENCHMARK}.csv", index_col=0, parse_dates=True)["Close"]
        self.bench = bench.reindex(cal).ffill()   # 시장 국면 판단용 코스피200 ETF 종가

    def _dividends(self):
        """배당락일 x 종목의 주당 배당금 (네이버 수정주가 기준으로 환산). 기록이 없으면 0."""
        D = np.zeros(self.C.shape)
        for s, j in self.col.items():
            f = YCACHE / f"{s}.json"
            if not f.exists():
                continue
            for day, amt, yclose in json.loads(f.read_text()):
                i = self.dates.searchsorted(pd.Timestamp(day))
                if i >= len(self.dates) or (self.dates[i] - pd.Timestamp(day)).days > 7:
                    continue
                px = self.Cf.iat[i, j]
                if not px == px:
                    continue
                if yclose and yclose > 0:
                    k = px / yclose          # 두 데이터의 주가 기준(분할·증자 조정) 차이를 맞춘다
                    if 0.9 < k < 1.1:
                        k = 1.0
                    amt *= k
                if 0 < amt < 0.25 * px:      # 주가의 25%를 넘는 값은 오류로 보고 버린다
                    D[i, j] += amt
        return D

    def liquidity_filter(self, top=100, window=60):
        """전일까지의 60일 평균 거래대금 상위 top 종목만 신규 매수 대상 (시점별 유니버스)."""
        tv = (self.C * self.V).rolling(window, min_periods=window // 2).mean().shift(1)
        self.eligible = tv.rank(axis=1, ascending=False) <= top
        return self
