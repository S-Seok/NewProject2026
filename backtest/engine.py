"""일봉 기반 포트폴리오 백테스트 엔진 (정수 주식 수, 비용 반영).

규칙: 전략은 i일에 i-1일까지의 정보로 결정한다. 예외는 i일 장중 가격 조건
(변동성 돌파 목표가 도달)과 i일 종가 체결(종가 근처 주문)뿐이며, 각 전략에 명시한다.
"""
import math
from dataclasses import dataclass, field

import pandas as pd

FEE = 0.00015   # 매매 수수료 (편도)
TAX = 0.0020    # 증권거래세 + 농특세 (매도 시)
SLIP = 0.0005   # 슬리피지 (편도)


@dataclass
class Position:
    shares: int
    entry_px: float
    entry_i: int
    cost: float
    stop: float = 0.0


@dataclass
class Portfolio:
    cash: float
    tax: float = TAX
    positions: dict = field(default_factory=dict)
    trades: list = field(default_factory=list)

    def buy(self, sym, px, budget, i, date, stop=0.0):
        fill = px * (1 + SLIP)
        shares = math.floor(budget / (fill * (1 + FEE)))
        if shares <= 0 or sym in self.positions:
            return False
        cost = shares * fill * (1 + FEE)
        if cost > self.cash:
            shares = math.floor(self.cash / (fill * (1 + FEE)))
            if shares <= 0:
                return False
            cost = shares * fill * (1 + FEE)
        self.cash -= cost
        self.positions[sym] = Position(shares, fill, i, cost, stop)
        return True

    def sell(self, sym, px, i, date, reason):
        p = self.positions.pop(sym)
        fill = px * (1 - SLIP)
        proceeds = p.shares * fill * (1 - FEE - self.tax)
        self.cash += proceeds
        self.trades.append({"sym": sym, "entry_i": p.entry_i, "exit_i": i, "exit_date": str(date.date()),
                            "pnl": proceeds - p.cost, "ret": proceeds / p.cost - 1, "reason": reason})

    def equity(self, closes: dict):
        return self.cash + sum(p.shares * closes[s] for s, p in self.positions.items())


def run(strategy, data: dict, calendar: pd.DatetimeIndex, capital: float = 1_000_000):
    """data: sym -> DataFrame(OHLCV)를 calendar 에 맞춰 reindex 한 것 (거래 없는 날 NaN)."""
    strategy.prepare(data, calendar)
    pf = Portfolio(cash=capital, tax=getattr(strategy, 'sell_tax', TAX))
    last_close = {s: float("nan") for s in data}
    curve = []
    for i, date in enumerate(calendar):
        strategy.marks = dict(last_close)  # 결정 시점에는 전일 종가까지만 안다
        for s, df in data.items():
            c = df["Close"].iat[i]
            if c == c:
                last_close[s] = c
        strategy.on_day(i, date, pf, data)
        curve.append(pf.equity(last_close))
    # 마지막 날 보유 종목은 종가 기준 평가만 하고 거래 기록에는 넣지 않는다.
    return pd.Series(curve, index=calendar), pf.trades


def metrics(curve: pd.Series, trades: list) -> dict:
    yrs = (curve.index[-1] - curve.index[0]).days / 365.25
    total = curve.iat[-1] / curve.iat[0] - 1
    cagr = (1 + total) ** (1 / yrs) - 1 if yrs > 0 and total > -1 else -1
    dd = curve / curve.cummax() - 1
    daily = curve.pct_change().dropna()
    sharpe = daily.mean() / daily.std() * math.sqrt(252) if daily.std() > 0 else 0
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    return {
        "total_return": total, "cagr": cagr, "mdd": dd.min(), "sharpe": sharpe,
        "trades": len(trades), "trades_per_month": len(trades) / max(yrs * 12, 1e-9),
        "win_rate": len(wins) / len(trades) if trades else 0,
        "avg_win": sum(t["ret"] for t in wins) / len(wins) if wins else 0,
        "avg_loss": sum(t["ret"] for t in losses) / len(losses) if losses else 0,
        "years_to_double": math.log(2) / math.log(1 + cagr) if cagr > 0 else None,
    }


def monte_carlo(curve: pd.Series, sims: int = 3000, horizon_months: int = 60,
                ruin: float = -0.30, seed: int = 7) -> dict:
    """월간 수익률을 무작위로 다시 뽑아 '2배 도달'과 '퇴출(-30%) 먼저' 확률을 추정한다."""
    import numpy as np

    m = curve.resample("ME").last().pct_change().dropna().to_numpy()
    if len(m) < 12:
        return {}
    rng = np.random.default_rng(seed)
    hit, ruined, months = 0, 0, []
    for _ in range(sims):
        eq = 1.0
        for k, r in enumerate(rng.choice(m, horizon_months), 1):
            eq *= 1 + r
            if eq <= 1 + ruin:
                ruined += 1
                break
            if eq >= 2:
                hit += 1
                months.append(k)
                break
    months.sort()
    return {
        "p_double_5y": hit / sims,
        "p_retired_first": ruined / sims,
        "median_months_to_double": months[len(months) // 2] if months else None,
    }
