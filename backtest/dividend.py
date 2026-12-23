"""배당 전략 에이전트와 배당 ETF 보유 평가.

배당 정보의 시점: 회계연도 창을 5월~다음 해 4월로 잡고(12월 결산 배당과 2~4월 배당기준일 모두 포함),
그 합계를 5월 첫 거래일부터 '알려진 값'으로 쓴다. 배당금은 세후(15.4%)로 배당락일에 입금된다고 가정한다.
"""
import json

import numpy as np
import pandas as pd

from . import data as D
from .strategies import Strategy


def _fy(dates):
    return np.where(dates.month <= 4, dates.year, dates.year + 1)


class DividendBase(Strategy):
    slots = 10

    def setup(self, M):
        dates = M.dates
        # 수익률 계산용: 네이버 주가 기준 배당 (2014-10 이후)
        y = pd.DataFrame(M.D, index=dates, columns=M.syms).groupby(_fy(dates)).sum()
        # 이력 판정용: 야후 원자료 (2009년 이후, 같은 종목 안에서는 기준이 일관됨)
        raw = {}
        for s in M.syms:
            f = D.YCACHE / f"{s}.json"
            rows = json.loads(f.read_text()) if f.exists() else []
            ser = pd.Series({pd.Timestamp(d): a for d, a, _ in rows}, dtype=float)
            raw[s] = ser.groupby(_fy(ser.index)).sum() if len(ser) else pd.Series(dtype=float)
        raw = pd.DataFrame(raw).reindex(range(2009, dates.year.max() + 2)).fillna(0.0)
        known = np.where(dates.month >= 5, dates.year, dates.year - 1)   # 그날 기준 확정된 최근 회계연도
        self.known = known
        self.dps = y.reindex(known).fillna(0.0).to_numpy()               # 날짜 x 종목: 확정 연간 배당
        self.hist = [raw.reindex(known - k).fillna(0.0).to_numpy() for k in range(5)]   # 0=최근, 4=4년 전
        self.yld = self.dps / M.Cf.shift(1).to_numpy()                   # 전일 종가 기준 배당수익률
        self.may_start = self.month_start & (dates.month == 5)
        self.extra(M)

    def extra(self, M):
        pass

    def fill(self, i, pf, ranked, budget):
        """순위대로 사되, 예산으로 1주도 못 사는 종목은 건너뛴다 (소액 계좌 제약)."""
        for j in ranked:
            if len(pf.positions) >= self.slots:
                break
            pf.buy(j, self.O[i, j], budget, i)

    def ranked(self, i, ok, score):
        js = np.nonzero(ok & self.elig[i] & ~np.isnan(self.O[i]) & ~np.isnan(score))[0]
        return list(js[np.argsort(score[js])[::-1]])

    def rebalance(self, i, pf, ok, score):
        budget = self.equity_prev / self.slots
        ranked = [j for j in self.ranked(i, ok, score) if self.O[i, j] * 1.001 <= budget]
        target = set(ranked[: self.slots])
        for j in list(pf.positions):
            if j not in target and self.O[i, j] == self.O[i, j]:
                pf.sell(j, self.O[i, j], i, "rebalance")
        self.fill(i, pf, ranked, budget)


class OHiggins(DividendBase):
    """고배당 (마이클 오히긴스의 '다우의 개') 국내판.
    매년 5월 첫 거래일, 매수 대상 중 확정 배당수익률 상위 10종목을 같은 금액으로 보유하고 1년 뒤 교체."""
    name, investor = "KR-OHiggins", "마이클 오히긴스"

    def on_day(self, i, pf):
        if self.may_start[i]:
            self.rebalance(i, pf, self.yld[i] > 0, self.yld[i])


class Miller(DividendBase):
    """배당 성장 (로웰 밀러: 우량 + 배당수익률 + 배당 성장) 단순화.
    3년 연속 배당을 줄이지 않았고 3년 전보다 늘었으며 배당수익률 2% 이상인 종목 중
    '배당수익률 + 3년 배당 성장률(연 30% 상한)' 상위 10종목. 매년 5월 교체."""
    name, investor = "KR-Miller", "로웰 밀러"

    def on_day(self, i, pf):
        if not self.may_start[i]:
            return
        h = [x[i] for x in self.hist]
        with np.errstate(divide="ignore", invalid="ignore"):
            growth = np.minimum((h[0] / h[3]) ** (1 / 3) - 1, 0.30)
        ok = (h[0] >= h[1]) & (h[1] >= h[2]) & (h[2] >= h[3]) & (h[3] > 0) & (h[0] > h[3]) & (self.yld[i] >= 0.02)
        self.rebalance(i, pf, ok, self.yld[i] + growth)


class Weiss(DividendBase):
    """배당수익률 밴드 (제럴딘 와이스) 단순화.
    5년 연속 배당을 줄이지 않은 종목만 대상. 현재 배당수익률이 그 종목의 최근 2년 범위에서 상위 20%(주가가 쌈)면
    매월 첫 거래일에 매수, 하위 20%(주가가 비쌈)로 내려오거나 배당을 줄이면 매도. 최대 10종목."""
    name, investor = "KR-Weiss", "제럴딘 와이스"

    def extra(self, M):
        y = pd.DataFrame(self.yld, index=M.dates).where(lambda d: d > 0)
        self.pct = y.rolling(504, min_periods=378).rank(pct=True).to_numpy()

    def on_day(self, i, pf):
        if not self.month_start[i]:
            return
        h = [x[i] for x in self.hist]
        quality = (h[0] >= h[1]) & (h[1] >= h[2]) & (h[2] >= h[3]) & (h[3] >= h[4]) & (h[4] > 0)
        for j in list(pf.positions):
            if self.O[i, j] == self.O[i, j] and (self.pct[i, j] <= 0.2 or h[0][j] < h[1][j]):
                pf.sell(j, self.O[i, j], i, "overvalued_or_cut")
        budget = self.equity_prev / self.slots
        ranked = [j for j in self.ranked(i, quality & (self.pct[i] >= 0.8), self.yld[i]) if j not in pf.positions]
        self.fill(i, pf, ranked, budget)


def hold(code, label):
    """ETF(또는 종목) 하나를 사서 보유하고, 받은 분배금은 매월 첫 거래일에 재투자."""

    class Hold(Strategy):
        name, investor, slots, sell_tax = label, "보유", 1, 0.0
        only = [code]

        def on_day(self, i, pf):
            j = self.M.col[code]
            o = self.O[i, j]
            if o != o:
                return
            if j not in pf.positions:
                pf.buy(j, o, pf.cash, i)
            elif self.month_start[i] and pf.cash >= o * 1.002:
                p = pf.positions[j]
                n = int(pf.cash // (o * 1.00065))
                p.shares += n
                p.cost += n * o * 1.00065
                pf.cash -= n * o * 1.00065

    return Hold


DIVIDEND_STOCK = [OHiggins, Miller, Weiss]
