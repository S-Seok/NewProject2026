"""민감도·과최적화 점검: 숫자·체결 방식·비용·금액·기간을 바꿔도 결론이 유지되는지.
실행: python3 scripts/run_sensitivity.py  (먼저 run_committee_backtest.py 와 같은 데이터 필요)
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from run_committee_backtest import KR, KR_STOCK, US, run  # noqa: E402
from trader.backtest.metrics import compare, window_cagr  # noqa: E402
from trader.backtest.strategies import Hold, SMATrend  # noqa: E402

BASE = {"KR": lambda: Hold({"069500.KS": 1.0}, "069500.KS", kr_stock_etfs=KR_STOCK),
        "US": lambda: Hold({"SPY": 1.0}, "SPY")}
WIN = {"KR": KR, "US": US}
rows = []


def test(label, team, mk, window=None, **kw):
    window = window or WIN[team]
    base_kw = {k: v for k, v in kw.items() if k in ("cost_mult", "fx_mult", "capital", "exec_at")}
    b = run(BASE[team](), window, **base_kw)
    r = run(mk(), window, **kw)
    m = compare(r, b)
    rows.append({"label": label, "team": team, "window": window, "cagr": r.cagr, "base": b.cagr,
                 "excess": r.cagr - b.cagr, "mdd": m["mdd"], "roll3": m["roll3_win"], "t": m["t_stat"]})
    print(f"{label:42s} {window[0]}~{window[1]}  세후 {r.cagr:6.2%}  기준선 {b.cagr:6.2%}  초과 {r.cagr - b.cagr:+6.2%}"
          f"  MDD {m['mdd']:7.2%}  3년승 {m['roll3_win']:4.0%}  t {m['t_stat']:+.2f}")


kr_tr = lambda n=10, d=None: (lambda: SMATrend("069500.KS", "114260.KS", n, daily_days=d, kr_stock_etfs=KR_STOCK))
us_tr = lambda n=10, d=None: (lambda: SMATrend("SPY", "BIL", n, daily_days=d))
kr_g = lambda w=0.2, g="GLD", reb="annual": (lambda: Hold({"069500.KS": 1 - w, g: w}, "069500.KS", reb,
                                                          kr_stock_etfs=KR_STOCK))
us_g = lambda w=0.2, g="GLD", reb="annual": (lambda: Hold({"SPY": 1 - w, g: w}, "SPY", reb))

print("■ 추세: 평균 기간 바꾸기")
for n in (6, 8, 10, 12):
    test(f"국내 추세 {n}개월선", "KR", kr_tr(n))
    test(f"해외 추세 {n}개월선", "US", us_tr(n))
test("국내 추세 200일선(월말 판단)", "KR", kr_tr(d=200))
test("해외 추세 200일선(월말 판단)", "US", us_tr(d=200))
print("■ 체결: 다음 날 종가로")
test("국내 추세 10개월 / 종가 체결", "KR", kr_tr(), exec_at="close")
test("해외 추세 10개월 / 종가 체결", "US", us_tr(), exec_at="close")
test("국내 금20 / 종가 체결", "KR", kr_g(), exec_at="close")
test("해외 금20 / 종가 체결", "US", us_g(), exec_at="close")
print("■ 비용 2배, 환전 야간요율(0.5%)")
for lab, kw in (("비용 2배", {"cost_mult": 2.0}), ("환전 0.5%", {"fx_mult": 10.0})):
    test(f"국내 추세 10개월 / {lab}", "KR", kr_tr(), **kw)
    test(f"해외 추세 10개월 / {lab}", "US", us_tr(), **kw)
    test(f"국내 금20 / {lab}", "KR", kr_g(), **kw)
    test(f"해외 금20 / {lab}", "US", us_g(), **kw)
print("■ 투자금 규모 (해외 양도세 250만원 공제 효과)")
for cap in (3_000_000, 100_000_000):
    test(f"국내 추세 10개월 / {cap // 10000}만원", "KR", kr_tr(), capital=cap)
    test(f"해외 추세 10개월 / {cap // 10000}만원", "US", us_tr(), capital=cap)
    test(f"국내 금20 / {cap // 10000}만원", "KR", kr_g(), capital=cap)
    test(f"해외 금20 / {cap // 10000}만원", "US", us_g(), capital=cap)
print("■ 금 비중·상품·비율 맞추기")
for w in (0.1, 0.15, 0.25, 0.3):
    test(f"국내 금{int(w * 100)}", "KR", kr_g(w))
    test(f"해외 금{int(w * 100)}", "US", us_g(w))
test("국내 금20 / 비율 맞추기 없음", "KR", kr_g(reb="never"))
test("해외 금20 / 비율 맞추기 없음", "US", us_g(reb="never"))
test("국내 금20 / IAU(보수 낮은 금 ETF)", "KR", kr_g(g="IAU"))
test("국내 금20 / ACE KRX금현물(411060)", "KR", kr_g(g="411060.KS"), window=("2022-01-03", KR[1]))
test("국내 금20 / GLD 같은 기간", "KR", kr_g(), window=("2022-01-03", KR[1]))
print("■ 기간: 2026년 빼고, 앞·뒤 반")
test("국내 추세 10개월 / ~2025년 말", "KR", kr_tr(), window=(KR[0], "2025-12-30"))
test("해외 추세 10개월 / ~2025년 말", "US", us_tr(), window=(US[0], "2025-12-31"))
test("국내 금20 / ~2025년 말", "KR", kr_g(), window=(KR[0], "2025-12-30"))
test("해외 금20 / ~2025년 말", "US", us_g(), window=(US[0], "2025-12-31"))
test("국내 추세 10개월 / 2019-06~", "KR", kr_tr(), window=("2019-06-03", KR[1]))
test("해외 추세 10개월 / 2017~", "US", us_tr(), window=("2017-01-03", US[1]))
print("■ 시작 연도 바꾸기 (각 해 1월에 시작해 끝까지)")
for y in range(2012, 2023, 2):
    test(f"국내 추세 10개월 / {y}~", "KR", kr_tr(), window=(f"{y}-01-02", KR[1]))
    test(f"국내 금20 / {y}~", "KR", kr_g(), window=(f"{y}-01-02", KR[1]))
for y in range(2008, 2023, 2):
    test(f"해외 추세 10개월 / {y}~", "US", us_tr(), window=(f"{y}-01-02", US[1]))
    test(f"해외 금20 / {y}~", "US", us_g(), window=(f"{y}-01-02", US[1]))

(ROOT / "results" / "sensitivity_2026-12-05.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))
