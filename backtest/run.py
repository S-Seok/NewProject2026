"""국내 전략 백테스트 실행: python -m backtest.run [--refresh]

결과: results/backtest_kr.json, 화면에 요약 표.
"""
import json
import sys
from pathlib import Path

import pandas as pd

from . import data as D
from . import universe as U
from .engine import metrics, monte_carlo, run
from .strategies import ETF, STOCK

ROOT = Path(__file__).resolve().parent.parent
PERIODS = {"학습": ("2016-01-01", "2021-12-31"), "검증": ("2022-01-01", "2100-01-01")}
CAPITAL = 1_000_000
UNIVERSES = {
    "넓은 종목군": "2015년 대형주(이후 부진·상장폐지 포함) + 이후 상장·성장주, 시점별 거래대금 상위 100개만 매수",
    "2015년 종목군": "2015년 무렵 대형주만 (이후 부진·상장폐지 포함), 시점별 거래대금 상위 100개만 매수",
    "기존 58개": "현재 기준 대형·중형주 58개 (연구 일지 #1, 생존 편향 큼)",
}


def evaluate(cls, M):
    curve, trades = run(cls(), M, CAPITAL)
    out = {"investor": cls.investor, "periods": {}}
    for pname, (s, e) in PERIODS.items():
        c = curve[(curve.index >= s) & (curve.index <= e)]
        i0, i1 = M.dates.get_loc(c.index[0]), M.dates.get_loc(c.index[-1])
        m = metrics(c, [t for t in trades if i0 <= t["exit_i"] <= i1])
        m.update(monte_carlo(c))
        m["p_retired_first_40"] = monte_carlo(c, ruin=-0.40).get("p_retired_first")
        out["periods"][pname] = m
    full = curve[curve.index >= PERIODS["학습"][0]]
    out["monthly"] = full.resample("ME").last().pct_change().dropna()
    out["weekly"] = [[d.strftime("%Y-%m-%d"), round(v / full.iat[0] * CAPITAL)] for d, v in full.resample("W-FRI").last().dropna().items()]
    yr = full.resample("YE").last()
    out["yearly"] = {str(d.year): v / p - 1 for d, v, p in zip(yr.index, yr, [full.iat[0]] + list(yr[:-1]))}
    return out


def show(title, res):
    print(f"\n== {title} ==")
    print(f"{'에이전트':16}|{'학습 연복리':>9}{'MDD':>7}{'월매매':>6}|{'검증 연복리':>9}{'MDD':>7}{'시작대비최저':>8}{'승률':>5}{'2배확률':>7}{'퇴출30':>7}{'퇴출40':>7}")
    for n, r in res.items():
        a, b = r["periods"]["학습"], r["periods"]["검증"]
        print(f"{n:16}|{a['cagr']:>10.1%}{a['mdd']:>8.0%}{a['trades_per_month']:>7.1f}|{b['cagr']:>10.1%}{b['mdd']:>8.0%}{b['worst_vs_start']:>10.0%}"
              f"{b['win_rate']:>6.0%}{b.get('p_double_5y', 0):>8.0%}{b.get('p_retired_first', 0):>8.0%}{b.get('p_retired_first_40') or 0:>8.0%}")


def main():
    codes = list(dict.fromkeys(U.VINTAGE_2015 + U.LATER + U.CURRENT_58 + list(U.ETFS)))
    D.download(codes, refresh="--refresh" in sys.argv)
    wide = list(dict.fromkeys(U.VINTAGE_2015 + U.LATER + U.CURRENT_58))
    markets = {
        "넓은 종목군": D.Market(wide).liquidity_filter(100),
        "2015년 종목군": D.Market(U.VINTAGE_2015).liquidity_filter(100),
        "기존 58개": D.Market(U.CURRENT_58),
    }
    etf_market = D.Market(list(U.ETFS))
    out = {"capital": CAPITAL, "data_through": str(etf_market.dates[-1].date()), "periods": PERIODS,
           "universes": {k: {"desc": v, "symbols": len(markets[k].syms)} for k, v in UNIVERSES.items()}, "stock": {}, "etf": {}}
    monthly = {}
    for uname, M in markets.items():
        res = {cls.name: evaluate(cls, M) for cls in STOCK}
        show(f"주식 전략 · {uname} ({len(M.syms)}종목)", res)
        if uname == "넓은 종목군":
            monthly.update({n: r["monthly"] for n, r in res.items()})
        out["stock"][uname] = res
    res = {cls.name: evaluate(cls, etf_market) for cls in ETF}
    show("ETF 전략", res)
    monthly.update({n: r["monthly"] for n, r in res.items()})
    out["etf"] = res
    corr = pd.DataFrame(monthly).corr()
    print("\n== 월간 수익률 상관관계 (2016~, 주식 전략은 넓은 종목군) ==")
    print(corr.round(2).to_string())
    out["correlation"] = corr.round(3).to_dict()
    for grp in list(out["stock"].values()) + [out["etf"]]:
        for r in grp.values():
            r.pop("monthly")
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "backtest_kr.json").write_text(json.dumps(out, ensure_ascii=False, default=float))
    print("\n저장: results/backtest_kr.json")


if __name__ == "__main__":
    main()
