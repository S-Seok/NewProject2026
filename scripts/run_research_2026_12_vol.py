"""연구 2: 변동성 먹기 전략과 개별 종목 퀀트 근거 (docs/committee/2026-12-07-research-plan-2-volatility.md 사전 등록 계획 그대로).
실행: python3 scripts/fetch_prices.py french && python3 scripts/run_research_2026_12_vol.py
결과: results/research_2026-12_vol.json
"""
import importlib.util
import json
import math
import statistics
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("r1", ROOT / "scripts" / "run_research_2026_12.py")
r1 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(r1)  # 1차 연구와 같은 데이터·엔진·판정 함수를 그대로 씀

from trader.backtest.data import load_series  # noqa: E402
from trader.backtest.metrics import compare  # noqa: E402
from trader.backtest.strategies import RSI2, EqualWeight, Grid, Hold, Reversal, VolSort  # noqa: E402

S, P, KR_STOCK = r1.S, r1.P, r1.KR_STOCK
S["SPHB"] = load_series(P, "SPHB", "USD")
KRS = [a for a in r1.KR_SECTORS if a in S]
UNIVERSES = {"국내업종": (KRS, "KR", "069500.KS"), "국가": (r1.COUNTRIES, "US", "SPY"),
             "미국업종": (r1.SECTORS, "US", "SPY")}
SINGLES = {"KODEX200": ("069500.KS", "114260.KS", "KR"), "SPY": ("SPY", "BIL", "US"),
           "코스닥150": ("229200.KS", "114260.KS", "KR")}


def part_a():
    fams, single = {}, {}
    for un, (u, team, cal) in UNIVERSES.items():
        kw = {"kr_stock_etfs": KR_STOCK}
        # A1 리밸런싱 수확
        v = {f"{f}": (lambda f=f: EqualWeight(u, cal, f, **kw)) for f in ("M", "Q", "A")}
        fams[f"A1 리밸런싱 {un}"] = r1.family(f"A1{un}", team, v, u, 13)
        start = fams[f"A1 리밸런싱 {un}"]["start"]
        bh = r1.run(Hold({a: 1.0 / len(u) for a in u}, cal, kr_stock_etfs=KR_STOCK), start)
        for f in ("M", "Q", "A"):
            r = r1.run(EqualWeight(u, cal, f, **kw), start)
            m = compare(r, bh)
            single[f"A1 {un} {f} vs 같은 묶음 그냥 보유"] = {"start": start, "cagr": r.cagr, "base": bh.cagr,
                                                       "excess": r.cagr - bh.cagr, "t": m["t_stat"]}
            print(f"  A1 {un} {f} vs 그냥보유 {r.cagr:6.2%} / {bh.cagr:6.2%} t {m['t_stat']:+.2f}")
        # A2 고변동 / 저변동 절반
        for hi, lab in ((True, "고변동"), (False, "저변동")):
            v = {f"{d}일": (lambda d=d, hi=hi: VolSort(u, cal, d, hi, 0.5, **kw)) for d in (60, 250)}
            fams[f"A2 {lab} {un}"] = r1.family(f"A2{lab[:1]}{un}", team, v, u, 13)
        # A4 단기 반전
        v = {"5일-매주": (lambda: Reversal(u, cal, 5, 3, "W", **kw)),
             "21일-매월": (lambda: Reversal(u, cal, 21, 3, "M", **kw))}
        fams[f"A4 단기반전 {un}"] = r1.family(f"A4{un}", team, v, u, 2)
    for sn, (risk, safe, team) in SINGLES.items():
        kw = {"kr_stock_etfs": KR_STOCK}
        v = {f"RSI{t}-{'추세' if tr else '무필터'}": (lambda t=t, tr=tr: RSI2(risk, safe, t, 5, tr, stop=0.10, **kw))
             for t in (5, 10, 20) for tr in (200, 0)}
        fams[f"A3 눌림목 {sn}"] = r1.family(f"A3{sn}", team, v, [risk, safe], 11)
        v = {f"간격{int(s * 100)}%": (lambda s=s: Grid(risk, safe, s, 4, 20, **kw)) for s in (0.05, 0.10)}
        fams[f"A5 분할매수 {sn}"] = r1.family(f"A5{sn}", team, v, [risk, safe], 1)
    # 참고: 고베타 ETF(SPHB) vs 저변동 ETF(SPLV) 그냥 보유
    for a in ("SPHB", "SPLV"):
        start = r1.month_after(S[a].dates[0], 1)
        e = r1.evaluate(lambda a=a: Hold({a: 1.0}, a), "US", start)
        single[f"참고 {a} 보유"] = e
        print(f"  참고 {a} {start}~ 세후 {e['cagr']:6.2%} 기준 {e['base']:6.2%} t {e['t']:+.2f} MDD {e['mdd']:.1%}/{e['base_mdd']:.1%}")
    return fams, single


def kr2025(fams):
    """국내 결과는 2026년 급등락을 빼고 2025년 말까지도 확인."""
    out = {}
    builders = {}
    for sn, (risk, safe, team) in SINGLES.items():
        if team == "KR":
            for t in (5, 10, 20):
                for tr in (200, 0):
                    builders[f"A3 눌림목 {sn} / RSI{t}-{'추세' if tr else '무필터'}"] = \
                        (lambda t=t, tr=tr, risk=risk, safe=safe: RSI2(risk, safe, t, 5, tr, stop=0.10, kr_stock_etfs=KR_STOCK))
            for s in (0.05, 0.10):
                builders[f"A5 분할매수 {sn} / 간격{int(s * 100)}%"] = \
                    (lambda s=s, risk=risk, safe=safe: Grid(risk, safe, s, 4, 20, kr_stock_etfs=KR_STOCK))
    u, team, cal = UNIVERSES["국내업종"]
    for f in ("M", "Q", "A"):
        builders[f"A1 리밸런싱 국내업종 / {f}"] = (lambda f=f: EqualWeight(u, cal, f, kr_stock_etfs=KR_STOCK))
    for hi, lab in ((True, "고변동"), (False, "저변동")):
        for d in (60, 250):
            builders[f"A2 {lab} 국내업종 / {d}일"] = (lambda d=d, hi=hi: VolSort(u, cal, d, hi, 0.5, kr_stock_etfs=KR_STOCK))
    builders["A4 단기반전 국내업종 / 5일-매주"] = lambda: Reversal(u, cal, 5, 3, "W", kr_stock_etfs=KR_STOCK)
    builders["A4 단기반전 국내업종 / 21일-매월"] = lambda: Reversal(u, cal, 21, 3, "M", kr_stock_etfs=KR_STOCK)
    for key, mk in builders.items():
        fam, var = key.split(" / ")
        start = fams[fam]["start"]
        e = r1.evaluate(mk, "KR", start, "2025-12-31")
        out[key] = {"excess": e["excess"], "t": e["t"]}
    return out


# ---------- B. Ken French (미국 전 종목, 상장폐지 포함, 비용 전) ----------
def read_french(fname):
    """[(구역 제목, {열이름: [(YYYYMM, 수익)]})] 파일 순서대로. 연간·종목수 구역은 날짜가 4자리라 비어 있음."""
    z = zipfile.ZipFile(P / fname)
    lines = z.read(z.namelist()[0]).decode("latin-1").splitlines()
    out, title, header, cur = [], "", None, None
    for ln in lines:
        parts = [x.strip() for x in ln.split(",")]
        if ln.startswith(","):
            header = parts
            cur = {c: [] for c in header[1:]}
            out.append((title, cur))
        elif header is not None and len(parts) == len(header) and parts[0].isdigit() and len(parts[0]) in (6, 8):
            for c, x in zip(header[1:], parts[1:]):
                v = float(x)
                if v > -99:
                    cur[c].append((parts[0], v / 100))
        elif ln.strip() and not parts[0].isdigit():
            title, header = ln.strip(), None
    return [(t, c) for t, c in out if any(c.values())]


def stats(xs):
    mu, sd = statistics.mean(xs), statistics.stdev(xs)
    return {"ann": mu * 12, "t": mu / (sd / math.sqrt(len(xs))), "months": len(xs)}


PERIODS = (("1963-1999", "196307", "199912"), ("2000-", "200001", "999999"))


def part_b():
    ff3 = read_french("ff3_factors_monthly.zip")[0][1]
    mkt = {d: x + rf for (d, x), (_, rf) in zip(ff3["Mkt-RF"], ff3["RF"])}
    out = {}

    def rel(series, label, vs_market=True):
        for pl, a, b in PERIODS:
            xs = [x - (mkt[d] if vs_market else 0) for d, x in series if a <= d <= b and d in mkt]
            if len(xs) >= 24:
                out[f"{label} {pl}"] = stats(xs)

    st = read_french("ff_st_reversal_monthly.zip")[0][1]["ST_Rev"]
    rel(st, "B1 단기반전 팩터(롱숏)", vs_market=False)
    six = read_french("ff_6_me_strev.zip")
    for sec, cols in six:
        if "Monthly" not in sec:
            continue
        w = "시총가중" if "Value" in sec else "동일가중"
        for c in ("SMALL LoPRIOR", "BIG LoPRIOR"):
            rel(cols[c], f"B1 지난달 하락 {('소형' if 'SMALL' in c else '대형')}({w}) - 시장")
    for fname, lab, cols in (("ff_port_var.zip", "B2 변동성", ("Lo 20", "Hi 20")),
                             ("ff_port_resvar.zip", "B2 잔차변동성", ("Lo 20", "Hi 20")),
                             ("ff_port_beta.zip", "B2 베타", ("Lo 20", "Hi 20")),
                             ("ff_port_op.zip", "B3 수익성", ("Lo 20", "Hi 20")),
                             ("ff_port_beme.zip", "B3 저평가(BE/ME)", ("Lo 20", "Hi 20"))):
        secs = read_french(fname)
        for sec, cs in secs:
            if "Monthly" not in sec:
                continue
            w = "시총가중" if "Value" in sec else "동일가중"
            for c in cols:
                if c in cs:
                    nm = {"Lo 20": "하위20%", "Hi 20": "상위20%"}[c]
                    rel(cs[c], f"{lab} {nm}({w}) - 시장")
    for k, v in out.items():
        print(f"  {k:45s} 연 {v['ann']:+6.2%}  t {v['t']:+5.2f}  ({v['months']}개월)")
    return out


def main():
    fams, single = part_a()
    n_tests = sum(len(f["variants"]) for f in fams.values())
    t_bonf = statistics.NormalDist().inv_cdf(1 - 0.05 / n_tests)  # 1차 연구와 같은 방식(한쪽 검정)
    verdicts = {}
    for fn, f in fams.items():
        for lab, v in f["variants"].items():
            g, c = r1.judge(v, f, t_bonf)
            verdicts[f"{fn} / {lab}"] = {"grade": g, "checks": c}
    print(f"\n시험 수 {n_tests}, 보정 기준 t ≥ {t_bonf:.2f}")
    for k, v in verdicts.items():
        if v["grade"] != "탈락":
            print(f"  {v['grade']} | {k} {v['checks']}")
    print(f"탈락: {sum(1 for v in verdicts.values() if v['grade'] == '탈락')}")
    print("\n국내 2025년 말까지")
    k25 = kr2025(fams)
    for k, v in k25.items():
        print(f"  {k:40s} 초과 {v['excess']:+6.2%} t {v['t']:+.2f}")
    print("\nB. Ken French")
    b = part_b()
    out = {"families": fams, "single": single, "n_tests": n_tests, "t_bonferroni": t_bonf,
           "verdicts": verdicts, "kr_to_2025": k25, "french": b}
    (ROOT / "results" / "research_2026-12_vol.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
