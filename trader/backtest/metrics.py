"""성과 지표: 기준선과 같은 방식으로 계산."""
import math


def month_end_nav(nav):
    out = []
    for i, (d, v) in enumerate(nav):
        if i == len(nav) - 1 or nav[i + 1][0][:7] != d[:7]:
            out.append((d[:7], v))
    return out


def max_drawdown(nav):
    peak, mdd, peak_d, trough_d, rec = -1, 0.0, None, None, None
    cur_peak_d = None
    worst = (0.0, None, None)
    for d, v in nav:
        if v > peak:
            peak, cur_peak_d = v, d
        dd = v / peak - 1
        if dd < worst[0]:
            worst = (dd, cur_peak_d, d)
    # 회복일: 최저점 이후 이전 고점을 다시 넘은 첫날
    dd, pk, tr = worst
    recovery = None
    if pk:
        pv = dict(nav)[pk]
        after = False
        for d, v in nav:
            if d == tr:
                after = True
            if after and v >= pv:
                recovery = d
                break
    return dd, pk, tr, recovery


def calendar_years(nav):
    out, prev = {}, nav[0][1]
    for i, (d, v) in enumerate(nav):
        if i == len(nav) - 1 or nav[i + 1][0][:4] != d[:4]:
            out[d[:4]] = v / prev - 1
            prev = v
    return out


def window_cagr(nav, start, end):
    pts = [(d, v) for d, v in nav if start <= d <= end]
    if len(pts) < 2:
        return None
    import datetime as dt
    d0 = dt.date(*map(int, pts[0][0].split("-")))
    d1 = dt.date(*map(int, pts[-1][0].split("-")))
    yrs = (d1 - d0).days / 365.25
    return (pts[-1][1] / pts[0][1]) ** (1 / yrs) - 1 if yrs > 0.2 else pts[-1][1] / pts[0][1] - 1


def window_return(nav, start, end):
    pts = [(d, v) for d, v in nav if start <= d <= end]
    if len(pts) < 2:
        return None
    # 구간 시작 직전 값 기준
    before = [v for d, v in nav if d < start]
    base = before[-1] if before else pts[0][1]
    return pts[-1][1] / base - 1


def compare(res, base, regimes=None, split_dates=()):
    """res, base: engine.Result. regimes: {date: label} (전날 국면을 다음 날 수익에 붙임)."""
    m = {}
    m["cagr"] = res.cagr
    m["cagr_pre_liq"] = res.cagr_pre_liq
    m["final_krw"] = res.final_after_liq
    dd, pk, tr, rec = max_drawdown(res.nav)
    m["mdd"], m["mdd_peak"], m["mdd_trough"], m["mdd_recovery"] = dd, pk, tr, rec
    yrs = calendar_years(res.nav)
    m["years"] = yrs
    m["worst_year"] = min(yrs.values())
    m["stats"] = res.stats
    m["trades_per_year"] = res.stats["trades"] / res.years
    m["turnover_per_year"] = res.stats["turnover_krw"] / res.years / res.capital
    if base is None:
        return m
    m["excess_cagr"] = res.cagr - base.cagr
    me, mb = month_end_nav(res.nav), month_end_nav(base.nav)
    bmap = dict(mb)
    keys = [k for k, _ in me if k in bmap]
    sv = dict(me)
    # 롤링 3년 승률
    win = tot = 0
    for i in range(36, len(keys)):
        a, b = keys[i - 36], keys[i]
        tot += 1
        if sv[b] / sv[a] > bmap[b] / bmap[a]:
            win += 1
    m["roll3_win"] = win / tot if tot else None
    # 월 초과수익(로그)의 t값, 추적오차
    ex = []
    for i in range(1, len(keys)):
        a, b = keys[i - 1], keys[i]
        ex.append(math.log(sv[b] / sv[a]) - math.log(bmap[b] / bmap[a]))
    n = len(ex)
    mu = sum(ex) / n
    sd = math.sqrt(sum((x - mu) ** 2 for x in ex) / (n - 1))
    m["tracking_error"] = sd * math.sqrt(12)
    m["t_stat"] = mu / (sd / math.sqrt(n)) if sd > 0 else 0.0
    # 월 수익 상관
    rs = [math.log(sv[keys[i]] / sv[keys[i - 1]]) for i in range(1, len(keys))]
    rb = [math.log(bmap[keys[i]] / bmap[keys[i - 1]]) for i in range(1, len(keys))]
    m["corr_base"] = corr(rs, rb)
    m["base_years"] = calendar_years(base.nav)
    # 국면별: 일 로그수익 차이 평균 × 252
    if regimes:
        bnav = dict(base.nav)
        agg = {}
        prev_d = None
        for d, v in res.nav:
            if prev_d is not None and d in bnav and prev_d in bnav:
                lab = regimes.get(prev_d)
                if lab:
                    x = math.log(v / dict_get(res, prev_d)) - math.log(bnav[d] / bnav[prev_d])
                    s = agg.setdefault(lab, [0.0, 0, 0.0, 0.0])
                    s[0] += x
                    s[1] += 1
                    s[2] += math.log(v / dict_get(res, prev_d))
                    s[3] += math.log(bnav[d] / bnav[prev_d])
            prev_d = d
        m["regimes"] = {k: {"days": c, "excess_ann": s / c * 252, "strat_ann": a / c * 252, "base_ann": b / c * 252}
                        for k, (s, c, a, b) in agg.items()}
    # 구간별 초과 (청산 전 가치 기준)
    m["splits"] = []
    pts = [res.nav[0][0]] + list(split_dates) + [res.nav[-1][0]]
    for a, b in zip(pts[:-1], pts[1:]):
        cs, cb = window_cagr(res.nav, a, b), window_cagr(base.nav, a, b)
        m["splits"].append((a, b, cs, cb, None if cs is None or cb is None else cs - cb))
    return m


_navcache = {}


def dict_get(res, d):
    key = id(res)
    if key not in _navcache:
        _navcache[key] = dict(res.nav)
    return _navcache[key][d]


def corr(x, y):
    n = min(len(x), len(y))
    x, y = x[:n], y[:n]
    mx, my = sum(x) / n, sum(y) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    sx = math.sqrt(sum((a - mx) ** 2 for a in x))
    sy = math.sqrt(sum((b - my) ** 2 for b in y))
    return sxy / (sx * sy) if sx and sy else 0.0


def monthly_log_returns(res):
    me = month_end_nav(res.nav)
    return {me[i][0]: math.log(me[i][1] / me[i - 1][1]) for i in range(1, len(me))}


def regimes_from(series, sma_days=200, vol_days=20, vol_lookback=252):
    """14.2의 4가지 국면: 200일선 위/아래 × 20일 변동성이 지난 1년 평균보다 큼/작음."""
    c, a, ds = series.close, series.adj, series.dates
    rets = [None] + [math.log(a[i] / a[i - 1]) for i in range(1, len(a))]
    vol = [None] * len(a)
    for i in range(vol_days, len(a)):
        w = rets[i - vol_days + 1:i + 1]
        mu = sum(w) / vol_days
        vol[i] = math.sqrt(sum((x - mu) ** 2 for x in w) / (vol_days - 1))
    out = {}
    run = 0.0
    for i in range(len(c)):
        run += c[i]
        if i >= sma_days:
            run -= c[i - sma_days]
        if i < max(sma_days, vol_lookback + vol_days):
            continue
        sma = run / sma_days
        vs = [v for v in vol[i - vol_lookback + 1:i + 1] if v is not None]
        avg = sum(vs) / len(vs)
        up = c[i] > sma
        hi = vol[i] > avg
        out[ds[i]] = ("상승" if up else "하락") + ("·변동큼" if hi else "·변동작음")
    return out
