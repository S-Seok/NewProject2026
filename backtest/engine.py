"""일봉 기반 포트폴리오 백테스트 엔진 (정수 주식 수, 비용·세금 반영, 행렬 연산).

미래 정보 차단 규칙: i일의 결정은 i-1일 종가까지의 정보만 쓴다. 예외는 전략에 명시한
(1) i일 장중 목표가 도달 시 체결(변동성 돌파), (2) i일 종가 근처 주문(Connors)뿐이다.
"""
import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

FEE = 0.00015      # 매매 수수료 (편도)
TAX = 0.0020       # 증권거래세 + 농특세 (주식 매도 시). ETF는 0
SLIP = 0.0005      # 슬리피지 (편도)
GAIN_TAX = 0.154   # 국내 주식형이 아닌 ETF의 매매차익 배당소득세 (근사)
DIV_TAX = 0.154    # 배당·분배금 배당소득세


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
    sell_tax: float = TAX
    gain_tax_cols: frozenset = frozenset()
    positions: dict = field(default_factory=dict)
    trades: list = field(default_factory=list)
    dividends: list = field(default_factory=list)   # (날짜 인덱스, 세후 배당금)

    def buy(self, j, px, budget, i, stop=0.0):
        if j in self.positions or not px == px or px <= 0:
            return False
        fill = px * (1 + SLIP)
        shares = math.floor(min(budget, self.cash) / (fill * (1 + FEE)))
        if shares <= 0:
            return False
        cost = shares * fill * (1 + FEE)
        self.cash -= cost
        self.positions[j] = Position(shares, fill, i, cost, stop)
        return True

    def sell(self, j, px, i, reason):
        p = self.positions.pop(j)
        proceeds = p.shares * px * (1 - SLIP) * (1 - FEE - self.sell_tax)
        if j in self.gain_tax_cols:
            proceeds -= GAIN_TAX * max(0.0, proceeds - p.cost)
        self.cash += proceeds
        self.trades.append({"j": j, "entry_i": p.entry_i, "exit_i": i, "pnl": proceeds - p.cost,
                            "ret": proceeds / p.cost - 1, "reason": reason})


def run(strategy, M, capital=1_000_000):
    strategy.prepare(M)
    pf = Portfolio(cash=capital, sell_tax=strategy.sell_tax,
                   gain_tax_cols=frozenset(M.col[s] for s in strategy.gain_tax_syms if s in M.col))
    Cf = np.nan_to_num(M.Cf.to_numpy())
    n = len(M.dates)
    curve = np.empty(n)
    for i in range(n):
        for j in [j for j in pf.positions if M.last_valid[j] < i]:
            pf.sell(j, Cf[i, j], i, "delisted")  # 상장폐지·합병: 마지막 종가로 정리
        for j, p in pf.positions.items():           # 배당락일 전부터 보유한 종목의 배당 (세후, 배당락일에 입금 가정)
            if M.D[i, j] > 0:
                amt = p.shares * M.D[i, j] * (1 - DIV_TAX)
                pf.cash += amt
                pf.dividends.append((i, amt))
        prev = Cf[i - 1] if i else Cf[i]
        strategy.equity_prev = pf.cash + sum(p.shares * prev[j] for j, p in pf.positions.items())
        strategy.on_day(i, pf)
        curve[i] = pf.cash + sum(p.shares * Cf[i, j] for j, p in pf.positions.items())
    strategy.dividends = pd.Series({M.dates[i]: 0.0 for i, _ in pf.dividends}, dtype=float)
    for i, amt in pf.dividends:
        strategy.dividends[M.dates[i]] += amt
    return pd.Series(curve, index=M.dates), pf.trades


def metrics(curve: pd.Series, trades: list) -> dict:
    yrs = (curve.index[-1] - curve.index[0]).days / 365.25
    total = curve.iat[-1] / curve.iat[0] - 1
    cagr = (1 + total) ** (1 / yrs) - 1 if yrs > 0 and total > -1 else -1.0
    daily = curve.pct_change().dropna()
    sharpe = daily.mean() / daily.std() * math.sqrt(252) if daily.std() > 0 else 0.0
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    return {
        "total_return": total, "cagr": cagr, "mdd": (curve / curve.cummax() - 1).min(),
        "worst_vs_start": curve.min() / curve.iat[0] - 1, "sharpe": sharpe,
        "trades": len(trades), "trades_per_month": len(trades) / max(yrs * 12, 1e-9),
        "win_rate": len(wins) / len(trades) if trades else 0.0,
        "avg_win": float(np.mean([t["ret"] for t in wins])) if wins else 0.0,
        "avg_loss": float(np.mean([t["ret"] for t in losses])) if losses else 0.0,
        "years_to_double": math.log(2) / math.log(1 + cagr) if cagr > 0 else None,
    }


def monte_carlo(curve: pd.Series, sims=4000, horizon_months=60, ruin=-0.30, block=3, seed=7) -> dict:
    """월간 수익률을 3개월 블록 단위로 다시 뽑아 5년 안에 '2배 도달'과 '퇴출선 먼저 도달' 확률을 추정."""
    m = curve.resample("ME").last().pct_change().dropna().to_numpy()
    if len(m) < 24:
        return {}
    rng = np.random.default_rng(seed)
    hit = ruined = 0
    months = []
    for _ in range(sims):
        starts = rng.integers(0, len(m) - block + 1, horizon_months // block + 1)
        path = np.concatenate([m[s:s + block] for s in starts])[:horizon_months]
        eq = np.cumprod(1 + path)
        a = np.argmax(eq >= 2) if (eq >= 2).any() else 10 ** 9
        b = np.argmax(eq <= 1 + ruin) if (eq <= 1 + ruin).any() else 10 ** 9
        if a < b:
            hit += 1
            months.append(a + 1)
        elif b < a:
            ruined += 1
    months.sort()
    return {"p_double_5y": hit / sims, "p_retired_first": ruined / sims,
            "median_months_to_double": int(months[len(months) // 2]) if months else None}
