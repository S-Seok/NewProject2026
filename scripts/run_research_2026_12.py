"""연구: 지수 ETF를 이기는 전략 찾기 (docs/committee/2026-12-07-research-plan.md 의 사전 등록 계획 그대로).
실행: python3 scripts/fetch_prices.py && python3 scripts/fetch_prices.py research && python3 scripts/run_research_2026_12.py
결과: results/research_2026-12.json
"""
import csv
import io
import json
import math
import statistics
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from trader.backtest.data import load_fx, load_series  # noqa: E402
from trader.backtest.engine import Backtest, Costs  # noqa: E402
from trader.backtest.metrics import compare  # noqa: E402
from trader.backtest.strategies import Hold, TopNMomentum  # noqa: E402

P = ROOT / "data" / "prices"
CFG = json.loads((ROOT / "config" / "backtest_costs_2026.json").read_text())
END = "2026-12-04"
CAPITAL = 10_000_000

SECTORS = ["XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY"]
COUNTRIES = ["EWA", "EWC", "EWD", "EWG", "EWH", "EWI", "EWJ", "EWK", "EWL", "EWM", "EWN", "EWO", "EWP",
             "EWQ", "EWS", "EWU", "EWW", "EWY", "EWZ", "EWT", "SPY"]
KR_SECTORS = ["091160.KS", "091170.KS", "091180.KS", "102960.KS", "102970.KS", "117460.KS", "117680.KS",
              "117700.KS", "140700.KS", "140710.KS"]
US_FACTORS = ["RSP", "IWD", "IWF", "IWN", "IWO", "IWM", "MDY", "VBR", "VTV", "VUG", "VIG", "DVY", "SCHD",
              "MTUM", "QUAL", "USMV", "VLUE", "SIZE", "SPLV", "QQQ"]
KR_FACTORS = ["229200.KS", "279530.KS", "161510.KS", "211560.KS", "104530.KS"]
KR_STOCK = tuple(["069500.KS"] + KR_SECTORS + KR_FACTORS)

S, missing = {}, []
for n in ["SPY", "BIL", "069500.KS", "114260.KS"] + SECTORS + COUNTRIES + US_FACTORS + KR_SECTORS + KR_FACTORS:
    if n in S:
        continue
    try:
        S[n] = load_series(P, n, "KRW" if n.endswith(".KS") else "USD")
    except FileNotFoundError:
        missing.append(n)
FX = load_fx(P)


def run(strategy, start, end=END, cost_mult=1.0):
    return Backtest(S, FX, Costs(CFG, cost_mult=cost_mult), strategy, start, end, capital_krw=CAPITAL).run()


def base_strategy(team):
    return Hold({"069500.KS": 1.0}, "069500.KS", kr_stock_etfs=KR_STOCK) if team == "KR" else Hold({"SPY": 1.0}, "SPY")


def month_after(d, months):
    y, m = int(d[:4]), int(d[5:7]) + months
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return f"{y}-{m:02d}-01"


def first_start(assets, months_needed):
    latest = max(S[a].dates[0] for a in assets)
    return month_after(latest, months_needed + 1)


def evaluate(mk, team, start, end=END):
    b = run(base_strategy(team), start, end)
    r = run(mk(), start, end)
    m = compare(r, b, None, [])
    half = mid(start, end)
    return {"start": start, "end": end, "cagr": r.cagr, "base": b.cagr, "excess": r.cagr - b.cagr,
            "t": m["t_stat"], "mdd": m["mdd"], "base_mdd": compare(b, None)["mdd"], "roll3": m["roll3_win"],
            "trades_py": m["trades_per_year"], "half": half}


def mid(a, b):
    import datetime as dt
    d0, d1 = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
    return (d0 + (d1 - d0) / 2).isoformat()


def family(name, team, variants, needed_assets, months_needed):
    """variants: {label: factory}. 전체 기간, 앞/뒤 반, 비용 2배까지 계산하고 사전 등록 기준을 판정."""
    start = first_start(needed_assets, months_needed)
    res = {}
    for lab, mk in variants.items():
        e = evaluate(mk, team, start)
        h = e["half"]
        first = evaluate(mk, team, start, h)
        second = evaluate(mk, team, h)
        b2 = run(base_strategy(team), start, cost_mult=2.0)
        r2 = run(mk(), start, cost_mult=2.0)
        e.update({"first_excess": first["excess"], "second_excess": second["excess"],
                  "cost2_excess": r2.cagr - b2.cagr})
        res[lab] = e
        print(f"  {name:8s} {lab:22s} {start}~  세후 {e['cagr']:6.2%} 기준 {e['base']:6.2%} 초과 {e['excess']:+6.2%} "
              f"t {e['t']:+.2f}  앞 {first['excess']:+6.2%} 뒤 {second['excess']:+6.2%}  비용2배 {e['cost2_excess']:+6.2%} "
              f"MDD {e['mdd']:6.1%}/{e['base_mdd']:6.1%}")
    # 앞 기간에서 가장 좋은 변형을 골라 뒤 기간 성적 확인 (본 적 없는 데이터)
    best = max(res, key=lambda k: res[k]["first_excess"])
    share_pos = sum(1 for v in res.values() if v["excess"] > 0) / len(res)
    return {"start": start, "variants": res, "walkforward_pick": best,
            "walkforward_oos_excess": res[best]["second_excess"], "share_positive": share_pos}


def judge(v, fam, t_bonf):
    c1 = v["excess"] > 0
    c2 = v["t"] >= 2.0
    c3 = fam["walkforward_oos_excess"] > 0
    c4 = fam["share_positive"] >= 0.75
    c5 = v["cost2_excess"] > 0
    c6 = v["mdd"] >= v["base_mdd"] - 0.10
    if all((c1, c2, c3, c4, c5, c6)):
        g = "확실히 이김" + (" (다중검정 보정도 통과)" if v["t"] >= t_bonf else " (다중검정 보정은 미통과)")
    elif all((c1, c3, c4, c5)):
        g = "가능성 있음"
    else:
        g = "탈락"
    return g, [c1, c2, c3, c4, c5, c6]


def french():
    out = {}
    for fname, cols in (("ff5_factors_monthly.zip", None), ("ff_momentum_monthly.zip", None)):
        p = P / fname
        if not p.exists():
            continue
        z = zipfile.ZipFile(p)
        text = z.read(z.namelist()[0]).decode("latin-1")
        header, rows = None, []
        for line in text.splitlines():
            parts = [x.strip() for x in line.split(",")]
            if header is None and len(parts) > 1 and parts[0] == "" and any(c in parts for c in ("Mkt-RF", "Mom")):
                header = parts
                continue
            if header is not None:
                if len(parts) != len(header) or not parts[0].isdigit() or len(parts[0]) != 6:
                    if rows:
                        break
                    continue
                rows.append(parts)
        for j, col in enumerate(header[1:], start=1):
            series = [(r[0], float(r[j]) / 100) for r in rows]
            out[col] = series
    stats = {}
    for col, series in out.items():
        if col == "RF":
            continue
        for lab, a, b in (("1963-1999", "196307", "199912"), ("2000-", "200001", "999999")):
            xs = [x for d, x in series if a <= d <= b]
            if len(xs) < 24:
                continue
            mu, sd = statistics.mean(xs), statistics.stdev(xs)
            stats[f"{col} {lab}"] = {"ann": mu * 12, "t": mu / (sd / math.sqrt(len(xs))), "months": len(xs),
                                     "last": series[-1][0]}
    return stats


def main():
    out = {"missing": missing, "families": {}, "single": {}}
    print("데이터 없음:", missing)
    fams = {}
    # H1 미국 업종 모멘텀
    v = {f"{L}개월-상위{N}": (lambda L=L, N=N: TopNMomentum(SECTORS, "SPY", L, 1, N)) for L in (3, 6, 9, 12) for N in (2, 3)}
    fams["H1 미국 업종"] = family("H1", "US", v, SECTORS, 13)
    # H2 국가 모멘텀
    v = {f"{L}개월-상위{N}": (lambda L=L, N=N: TopNMomentum(COUNTRIES, "SPY", L, 1, N)) for L in (3, 6, 9, 12) for N in (3, 5)}
    fams["H2 국가"] = family("H2", "US", v, COUNTRIES, 13)
    # H3 국내 업종 모멘텀
    krs = [a for a in KR_SECTORS if a in S]
    v = {f"{L}개월-상위{N}": (lambda L=L, N=N: TopNMomentum(krs, "069500.KS", L, 1, N, kr_stock_etfs=KR_STOCK))
         for L in (3, 6, 12) for N in (2, 3)}
    fams["H3 국내 업종"] = family("H3", "KR", v, krs, 13)
    # H4 절대 모멘텀 필터 (기본형 12-1)
    v = {"업종12-1 상위3+BIL": lambda: TopNMomentum(SECTORS, "SPY", 12, 1, 3, safe="BIL")}
    fams["H4a 미국 업종+필터"] = family("H4a", "US", v, SECTORS + ["BIL"], 13)
    v = {"국가12-1 상위5+BIL": lambda: TopNMomentum(COUNTRIES, "SPY", 12, 1, 5, safe="BIL")}
    fams["H4b 국가+필터"] = family("H4b", "US", v, COUNTRIES + ["BIL"], 13)
    v = {"국내업종12-1 상위3+국고채": lambda: TopNMomentum(krs, "069500.KS", 12, 1, 3, safe="114260.KS",
                                                     kr_stock_etfs=KR_STOCK)}
    fams["H4c 국내 업종+필터"] = family("H4c", "KR", v, krs + ["114260.KS"], 13)
    # H5 국내↔미국 (원화 환산 모멘텀)
    v = {f"{L}개월": (lambda L=L: TopNMomentum(["069500.KS", "SPY"], "069500.KS", L, 0, 1, in_krw=True,
                                               kr_stock_etfs=KR_STOCK)) for L in (6, 12)}
    fams["H5 국내↔미국 (KR 기준선)"] = family("H5k", "KR", v, ["069500.KS", "SPY"], 13)
    fams["H5 국내↔미국 (US 기준선)"] = family("H5u", "US", v, ["069500.KS", "SPY"], 13)
    out["families"] = fams
    # H5 50:50 기준선 대비
    start = fams["H5 국내↔미국 (KR 기준선)"]["start"]
    mix = run(Hold({"069500.KS": .5, "SPY": .5}, "069500.KS", "annual", kr_stock_etfs=KR_STOCK), start)
    for L in (6, 12):
        r = run(TopNMomentum(["069500.KS", "SPY"], "069500.KS", L, 0, 1, in_krw=True, kr_stock_etfs=KR_STOCK), start)
        m = compare(r, mix)
        out["single"][f"H5 {L}개월 vs 50:50"] = {"start": start, "cagr": r.cagr, "base": mix.cagr,
                                                 "excess": r.cagr - mix.cagr, "t": m["t_stat"], "mdd": m["mdd"]}
        print(f"  H5 {L}개월 vs 50:50  세후 {r.cagr:6.2%} 기준 {mix.cagr:6.2%} t {m['t_stat']:+.2f}")
    # H6 스타일·팩터 ETF 그냥 보유
    for a in US_FACTORS + KR_FACTORS:
        if a not in S:
            continue
        team = "KR" if a.endswith(".KS") else "US"
        start = month_after(S[a].dates[0], 1)
        e = evaluate(lambda a=a, team=team: Hold({a: 1.0}, "069500.KS" if team == "KR" else "SPY",
                                                   kr_stock_etfs=KR_STOCK), team, start)
        b2 = run(base_strategy(team), start, cost_mult=2.0)
        r2 = run(Hold({a: 1.0}, "069500.KS" if team == "KR" else "SPY", kr_stock_etfs=KR_STOCK), start, cost_mult=2.0)
        first = evaluate(lambda a=a, team=team: Hold({a: 1.0}, "069500.KS" if team == "KR" else "SPY",
                                                       kr_stock_etfs=KR_STOCK), team, start, e["half"])
        second = evaluate(lambda a=a, team=team: Hold({a: 1.0}, "069500.KS" if team == "KR" else "SPY",
                                                        kr_stock_etfs=KR_STOCK), team, e["half"])
        e.update({"first_excess": first["excess"], "second_excess": second["excess"], "cost2_excess": r2.cagr - b2.cagr})
        out["single"][f"H6 {a}"] = e
        print(f"  H6 {a:10s} {start}~ 세후 {e['cagr']:6.2%} 기준 {e['base']:6.2%} 초과 {e['excess']:+6.2%} t {e['t']:+.2f} "
              f"앞 {first['excess']:+6.2%} 뒤 {second['excess']:+6.2%} MDD {e['mdd']:6.1%}/{e['base_mdd']:6.1%}")
    # 판정
    n_tests = sum(len(f["variants"]) for f in fams.values()) + len(out["single"])
    t_bonf = statistics.NormalDist().inv_cdf(1 - 0.05 / n_tests)
    out["n_tests"], out["t_bonferroni"] = n_tests, t_bonf
    out["verdicts"] = {}
    for fname, f in fams.items():
        for lab, v in f["variants"].items():
            out["verdicts"][f"{fname} / {lab}"] = judge(v, f, t_bonf)
    for k, v in out["single"].items():
        if k.startswith("H6"):
            pseudo = {"walkforward_oos_excess": v["second_excess"], "share_positive": 1.0 if v["excess"] > 0 else 0.0}
            out["verdicts"][k] = judge(v, pseudo, t_bonf)
    print(f"\n시험 수 {n_tests}, 보정 기준 t ≥ {t_bonf:.2f}")
    for k, (g, cs) in out["verdicts"].items():
        if g != "탈락":
            print(" ", g, "|", k, cs)
    print("탈락:", sum(1 for g, _ in out["verdicts"].values() if g == "탈락"))
    out["french"] = french()
    for k, v in out["french"].items():
        print(f"  팩터 {k:22s} 연 {v['ann']:+6.2%}  t {v['t']:+.2f}  ({v['months']}개월, 마지막 {v['last']})")
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "research_2026-12.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
