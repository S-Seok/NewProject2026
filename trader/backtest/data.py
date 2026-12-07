"""백테스트 데이터 읽기와 점검.

scripts/fetch_prices.py 가 만든 data/prices/*.csv 를 읽습니다.
- 가격: 분할만 반영된 실제 거래 가격(open/close). 분배금은 따로(*_div.csv) 받아 현금으로 처리합니다.
- adjclose: 분배금 재투자 가정 가격. 신호 계산(모멘텀)에만 씁니다.
"""
import bisect
import csv
from pathlib import Path


class Series:
    def __init__(self, name, currency, dates, opens, closes, adjs, divs):
        self.name = name
        self.currency = currency
        self.dates = dates
        self.open = opens
        self.close = closes
        self.adj = adjs
        self.divs = divs  # {ex_date: 1주당 분배금}
        self.index = {d: i for i, d in enumerate(dates)}
        self.fixes = []

    def idx_on_or_before(self, d):
        """d 이하 마지막 거래일의 인덱스 (없으면 -1)."""
        return bisect.bisect_right(self.dates, d) - 1

    def trades_on(self, d):
        return d in self.index

    def is_month_end(self, d):
        """d 가 이 종목 달력에서 그달 마지막 거래일인지 (거래소 달력은 미리 알 수 있는 정보)."""
        i = self.index.get(d)
        if i is None:
            return False
        if i + 1 >= len(self.dates):
            return True
        return self.dates[i + 1][:7] != d[:7]


def _days(a, b):
    import datetime as dt
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def _f(x):
    return float(x) if x not in ("", "None", None) else None


def load_series(prices_dir, name, currency, spike_limit=0.10):
    p = Path(prices_dir)
    rows = []
    with open(p / f"{name}.csv") as f:
        for r in csv.DictReader(f):
            c = _f(r["close"])
            if c is None or c <= 0:
                continue
            o = _f(r["open"])
            if o is None or o <= 0:
                o = c
            a = _f(r["adjclose"]) or c
            rows.append([r["date"], o, c, a])
    divs = {}
    dpath = p / f"{name}_div.csv"
    if dpath.exists():
        with open(dpath) as f:
            for r in csv.DictReader(f):
                divs[r["ex_date"]] = divs.get(r["ex_date"], 0.0) + float(r["amount"])
    dates = [r[0] for r in rows]
    # 배당락일이 휴일로 찍혀 오는 경우(야후 시간대 문제) 그 다음 거래일로 옮김
    moved = {}
    for d, amt in divs.items():
        i = bisect.bisect_left(dates, d)
        # 7일 넘게 떨어진 날로는 옮기지 않음 (시세가 빠진 구간의 분배금은 버림)
        if i < len(dates) and _days(d, dates[i]) <= 7:
            moved[dates[i]] = moved.get(dates[i], 0.0) + amt
    s = Series(name, currency, dates, [r[1] for r in rows],
               [r[2] for r in rows], [r[3] for r in rows], moved)
    _fix_spikes(s, spike_limit)
    _fix_bad_opens(s)
    return s


def _fix_spikes(s, limit):
    """하루만 튀었다가 다음 날 제자리로 돌아오는 값(데이터 오류)을 앞뒤 평균으로 고침. 고친 내역은 s.fixes 에 남김."""
    c = s.close
    for i in range(1, len(c) - 1):
        up = c[i] / c[i - 1] - 1
        back = c[i + 1] / c[i] - 1
        if abs(up) > limit and abs(back) > limit * 0.8 and up * back < 0 and abs(c[i + 1] / c[i - 1] - 1) < limit / 3:
            new = (c[i - 1] + c[i + 1]) / 2
            ratio = new / c[i]
            s.fixes.append((s.dates[i], "close", c[i], new))
            c[i] = new
            s.adj[i] *= ratio
            s.open[i] = min(max(s.open[i], min(c[i - 1], c[i + 1])), max(c[i - 1], c[i + 1]))


def _fix_bad_opens(s):
    """시가가 0이거나 종가와 터무니없이 다르면(±25% 초과) 종가로 대신함."""
    for i, (o, c) in enumerate(zip(s.open, s.close)):
        if o <= 0 or abs(o / c - 1) > 0.25:
            s.fixes.append((s.dates[i], "open", o, c))
            s.open[i] = c


class FX:
    """원/달러 환율 (1달러당 원). 그날 값이 없으면 직전 값 사용."""

    def __init__(self, dates, values):
        self.dates = dates
        self.values = values

    def on(self, d):
        i = bisect.bisect_right(self.dates, d) - 1
        if i < 0:
            return self.values[0]
        return self.values[i]


def load_fx(prices_dir):
    p = Path(prices_dir)
    pts = {}
    fred = p / "fx_usdkrw_fred.csv"
    if fred.exists():
        with open(fred) as f:
            for r in csv.DictReader(f):
                pts[r["date"]] = float(r["krw_per_usd"])
    # FRED가 늦게 갱신되는 최근 구간만 야후 값으로 메움 (깨진 값 500 미만/3000 초과는 버림)
    yahoo = p / "KRW_X.csv"
    if yahoo.exists():
        last_fred = max(pts) if pts else ""
        with open(yahoo) as f:
            for r in csv.DictReader(f):
                v = _f(r["close"])
                if v and 500 < v < 3000 and r["date"] > last_fred:
                    pts[r["date"]] = v
    ds = sorted(pts)
    return FX(ds, [pts[d] for d in ds])
