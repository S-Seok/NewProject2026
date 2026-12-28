"""2026-12-28 조사분. 연구 방향: 상승 종목 비율(시장 폭) 필터 모멘텀의 낙폭 관리.

12-25 조사에서 '200일선 위 종목 비율 50% 이상일 때만 모멘텀'이 수익 기준은 통과했으나
학습 구간 낙폭(-44%)으로 탈락했다. 오늘은 낙폭을 줄이는 서로 다른 구조의 규칙을 시험한다.
"""
import numpy as np

from ..strategies import Driehaus, Minervini, Strategy
from ..universe import SECTOR_ETFS


def _breadth(M, cols=None):
    """전일 기준 200일선 위 종목 비율."""
    c = M.Cf if cols is None else M.Cf[cols]
    el = M.eligible if cols is None else c.notna() & c.rolling(200).mean().notna()
    above = (c > c.rolling(200).mean()) & el
    return (above.sum(axis=1) / el.sum(axis=1).clip(lower=1)).shift(1, fill_value=0.0).to_numpy()


def _sell_all(self, i, pf, why):
    for j in list(pf.positions):
        if self.O[i, j] == self.O[i, j]:
            pf.sell(j, self.O[i, j], i, why)


class BreadthDailyExit(Driehaus):
    """시장 폭 모멘텀 + 매일 점검. 진입은 매월 첫 거래일(시장 폭 50% 이상일 때),
    보유 중 어느 날이든 시장 폭이 50% 아래로 내려가면 다음 날 시가에 전량 매도하고 다음 달까지 쉰다."""
    name, investor = "KR-Breadth-DailyExit", "시장 폭 모멘텀 (매일 점검)"

    def setup(self, M):
        super().setup(M)
        self.br, self.active = _breadth(M), False

    def on_day(self, i, pf):
        if self.br[i] < 0.5:
            self.active = False
            return _sell_all(self, i, pf, "breadth_off")
        if self.month_start[i]:
            self.active = True
        if self.active:
            super().on_day(i, pf)


class BreadthPortfolioStop(Driehaus):
    """시장 폭 모멘텀 + 계좌 단위 손절. 매월 첫 거래일 시장 폭 50% 이상일 때만 운용.
    계좌 평가액이 이번 운용 구간의 최고점에서 15% 내려가면 전량 매도하고 다음 달 첫 거래일까지 쉰다."""
    name, investor = "KR-Breadth-PortfolioStop", "시장 폭 모멘텀 (계좌 손절 -15%)"

    def setup(self, M):
        super().setup(M)
        self.br, self.halt, self.peak = _breadth(M), False, 0.0

    def on_day(self, i, pf):
        if self.month_start[i]:
            self.halt, self.peak = False, self.equity_prev
            if self.br[i] < 0.5:
                return _sell_all(self, i, pf, "breadth_off")
        self.peak = max(self.peak, self.equity_prev)
        if not self.halt and pf.positions and self.equity_prev < 0.85 * self.peak:
            self.halt = True
            return _sell_all(self, i, pf, "portfolio_stop")
        if not self.halt:
            super().on_day(i, pf)


class BreadthTrailing(Driehaus):
    """시장 폭 모멘텀 + 종목별 추적 손절, 8종목 분산. 매월 첫 거래일 시장 폭 50% 이상일 때만 운용.
    보유 종목의 전일 종가가 매수 후 최고 종가에서 20% 내려가면 오늘 시가에 매도."""
    name, investor, slots = "KR-Breadth-Trailing", "시장 폭 모멘텀 (추적 손절, 8종목)", 8

    def setup(self, M):
        super().setup(M)
        self.br, self.hi = _breadth(M), {}

    def on_day(self, i, pf):
        if i == 0:
            return
        if self.month_start[i] and self.br[i] < 0.5:
            return _sell_all(self, i, pf, "breadth_off")
        self.hi = {j: h for j, h in self.hi.items() if j in pf.positions}
        for j in list(pf.positions):
            c = self.Cf[i - 1, j]
            self.hi[j] = max(self.hi.get(j, pf.positions[j].entry_px), c)
            if c < 0.8 * self.hi[j] and self.O[i, j] == self.O[i, j]:
                pf.sell(j, self.O[i, j], i, "trail_-20%")
        super().on_day(i, pf)


class MinerviniBreadth(Minervini):
    """Minervini 트렌드 템플릿 + 시장 폭 필터, 8종목. 전일 기준 200일선 위 종목 비율이 50% 이상인 날에만 신규 매수."""
    name, investor, slots = "KR-Minervini-Breadth", "마크 미너비니 + 시장 폭", 8

    def setup(self, M):
        super().setup(M)
        self.sig = self.sig & (_breadth(M) >= 0.5)[:, None]


class SectorBreadthMomentum(Strategy):
    """업종 ETF 모멘텀 + 업종 폭 필터. 매월 첫 거래일, 업종 ETF 중 200일선 위 비율이 50% 이상이면
    6개월 수익률 상위 3개를 같은 금액으로 보유, 아니면 전량 현금. (거래세·차익 과세 없음)"""
    name, investor, slots, sell_tax = "KR-Sector-Breadth", "업종 ETF 모멘텀 + 업종 폭", 3, 0.0
    only = SECTOR_ETFS

    def setup(self, M):
        self.br = _breadth(M, SECTOR_ETFS)
        self.mom = M.Cf.pct_change(126, fill_method=None).shift(1).to_numpy()

    def on_day(self, i, pf):
        if not self.month_start[i]:
            return
        if self.br[i] < 0.5:
            return _sell_all(self, i, pf, "breadth_off")
        ok = self.elig[i] & ~np.isnan(self.mom[i]) & ~np.isnan(self.O[i])
        js = np.nonzero(ok)[0]
        target = list(js[np.argsort(self.mom[i, js])[::-1]][: self.slots])
        for j in list(pf.positions):
            if j not in target and self.O[i, j] == self.O[i, j]:
                pf.sell(j, self.O[i, j], i, "rank_out")
        for j in target:
            pf.buy(j, self.O[i, j], self.equity_prev / self.slots, i)


class _Switch(Strategy):
    slots, sell_tax = 1, 0.0

    def on_day(self, i, pf):
        if not (self.month_start[i] or not pf.positions):
            return
        t = self.target[i]
        if t in pf.positions or self.O[i, t] != self.O[i, t]:
            return
        _sell_all(self, i, pf, "switch")
        pf.buy(t, self.O[i, t], pf.cash, i)


class BreadthIndex(_Switch):
    """지수 + 업종 폭 필터. 매월 첫 거래일, 업종 ETF 중 200일선 위 비율이 50% 이상이면 KODEX 200,
    아니면 KODEX 국고채3년을 전액 보유."""
    name, investor = "KR-Breadth-Index", "지수 + 업종 폭 필터"
    only = ["069500", "114260"]
    gain_tax_syms = {"114260"}

    def setup(self, M):
        self.target = np.where(_breadth(M, SECTOR_ETFS) >= 0.5, M.col["069500"], M.col["114260"])


class DividendIndexBond(_Switch):
    """고배당·지수 갈아타기 + 절대 모멘텀. 매월 첫 거래일, PLUS 고배당주와 KODEX 200 중 전일 기준
    6개월 수익률이 높은 쪽을 보유하되, 그 수익률이 0 이하면 KODEX 국고채3년으로 대피."""
    name, investor = "KR-DividendIndexBond", "이중 모멘텀 (고배당·지수·채권)"
    only = ["161510", "069500", "114260"]
    gain_tax_syms = {"114260"}

    def setup(self, M):
        r = M.Cf.pct_change(126, fill_method=None).shift(1)
        a, b = r["161510"].to_numpy(), r["069500"].to_numpy()
        best = np.where(a >= b, M.col["161510"], M.col["069500"])
        with np.errstate(invalid="ignore"):
            self.target = np.where(np.fmax(a, b) > 0, best, M.col["114260"])


IDEAS = [(BreadthDailyExit, "stock"), (BreadthPortfolioStop, "stock"), (BreadthTrailing, "stock"),
         (MinerviniBreadth, "stock"), (SectorBreadthMomentum, "etf"), (BreadthIndex, "etf"), (DividendIndexBond, "etf")]
