"""후보 전략들. 모두 '그날 종가까지의 정보'로 목표 비중만 냅니다(14.3: 에이전트는 주문하지 않음)."""


class Hold:
    """고정 비중 보유. rebalance='annual' 이면 매년 12월 마지막 거래일 신호 → 1월 첫 거래일 체결."""

    def __init__(self, weights, calendar_asset, rebalance="never", kr_stock_etfs=()):
        self.w = dict(weights)
        self.assets = list(weights)
        self.calendar_asset = calendar_asset
        self.rebalance = rebalance
        self.kr_stock_etfs = kr_stock_etfs

    def on_close(self, ctx, force=False):
        if force:
            return self.w
        if self.rebalance == "annual" and ctx.trades_today(self.calendar_asset) \
                and ctx.is_month_end(self.calendar_asset) and ctx.today[5:7] == "12":
            return self.w
        return None


class SMATrend:
    """Faber(2007) 10개월선: 월말 가격 > 최근 N개 월말 평균 → 위험자산, 아니면 안전자산.
    daily_days 를 주면 월말에 'N일 이동평균' 으로 판단(200일선 변형)."""

    def __init__(self, risk, safe, months=10, daily_days=None, kr_stock_etfs=()):
        self.risk, self.safe = risk, safe
        self.months = months
        self.daily_days = daily_days
        self.assets = [risk, safe]
        self.calendar_asset = risk
        self.kr_stock_etfs = kr_stock_etfs

    def on_close(self, ctx, force=False):
        if not force and not (ctx.trades_today(self.risk) and ctx.is_month_end(self.risk)):
            return None
        if self.daily_days:
            xs = ctx.closes(self.risk, self.daily_days)
        else:
            xs = ctx.month_end_closes(self.risk, self.months)
        if xs is None:
            return {self.safe: 1.0}
        return {self.risk: 1.0} if ctx.close(self.risk) > sum(xs) / len(xs) else {self.safe: 1.0}


class GEM:
    """Antonacci(2014) 듀얼 모멘텀: 12개월 총수익이 단기국채보다 높으면 미국·선진국 중 강한 쪽, 아니면 채권."""

    def __init__(self, us, intl, bonds, tbill, lookback=12):
        self.us, self.intl, self.bonds, self.tbill = us, intl, bonds, tbill
        self.lb = lookback
        self.assets = [us, intl, bonds, tbill]
        self.calendar_asset = us
        self.kr_stock_etfs = ()

    def _ret(self, ctx, a):
        xs = ctx.month_end_closes(a, self.lb + 1, field="adj")
        return None if xs is None else xs[-1] / xs[0] - 1

    def on_close(self, ctx, force=False):
        if not force and not (ctx.trades_today(self.us) and ctx.is_month_end(self.us)):
            return None
        r_us, r_in, r_tb = self._ret(ctx, self.us), self._ret(ctx, self.intl), self._ret(ctx, self.tbill)
        if None in (r_us, r_in, r_tb):
            return {self.bonds: 1.0}
        if r_us > r_tb:
            return {self.us: 1.0} if r_us >= r_in else {self.intl: 1.0}
        return {self.bonds: 1.0}


class RSI2:
    """Connors & Alvarez(2008) RSI(2) 눌림목: 200일선 위에서 RSI(2) < thr 이면 매수, 종가가 5일선 위로 가면 매도.
    신호는 종가, 체결은 다음 거래일(엔진 설정)."""

    def __init__(self, risk, safe, thr=10, exit_ma=5, trend=200, kr_stock_etfs=(), stop=None):
        self.risk, self.safe = risk, safe
        self.thr, self.exit_ma, self.trend = thr, exit_ma, trend
        self.stop = stop  # 예: 0.10 → 신호일 종가보다 10% 넘게 떨어지면 손절 (trend=0 이면 추세 필터 없음)
        self.entry = None
        self.assets = [risk, safe]
        self.calendar_asset = risk
        self.kr_stock_etfs = kr_stock_etfs
        self.inpos = False

    @staticmethod
    def rsi(closes, n=2):
        ag = al = 0.0
        for i in range(1, len(closes)):
            ch = closes[i] - closes[i - 1]
            g, l = max(ch, 0.0), max(-ch, 0.0)
            if i <= n:
                ag += g / n
                al += l / n
            else:
                ag = (ag * (n - 1) + g) / n
                al = (al * (n - 1) + l) / n
        if al == 0:
            return 100.0
        return 100 - 100 / (1 + ag / al)

    def on_close(self, ctx, force=False):
        if force:
            self.inpos = False
            return {self.safe: 1.0}
        if not ctx.trades_today(self.risk):
            return None
        xs = ctx.closes(self.risk, max(self.trend, 60))
        if xs is None:
            return None
        c = xs[-1]
        trend_ok = True if not self.trend else c > sum(xs[-self.trend:]) / self.trend
        sma_x = sum(xs[-self.exit_ma:]) / self.exit_ma
        r = self.rsi(xs[-60:])
        if not self.inpos and trend_ok and r < self.thr:
            self.inpos = True
            self.entry = c
            return {self.risk: 1.0}
        if self.inpos and (c > sma_x or (self.stop and c < self.entry * (1 - self.stop))):
            self.inpos = False
            return {self.safe: 1.0}
        return None


class TopNMomentum:
    """상대 모멘텀 순환 (Jegadeesh·Titman 1993, Moskowitz·Grinblatt 1999의 업종 모멘텀을 ETF로).
    매월 말 universe 를 과거 lookback 개월 총수익(최근 skip 개월 제외)으로 줄 세워 상위 top 개를 같은 비중으로 보유.
    safe 를 주면 절대 모멘텀 필터: 고른 종목의 수익이 safe 보다 낮으면 그 몫은 safe 로."""

    def __init__(self, universe, calendar_asset, lookback=12, skip=1, top=3, safe=None, in_krw=False,
                 kr_stock_etfs=()):
        self.universe = list(universe)
        self.lookback, self.skip, self.top = lookback, skip, top
        self.safe = safe
        self.in_krw = in_krw
        self.assets = self.universe + ([safe] if safe and safe not in universe else [])
        self.calendar_asset = calendar_asset
        self.kr_stock_etfs = kr_stock_etfs

    def on_close(self, ctx, force=False):
        if not force and not (ctx.trades_today(self.calendar_asset) and ctx.is_month_end(self.calendar_asset)):
            return None
        scores = []
        for a in self.universe:
            r = ctx.total_return(a, self.lookback, self.skip, self.in_krw)
            if r is not None:
                scores.append((r, a))
        if len(scores) < self.top:
            return {self.safe: 1.0} if self.safe else None
        scores.sort(reverse=True)
        pick = scores[:self.top]
        w = {}
        safe_r = ctx.total_return(self.safe, self.lookback, self.skip, self.in_krw) if self.safe else None
        for r, a in pick:
            k = self.safe if (self.safe and safe_r is not None and r < safe_r) else a
            w[k] = w.get(k, 0.0) + 1.0 / self.top
        return w


def _period_end(ctx, cal, freq):
    if not (ctx.trades_today(cal) and ctx.is_month_end(cal)):
        return False
    m = int(ctx.today[5:7])
    return freq == "M" or (freq == "Q" and m % 3 == 0) or (freq == "A" and m == 12)


class EqualWeight:
    """같은 비중 바스켓을 freq(M/Q/A) 마다 다시 같은 비중으로 맞춤 (리밸런싱 수확, Fernholz·Shay 1982)."""

    def __init__(self, universe, calendar_asset, freq="M", kr_stock_etfs=()):
        self.universe = list(universe)
        self.assets = list(universe)
        self.calendar_asset = calendar_asset
        self.freq = freq
        self.kr_stock_etfs = kr_stock_etfs

    def on_close(self, ctx, force=False):
        if force or _period_end(ctx, self.calendar_asset, self.freq):
            return {a: 1.0 / len(self.universe) for a in self.universe}
        return None


def _vol(ctx, a, days):
    import math
    xs = ctx.closes(a, days + 1)
    if xs is None:
        return None
    rs = [math.log(xs[i] / xs[i - 1]) for i in range(1, len(xs)) if xs[i - 1] > 0 and xs[i] > 0]
    if len(rs) < days // 2:
        return None
    m = sum(rs) / len(rs)
    return (sum((r - m) ** 2 for r in rs) / (len(rs) - 1)) ** 0.5


class VolSort:
    """매월 말 최근 days 일 변동성으로 줄 세워 높은(high=True) 또는 낮은 절반을 같은 비중으로 보유."""

    def __init__(self, universe, calendar_asset, days=60, high=True, frac=0.5, kr_stock_etfs=()):
        self.universe = list(universe)
        self.assets = list(universe)
        self.calendar_asset = calendar_asset
        self.days, self.high, self.frac = days, high, frac
        self.kr_stock_etfs = kr_stock_etfs

    def on_close(self, ctx, force=False):
        if not force and not (ctx.trades_today(self.calendar_asset) and ctx.is_month_end(self.calendar_asset)):
            return None
        vs = [(v, a) for a in self.universe for v in [_vol(ctx, a, self.days)] if v is not None]
        if not vs:
            return {a: 1.0 / len(self.universe) for a in self.universe}
        vs.sort(reverse=self.high)
        k = max(1, int(round(len(vs) * self.frac)))
        return {a: 1.0 / k for _, a in vs[:k]}


class Reversal:
    """횡단면 단기 반전 (Jegadeesh 1990, Lehmann 1990): 최근 days 거래일 수익이 가장 낮은 bottom 개를 같은 비중으로.
    freq='W' 면 기준 종목의 5거래일마다, 'M' 이면 월말마다 교체."""

    def __init__(self, universe, calendar_asset, days=5, bottom=3, freq="W", kr_stock_etfs=()):
        self.universe = list(universe)
        self.assets = list(universe)
        self.calendar_asset = calendar_asset
        self.days, self.bottom, self.freq = days, bottom, freq
        self.kr_stock_etfs = kr_stock_etfs
        self.n = 0

    def on_close(self, ctx, force=False):
        if not force:
            if not ctx.trades_today(self.calendar_asset):
                return None
            self.n += 1
            if self.freq == "W" and self.n % 5:
                return None
            if self.freq == "M" and not ctx.is_month_end(self.calendar_asset):
                return None
        rs = []
        for a in self.universe:
            now, then = ctx.adj(a), ctx.adj(a, self.days)
            if now and then:
                rs.append((now / then - 1, a))
        if len(rs) < self.bottom:
            return {a: 1.0 / len(self.universe) for a in self.universe}
        rs.sort()
        return {a: 1.0 / self.bottom for _, a in rs[:self.bottom]}


class Grid:
    """분할매수(그리드) + 손절. 처음 1/n 매수 → 종가가 마지막 매수 신호가보다 step 떨어질 때마다 1/n 추가(최대 n번)
    → 종가 ≥ 평균단가×(1+step) 이면 전부 매도. n번 다 산 뒤 평균단가×(1-2·step) 아래면 전부 손절하고 cooldown 거래일 쉼.
    평균단가는 신호일 종가로 추정(실제 체결은 엔진이 다음 날 시가로)."""

    def __init__(self, risk, safe, step=0.05, n=4, cooldown=20, kr_stock_etfs=()):
        self.risk, self.safe = risk, safe
        self.step, self.n, self.cooldown = step, n, cooldown
        self.assets = [risk, safe]
        self.calendar_asset = risk
        self.kr_stock_etfs = kr_stock_etfs
        self.k, self.buys, self.rest = 0, [], 0

    def _w(self):
        f = self.k / self.n
        return {self.risk: f, self.safe: 1.0 - f} if f < 1 else {self.risk: 1.0}

    def on_close(self, ctx, force=False):
        c = ctx.close(self.risk)
        if force:
            self.k, self.buys, self.rest = 1, [c], 0
            return self._w()
        if not ctx.trades_today(self.risk):
            return None
        if self.rest > 0:
            self.rest -= 1
            if self.rest == 0:
                self.k, self.buys = 1, [c]
                return self._w()
            return None
        if self.k == 0:
            self.k, self.buys = 1, [c]
            return self._w()
        avg = sum(self.buys) / len(self.buys)
        if c >= avg * (1 + self.step):
            self.k, self.buys = 0, []
            return {self.safe: 1.0}
        if self.k >= self.n and c <= avg * (1 - 2 * self.step):
            self.k, self.buys, self.rest = 0, [], self.cooldown
            return {self.safe: 1.0}
        if self.k < self.n and c <= self.buys[-1] * (1 - self.step):
            self.k += 1
            self.buys.append(c)
            return self._w()
        return None
