"""국내 전략 에이전트 (유명 투자자의 공개 원칙을 단순화한 규칙. 실제 그 투자자의 매매와 같지 않음).

파라미터는 원전의 표준값을 그대로 쓰고 최적화하지 않는다 (과최적화 방지).
"""
import math

import pandas as pd

from .indicators import atr, rsi, sma


def _v(df, col, i):
    x = df[col].iat[i]
    return x if x == x else None


class Strategy:
    name = "base"
    slots = 3

    def prepare(self, data, calendar):
        self.ind = {s: self.indicators(df) for s, df in data.items()}

    def indicators(self, df):
        return pd.DataFrame(index=df.index)

    def slot_budget(self, pf, data, i):
        eq = pf.cash + sum(p.shares * (self.marks.get(s) or p.entry_px) for s, p in pf.positions.items())
        return eq / self.slots


class Williams(Strategy):
    """변동성 돌파 (래리 윌리엄스).
    목표가 = 오늘 시가 + 전일 (고가-저가) x 0.5. 장중 고가가 목표가에 닿으면 목표가에 매수(장중 체결).
    시가가 전일까지의 5일 이동평균 위일 때만. 다음 날 시가에 매도."""
    name, investor, slots, k = "KR-Williams", "래리 윌리엄스", 3, 0.5

    def indicators(self, df):
        out = pd.DataFrame(index=df.index)
        out["target"] = df["Open"] + self.k * (df["High"] - df["Low"]).shift(1)
        out["ma5"] = sma(df["Close"], 5).shift(1)
        out["mom"] = (df["Close"] / sma(df["Close"], 20)).shift(1)
        return out

    def on_day(self, i, date, pf, data):
        for s in list(pf.positions):
            o = _v(data[s], "Open", i)
            if o:
                pf.sell(s, o, i, date, "next_open")
        budget = self.slot_budget(pf, data, i)
        cands = []
        for s, df in data.items():
            ind = self.ind[s]
            o, h, tg, m5, mom = _v(df, "Open", i), _v(df, "High", i), _v(ind, "target", i), _v(ind, "ma5", i), _v(ind, "mom", i)
            if None in (o, h, tg, m5, mom) or tg <= o:
                continue
            if o > m5 and h >= tg:
                cands.append((mom, s, tg))
        for _, s, tg in sorted(cands, reverse=True)[: self.slots]:
            pf.buy(s, tg, budget, i, date)


class WilliamsETF(Williams):
    """변동성 돌파를 개별 주식 대신 국내 주식형 ETF에 적용 (국내 자동매매에서 흔한 방식).
    국내 주식형 ETF는 매도 시 증권거래세가 없어 매일 사고파는 전략의 비용 부담이 크게 줄어든다.
    레버리지 ETF는 기본예탁금 1천만 원 요건이 있어 제외."""
    name, slots, sell_tax = "KR-Williams-ETF", 2, 0.0
    universe = {"069500": "KODEX 200", "229200": "KODEX 코스닥150", "091160": "KODEX 반도체",
                "091170": "KODEX 은행", "102970": "KODEX 증권"}


class Turtle(Strategy):
    """20일 돌파 추세추종 (리처드 데니스, 터틀 시스템1 단순화).
    전일 종가가 직전 20일 최고가를 넘으면 오늘 시가 매수. 수량: 계좌 1% 위험 / ATR, 종목당 최대 25%.
    전일 종가가 직전 10일 최저가 아래거나 진입가-2ATR 아래면 오늘 시가 매도."""
    name, investor, slots = "KR-Turtle", "리처드 데니스", 4

    def indicators(self, df):
        out = pd.DataFrame(index=df.index)
        out["hh20"] = df["High"].rolling(20).max().shift(1)
        out["ll10"] = df["Low"].rolling(10).min().shift(1)
        out["atr"] = atr(df, 20)
        out["roc"] = df["Close"].pct_change(20, fill_method=None)
        return out

    def on_day(self, i, date, pf, data):
        if i == 0:
            return
        for s in list(pf.positions):
            df, ind, p = data[s], self.ind[s], pf.positions[s]
            c, ll, o = _v(df, "Close", i - 1), _v(ind, "ll10", i - 1), _v(df, "Open", i)
            if o and c and ((ll and c < ll) or c < p.stop):
                pf.sell(s, o, i, date, "exit_10d_low_or_stop")
        free = self.slots - len(pf.positions)
        if free <= 0:
            return
        eq = self.slot_budget(pf, data, i) * self.slots
        cands = []
        for s, df in data.items():
            if s in pf.positions:
                continue
            ind = self.ind[s]
            c, hh, a, roc, o = _v(df, "Close", i - 1), _v(ind, "hh20", i - 1), _v(ind, "atr", i - 1), _v(ind, "roc", i - 1), _v(df, "Open", i)
            if None in (c, hh, a, roc, o) or a <= 0:
                continue
            if c > hh:
                cands.append((roc, s, o, a))
        for _, s, o, a in sorted(cands, reverse=True)[:free]:
            budget = min(0.01 * eq / a * o, 0.25 * eq)
            pf.buy(s, o, budget, i, date, stop=o - 2 * a)


class Minervini(Strategy):
    """트렌드 템플릿 (마크 미너비니) 단순화.
    전일 기준 종가>50일>150일>200일선, 200일선이 한 달 전보다 높음, 52주 저점 대비 +30% 이상,
    52주 고점 대비 -25% 이내, 12개월 수익률 상위 30% 이면서 20일 고점 돌파 → 오늘 시가 매수.
    전일 종가가 50일선 아래거나 진입가 -8% 아래면 오늘 시가 매도."""
    name, investor, slots = "KR-Minervini", "마크 미너비니", 4

    def indicators(self, df):
        c = df["Close"]
        out = pd.DataFrame(index=df.index)
        out["ma50"], out["ma150"], out["ma200"] = sma(c, 50), sma(c, 150), sma(c, 200)
        out["ma200_1m"] = out["ma200"].shift(21)
        out["lo52"], out["hi52"] = c.rolling(252).min(), c.rolling(252).max()
        out["hh20"] = df["High"].rolling(20).max().shift(1)
        out["r12"] = c.pct_change(252, fill_method=None)
        return out

    def prepare(self, data, calendar):
        super().prepare(data, calendar)
        r12 = pd.DataFrame({s: self.ind[s]["r12"] for s in data})
        self.rs = r12.rank(axis=1, pct=True)

    def on_day(self, i, date, pf, data):
        if i == 0:
            return
        for s in list(pf.positions):
            df, ind, p = data[s], self.ind[s], pf.positions[s]
            c, m50, o = _v(df, "Close", i - 1), _v(ind, "ma50", i - 1), _v(df, "Open", i)
            if o and c and ((m50 and c < m50) or c < p.entry_px * 0.92):
                pf.sell(s, o, i, date, "below_ma50_or_-8%")
        free = self.slots - len(pf.positions)
        if free <= 0:
            return
        budget = self.slot_budget(pf, data, i)
        cands = []
        for s, df in data.items():
            if s in pf.positions:
                continue
            ind = self.ind[s]
            vals = [_v(df, "Close", i - 1)] + [_v(ind, k, i - 1) for k in ("ma50", "ma150", "ma200", "ma200_1m", "lo52", "hi52", "hh20")]
            o, rs = _v(df, "Open", i), self.rs[s].iat[i - 1]
            if None in vals or not o or rs != rs:
                continue
            c, m50, m150, m200, m200b, lo, hi, hh = vals
            if c > m50 > m150 > m200 and m200 > m200b and c >= 1.3 * lo and c >= 0.75 * hi and rs >= 0.7 and c > hh:
                cands.append((rs, s, o))
        for _, s, o in sorted(cands, reverse=True)[:free]:
            pf.buy(s, o, budget, i, date)


class Connors(Strategy):
    """RSI(2) 눌림목 (래리 코너스).
    종가가 200일선 위이고 RSI(2) < 10 이면 그날 종가 근처에 매수(15:20 동시호가 주문 가정).
    종가가 5일선 위로 올라오거나 10거래일이 지나면 그날 종가에 매도."""
    name, investor, slots = "KR-Connors", "래리 코너스", 4

    def indicators(self, df):
        c = df["Close"]
        out = pd.DataFrame(index=df.index)
        out["ma200"], out["ma5"], out["rsi2"] = sma(c, 200), sma(c, 5), rsi(c, 2)
        return out

    def on_day(self, i, date, pf, data):
        for s in list(pf.positions):
            df, ind, p = data[s], self.ind[s], pf.positions[s]
            c, m5 = _v(df, "Close", i), _v(ind, "ma5", i)
            if c and ((m5 and c > m5) or i - p.entry_i >= 10):
                pf.sell(s, c, i, date, "above_ma5_or_10d")
        free = self.slots - len(pf.positions)
        if free <= 0:
            return
        budget = self.slot_budget(pf, data, i)
        cands = []
        for s, df in data.items():
            if s in pf.positions:
                continue
            ind = self.ind[s]
            c, m200, r = _v(df, "Close", i), _v(ind, "ma200", i), _v(ind, "rsi2", i)
            if None in (c, m200, r):
                continue
            if c > m200 and r < 10:
                cands.append((r, s, c))
        for _, s, c in sorted(cands)[:free]:
            pf.buy(s, c, budget, i, date)


class Buffett(Strategy):
    """기준선: 코스피200 ETF(KODEX 200)를 첫날 사서 보유. 분배금은 반영하지 않음."""
    name, investor, slots = "KR-Buffett", "워런 버핏", 1

    def on_day(self, i, date, pf, data):
        if not pf.positions:
            o = _v(data["069500"], "Open", i)
            if o:
                pf.buy("069500", o, pf.cash, i, date)


ALL = [Williams, WilliamsETF, Turtle, Minervini, Connors]
