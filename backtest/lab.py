"""전략 연구소: 등록된 모든 전략을 같은 기준으로 평가해 순위표를 만든다.

실행: python -m backtest.lab [--refresh]
결과: results/leaderboard.json, docs/leaderboard.md

관문
- 1차 관문: 학습·검증 두 구간 모두에서 기준선(KODEX 200 분배금 재투자)보다 연복리가 높고,
  최대 낙폭이 기준선보다 10%p 넘게 나쁘지 않아야 한다. 조건(종목군·자금 규모)을 바꾼 시험 대부분에서 성립해야 한다.
- 최종 시험: 1차 관문을 통과한 전략에만 2024년 이후 구간 성적을 연다 (같은 기준).
- 이후 드라이런(실시간 모의) 4주를 거쳐야 자금을 배정한다.
시험한 전략 수가 늘수록 우연히 통과하는 전략도 생기므로, 시험 횟수를 모두 기록한다.
"""
import importlib
import json
import pkgutil
import sys
from pathlib import Path

import numpy as np

from . import data as D
from . import ideas
from . import universe as U
from .dividend import Miller, OHiggins, Weiss, hold
from .engine import metrics, run
from .strategies import (Antonacci, Buffett, Connors, Darvas, Driehaus, Faber, Livermore, Minervini, Turtle,
                         Williams, WilliamsETF)

ROOT = Path(__file__).resolve().parent.parent
PERIODS = {"학습": ("2016-01-01", "2019-12-31"), "검증": ("2020-01-01", "2023-12-31"), "최종": ("2024-01-01", "2100-01-01")}
MDD_SLACK = 0.10

BASE = [
    ("2026-12-09", [(Williams, "stock"), (WilliamsETF, "etf"), (Turtle, "stock"), (Minervini, "stock"), (Connors, "stock")]),
    ("2026-12-23", [(Darvas, "stock"), (Driehaus, "stock"), (Antonacci, "etf"), (Faber, "etf"), (Livermore, "etf"),
                    (OHiggins, "div"), (Miller, "div"), (Weiss, "div"),
                    (hold("161510", "보유: PLUS 고배당주"), "etf"), (hold("458730", "보유: TIGER 미국배당다우존스"), "etf")]),
]


def registry():
    out = [(d, c, k) for d, items in BASE for c, k in items]
    for m in sorted(x.name for x in pkgutil.iter_modules(ideas.__path__)):
        mod = importlib.import_module(f"{ideas.__name__}.{m}")
        day = f"{m[1:5]}-{m[5:7]}-{m[7:9]}"
        out += [(day, c, k) for c, k in mod.IDEAS]
    return out


def markets():
    wide = list(dict.fromkeys(U.VINTAGE_2015 + U.LATER + U.CURRENT_58))
    etfs = list(dict.fromkeys(list(U.ETFS) + U.DIVIDEND_ETFS + U.SECTOR_ETFS + U.EXTRA_ETFS))
    codes = list(dict.fromkeys(wide + U.DIVIDEND_EXTRA + etfs))
    refresh = "--refresh" in sys.argv
    D.download(codes, refresh=refresh)
    D.download_dividends(codes, refresh=refresh)
    w = D.Market(wide).liquidity_filter(100)
    v = D.Market(U.VINTAGE_2015).liquidity_filter(100)
    dv = D.Market(list(dict.fromkeys(wide + U.DIVIDEND_EXTRA))).liquidity_filter(200)
    e = D.Market(etfs, min_rows=200)
    caps = (1_000_000, 10_000_000)
    return {"stock": [(m, c) for m in (w, v) for c in caps], "div": [(dv, c) for c in caps], "etf": [(e, c) for c in caps]}, e


def slices(curve, M, cls):
    out = {}
    first = min((M.C[s].first_valid_index() for s in (cls.only or [])), default=None) if cls.only and len(cls.only) <= 2 else None
    for p, (a, b) in PERIODS.items():
        c = curve[(curve.index >= a) & (curve.index <= b)]
        if len(c) < 200 or (first is not None and first > c.index[0]):
            out[p] = None          # 그 구간에 상품이 없었음
        else:
            m = metrics(c, [])
            out[p] = (m["cagr"], m["mdd"])
    return out


def main():
    mk, etf_market = markets()
    bench = slices(run(Buffett(), etf_market)[0], etf_market, Buffett)
    rows = []
    for n, (day, cls, kind) in enumerate(registry(), 1):
        runs = []
        for M, cap in mk[kind]:
            strat = cls()
            curve, trades = run(strat, M, cap)
            runs.append((slices(curve, M, cls), len(trades), len(curve)))
        row = {"no": n, "name": cls.name, "investor": cls.investor, "kind": kind, "added": day,
               "rule": " ".join((cls.__doc__ or "").split()), "periods": {}, "trades_per_month": float(np.median([t / (L / 21) for _, t, L in runs]))}
        need = len(runs) if len(runs) <= 2 else len(runs) - 1
        ok = {}
        for p in PERIODS:
            vals = [r[p] for r, _, _ in runs if r[p] is not None]
            if not vals:
                row["periods"][p] = None
                ok[p] = None
                continue
            wins = sum(c > bench[p][0] and d >= bench[p][1] - MDD_SLACK for c, d in vals)
            ok[p] = wins >= min(need, len(vals))
            row["periods"][p] = {"cagr": float(np.median([c for c, _ in vals])), "mdd": float(np.median([d for _, d in vals])),
                                 "excess": float(np.median([c for c, _ in vals]) - bench[p][0]), "wins": f"{wins}/{len(vals)}"}
        row["gate1"] = None if ok["학습"] is None or ok["검증"] is None else bool(ok["학습"] and ok["검증"])
        row["final"] = bool(ok["최종"]) if row["gate1"] else None
        if not row["gate1"]:
            row["periods"]["최종"] = None      # 1차 관문 통과 전에는 최종 구간 성적을 열지 않는다
        rows.append(row)
    key = lambda r: (r["final"] is True, r["gate1"] is True,
                     min((r["periods"][p] or {"excess": -9})["excess"] for p in ("학습", "검증")))
    rows.sort(key=key, reverse=True)
    out = {"data_through": str(etf_market.dates[-1].date()), "trials": len(rows), "periods": PERIODS,
           "benchmark": {p: {"cagr": v[0], "mdd": v[1]} for p, v in bench.items()}, "rows": rows}
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "leaderboard.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    f = lambda x: "—" if x is None else f"{x['cagr']:+.1%} ({x['excess']:+.1%}p) / {x['mdd']:.0%}"
    g = {True: "✅ 통과", False: "❌", None: "자료 부족"}
    md = [f"# 전략 순위표\n", f"자료 기준일 {out['data_through']} · 지금까지 시험한 전략 {len(rows)}개 · `python -m backtest.lab` 로 갱신\n",
          "칸 읽는 법: 연복리 (기준선 대비 초과분) / 최대 낙폭. 여러 조건(종목군 2가지 × 자금 100만·1000만 원) 시험의 중간값.\n",
          f"기준선 KODEX 200 (분배금 재투자): 학습 {bench['학습'][0]:+.1%} / {bench['학습'][1]:.0%} · 검증 {bench['검증'][0]:+.1%} / {bench['검증'][1]:.0%} · 최종 {bench['최종'][0]:+.1%} / {bench['최종'][1]:.0%}\n",
          "| 순위 | 에이전트 | 추가일 | 학습 2016~2019 | 검증 2020~2023 | 1차 관문 | 최종 2024~ | 월 매매 |", "|---|---|---|---|---|---|---|---|"]
    for k, r in enumerate(rows, 1):
        fin = "미공개" if not r["gate1"] else f"{f(r['periods']['최종'])} {g[r['final']]}"
        md.append(f"| {k} | {r['name']} | {r['added']} | {f(r['periods']['학습'])} | {f(r['periods']['검증'])} | {g[r['gate1']]} | {fin} | {r['trades_per_month']:.1f} |")
    (ROOT / "docs" / "leaderboard.md").write_text("\n".join(md) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    main()
