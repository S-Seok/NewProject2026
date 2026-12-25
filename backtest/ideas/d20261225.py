"""2026-12-25 조사분. 연구 방향: 모멘텀이 통하는 시기를 가르는 조건.

근거 문헌: 모멘텀 전략은 약세장 직후 반등기에 크게 무너진다 (Daniel & Moskowitz, "Momentum Crashes").
그래서 시장 상태(지수 추세, 상승 종목 비율)로 모멘텀 전략을 켜고 끄는 규칙을 시험한다.
"""
import numpy as np

from ..strategies import Driehaus, Strategy


def _sell_all(self, i, pf, why):
    for j in list(pf.positions):
        if self.O[i, j] == self.O[i, j]:
            pf.sell(j, self.O[i, j], i, why)


class DriehausBreadth(Driehaus):
    """Driehaus 모멘텀 + 상승 종목 비율 필터. 매월 첫 거래일, 매수 대상 종목 중 200일선 위에 있는
    종목 비율(전일 기준)이 50% 이상일 때만 운용. 미만이면 전량 매도 후 현금."""
    name, investor = "KR-Driehaus-Breadth", "드리하우스 + 상승 종목 비율"

    def setup(self, M):
        super().setup(M)
        c = M.Cf
        above = (c > c.rolling(200).mean()).where(M.eligible)
        self.reg = (above.sum(axis=1) / M.eligible.sum(axis=1).clip(lower=1) >= 0.5).shift(1, fill_value=False).to_numpy()

    def on_day(self, i, pf):
        if self.month_start[i] and not self.reg[i]:
            return _sell_all(self, i, pf, "breadth_off")
        super().on_day(i, pf)


class DriehausBull(Driehaus):
    """Driehaus 모멘텀 + 약세장 회피 (모멘텀 붕괴 연구). 매월 첫 거래일, 코스피200 ETF의
    전일 기준 6개월 수익률이 0보다 클 때만 운용. 아니면 전량 매도 후 현금."""
    name, investor = "KR-Driehaus-Bull", "드리하우스 + 약세장 회피"

    def setup(self, M):
        super().setup(M)
        self.reg = (M.bench.pct_change(126) > 0).shift(1, fill_value=False).to_numpy()

    def on_day(self, i, pf):
        if self.month_start[i] and not self.reg[i]:
            return _sell_all(self, i, pf, "bear_off")
        super().on_day(i, pf)


class _MonthlyTop(Strategy):
    """매월 첫 거래일 점수 상위 slots 종목을 같은 금액으로 보유 (살 수 있는 가격의 종목만)."""
    slots = 8

    def on_day(self, i, pf):
        if not self.month_start[i]:
            return
        budget = self.equity_prev / self.slots
        ok = self.elig[i] & ~np.isnan(self.score[i]) & (self.O[i] * 1.001 <= budget)
        js = np.nonzero(ok)[0]
        target = list(js[np.argsort(self.score[i, js])[::-1]][: self.slots])
        for j in list(pf.positions):
            if j not in target and self.O[i, j] == self.O[i, j]:
                pf.sell(j, self.O[i, j], i, "rank_out")
        for j in target:
            pf.buy(j, self.O[i, j], budget, i)


class High52(_MonthlyTop):
    """52주 신고가 근접 (조지·황의 연구). 매월 첫 거래일, 전일 종가 ÷ 52주 최고 종가가
    가장 높은 8종목을 같은 금액으로 보유."""
    name, investor = "KR-High52", "조지·황 (52주 신고가)"

    def setup(self, M):
        c = M.Cf
        self.score = (c / c.rolling(252, min_periods=200).max()).shift(1).to_numpy()


class RiskAdjMomentum(_MonthlyTop):
    """위험 조정 모멘텀. 매월 첫 거래일, (최근 1개월을 뺀 12개월 수익률 ÷ 같은 기간 일간 변동성)이
    가장 높은 8종목을 같은 금액으로 보유. 급등락 종목보다 꾸준히 오른 종목을 고른다."""
    name, investor = "KR-RiskAdjMomentum", "위험 조정 모멘텀 (12-1개월)"

    def setup(self, M):
        c = M.Cf
        r = c.shift(21) / c.shift(252) - 1
        vol = c.pct_change(fill_method=None).rolling(231, min_periods=180).std().shift(21)
        self.score = (r / vol).shift(1).to_numpy()


class DividendOrIndex(Strategy):
    """고배당·지수 갈아타기. 매월 첫 거래일, PLUS 고배당주와 KODEX 200 중 전일 기준 6개월 수익률이
    높은 쪽을 전액 보유 (둘 다 국내 주식형 ETF: 거래세·차익 과세 없음)."""
    name, investor, slots, sell_tax = "KR-DividendOrIndex", "상대 모멘텀 (고배당 vs 지수)", 1, 0.0
    only = ["161510", "069500"]

    def setup(self, M):
        r = M.Cf.pct_change(126, fill_method=None).shift(1)
        self.a, self.b = M.col["161510"], M.col["069500"]
        self.pick_a = (r["161510"] >= r["069500"]).to_numpy()

    def on_day(self, i, pf):
        if not (self.month_start[i] or not pf.positions):
            return
        t = self.a if self.pick_a[i] else self.b
        if t in pf.positions or self.O[i, t] != self.O[i, t]:
            return
        _sell_all(self, i, pf, "switch")
        pf.buy(t, self.O[i, t], pf.cash, i)


class LeverageTrend(Strategy):
    """레버리지 + 추세 필터. 매월 첫 거래일, KODEX 200의 전일 종가가 200일선 위면 KODEX 레버리지(2배)를,
    아래면 KODEX 국고채3년을 전액 보유. 두 상품 모두 매매차익에 15.4% 과세."""
    name, investor, slots, sell_tax = "KR-LeverageTrend", "레버리지 + 200일선", 1, 0.0
    only = ["122630", "114260"]
    gain_tax_syms = {"122630", "114260"}

    def setup(self, M):
        self.up = (M.bench > M.bench.rolling(200).mean()).shift(1, fill_value=False).to_numpy()
        self.a, self.b = M.col["122630"], M.col["114260"]

    def on_day(self, i, pf):
        if not (self.month_start[i] or not pf.positions):
            return
        t = self.a if self.up[i] else self.b
        if t in pf.positions or self.O[i, t] != self.O[i, t]:
            return
        _sell_all(self, i, pf, "switch")
        pf.buy(t, self.O[i, t], pf.cash, i)


IDEAS = [(DriehausBreadth, "stock"), (DriehausBull, "stock"), (High52, "stock"), (RiskAdjMomentum, "stock"),
         (DividendOrIndex, "etf"), (LeverageTrend, "etf")]
