"""백테스트 엔진 (설계 문서 6b단계, 14.7 순수익 방식).

하루씩 진행하며 실제로 계좌에서 일어나는 일을 그대로 흉내 냅니다.
- 계좌 통화는 원화. 미국 ETF는 원화를 달러로 바꿔서(환전 스프레드) 사고, 달러는 달러 현금으로 남습니다.
- 신호: 그날 종가까지의 정보로만 계산 (전략의 on_close)
- 체결: 다음 거래일 시가(기본) 또는 종가, 슬리피지·수수료·SEC 수수료 반영
- 분배금: 배당락일에 보유 주식 수 × 1주당 분배금, 세금(국내 15.4%, 미국 15%) 떼고 현금으로 → 다음 거래일 같은 종목 재투자
- 세금: 국내 주식형 ETF 매매차익 비과세 / 국내 기타 ETF 매매차익 15.4% (매도 때마다) /
        해외 ETF 연간 순이익(원화 환산) − 250만원 공제 후 22% (다음 해 첫 거래일에 납부)
- 마지막 날: 전부 팔고(비용·세금·환전 포함) 원화로 남는 돈 = 세후 청산 가치
"""
import math


class Costs:
    def __init__(self, cfg, cost_mult=1.0, tax=True, fx_mult=1.0):
        d, o = cfg["domestic"], cfg["overseas"]
        self.kr_comm = d["commission"] * cost_mult
        self.kr_slip = d["slippage"] * cost_mult
        self.kr_div_tax = d["dividend_tax"] if tax else 0.0
        self.kr_other_gain_tax = d["other_etf_gain_tax"] if tax else 0.0
        self.us_comm = o["commission"] * cost_mult
        self.us_slip = o["slippage"] * cost_mult
        self.us_sec = o["sec_fee_sell"] * cost_mult
        self.fx_spread = o["fx_spread"] * cost_mult * fx_mult
        self.us_div_tax = o["dividend_withholding"] if tax else 0.0
        self.us_cgt = o["capital_gains_tax"] if tax else 0.0
        self.us_deduction = o["capital_gains_deduction_krw"]

    def comm(self, ccy):
        return self.kr_comm if ccy == "KRW" else self.us_comm

    def slip(self, ccy):
        return self.kr_slip if ccy == "KRW" else self.us_slip


class Context:
    """전략이 보는 창. d 이후의 가격은 볼 수 없습니다."""

    def __init__(self, series, fx=None):
        self.series = series
        self.fx = fx
        self.today = None

    def _i(self, name):
        return self.series[name].idx_on_or_before(self.today)

    def close(self, name, back=0):
        i = self._i(name) - back
        return self.series[name].close[i] if i >= 0 else None

    def closes(self, name, n):
        i = self._i(name)
        if i - n + 1 < 0:
            return None
        return self.series[name].close[i - n + 1:i + 1]

    def adj(self, name, back=0):
        i = self._i(name) - back
        return self.series[name].adj[i] if i >= 0 else None

    def month_end_closes(self, name, n, field="close"):
        """오늘을 포함해 최근 n개 월말 값 (오늘이 월말이 아니면 마지막 값은 오늘 값)."""
        s = self.series[name]
        i = self._i(name)
        arr = s.close if field == "close" else s.adj
        out = [arr[i]]
        cur = s.dates[i][:7]
        j = i - 1
        while j >= 0 and len(out) < n:
            if s.dates[j][:7] != cur:
                out.append(arr[j])
                cur = s.dates[j][:7]
            j -= 1
        if len(out) < n:
            return None
        return list(reversed(out))

    def month_end_dates(self, name, n):
        """month_end_closes 와 같은 시점들의 날짜."""
        s = self.series[name]
        i = self._i(name)
        out = [s.dates[i]]
        cur = s.dates[i][:7]
        j = i - 1
        while j >= 0 and len(out) < n:
            if s.dates[j][:7] != cur:
                out.append(s.dates[j])
                cur = s.dates[j][:7]
            j -= 1
        if len(out) < n:
            return None
        return list(reversed(out))

    def total_return(self, name, months, skip=0, in_krw=False):
        """skip 개월 전 월말 기준으로 과거 months 개월 총수익(분배금 포함). in_krw 면 달러 자산을 원화로 환산."""
        xs = self.month_end_closes(name, months + skip + 1, field="adj")
        if xs is None:
            return None
        end, start = xs[-1 - skip], xs[0]
        r = end / start
        if in_krw and self.series[name].currency == "USD" and self.fx is not None:
            ds = self.month_end_dates(name, months + skip + 1)
            r *= self.fx.on(ds[-1 - skip]) / self.fx.on(ds[0])
        return r - 1

    def is_month_end(self, name):
        return self.series[name].is_month_end(self.today)

    def trades_today(self, name):
        return self.series[name].trades_on(self.today)


class Backtest:
    def __init__(self, series, fx, costs, strategy, start, end, capital_krw=10_000_000,
                 exec_at="open", rebalance_band=0.0, reinvest_dividends=True, record_trades=False):
        self.s = series
        self.fx = fx
        self.c = costs
        self.strategy = strategy
        self.start, self.end = start, end
        self.capital = capital_krw
        self.exec_at = exec_at
        self.band = rebalance_band
        self.reinvest = reinvest_dividends
        self.record_trades = record_trades
        self.assets = strategy.assets
        # 국내 주식형 ETF(매매차익 비과세) 목록은 전략이 알려 줌
        self.kr_stock_etfs = set(getattr(strategy, "kr_stock_etfs", ()))

    # ---------- 보조 ----------
    def ccy(self, a):
        return self.s[a].currency

    def fx_rate(self, d):
        return self.fx.on(d)

    def last_px(self, a, d):
        s = self.s[a]
        i = s.idx_on_or_before(d)
        return s.close[i]

    def exec_px(self, a, d):
        s = self.s[a]
        i = s.index[d]
        return s.open[i] if self.exec_at == "open" else s.close[i]

    def value_krw(self, d, use_exec=False):
        fx = self.fx_rate(d)
        v = self.cash["KRW"] + self.cash["USD"] * fx
        for a, q in self.shares.items():
            if q == 0:
                continue
            if use_exec and self.s[a].trades_on(d):
                p = self.exec_px(a, d)
            else:
                p = self.last_px(a, d)
            v += q * p * (fx if self.ccy(a) == "USD" else 1.0)
        return v

    # ---------- 매매 ----------
    def _sell(self, a, qty, px, d):
        if qty <= 0:
            return
        ccy = self.ccy(a)
        fill = px * (1 - self.c.slip(ccy))
        gross = qty * fill
        fee = gross * self.c.comm(ccy) + (gross * self.c.us_sec if ccy == "USD" else 0.0)
        net = gross - fee
        avg_cost = self.cost[a] / self.shares[a]
        basis = avg_cost * qty
        fx = self.fx_rate(d)
        self.stats["fees_krw"] += fee * (fx if ccy == "USD" else 1)
        self.stats["slippage_krw"] += qty * px * self.c.slip(ccy) * (fx if ccy == "USD" else 1)
        self.stats["turnover_krw"] += gross * (fx if ccy == "USD" else 1)
        self.stats["trades"] += 1
        if ccy == "USD":
            basis_krw = self.cost_krw[a] / self.shares[a] * qty
            gain_krw = net * fx - basis_krw
            y = d[:4]
            self.os_realized[y] = self.os_realized.get(y, 0.0) + gain_krw
            self.cost_krw[a] -= basis_krw
        else:
            gain = net - basis
            if a not in self.kr_stock_etfs and gain > 0 and self.c.kr_other_gain_tax > 0:
                tax = gain * self.c.kr_other_gain_tax
                net -= tax
                self.stats["tax_gain_krw"] += tax
        self.cost[a] -= basis
        self.shares[a] -= qty
        if self.shares[a] < 1e-12:
            self.shares[a] = 0.0
            self.cost[a] = 0.0
            self.cost_krw[a] = 0.0
        self.cash[ccy] += net
        if self.record_trades:
            self.trade_log.append((d, a, "SELL", qty, px))

    def _convert(self, to_ccy, amount_needed, d):
        """to_ccy 현금이 amount_needed 만큼 되도록 다른 통화를 환전 (가능한 만큼)."""
        fx = self.fx_rate(d)
        have = self.cash[to_ccy]
        short = amount_needed - have
        if short <= 1e-9:
            return
        if to_ccy == "USD":
            krw_needed = short * fx * (1 + self.c.fx_spread)
            krw = min(krw_needed, max(self.cash["KRW"], 0.0))
            usd = krw / (fx * (1 + self.c.fx_spread))
            self.cash["KRW"] -= krw
            self.cash["USD"] += usd
            self.stats["fx_cost_krw"] += krw - usd * fx
        else:
            usd_needed = short / (fx * (1 - self.c.fx_spread))
            usd = min(usd_needed, max(self.cash["USD"], 0.0))
            krw = usd * fx * (1 - self.c.fx_spread)
            self.cash["USD"] -= usd
            self.cash["KRW"] += krw
            self.stats["fx_cost_krw"] += usd * fx - krw

    def _buy_value(self, a, spend, px, d):
        """asset 통화 기준 spend 만큼 사기 (수수료 포함)."""
        if spend <= 0:
            return
        ccy = self.ccy(a)
        self._convert(ccy, spend, d)
        spend = min(spend, self.cash[ccy])
        if spend <= 1e-9:
            return
        fill = px * (1 + self.c.slip(ccy))
        comm = self.c.comm(ccy)
        qty = spend / (fill * (1 + comm))
        fee = qty * fill * comm
        fx = self.fx_rate(d)
        self.cash[ccy] -= spend
        self.shares[a] = self.shares.get(a, 0.0) + qty
        self.cost[a] = self.cost.get(a, 0.0) + spend
        if ccy == "USD":
            self.cost_krw[a] = self.cost_krw.get(a, 0.0) + spend * fx
        self.stats["fees_krw"] += fee * (fx if ccy == "USD" else 1)
        self.stats["slippage_krw"] += qty * px * self.c.slip(ccy) * (fx if ccy == "USD" else 1)
        self.stats["turnover_krw"] += qty * fill * (fx if ccy == "USD" else 1)
        self.stats["trades"] += 1
        if self.record_trades:
            self.trade_log.append((d, a, "BUY", qty, px))

    def _rebalance(self, d):
        """오늘 거래되는 종목에 대해 목표 비중으로 맞춤. 거래 안 되는 종목은 다음 거래일로 미룸."""
        target = self.pending
        total = self.value_krw(d, use_exec=True)
        fx = self.fx_rate(d)
        today = [a for a in self.assets if self.s[a].trades_on(d)]
        if not today:
            return
        diffs = {}
        for a in today:
            px = self.exec_px(a, d)
            unit = px * (fx if self.ccy(a) == "USD" else 1.0)
            cur = self.shares.get(a, 0.0) * unit
            want = target.get(a, 0.0) * total
            diffs[a] = (want - cur, px, unit)
        for a, (diff, px, unit) in diffs.items():
            if diff < 0 and (-diff > self.band * total or target.get(a, 0.0) == 0):
                qty = min(self.shares.get(a, 0.0), -diff / unit)
                self._sell(a, qty, px, d)
        for a, (diff, px, unit) in diffs.items():
            if diff > 0 and diff > self.band * total:
                spend = diff / (fx if self.ccy(a) == "USD" else 1.0)
                self._buy_value(a, spend, px, d)
        for a in today:
            self.pending_assets.discard(a)
        if not self.pending_assets:
            self.pending = None

    def _raise_krw(self, amount, d):
        """세금 낼 원화가 모자라면 달러 현금 → 보유 종목 순서로 비율대로 팔아 마련."""
        self._convert("KRW", amount, d)
        short = amount - self.cash["KRW"]
        if short <= 1e-6:
            return
        total = self.value_krw(d)
        frac = min(1.0, short * 1.01 / max(total - self.cash["KRW"], 1e-9))
        for a in list(self.shares):
            q = self.shares[a]
            if q > 0 and self.s[a].trades_on(d):
                self._sell(a, q * frac, self.exec_px(a, d), d)
        self._convert("KRW", amount, d)

    def _settle_overseas_tax(self, year, d):
        gain = self.os_realized.pop(year, 0.0)
        taxable = max(0.0, gain - self.c.us_deduction)
        tax = taxable * self.c.us_cgt
        if tax > 0:
            self._raise_krw(tax, d)
            self.cash["KRW"] -= tax
            self.stats["tax_gain_krw"] += tax

    # ---------- 실행 ----------
    def run(self):
        s0 = self.s[self.strategy.calendar_asset]
        cal = sorted({d for a in self.assets for d in self.s[a].dates if self.start <= d <= self.end})
        # 기준 종목이 그날 거래되는지와 상관없이 모든 종목 거래일의 합집합을 씀
        self.cash = {"KRW": float(self.capital), "USD": 0.0}
        self.shares, self.cost, self.cost_krw = {}, {}, {}
        self.os_realized = {}
        self.stats = {k: 0.0 for k in ("fees_krw", "slippage_krw", "fx_cost_krw", "tax_gain_krw",
                                       "tax_div_krw", "div_gross_krw", "turnover_krw", "trades")}
        self.trade_log = []
        self.nav = []
        self.div_topup = {}
        ctx = Context(self.s, self.fx)
        # 시작 전날 종가로 첫 목표를 정함
        prev_days = [d for d in s0.dates if d < cal[0]]
        ctx.today = prev_days[-1] if prev_days else cal[0]
        first = self.strategy.on_close(ctx, force=True)
        self.pending = dict(first)
        self.pending_assets = set(self.assets)
        year = cal[0][:4]
        for d in cal:
            # 1) 해가 바뀌면 지난해 해외 양도세 납부
            if d[:4] != year:
                self._settle_overseas_tax(year, d)
                year = d[:4]
            # 2) 배당락: 분배금 받기
            fx = self.fx_rate(d)
            for a, q in list(self.shares.items()):
                amt = self.s[a].divs.get(d)
                if q > 0 and amt:
                    gross = q * amt
                    rate = self.c.us_div_tax if self.ccy(a) == "USD" else self.c.kr_div_tax
                    tax = gross * rate
                    self.cash[self.ccy(a)] += gross - tax
                    k = fx if self.ccy(a) == "USD" else 1.0
                    self.stats["div_gross_krw"] += gross * k
                    self.stats["tax_div_krw"] += tax * k
                    if self.reinvest:
                        self.div_topup[a] = self.div_topup.get(a, 0.0) + gross - tax
            # 3) 대기 중인 목표 비중 체결
            if self.pending is not None:
                self._rebalance(d)
            # 4) 분배금 재투자 (같은 종목, 목표에 남아 있을 때만)
            for a in list(self.div_topup):
                if self.s[a].trades_on(d) and (self.pending is None or a not in self.pending_assets):
                    amt = min(self.div_topup.pop(a), self.cash[self.ccy(a)])
                    if self.shares.get(a, 0) > 0 and amt > 0:
                        self._buy_value(a, amt, self.exec_px(a, d), d)
            # 5) 장 마감 평가
            self.nav.append((d, self.value_krw(d)))
            # 6) 종가로 다음 목표 계산 (다음 거래일 체결)
            ctx.today = d
            t = self.strategy.on_close(ctx)
            if t is not None:
                self.pending = dict(t)
                self.pending_assets = set(self.assets)
        # 마지막 날: 전부 청산
        d = cal[-1]
        pre_liq = self.nav[-1][1]
        for a in list(self.shares):
            if self.shares[a] > 0:
                self._sell(a, self.shares[a], self.last_px(a, d), d)
        self._settle_overseas_tax(d[:4], d)
        self._convert("KRW", self.cash["KRW"] + self.cash["USD"] * self.fx_rate(d) * 2, d)
        final = self.cash["KRW"]
        return Result(self, pre_liq, final)


class Result:
    def __init__(self, bt, pre_liq, final):
        self.nav = bt.nav
        self.final_after_liq = final
        self.pre_liq = pre_liq
        self.capital = bt.capital
        self.stats = dict(bt.stats)
        self.trade_log = bt.trade_log
        self.years = (len(self.nav)) / 252.0
        d0, d1 = self.nav[0][0], self.nav[-1][0]
        y0, m0, dd0 = map(int, d0.split("-"))
        y1, m1, dd1 = map(int, d1.split("-"))
        import datetime as _dt
        self.years = (_dt.date(y1, m1, dd1) - _dt.date(y0, m0, dd0)).days / 365.25
        self.cagr = (final / self.capital) ** (1 / self.years) - 1
        self.cagr_pre_liq = (pre_liq / self.capital) ** (1 / self.years) - 1


def log(x):
    return math.log(x)
