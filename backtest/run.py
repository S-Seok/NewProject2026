"""국내 전략 백테스트 실행: python -m backtest.run

결과: results/backtest_kr.json (대시보드·리포트용), 화면에 요약 표.
"""
import json
import math
from pathlib import Path

import pandas as pd

from . import data as D
from .engine import metrics, monte_carlo, run
from .strategies import ALL, Buffett, WilliamsETF

ROOT = Path(__file__).resolve().parent.parent
PERIODS = {"학습 구간": ("2015-01-01", "2021-12-31"), "검증 구간": ("2022-01-01", None), "전체": ("2015-01-01", None)}
CAPITAL = 1_000_000


def frames(raw, start, end):
    bench = raw[D.BENCHMARK]
    cal = bench.index[(bench.index >= start) & ((bench.index <= end) if end else True)]
    warm = bench.index[bench.index < start][-260:]  # 지표 계산용 앞 구간
    full = warm.append(cal)
    return {s: df.reindex(full) for s, df in raw.items()}, full, len(warm)


def main():
    print("데이터 불러오는 중 ...")
    raw = D.load_universe()
    raw[D.BENCHMARK] = D.load(D.BENCHMARK)
    etf = {c: D.load(c) for c in WilliamsETF.universe}
    print(f"종목 {len(raw) - 1}개 + 기준선")
    out = {"capital": CAPITAL, "universe": len(raw) - 1, "periods": {}, "curves": {}}
    for pname, (start, end) in PERIODS.items():
        data, cal, warm = frames(raw, start, end)
        etf_data = {c: df.reindex(cal) for c, df in etf.items()}
        res = {}
        for cls in ALL + [Buffett]:
            strat = cls()
            universe = {Buffett: {D.BENCHMARK: data[D.BENCHMARK]}, WilliamsETF: etf_data}.get(cls, data)
            curve, trades = run(strat, universe, cal, CAPITAL)
            curve = curve.iloc[warm:]  # 워밍업 구간 제외 (그 기간엔 신호가 없도록 시작일 전 거래 제거)
            curve = curve / curve.iat[0] * CAPITAL
            trades = [t for t in trades if t["exit_i"] >= warm]
            m = metrics(curve, trades)
            m.update(monte_carlo(curve))
            m["investor"] = cls.investor
            res[cls.name] = m
            if pname == "전체":
                out["curves"][cls.name] = [[d.strftime("%Y-%m-%d"), round(v)] for d, v in curve.resample("W-FRI").last().dropna().items()]
                yearly = curve.resample("YE").last()
                prev = pd.concat([pd.Series([CAPITAL], index=[curve.index[0]]), yearly]).shift(1).iloc[1:]
                res[cls.name]["yearly"] = {str(d.year): v / p - 1 for d, v, p in zip(yearly.index, yearly, prev)}
        out["periods"][pname] = {"start": start, "end": str(cal[-1].date()), "results": res}
        print(f"\n== {pname} ({start} ~ {cal[-1].date()}) ==")
        print(f"{'에이전트':14}{'연복리':>8}{'총수익':>9}{'MDD':>8}{'샤프':>6}{'월매매':>7}{'승률':>6}{'2배(년)':>8}{'2배확률':>8}{'퇴출먼저':>8}")
        for n, m in res.items():
            ytd = m['years_to_double']
            print(f"{n:14}{m['cagr']:>8.1%}{m['total_return']:>9.1%}{m['mdd']:>8.1%}{m['sharpe']:>6.2f}{m['trades_per_month']:>7.1f}{m['win_rate']:>6.0%}"
                  f"{(f'{ytd:.1f}' if ytd else '-'):>8}{m.get('p_double_5y', 0):>8.0%}{m.get('p_retired_first', 0):>8.0%}")
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "backtest_kr.json").write_text(json.dumps(out, ensure_ascii=False, default=float))
    print("\n저장: results/backtest_kr.json")


if __name__ == "__main__":
    main()
