"""2027-01-01 조사분. 사용자가 보낸 유튜브 쇼츠 5편의 규칙 (다른 세션이 음성·화면·설명란을 받아 적어 전달).

영상이 말하지 않은 부분(매도 시점 등)은 가장 단순한 가정으로 채웠고 각 전략에 '가정'이라고 적었다.
① 래리 윌리엄스 0.5 공식은 이미 시험한 KR-Williams / KR-Williams-ETF 와 같은 규칙이라 다시 넣지 않는다.
③ 은 도구 소개라 전략이 아니다.
"""
import numpy as np

from ..strategies import Strategy


class _TimedExit(Strategy):
    hold_days = 20

    def exits(self, i, pf):
        for j in list(pf.positions):
            p, o = pf.positions[j], self.O[i, j]
            if o == o and (i - p.entry_i >= self.hold_days or (p.stop and self.Cf[i - 1, j] < p.stop)):
                pf.sell(j, o, i, "time_or_stop")


class VolumeSpike(_TimedExit):
    """쇼츠②: 거래량 급증·주가 정체 종목. 전일 거래량이 직전 20거래일 평균의 3배 이상이고 전일 등락률이 ±3% 이내인
    종목을 오늘 시가 매수 (거래량 배수 순, 4종목). 가정: 20거래일 뒤 시가에 매도 (영상에 매수·매도 시점 없음)."""
    name, investor, slots = "KR-VolumeSpike", "쇼츠②: 거래량 3배·주가 정체", 4

    def setup(self, M):
        c, v = M.Cf, M.V
        ratio = v / v.rolling(20).mean().shift(1)
        sig = (ratio >= 3) & (c.pct_change(fill_method=None).abs() <= 0.03)
        self.sig, self.score = sig.shift(1, fill_value=False).to_numpy(), ratio.shift(1).to_numpy()

    def on_day(self, i, pf):
        self.exits(i, pf)
        for j in self.pick(i, self.sig, self.score, self.slots - len(pf.positions)):
            pf.buy(j, self.O[i, j], self.equity_prev / self.slots, i)


class SurgeHold3(_TimedExit):
    """쇼츠④: 급등주 3일 버티기. 하루에 종가 기준 20% 이상 오른 뒤 3거래일 동안 종가가 상승분의 절반을 지키면
    다음 날 시가 매수 (4종목). 가정: 종가가 그 절반 선 아래로 내려가면 다음 날 시가 매도, 아니면 20거래일 뒤 매도."""
    name, investor, slots = "KR-SurgeHold3", "쇼츠④: 급등 후 3일 버티기", 4

    def setup(self, M):
        c = M.Cf
        prev = c.shift(1)
        surge = (c / prev - 1) >= 0.20
        half = prev + 0.5 * (c - prev)
        ok = surge.shift(3, fill_value=False) & (c.rolling(3).min() >= half.shift(3))
        self.sig = ok.shift(1, fill_value=False).to_numpy()
        self.half = half.shift(4).to_numpy()
        self.score = (c / prev - 1).shift(4).to_numpy()

    def on_day(self, i, pf):
        self.exits(i, pf)
        for j in self.pick(i, self.sig, self.score, self.slots - len(pf.positions)):
            pf.buy(j, self.O[i, j], self.equity_prev / self.slots, i, stop=self.half[i, j])


class RewardRisk10(Strategy):
    """쇼츠⑤: 손익비 1:3. 10종목을 같은 금액으로 보유, 전일 종가가 진입가 -5% 이하면 손절, +15% 이상이면 익절 (오늘 시가).
    가정: 영상은 '사고 싶은 10종목'이라고만 해서, 종목은 매수 대상 중 무작위(고정 난수)로 고르고 빈자리는 바로 채운다."""
    name, investor, slots = "KR-RewardRisk10", "쇼츠⑤: 손익비 1:3 (무작위 10종목)", 10

    def setup(self, M):
        self.score = np.random.default_rng(20270101).random(M.Cf.shape)
        self.sig = np.ones(M.Cf.shape, bool)

    def on_day(self, i, pf):
        if i < 260:
            return
        for j in list(pf.positions):
            c, o, e = self.Cf[i - 1, j], self.O[i, j], pf.positions[j].entry_px
            if o == o and (c <= e * 0.95 or c >= e * 1.15):
                pf.sell(j, o, i, "stop" if c < e else "target")
        budget = self.equity_prev / self.slots
        for j in self.pick(i, self.sig & (self.O[i] * 1.001 <= budget), self.score, self.slots - len(pf.positions)):
            pf.buy(j, self.O[i, j], budget, i)


IDEAS = [(VolumeSpike, "stock"), (SurgeHold3, "stock"), (RewardRisk10, "stock")]
