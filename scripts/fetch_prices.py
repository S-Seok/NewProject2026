"""백테스트용 공개 시세 내려받기 (주문·계좌와 무관, 조회 전용).

실행: python3 scripts/fetch_prices.py            (기본 묶음)
      python3 scripts/fetch_prices.py research   (연구용 섹터·국가·팩터 ETF + Fama-French 팩터)
결과: data/prices/<심볼>.csv, data/prices/<심볼>_div.csv, data/prices/fx_usdkrw_fred.csv,
      data/prices/manifest.json (언제, 어디서 받았는지)

- 시세·분배금: 야후 파이낸스 공개 차트 API (일봉, 분할 반영 가격 + 배당 이벤트)
- 원·달러 환율: 미국 연준 FRED DEXKOUS (정오 기준 환율, 일별)
- 외부 패키지 없이 Python 3.9+ 표준 라이브러리만 사용합니다.
- data/ 폴더는 .gitignore 에 있어 GitHub에 올라가지 않습니다(데이터 재배포 금지).
"""
import csv
import datetime as dt
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "prices"

SYMBOLS = [
    # 미국 상장 ETF
    "SPY", "EFA", "AGG", "IEF", "TLT", "GLD", "BIL", "SHY", "IAU",
    # 국내 상장 ETF
    "069500.KS",  # KODEX 200
    "102110.KS",  # TIGER 200 (데이터 교차 확인용)
    "114260.KS",  # KODEX 국고채3년
    "148070.KS",  # KOSEF 국고채10년
    "132030.KS",  # KODEX 골드선물(H)
    "411060.KS",  # ACE KRX금현물
    # 지수·환율 (교차 확인용)
    "^GSPC", "^KS11", "KRW=X",
]
# 연구용 추가 묶음: python3 scripts/fetch_prices.py research
RESEARCH = [
    # 미국 섹터 SPDR 9개 (1998-12 상장, 처음부터 있던 것만 써서 생존 편향 없음)
    "XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY",
    # 국가 ETF (iShares, 2000년 이전 상장분)
    "EWA", "EWC", "EWD", "EWG", "EWH", "EWI", "EWJ", "EWK", "EWL", "EWM", "EWN", "EWO", "EWP",
    "EWQ", "EWS", "EWU", "EWW", "EWY", "EWZ", "EWT", "EEM",
    # 미국 스타일·팩터 ETF
    "RSP", "IWD", "IWF", "IWN", "IWO", "IWM", "MDY", "VBR", "VTV", "VUG", "VIG", "DVY", "SCHD",
    "MTUM", "QUAL", "USMV", "VLUE", "SIZE", "SPLV", "QQQ",
    # 국내 업종·스타일 ETF
    "091160.KS", "091170.KS", "091180.KS", "102960.KS", "102970.KS", "117460.KS", "117680.KS",
    "117700.KS", "140700.KS", "140710.KS", "229200.KS", "279530.KS", "161510.KS", "211560.KS",
    "104530.KS",
]
B = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
FRENCH = {
    "ff5_factors_monthly.zip": "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_5_Factors_2x3_CSV.zip",
    "ff_momentum_monthly.zip": "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Momentum_Factor_CSV.zip",
}
# 3차 연구(변동성·개별 종목 팩터): python3 scripts/fetch_prices.py french
FRENCH2 = {
    "ff3_factors_monthly.zip": B + "F-F_Research_Data_Factors_CSV.zip",
    "ff_st_reversal_monthly.zip": B + "F-F_ST_Reversal_Factor_CSV.zip",
    "ff_st_reversal_daily.zip": B + "F-F_ST_Reversal_Factor_daily_CSV.zip",
    "ff_lt_reversal_monthly.zip": B + "F-F_LT_Reversal_Factor_CSV.zip",
    "ff_port_var.zip": B + "Portfolios_Formed_on_VAR_CSV.zip",
    "ff_port_resvar.zip": B + "Portfolios_Formed_on_RESVAR_CSV.zip",
    "ff_port_beta.zip": B + "Portfolios_Formed_on_BETA_CSV.zip",
    "ff_port_op.zip": B + "Portfolios_Formed_on_OP_CSV.zip",
    "ff_port_beme.zip": B + "Portfolios_Formed_on_BE-ME_CSV.zip",
    "ff_6_me_strev.zip": B + "6_Portfolios_ME_Prior_1_0_CSV.zip",
}
FRENCH2_SYMBOLS = ["SPHB"]
START = 946684800  # 2000-01-01
UA = {"User-Agent": "Mozilla/5.0 (backtest data fetch)"}


def get(url, binary=False):
    req = urllib.request.Request(url, headers=UA)
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
                return data if binary else data.decode("utf-8")
        except Exception as e:  # 네트워크 일시 오류는 잠시 후 재시도
            if attempt == 3:
                raise
            print(f"  재시도 {attempt + 1}: {e}")
            time.sleep(3 * (attempt + 1))


def fetch_yahoo(sym):
    end = int(time.time()) + 86400
    q = urllib.parse.urlencode({"period1": START, "period2": end, "interval": "1d",
                                "events": "div,split", "includeAdjustedClose": "true"})
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?{q}"
    j = json.loads(get(url))["chart"]["result"][0]
    tz = j["meta"].get("gmtoffset", 0)
    q0 = j["indicators"]["quote"][0]
    adj = j["indicators"].get("adjclose", [{}])[0].get("adjclose") or q0["close"]
    rows = []
    for i, t in enumerate(j.get("timestamp", [])):
        c = q0["close"][i]
        if c is None:
            continue
        d = dt.datetime.utcfromtimestamp(t + tz).date().isoformat()
        o = q0["open"][i] if q0["open"][i] is not None else c
        rows.append([d, o, q0["high"][i], q0["low"][i], c, adj[i], q0["volume"][i]])
    # 같은 날짜가 두 번 오면 마지막 값 사용
    dedup = {}
    for r in rows:
        dedup[r[0]] = r
    rows = [dedup[k] for k in sorted(dedup)]
    divs = []
    for ev in (j.get("events", {}).get("dividends", {}) or {}).values():
        d = dt.datetime.utcfromtimestamp(ev["date"] + tz).date().isoformat()
        divs.append([d, ev["amount"]])
    splits = []
    for ev in (j.get("events", {}).get("splits", {}) or {}).values():
        d = dt.datetime.utcfromtimestamp(ev["date"] + tz).date().isoformat()
        splits.append([d, ev.get("numerator"), ev.get("denominator")])
    return url, rows, sorted(divs), sorted(splits), j["meta"].get("currency")


def fetch_fred(series="DEXKOUS"):
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}"
    text = get(url)
    rows = []
    for line in text.splitlines()[1:]:
        d, v = line.split(",")
        if v not in (".", ""):
            rows.append([d, float(v)])
    return url, rows


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    french = mode == "french"
    research = mode == "research" or french
    symbols = FRENCH2_SYMBOLS if french else (RESEARCH if research else SYMBOLS)
    zips = FRENCH2 if french else FRENCH
    mpath = OUT / "manifest.json"
    manifest = json.loads(mpath.read_text()) if mpath.exists() else {"files": {}}
    manifest["fetched_at_utc" + ("_research" if research else "")] = \
        dt.datetime.utcnow().isoformat(timespec="seconds") + "Z"
    ok = True
    if research:
        for fname, url in zips.items():
            try:
                (OUT / fname).write_bytes(get(url, binary=True))
                manifest["files"][fname] = {"source": url}
                print(f"[완료] {fname}")
            except Exception as e:
                print(f"[실패] {fname}: {e}")
                ok = False
    for sym in symbols:
        name = sym.replace("^", "IDX_").replace("=", "_")
        try:
            url, rows, divs, splits, ccy = fetch_yahoo(sym)
        except Exception as e:
            print(f"[실패] {sym}: {e}")
            ok = False
            continue
        with open(OUT / f"{name}.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["date", "open", "high", "low", "close", "adjclose", "volume"])
            w.writerows(rows)
        with open(OUT / f"{name}_div.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["ex_date", "amount"])
            w.writerows(divs)
        manifest["files"][name] = {"symbol": sym, "source": url.split("?")[0], "currency": ccy,
                                   "rows": len(rows), "first": rows[0][0] if rows else None,
                                   "last": rows[-1][0] if rows else None, "dividends": len(divs),
                                   "splits": splits}
        print(f"[완료] {sym}: {len(rows)}일, 분배금 {len(divs)}건, {rows[0][0]}~{rows[-1][0]}")
        time.sleep(1)
    try:
        if research:
            raise StopIteration
        url, rows = fetch_fred()
        with open(OUT / "fx_usdkrw_fred.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["date", "krw_per_usd"])
            w.writerows(rows)
        manifest["files"]["fx_usdkrw_fred"] = {"source": url, "rows": len(rows),
                                               "first": rows[0][0], "last": rows[-1][0]}
        print(f"[완료] FRED DEXKOUS: {len(rows)}일, {rows[0][0]}~{rows[-1][0]}")
    except StopIteration:
        pass
    except Exception as e:
        print(f"[실패] FRED DEXKOUS: {e}")
        ok = False
    mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    print("모두 완료" if ok else "일부 실패 (위 [실패] 줄 확인)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
