"""2026-12-30 조사분. 주제: 수학자들의 전략 (사용자 요청).

- 클로드 섀넌: 반반 재조정 ('섀넌의 도깨비', 변동성 수확)
- 존 켈리·에드워드 소프: 켈리 공식으로 투자 비중 결정, 짝 매매(통계적 차익거래)
- 짐 사이먼스(르네상스): 단기 되돌림을 여러 종목에 분산해 반복
- 손익비: 손절보다 익절을 크게 잡아 승률이 낮아도 기대값이 양수가 되게 하는 규칙
모두 공개된 원리를 단순화한 규칙이며 실제 그 인물의 매매와 같지 않다. 공매도·차입은 쓰지 않는다.
"""
import numpy as np

from ..strategies import Strategy
from ..universe import SECTOR_ETFS
from .d20261228 import _breadth


class _Weights(Strategy):
    """매월 첫 거래일 목표 비중으로 맞춘다. 모든 비중이 목표와 5%p 이내면 그대로 둔다."""
    sell_tax = 0.0

    def on_day(self, i, pf):
        if not (self.month_start[i] or (not pf.positions and i > 260)):
            return
        w = {j: x for j, x in self.weights(i).items() if x > 0.01 and self.O[i, j] == self.O[i, j]}
        eq = self.equity_prev
        cur = {j: p.shares * self.Cf[i - 1, j] / eq for j, p in pf.positions.items()}
        if pf.positions and all(abs(cur.get(j, 0) - w.get(j, 0)) < 0.05 for j in set(cur) | set(w)):
            return
        for j in list(pf.positions):
            if self.O[i, j] == self.O[i, j]:
                pf.sell(j, self.O[i, j], i, "rebalance")
        for j, x in w.items():
            pf.buy(j, self.O[i, j], x * eq, i)


class Shannon(_Weights):
    """섀넌의 도깨비 (클로드 섀넌). KODEX 200 50% + 현금 50%. 매월 첫 거래일, 비중이 5%p 넘게 벗어나면 반반으로 되돌린다."""
    name, investor, slots = "KR-Shannon", "클로드 섀넌", 1
    only = ["069500"]

    def weights(self, i):
        return {self.M.col["069500"]: 0.5}


class Kelly(_Weights):
    """켈리 공식 (존 켈리, 에드워드 소프). 매월 첫 거래일, 최근 1년 KODEX 200의 (연 수익률 - 3%) ÷ 연 분산의 절반(하프 켈리)을
    투자 비중으로 한다. 0~2배 범위. 1배 초과분은 KODEX 레버리지로 채운다 (레버리지 차익 15.4% 과세)."""
    name, investor, slots = "KR-Kelly", "존 켈리·에드워드 소프", 2
    only = ["069500", "122630"]
    gain_tax_syms = {"122630"}

    def setup(self, M):
        r = M.bench.pct_change()
        mu, var = r.rolling(252).mean() * 252 - 0.03, r.rolling(252).var() * 252
        self.k = (0.5 * mu / var).clip(0, 2).shift(1).fillna(0).to_numpy()

    def weights(self, i):
        k, a, b = self.k[i], self.M.col["069500"], self.M.col["122630"]
        return {a: k} if k <= 1 else {a: 2 - k, b: k - 1}


class VolTarget(_Weights):
    """변동성 목표 (위험 고정). 매월 첫 거래일, KODEX 200 비중 = 15% ÷ 최근 20일 연환산 변동성 (최대 100%). 나머지는 현금."""
    name, investor, slots = "KR-VolTarget", "변동성 목표 (위험 고정)", 1
    only = ["069500"]

    def setup(self, M):
        v = M.bench.pct_change().rolling(20).std() * 252 ** 0.5
        self.w = (0.15 / v).clip(upper=1).shift(1).fillna(0).to_numpy()

    def weights(self, i):
        return {self.M.col["069500"]: self.w[i]}


class RiskParity(_Weights):
    """위험 균형. 국내 주식·미국 주식·국고채10년·금·원유 5개 ETF를 최근 60일 변동성의 역수 비율로 보유. 매월 첫 거래일 조정."""
    name, investor, slots = "KR-RiskParity", "위험 균형 (변동성 역가중)", 5
    only = ["069500", "143850", "148070", "132030", "130680"]
    gain_tax_syms = {"143850", "148070", "132030", "130680"}

    def setup(self, M):
        v = M.Cf[self.only].pct_change(fill_method=None).rolling(60).std().shift(1)
        w = (1 / v).div((1 / v).sum(axis=1), axis=0)
        self.w, self.cols = w.fillna(0).to_numpy(), [M.col[s] for s in self.only]

    def weights(self, i):
        return dict(zip(self.cols, self.w[i]))


class ThorpPair(Strategy):
    """짝 매매 (에드워드 소프의 통계적 차익거래, 공매도 없는 판). 삼성전자 보통주와 우선주 중 하나를 전액 보유.
    우선주÷보통주 가격비의 60일 표준점수가 -1 아래면 우선주로, +1 위면 보통주로 갈아탄다 (전일 기준, 오늘 시가)."""
    name, investor, slots = "KR-ThorpPair", "에드워드 소프 (짝 매매)", 1
    only = ["005930", "005935"]

    def setup(self, M):
        r = M.Cf["005935"] / M.Cf["005930"]
        self.z = ((r - r.rolling(60).mean()) / r.rolling(60).std()).shift(1).to_numpy()
        self.a, self.b = M.col["005930"], M.col["005935"]

    def on_day(self, i, pf):
        z = self.z[i]
        if z != z:
            return
        t = self.a if not pf.positions else (self.b if z < -1 else self.a if z > 1 else None)
        if t is None or t in pf.positions or self.O[i, t] != self.O[i, t]:
            return
        for j in list(pf.positions):
            pf.sell(j, self.O[i, j], i, "switch")
        pf.buy(t, self.O[i, t], pf.cash, i)


class SimonsReversal(Strategy):
    """단기 되돌림 분산 (짐 사이먼스식 통계 매매의 단순판). 매주 첫 거래일, 국내 업종 ETF 중 직전 5거래일 수익률이
    가장 낮은 3개를 같은 금액으로 사서 다음 주 첫 거래일에 교체. (거래세·차익 과세 없음)"""
    name, investor, slots, sell_tax = "KR-SimonsReversal", "짐 사이먼스 (단기 되돌림)", 3, 0.0
    only = SECTOR_ETFS

    def setup(self, M):
        wk = M.dates.isocalendar().week.to_numpy()
        self.week_start = np.r_[False, wk[1:] != wk[:-1]]
        self.r5 = M.Cf.pct_change(5, fill_method=None).shift(1).to_numpy()

    def on_day(self, i, pf):
        if not self.week_start[i]:
            return
        ok = self.elig[i] & ~np.isnan(self.r5[i]) & ~np.isnan(self.O[i])
        js = np.nonzero(ok)[0]
        target = list(js[np.argsort(self.r5[i, js])][: self.slots])
        for j in list(pf.positions):
            if j not in target and self.O[i, j] == self.O[i, j]:
                pf.sell(j, self.O[i, j], i, "weekly")
        for j in target:
            pf.buy(j, self.O[i, j], self.equity_prev / self.slots, i)


class RewardRisk(Strategy):
    """손익비 3:1 돌파 매매. 시장 폭(200일선 위 종목 비율) 50% 이상인 날, 전일 종가가 20일 고점을 넘은 종목을
    6개월 수익률 순으로 오늘 시가 매수 (4종목). 전일 종가가 진입가 -5% 이하면 손절, +15% 이상이면 익절 (오늘 시가)."""
    name, investor, slots = "KR-RewardRisk", "손익비 3:1 (익절 +15%, 손절 -5%)", 4

    def setup(self, M):
        c = M.Cf
        hh = M.H.fillna(c).rolling(20).max().shift(1)
        self.sig = ((c > hh).shift(1, fill_value=False).to_numpy()) & (_breadth(M) >= 0.5)[:, None]
        self.score = c.pct_change(126, fill_method=None).shift(1).to_numpy()

    def on_day(self, i, pf):
        if i == 0:
            return
        for j in list(pf.positions):
            c, o, e = self.Cf[i - 1, j], self.O[i, j], pf.positions[j].entry_px
            if o == o and (c <= e * 0.95 or c >= e * 1.15):
                pf.sell(j, o, i, "stop" if c < e else "target")
        for j in self.pick(i, self.sig, self.score, self.slots - len(pf.positions)):
            pf.buy(j, self.O[i, j], self.equity_prev / self.slots, i)


IDEAS = [(Shannon, "etf"), (Kelly, "etf"), (VolTarget, "etf"), (RiskParity, "etf"),
         (ThorpPair, "div"), (SimonsReversal, "etf"), (RewardRisk, "stock")]
