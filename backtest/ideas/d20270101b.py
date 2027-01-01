"""2027-01-01 2차: 기존 전략의 매개변수 변형 10개 (사용자 요청).

10개는 결과를 보기 전에 정해 한 번에 시험했다. 한 번에 숫자 하나만 바꾼다.
목적은 '가장 좋은 숫자 고르기'가 아니라, 숫자를 조금 바꿔도 성적이 유지되는지(견고성) 확인하는 것이다.
"""
from ..strategies import Driehaus
from .d20261225 import DividendOrIndex
from .d20261228 import BreadthDailyExit, BreadthPortfolioStop, _breadth, _sell_all


class _Daily(BreadthDailyExit):
    br_min, mom_days = 0.5, 126

    def setup(self, M):
        super().setup(M)
        c = M.Cf
        self.mom = c.pct_change(self.mom_days, fill_method=None).where(c > c.rolling(50).mean()).shift(1).to_numpy()

    def on_day(self, i, pf):
        if self.br[i] < self.br_min:
            self.active = False
            return _sell_all(self, i, pf, "breadth_off")
        if self.month_start[i]:
            self.active = True
        if self.active:
            Driehaus.on_day(self, i, pf)


class _PStop(BreadthPortfolioStop):
    limit = 0.15

    def on_day(self, i, pf):
        if self.month_start[i]:
            self.halt, self.peak = False, self.equity_prev
            if self.br[i] < 0.5:
                return _sell_all(self, i, pf, "breadth_off")
        self.peak = max(self.peak, self.equity_prev)
        if not self.halt and pf.positions and self.equity_prev < (1 - self.limit) * self.peak:
            self.halt = True
            return _sell_all(self, i, pf, "portfolio_stop")
        if not self.halt:
            Driehaus.on_day(self, i, pf)


class _Switch(DividendOrIndex):
    days = 126

    def setup(self, M):
        super().setup(M)
        r = M.Cf.pct_change(self.days, fill_method=None).shift(1)
        self.pick_a = (r["161510"] >= r["069500"]).to_numpy()


def _v(base, name, rule, **kw):
    return type(name, (base,), {"name": name, "investor": "매개변수 변형", "__doc__": rule, **kw})


_D = "KR-Breadth-DailyExit 변형: "
IDEAS = [
    (_v(_Daily, "V-Daily 6종목", _D + "보유 4 → 6종목", slots=6), "stock"),
    (_v(_Daily, "V-Daily 8종목", _D + "보유 4 → 8종목", slots=8), "stock"),
    (_v(_Daily, "V-Daily 폭40%", _D + "시장 폭 기준 50 → 40%", br_min=0.4), "stock"),
    (_v(_Daily, "V-Daily 폭60%", _D + "시장 폭 기준 50 → 60%", br_min=0.6), "stock"),
    (_v(_Daily, "V-Daily 3개월", _D + "모멘텀 기간 6 → 3개월", mom_days=63), "stock"),
    (_v(_Daily, "V-Daily 12개월", _D + "모멘텀 기간 6 → 12개월", mom_days=252), "stock"),
    (_v(_PStop, "V-PStop -10%", "KR-Breadth-PortfolioStop 변형: 계좌 손절 -15 → -10%", limit=0.10), "stock"),
    (_v(_PStop, "V-PStop 6종목", "KR-Breadth-PortfolioStop 변형: 보유 4 → 6종목", slots=6), "stock"),
    (_v(_Switch, "V-Switch 3개월", "KR-DividendOrIndex 변형: 비교 기간 6 → 3개월", days=63), "etf"),
    (_v(_Switch, "V-Switch 12개월", "KR-DividendOrIndex 변형: 비교 기간 6 → 12개월", days=252), "etf"),
]
