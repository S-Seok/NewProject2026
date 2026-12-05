"""투자위원회 후보 전략 백테스트 (2026-12-05 첫 도전 후보).

실행 순서:
  1) python3 scripts/fetch_prices.py          # data/prices/ 에 시세·분배금·환율 받기
  2) python3 scripts/run_committee_backtest.py # results/committee_2026-12-05.json 생성

모든 결과는 원화 계좌 기준, 비용·세금을 뺀 순수익, 마지막 날 전부 팔았다고 가정(청산)한 값입니다.
"""
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from trader.backtest.data import load_fx, load_series  # noqa: E402
from trader.backtest.engine import Backtest, Costs  # noqa: E402
from trader.backtest.metrics import compare, corr, monthly_log_returns, regimes_from, window_return  # noqa: E402
from trader.backtest.strategies import GEM, RSI2, Hold, SMATrend  # noqa: E402

P = ROOT / "data" / "prices"
CFG = json.loads((ROOT / "config" / "backtest_costs_2026.json").read_text())
CCY = {"SPY": "USD", "EFA": "USD", "AGG": "USD", "IEF": "USD", "TLT": "USD", "GLD": "USD", "BIL": "USD",
       "SHY": "USD", "IAU": "USD", "069500.KS": "KRW", "102110.KS": "KRW", "114260.KS": "KRW",
       "148070.KS": "KRW", "132030.KS": "KRW", "411060.KS": "KRW"}
KR_STOCK = ("069500.KS", "102110.KS")
KR = ("2011-12-01", "2026-12-04")
US = ("2007-06-01", "2026-12-04")
CAPITAL = 10_000_000

S = {n: load_series(P, n, c) for n, c in CCY.items()}
FXR = load_fx(P)
REG = {"KR": regimes_from(S["069500.KS"]), "US": regimes_from(S["SPY"])}


def run(strategy, window, capital=CAPITAL, **kw):
    cost_mult = kw.pop("cost_mult", 1.0)
    tax = kw.pop("tax", True)
    fx_mult = kw.pop("fx_mult", 1.0)
    costs = Costs(CFG, cost_mult=cost_mult, tax=tax, fx_mult=fx_mult)
    return Backtest(S, FXR, costs, strategy, window[0], window[1], capital_krw=capital, **kw).run()


def candidates():
    k = {
        "KR_BASE": (lambda: Hold({"069500.KS": 1.0}, "069500.KS", kr_stock_etfs=KR_STOCK), KR, "KR"),
        "KR_TREND10": (lambda: SMATrend("069500.KS", "114260.KS", 10, kr_stock_etfs=KR_STOCK), KR, "KR"),
        "KR_RSI2": (lambda: RSI2("069500.KS", "114260.KS", 10, kr_stock_etfs=KR_STOCK), KR, "KR"),
        "KR_GOLDFUT_BOND": (lambda: Hold({"132030.KS": .5, "148070.KS": .5}, "132030.KS", "annual"), KR, "KR"),
        "KR_BASE80_GLD20": (lambda: Hold({"069500.KS": .8, "GLD": .2}, "069500.KS", "annual",
                                         kr_stock_etfs=KR_STOCK), KR, "KR"),
        "KR_BASE80_GOLDFUT20": (lambda: Hold({"069500.KS": .8, "132030.KS": .2}, "069500.KS", "annual",
                                             kr_stock_etfs=KR_STOCK), KR, "KR"),
        "US_BASE": (lambda: Hold({"SPY": 1.0}, "SPY"), US, "US"),
        "US_TREND10": (lambda: SMATrend("SPY", "BIL", 10), US, "US"),
        "US_GEM": (lambda: GEM("SPY", "EFA", "AGG", "SHY"), US, "US"),
        "US_RSI2": (lambda: RSI2("SPY", "BIL", 10), US, "US"),
        "US_PERMANENT": (lambda: Hold({"SPY": .25, "TLT": .25, "GLD": .25, "BIL": .25}, "SPY", "annual"), US, "US"),
        "US_GOLDTREND": (lambda: SMATrend("GLD", "IEF", 10), US, "US"),
        "US_SPY80_GLD20": (lambda: Hold({"SPY": .8, "GLD": .2}, "SPY", "annual"), US, "US"),
        "US_BUFFETT90_10": (lambda: Hold({"SPY": .9, "SHY": .1}, "SPY", "annual"), US, "US"),
        "US_GLD": (lambda: Hold({"GLD": 1.0}, "GLD"), US, "US"),
    }
    return k


SPLITS = {"KR": ["2019-06-01"], "US": ["2017-01-01"]}
CRISES = [("2008-09-01", "2009-03-09", "2008 금융위기"), ("2018-10-01", "2018-12-31", "2018 4분기 급락"),
          ("2020-02-19", "2020-03-23", "코로나 급락"), ("2022-01-01", "2022-10-14", "2022 금리 급등"),
          ("2026-06-01", "2026-07-30", "2026 여름 급변")]


def summarize(m):
    keep = {k: v for k, v in m.items() if k not in ("stats",)}
    keep["stats"] = {k: round(v, 0) for k, v in m["stats"].items()}
    return keep


def main():
    out = {"capital_krw": CAPITAL, "windows": {"KR": KR, "US": US}, "results": {}, "data_fixes": {},
           "fx_last": [FXR.dates[-1], FXR.values[-1]]}
    for n, s in S.items():
        if s.fixes:
            out["data_fixes"][n] = s.fixes
    runs = {}
    for name, (mk, win, team) in candidates().items():
        runs[name] = (run(mk(), win), team)
    for name, (r, team) in runs.items():
        base = runs[f"{team}_BASE"][0] if not name.endswith("_BASE") else None
        m = compare(r, base, REG[team], SPLITS[team])
        m["crises"] = {lab: window_return(r.nav, a, b) for a, b, lab in CRISES}
        # 겉 수익 → 비용 → 세금 단계 (같은 전략을 비용·세금 없이 다시 계산)
        mk, win, _ = candidates()[name]
        g = run(mk(), win, cost_mult=0.0, tax=False)
        c = run(mk(), win, tax=False)
        m["waterfall"] = {"gross": g.cagr, "after_costs": c.cagr, "after_tax": r.cagr}
        out["results"][name] = summarize(m)
        print(f"{name:20s} 세후 {r.cagr:6.2%}  겉 {g.cagr:6.2%}  비용후 {c.cagr:6.2%}  MDD {m['mdd']:7.2%}  "
              f"최악해 {m['worst_year']:7.2%}  초과 {m.get('excess_cagr', 0):+6.2%}  3년승 {m.get('roll3_win') or 0:4.0%}  "
              f"t {m.get('t_stat', 0):+.2f}  매매/년 {m['trades_per_year']:.1f}")
    # 상관 (원화 월 로그수익, 2012-01 이후 공통 구간)
    ml = {n: monthly_log_returns(r) for n, (r, _) in runs.items()}
    names = list(ml)
    cm = {}
    for a in names:
        for b in names:
            ks = sorted(k for k in ml[a] if k in ml[b] and k >= "2012-01")
            cm[f"{a}|{b}"] = corr([ml[a][k] for k in ks], [ml[b][k] for k in ks])
    out["correlations"] = cm
    dest = ROOT / "results"
    dest.mkdir(exist_ok=True)
    (dest / "committee_2026-12-05.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    print("저장:", dest / "committee_2026-12-05.json")


if __name__ == "__main__":
    main()
