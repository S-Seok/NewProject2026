"""모의 운용 장부. 규칙이 확정(커밋)된 다음 거래일부터 가상 자금 100만 원으로 계산한다. 실제 주문은 없다.

실행: python -m backtest.paper [--refresh]  →  docs/paper.md
일봉으로 사후 계산하는 장부라 실제 체결(호가, 미체결)은 확인하지 못한다.
"""
import sys

import pandas as pd

from . import data as D
from . import universe as U
from .engine import run
from .ideas.d20261225 import DividendOrIndex
from .ideas.d20261228 import BreadthDailyExit
from .lab import ROOT
from .strategies import Buffett

# (전략, 시작일, 시장). 시작일은 규칙을 커밋한 뒤 처음 열린 장
BOOK = [(DividendOrIndex, "2026-12-28", "etf"), (BreadthDailyExit, "2026-12-29", "stock")]


def _from(cls, start):
    class Paper(cls):
        def on_day(self, i, pf):
            if self.M.dates[i] >= pd.Timestamp(start):
                self.last_pf = pf
                super().on_day(i, pf)
    return Paper()


def main():
    wide = list(dict.fromkeys(U.VINTAGE_2015 + U.LATER + U.CURRENT_58))
    etf = ["069500", "161510"]
    if "--refresh" in sys.argv:
        D.download(wide + etf, refresh=True)
        D.download_dividends(wide + etf, refresh=True)
    mk = {"stock": D.Market(wide).liquidity_filter(100), "etf": D.Market(etf, min_rows=200)}
    names = D.names()
    md = ["# 모의 운용 장부\n", f"자료 기준일 {mk['etf'].dates[-1].date()} · 가상 자금 각 100만 원 · 실제 주문 없음 · `python -m backtest.paper --refresh`\n",
          "| 에이전트 | 시작일 | 평가액 | 수익률 | 같은 기간 지수 | 매매(청산) | 보유 |", "|---|---|---|---|---|---|---|"]
    for cls, start, kind in BOOK:
        M, s = mk[kind], _from(cls, start)
        curve, trades = run(s, M, 1_000_000)
        idx = run(_from(Buffett, start), mk["etf"], 1_000_000)[0]
        held = ", ".join(f"{names[M.syms[j]]} {p.shares}주" for j, p in s.last_pf.positions.items()) or "현금 (진입 신호 대기)"
        md.append(f"| {cls.name} | {start} | {curve.iat[-1]:,.0f}원 | {curve.iat[-1] / 1e6 - 1:+.2%} | {idx.iat[-1] / 1e6 - 1:+.2%} | {len(trades)} | {held} |")
    (ROOT / "docs" / "paper.md").write_text("\n".join(md) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    main()
