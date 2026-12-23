"""국내 전략 에이전트.

각 전략은 유명 투자자의 공개된 원칙을 단순화한 규칙이다 (실제 그 투자자의 매매와 같지 않음).
파라미터는 원전·통용 표준값을 그대로 쓰고 결과를 보고 조정하지 않는다 (과최적화 방지).
모든 신호는 '전일 종가까지의 정보'로 계산해 오늘 시가에 체결한다. 예외는 각 전략에 적었다.
"""
import numpy as np
import pandas as pd

from .universe import DOMESTIC_EQUITY_ETFS, ETFS

NON_EQUITY_ETFS = set(ETFS) - DOMESTIC_EQUITY_ETFS


def _rsi(c: pd.DataFrame, n: int) -> pd.DataFrame:
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, 1e-12))


def _atr(M, n=20):
    pc = M.Cf.shift(1)
    h, l = M.H.fillna(M.Cf), M.L.fillna(M.Cf)
    tr = np.maximum(h - l, np.maximum((h - pc).abs(), (l - pc).abs()))
    return tr.rolling(n).mean()


class Strategy:
    name = investor = "base"
    slots = 4
    sell_tax = 0.0020          # 주식 매도 세금. ETF 전략은 0
    gain_tax_syms = ()         # 매매차익에 15.4% 과세되는 종목 (국내 주식형이 아닌 ETF)
    only = None                # 특정 종목만 매매하는 전략이면 종목코드 목록

    def prepare(self, M):
        self.M = M
        self.O, self.H, self.L, self.C = (x.to_numpy() for x in (M.O, M.H, M.L, M.C))
        self.Cf = M.Cf.to_numpy()
        elig = M.eligible.to_numpy().copy()
        if self.only is not None:
            allowed = np.zeros(len(M.syms), bool)
            allowed[[M.col[s] for s in self.only]] = True
            elig &= allowed
        self.elig = elig
        d = M.dates
        # 전 거래일이 월말이었으면 오늘이 월초 리밸런싱 날
        self.month_start = np.r_[False, d.month[1:] != d.month[:-1]]
        self.setup(M)

    def setup(self, M):
        pass

    def pick(self, i, sig, score, k, largest=True):
        """i일 매수 후보: 신호가 있고, 매수 대상이며, 오늘 시가가 있는 종목 중 점수 상위 k개."""
        js = np.nonzero(sig[i] & self.elig[i] & ~np.isnan(self.O[i]))[0]
        js = js[~np.isnan(score[i, js])]
        order = np.argsort(score[i, js])
        return list(js[order[::-1] if largest else order][:k])


class Williams(Strategy):
    """변동성 돌파 (래리 윌리엄스).
    목표가 = 오늘 시가 + 전일 (고가-저가) x 0.5. 장중 고가가 목표가에 닿으면 목표가에 매수 (장중 체결).
    오늘 시가가 전일까지의 5일 이동평균 위일 때만. 다음 날 시가에 전량 매도."""
    name, investor, slots, k = "KR-Williams", "래리 윌리엄스", 3, 0.5

    def setup(self, M):
        self.target = (M.O + self.k * (M.H - M.L).shift(1)).to_numpy()
        ma5 = M.Cf.rolling(5).mean().shift(1).to_numpy()
        self.score = (M.Cf / M.Cf.rolling(20).mean()).shift(1).to_numpy()
        with np.errstate(invalid="ignore"):
            self.sig = (self.O > ma5) & (self.H >= self.target) & (self.target > self.O)

    def on_day(self, i, pf):
        for j in list(pf.positions):
            if self.O[i, j] == self.O[i, j]:
                pf.sell(j, self.O[i, j], i, "next_open")
        budget = self.equity_prev / self.slots
        for j in self.pick(i, self.sig, self.score, self.slots - len(pf.positions)):
            pf.buy(j, self.target[i, j], budget, i)


class WilliamsETF(Williams):
    """변동성 돌파를 국내 주식형 ETF에 적용. 매도 시 거래세가 없어 매일 매매의 비용 부담이 작다.
    레버리지 ETF는 기본예탁금 요건이 있어 제외."""
    name, slots, sell_tax = "KR-Williams-ETF", 2, 0.0
    only = ["069500", "229200", "091160", "091170", "102970"]


class Turtle(Strategy):
    """20일 돌파 추세추종 (리처드 데니스, 터틀 시스템1 단순화).
    전일 종가가 직전 20일 최고가를 넘으면 오늘 시가 매수. 수량: 계좌 1% 위험 / ATR, 종목당 최대 25%.
    전일 종가가 직전 10일 최저가 아래거나 진입가-2ATR 아래면 오늘 시가 매도."""
    name, investor, slots = "KR-Turtle", "리처드 데니스", 4

    def setup(self, M):
        h, l = M.H.fillna(M.Cf), M.L.fillna(M.Cf)
        self.sig = (M.Cf > h.rolling(20).max().shift(1)).shift(1, fill_value=False).to_numpy()
        self.ll10 = l.rolling(10).min().shift(1).shift(1).to_numpy()   # 전일 기준 직전 10일 최저가
        self.atr = _atr(M).shift(1).to_numpy()
        self.score = M.Cf.pct_change(20, fill_method=None).shift(1).to_numpy()

    def on_day(self, i, pf):
        if i == 0:
            return
        for j in list(pf.positions):
            c, o = self.Cf[i - 1, j], self.O[i, j]
            if o == o and (c < self.ll10[i, j] or c < pf.positions[j].stop):
                pf.sell(j, o, i, "10d_low_or_stop")
        eq = self.equity_prev
        for j in self.pick(i, self.sig, self.score, self.slots - len(pf.positions)):
            a, o = self.atr[i, j], self.O[i, j]
            if a == a and a > 0:
                pf.buy(j, o, min(0.01 * eq / a * o, 0.25 * eq), i, stop=o - 2 * a)


class Minervini(Strategy):
    """트렌드 템플릿 (마크 미너비니) 단순화.
    전일 기준 종가>50일>150일>200일선, 200일선이 한 달 전보다 높음, 52주 저점 대비 +30% 이상,
    52주 고점 대비 -25% 이내, 12개월 수익률이 매수 대상 종목 중 상위 30%, 20일 고점 돌파 → 오늘 시가 매수.
    전일 종가가 50일선 아래거나 진입가 -8% 아래면 오늘 시가 매도."""
    name, investor, slots = "KR-Minervini", "마크 미너비니", 4

    def setup(self, M):
        c = M.Cf
        m50, m150, m200 = c.rolling(50).mean(), c.rolling(150).mean(), c.rolling(200).mean()
        r12 = c.pct_change(252, fill_method=None)
        rs = r12.where(M.eligible.shift(-1, fill_value=False)).rank(axis=1, pct=True)  # 그날 매수 대상끼리 순위
        hh20 = M.H.fillna(c).rolling(20).max().shift(1)
        cond = ((c > m50) & (m50 > m150) & (m150 > m200) & (m200 > m200.shift(21))
                & (c >= 1.3 * c.rolling(252).min()) & (c >= 0.75 * c.rolling(252).max())
                & (rs >= 0.7) & (c > hh20))
        self.sig = cond.shift(1, fill_value=False).to_numpy()
        self.score = rs.shift(1).to_numpy()
        self.m50 = m50.shift(1).to_numpy()

    def on_day(self, i, pf):
        if i == 0:
            return
        for j in list(pf.positions):
            c, o = self.Cf[i - 1, j], self.O[i, j]
            if o == o and (c < self.m50[i, j] or c < pf.positions[j].entry_px * 0.92):
                pf.sell(j, o, i, "below_ma50_or_-8%")
        budget = self.equity_prev / self.slots
        for j in self.pick(i, self.sig, self.score, self.slots - len(pf.positions)):
            pf.buy(j, self.O[i, j], budget, i)


class Connors(Strategy):
    """RSI(2) 눌림목 (래리 코너스).
    종가가 200일선 위이고 RSI(2) < 10 이면 그날 종가 근처에 매수 (장 마감 동시호가 주문 가정).
    종가가 5일선 위로 올라오거나 10거래일이 지나면 그날 종가에 매도."""
    name, investor, slots = "KR-Connors", "래리 코너스", 4

    def setup(self, M):
        c = M.Cf
        self.rsi = _rsi(c, 2).to_numpy()
        self.sig = ((c > c.rolling(200).mean()).to_numpy() & (self.rsi < 10) & ~np.isnan(self.C))
        self.ma5 = c.rolling(5).mean().to_numpy()
        # 종가 매수이므로 그날의 매수 대상 여부를 쓴다 (eligible 은 이미 전일 기준)

    def on_day(self, i, pf):
        for j in list(pf.positions):
            c = self.C[i, j]
            if c == c and (c > self.ma5[i, j] or i - pf.positions[j].entry_i >= 10):
                pf.sell(j, c, i, "above_ma5_or_10d")
        budget = self.equity_prev / self.slots
        for j in self.pick(i, self.sig, self.rsi, self.slots - len(pf.positions), largest=False):
            pf.buy(j, self.C[i, j], budget, i)


class Darvas(Strategy):
    """박스 돌파 (니콜라스 다바스) 단순화.
    박스 상단 = 4~20일 전 구간의 최고가이면서 최근 3일 동안 넘지 못한 가격. 박스 하단 = 최근 3일 최저가.
    상단이 52주 고점의 95% 이상이고, 종가가 상단을 거래량(20일 평균의 1.5배 이상)과 함께 돌파하면 다음 날 시가 매수.
    손절선 = 박스 하단. 위에서 새 박스가 생기면 손절선을 그 하단으로 올린다. 전일 종가가 손절선 아래면 오늘 시가 매도."""
    name, investor, slots = "KR-Darvas", "니콜라스 다바스", 4

    def setup(self, M):
        c, h, l = M.Cf, M.H.fillna(M.Cf), M.L.fillna(M.Cf)
        top = h.shift(4).rolling(17).max()
        valid = h.shift(1).rolling(3).max() < top
        bottom = l.shift(1).rolling(3).min()
        near = top >= 0.95 * h.shift(1).rolling(252).max()
        vol = M.V.fillna(0)
        brk = valid & near & (c > top) & (vol > 1.5 * vol.rolling(20).mean().shift(1)) & M.C.notna()
        self.sig = brk.shift(1, fill_value=False).to_numpy()
        self.stop0 = bottom.shift(1).to_numpy()
        self.box_ok = valid.shift(1, fill_value=False).to_numpy()
        self.score = (vol / vol.rolling(20).mean().shift(1)).shift(1).to_numpy()

    def on_day(self, i, pf):
        if i == 0:
            return
        for j in list(pf.positions):
            p, c, o = pf.positions[j], self.Cf[i - 1, j], self.O[i, j]
            if self.box_ok[i, j] and p.stop < self.stop0[i, j] < c:
                p.stop = self.stop0[i, j]
            if o == o and c < p.stop:
                pf.sell(j, o, i, "box_bottom")
        budget = self.equity_prev / self.slots
        for j in self.pick(i, self.sig, self.score, self.slots - len(pf.positions)):
            pf.buy(j, self.O[i, j], budget, i, stop=self.stop0[i, j])


class Driehaus(Strategy):
    """모멘텀 순환 (리처드 드리하우스: '비싸게 사서 더 비싸게 판다') 단순화.
    매월 첫 거래일, 매수 대상 중 6개월 수익률 상위이면서 50일선 위인 종목 4개를 보유.
    보유 종목이 상위 8위 밖으로 밀리면 교체. 전일 종가가 진입가 -10% 아래면 오늘 시가 매도."""
    name, investor, slots = "KR-Driehaus", "리처드 드리하우스", 4

    def setup(self, M):
        c = M.Cf
        mom = c.pct_change(126, fill_method=None).where(c > c.rolling(50).mean())
        self.mom = mom.shift(1).to_numpy()

    def on_day(self, i, pf):
        if i == 0:
            return
        for j in list(pf.positions):
            o = self.O[i, j]
            if o == o and self.Cf[i - 1, j] < pf.positions[j].entry_px * 0.90:
                pf.sell(j, o, i, "stop_-10%")
        if not self.month_start[i]:
            return
        ok = self.elig[i] & ~np.isnan(self.mom[i]) & ~np.isnan(self.O[i])
        js = np.nonzero(ok)[0]
        ranked = list(js[np.argsort(self.mom[i, js])[::-1]])
        keep = set(ranked[: 2 * self.slots])
        for j in list(pf.positions):
            if j not in keep and self.O[i, j] == self.O[i, j]:
                pf.sell(j, self.O[i, j], i, "rank_out")
        budget = self.equity_prev / self.slots
        for j in ranked[: self.slots]:
            if len(pf.positions) >= self.slots:
                break
            pf.buy(j, self.O[i, j], budget, i)


class Antonacci(Strategy):
    """듀얼 모멘텀 (게리 안토나치), 국내 상장 ETF 판.
    매월 첫 거래일, 12개월 수익률이 더 높은 쪽(KODEX 200 vs TIGER 미국S&P500선물(H))을 보유.
    그 수익률이 KODEX 국고채3년의 12개월 수익률보다 낮으면 국고채3년 ETF로 대피."""
    name, investor, slots, sell_tax = "KR-Antonacci", "게리 안토나치", 1, 0.0
    only = ["069500", "143850", "114260"]
    gain_tax_syms = NON_EQUITY_ETFS

    def setup(self, M):
        self.r12 = M.Cf.pct_change(252, fill_method=None).shift(1).to_numpy()
        self.kr, self.us, self.bond = (M.col[s] for s in self.only)

    def on_day(self, i, pf):
        if not self.month_start[i]:
            return
        r = self.r12[i]
        if np.isnan(r[[self.kr, self.us, self.bond]]).any():
            return
        best = self.kr if r[self.kr] >= r[self.us] else self.us
        target = best if r[best] > r[self.bond] else self.bond
        if target in pf.positions or self.O[i, target] != self.O[i, target]:
            return
        for j in list(pf.positions):
            pf.sell(j, self.O[i, j], i, "switch")
        pf.buy(target, self.O[i, target], pf.cash, i)


class Faber(Strategy):
    """자산배분 추세 필터 (멥 파버의 GTAA) 국내 상장 ETF 판.
    국내 주식·미국 주식·국고채10년·금·원유 5개 자산에 20%씩. 매월 첫 거래일에
    전일 종가가 200일(약 10개월) 이동평균 위인 자산만 보유하고, 아래인 자산은 현금으로 둔다."""
    name, investor, slots, sell_tax = "KR-Faber", "멥 파버", 5, 0.0
    only = ["069500", "143850", "148070", "132030", "130680"]
    gain_tax_syms = NON_EQUITY_ETFS

    def setup(self, M):
        c = M.Cf
        self.above = (c > c.rolling(200).mean()).shift(1, fill_value=False).to_numpy()
        self.cols = [M.col[s] for s in self.only]

    def on_day(self, i, pf):
        if not self.month_start[i]:
            return
        budget = self.equity_prev / self.slots
        for j in self.cols:
            o = self.O[i, j]
            if o != o:
                continue
            if j in pf.positions and not self.above[i, j]:
                pf.sell(j, o, i, "below_ma200")
            elif j not in pf.positions and self.above[i, j]:
                pf.buy(j, o, budget, i)


class Livermore(Strategy):
    """하락 추세 숏 (제시 리버모어) 단순화, 인버스 ETF 사용.
    KODEX 200 전일 종가가 20일선 아래이고 20일선이 60일선 아래(하락 추세 확인)면 KODEX 인버스 매수.
    KODEX 200 전일 종가가 20일선 위로 올라오면 매도. 상승장에서는 현금으로 쉰다."""
    name, investor, slots, sell_tax = "KR-Livermore", "제시 리버모어", 1, 0.0
    only = ["114800"]
    gain_tax_syms = NON_EQUITY_ETFS

    def setup(self, M):
        c = M.Cf["069500"]
        m20, m60 = c.rolling(20).mean(), c.rolling(60).mean()
        self.down = ((c < m20) & (m20 < m60)).shift(1, fill_value=False).to_numpy()
        self.up = (c > m20).shift(1, fill_value=False).to_numpy()
        self.inv = M.col["114800"]

    def on_day(self, i, pf):
        o = self.O[i, self.inv]
        if o != o:
            return
        if self.inv in pf.positions:
            if self.up[i]:
                pf.sell(self.inv, o, i, "index_above_ma20")
        elif self.down[i]:
            pf.buy(self.inv, o, pf.cash, i)


class Buffett(Strategy):
    """기준선: 코스피200 ETF(KODEX 200)를 첫날 사서 보유. 분배금은 세후로 받아 매월 재투자."""
    name, investor, slots, sell_tax = "KR-Buffett", "워런 버핏", 1, 0.0
    only = ["069500"]

    def on_day(self, i, pf):
        j = self.M.col["069500"]
        o = self.O[i, j]
        if j not in pf.positions:
            pf.buy(j, o, pf.cash, i)
        elif self.month_start[i] and pf.cash >= o * 1.002:
            p, n = pf.positions[j], int(pf.cash // (o * 1.00065))
            p.shares += n
            p.cost += n * o * 1.00065
            pf.cash -= n * o * 1.00065


STOCK = [Williams, Turtle, Minervini, Connors, Darvas, Driehaus]
ETF = [WilliamsETF, Antonacci, Faber, Livermore, Buffett]
