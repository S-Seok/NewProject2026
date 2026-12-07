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

    def __init__(self, risk, safe, thr=10, exit_ma=5, trend=200, kr_stock_etfs=()):
        self.risk, self.safe = risk, safe
        self.thr, self.exit_ma, self.trend = thr, exit_ma, trend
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
        sma_t = sum(xs[-self.trend:]) / self.trend
        sma_x = sum(xs[-self.exit_ma:]) / self.exit_ma
        r = self.rsi(xs[-60:])
        if not self.inpos and c > sma_t and r < self.thr:
            self.inpos = True
            return {self.risk: 1.0}
        if self.inpos and c > sma_x:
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
