"""백테스트 엔진 손계산 대조 테스트. 실행: python3 -m unittest discover -s tests"""
import unittest

from trader.backtest.data import FX, Series
from trader.backtest.engine import Backtest, Costs
from trader.backtest.strategies import Hold, SMATrend

CFG = {
    "domestic": {"commission": 0.001, "slippage": 0.002, "dividend_tax": 0.154, "other_etf_gain_tax": 0.154},
    "overseas": {"commission": 0.001, "slippage": 0.0, "sec_fee_sell": 0.0, "fx_spread": 0.01,
                 "dividend_withholding": 0.15, "capital_gains_tax": 0.22, "capital_gains_deduction_krw": 2_500_000},
}
ZERO = {
    "domestic": {"commission": 0, "slippage": 0, "dividend_tax": 0, "other_etf_gain_tax": 0},
    "overseas": {"commission": 0, "slippage": 0, "sec_fee_sell": 0, "fx_spread": 0,
                 "dividend_withholding": 0, "capital_gains_tax": 0, "capital_gains_deduction_krw": 0},
}


def mk(name, ccy, rows, divs=None):
    ds = [r[0] for r in rows]
    return Series(name, ccy, ds, [r[1] for r in rows], [r[2] for r in rows], [r[2] for r in rows], divs or {})


class EngineTest(unittest.TestCase):
    def test_buy_hold_zero_cost(self):
        s = {"K": mk("K", "KRW", [("2020-01-01", 100, 100), ("2020-01-02", 100, 110), ("2020-01-03", 120, 121)])}
        bt = Backtest(s, FX(["2020-01-01"], [1000.0]), Costs(ZERO, tax=False), Hold({"K": 1.0}, "K"),
                      "2020-01-02", "2020-01-03", capital_krw=1000)
        r = bt.run()
        # 첫날 시가 100에 10주 → 마지막 종가 121
        self.assertAlmostEqual(r.final_after_liq, 1210.0, places=6)

    def test_domestic_costs_and_stock_etf_tax_free(self):
        s = {"K": mk("K", "KRW", [("2020-01-01", 100, 100), ("2020-01-02", 100, 100), ("2020-01-03", 150, 150)])}
        bt = Backtest(s, FX(["2020-01-01"], [1000.0]), Costs(CFG), Hold({"K": 1.0}, "K", kr_stock_etfs=("K",)),
                      "2020-01-02", "2020-01-03", capital_krw=1000)
        r = bt.run()
        qty = 1000 / (100 * 1.002 * 1.001)
        sell = qty * 150 * (1 - 0.002) * (1 - 0.001)
        self.assertAlmostEqual(r.final_after_liq, sell, places=6)

    def test_domestic_other_etf_gain_tax(self):
        s = {"B": mk("B", "KRW", [("2020-01-01", 100, 100), ("2020-01-02", 100, 100), ("2020-01-03", 150, 150)])}
        bt = Backtest(s, FX(["2020-01-01"], [1000.0]), Costs(CFG), Hold({"B": 1.0}, "B"),
                      "2020-01-02", "2020-01-03", capital_krw=1000)
        r = bt.run()
        qty = 1000 / (100 * 1.002 * 1.001)
        net = qty * 150 * (1 - 0.002) * (1 - 0.001)
        self.assertAlmostEqual(r.final_after_liq, net - (net - 1000) * 0.154, places=6)

    def test_dividend_tax_and_reinvest(self):
        rows = [("2020-01-01", 100, 100), ("2020-01-02", 100, 100), ("2020-01-03", 90, 90), ("2020-01-06", 90, 90)]
        s = {"K": mk("K", "KRW", rows, {"2020-01-03": 10.0})}
        bt = Backtest(s, FX(["2020-01-01"], [1000.0]), Costs(ZERO, tax=True) if False else Costs(
            {"domestic": dict(ZERO["domestic"], dividend_tax=0.154), "overseas": ZERO["overseas"]}),
            Hold({"K": 1.0}, "K", kr_stock_etfs=("K",)), "2020-01-02", "2020-01-06", capital_krw=1000)
        r = bt.run()
        # 10주, 배당 100 → 세후 84.6 → 다음날 90에 0.94주 추가 → (10+0.94)*90
        self.assertAlmostEqual(r.final_after_liq, (10 + 84.6 / 90) * 90 + 0.0, places=6)
        self.assertAlmostEqual(r.stats["tax_div_krw"], 15.4, places=6)

    def test_overseas_fx_and_tax_with_deduction(self):
        rows = [("2020-12-30", 100, 100), ("2020-12-31", 100, 100), ("2021-01-04", 200, 200)]
        s = {"U": mk("U", "USD", rows)}
        fx = FX(["2020-12-31", "2021-01-04"], [1000.0, 1100.0])
        cfg = {"domestic": ZERO["domestic"], "overseas": dict(ZERO["overseas"], fx_spread=0.01,
                                                                capital_gains_tax=0.22,
                                                                capital_gains_deduction_krw=2_500_000)}
        bt = Backtest(s, fx, Costs(cfg), Hold({"U": 1.0}, "U"), "2020-12-31", "2021-01-04",
                      capital_krw=10_000_000)
        r = bt.run()
        usd = 10_000_000 / (1000 * 1.01)            # 환전
        qty = usd / 100
        proceeds_usd = qty * 200
        gain_krw = proceeds_usd * 1100 - usd * 1000  # 원화 환산 양도차익
        tax = (gain_krw - 2_500_000) * 0.22
        final = proceeds_usd * 1100 * (1 - 0.01) - tax
        self.assertAlmostEqual(r.final_after_liq, final, places=2)

    def test_signal_executes_next_open(self):
        # 1월 말 종가가 10개월 평균보다 높으면 2월 첫날 시가에 사야 함(1월 말에 사면 안 됨)
        rows, safe = [], []
        import datetime as dt
        d = dt.date(2019, 1, 1)
        px = 100.0
        while d <= dt.date(2020, 2, 5):
            if d.weekday() < 5:
                o = px
                if d == dt.date(2020, 2, 3):
                    o = 150.0
                c = 150.0 if d >= dt.date(2020, 1, 31) else px
                rows.append((d.isoformat(), o, c))
                safe.append((d.isoformat(), 1.0, 1.0))
            d += dt.timedelta(days=1)
        s = {"K": mk("K", "KRW", rows), "C": mk("C", "KRW", safe)}
        strat = SMATrend("K", "C", months=10)
        bt = Backtest(s, FX(["2019-01-01"], [1.0]), Costs(ZERO, tax=False), strat, "2020-01-02", "2020-02-05",
                      capital_krw=1000, record_trades=True)
        bt.run()
        buys = [t for t in bt.trade_log if t[1] == "K" and t[2] == "BUY"]
        self.assertEqual(buys[0][0], "2020-02-03")
        self.assertEqual(buys[0][4], 150.0)


if __name__ == "__main__":
    unittest.main()
