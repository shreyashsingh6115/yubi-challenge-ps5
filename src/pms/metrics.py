"""Performance statistics with explicit conventions: daily returns, 252 days, zero risk-free rate."""
from __future__ import annotations

import math
import random
import statistics


def performance(nav: list[int], initial: int) -> dict[str, float]:
    path = [initial, *nav]
    rets = [b / a - 1 for a, b in zip(path, path[1:])]
    mean, sd = statistics.fmean(rets), statistics.pstdev(rets)
    peak, drawdown = path[0], 0.0
    for v in path:
        peak = max(peak, v)
        drawdown = max(drawdown, 1 - v / peak)
    years = len(rets) / 252
    return {
        "total_return": path[-1] / initial - 1,
        "annual_return": (path[-1] / initial) ** (1 / years) - 1,
        "volatility": sd * math.sqrt(252),
        "sharpe": mean / sd * math.sqrt(252) if sd > 0 else 0.0,
        "max_drawdown": drawdown,
    }


def percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


def bootstrap_ci(values: list[float], draws: int = 4000, seed: int = 1) -> tuple[float, float]:
    """95% percentile bootstrap interval for the mean."""
    rng = random.Random(seed)
    means = sorted(statistics.fmean(rng.choices(values, k=len(values))) for _ in range(draws))
    return means[int(0.025 * draws)], means[int(0.975 * draws)]
