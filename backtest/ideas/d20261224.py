"""2026-12-24 조사분 (1차 묶음). 소액 계좌·세금 제약을 반영한 아이디어 위주.

국내 주식형 ETF는 매도 거래세와 매매차익 과세가 없어, 기계적 매매의 비용이 가장 낮다.
"""
import numpy as np

from ..strategies import Connors, Minervini, NON_EQUITY_ETFS, Strategy
from ..universe import SECTOR_ETFS


class SectorMomentum(Strategy):
    """업종 ETF 상대 모멘텀 (멥 파버의 업종 순환 연구). 매월 첫 거래일, 국내 업종 ETF 중
    3개월 수익률 상위 3개를 같은 금액으로 보유. 수익률이 0 이하인 자리는 현금."""
    name, investor, slots, sell_tax = "KR-SectorMomentum", "멥 파버 (업종 순환)", 3, 0.0
    only = SECTOR_ETFS

    def setup(self, M):
        self.mom = M.Cf.pct_change(63, fill_method=None).shift(1).to_numpy()

    def on_day(self, i, pf):
        if not self.month_start[i]:
            return
        ok = self.elig[i] & ~np.isnan(self.mom[i]) & ~np.isnan(self.O[i]) & (self.mom[i] > 0)
        js = np.nonzero(ok)[0]
        target = list(js[np.argsort(self.mom[i, js])[::-1]][: self.slots])
        for j in list(pf.positions):
            if j not in target and self.O[i, j] == self.O[i, j]:
                pf.sell(j, self.O[i, j], i, "rank_out")
        for j in target:
            pf.buy(j, self.O[i, j], self.equity_prev / self.slots, i)


class TurnOfMonth(Strategy):
    """월말월초 효과. KODEX 200을 매월 마지막 거래일 시가에 사서 다음 달 3번째 거래일 종가에 판다.
    (거래일 달력은 미리 알 수 있으므로 미래 정보가 아니다.)"""
    name, investor, slots, sell_tax = "KR-TurnOfMonth", "월말월초 효과 (계절성)", 1, 0.0
    only = ["069500"]

    def setup(self, M):
        d = M.dates
        self.last_day = np.r_[d.month[1:] != d.month[:-1], False]
        dom = np.zeros(len(d), int)        # 그 달의 몇 번째 거래일인지
        for i in range(len(d)):
            dom[i] = 1 if i == 0 or d[i].month != d[i - 1].month else dom[i - 1] + 1
        self.dom, self.j = dom, M.col["069500"]

    def on_day(self, i, pf):
        j = self.j
        if self.last_day[i] and j not in pf.positions:
            pf.buy(j, self.O[i, j], pf.cash, i)
        elif j in pf.positions and self.dom[i] >= 3 and not self.last_day[i] and self.C[i, j] == self.C[i, j]:
            pf.sell(j, self.C[i, j], i, "day3_close")


class DividendTrend(Strategy):
    """고배당 ETF + 추세 필터. 매월 첫 거래일, PLUS 고배당주의 전일 종가가 200일선 위면 보유,
    아래면 KODEX 국고채3년으로 대피."""
    name, investor, slots, sell_tax = "KR-DividendTrend", "고배당 + 추세 필터", 1, 0.0
    only = ["161510", "114260"]
    gain_tax_syms = NON_EQUITY_ETFS

    def setup(self, M):
        c = M.Cf["161510"]
        self.up = (c > c.rolling(200).mean()).shift(1, fill_value=False).to_numpy()
        self.a, self.b = M.col["161510"], M.col["114260"]

    def on_day(self, i, pf):
        if not self.month_start[i]:
            return
        target = self.a if self.up[i] else self.b
        if target in pf.positions or self.O[i, target] != self.O[i, target]:
            return
        for j in list(pf.positions):
            pf.sell(j, self.O[i, j], i, "switch")
        pf.buy(target, self.O[i, target], pf.cash, i)


class LowVol(Strategy):
    """저변동성 (로버트 하우겐의 저변동성 이상 현상). 분기 첫 거래일(1·4·7·10월),
    매수 대상 중 1년 일간 변동성이 가장 낮은 10종목을 같은 금액으로 보유."""
    name, investor, slots = "KR-LowVol", "로버트 하우겐", 10

    def setup(self, M):
        self.vol = M.Cf.pct_change(fill_method=None).rolling(252, min_periods=200).std().shift(1).to_numpy()
        self.q_start = self.month_start & np.isin(M.dates.month, [1, 4, 7, 10])

    def on_day(self, i, pf):
        if not self.q_start[i]:
            return
        budget = self.equity_prev / self.slots
        ok = self.elig[i] & ~np.isnan(self.vol[i]) & (self.O[i] * 1.001 <= budget)
        js = np.nonzero(ok)[0]
        target = list(js[np.argsort(self.vol[i, js])][: self.slots])
        for j in list(pf.positions):
            if j not in target and self.O[i, j] == self.O[i, j]:
                pf.sell(j, self.O[i, j], i, "rebalance")
        for j in target:
            pf.buy(j, self.O[i, j], budget, i)


class MinerviniRegime(Minervini):
    """Minervini 트렌드 템플릿 + 시장 국면 필터. 코스피200 ETF의 전일 종가가 200일선 위일 때만 신규 매수.
    보유 종목 8개 (4개 집중은 한두 종목에 성적이 좌우됐음)."""
    name, investor, slots = "KR-Minervini-Regime", "마크 미너비니 + 시장 필터", 8

    def setup(self, M):
        super().setup(M)
        up = (M.bench > M.bench.rolling(200).mean()).shift(1, fill_value=False).to_numpy()
        self.sig = self.sig & up[:, None]


class ConnorsETF(Connors):
    """Connors RSI(2) 눌림목을 국내 업종 ETF에 적용 (거래세·차익 과세 없음). 2개 보유."""
    name, investor, slots, sell_tax = "KR-Connors-ETF", "래리 코너스 (ETF)", 2, 0.0
    only = SECTOR_ETFS


IDEAS = [(SectorMomentum, "etf"), (TurnOfMonth, "etf"), (DividendTrend, "etf"),
         (LowVol, "stock"), (MinerviniRegime, "stock"), (ConnorsETF, "etf")]
