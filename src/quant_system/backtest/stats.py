"""回测结果的统计可信度工具（纯函数，仅依赖标准库与 numpy）。

低频 A 股策略的交易笔数通常很少（几十笔），单看胜率/夏普极易被运气主导。这里提供：

* ``wilson_interval``：胜率的 Wilson 置信区间，比正态近似在小样本下可靠；
* ``probabilistic_sharpe_ratio``（PSR）：Bailey & López de Prado (2012)，在考虑偏度/峰度和
  样本长度后，真实夏普大于基准的概率；
* ``deflated_sharpe_ratio``（DSR）：Bailey & López de Prado (2014)，对“试了 N 组参数后挑最好”
  的多重检验偏差做惩罚；
* ``minimum_track_record_length``：达到给定置信度所需的最少观测数；
* ``sample_size_warnings``：把上面的结论转成中文提示，写入 metrics.json。
"""

from __future__ import annotations

import math
from statistics import NormalDist
from typing import Any

import numpy as np

_NORMAL = NormalDist()
_EULER_GAMMA = 0.5772156649015329


def wilson_interval(wins: int, total: int, confidence: float = 0.95) -> tuple[float, float]:
    """胜率的 Wilson 区间；total=0 时返回 (0, 1) 表示完全不确定。"""

    if total <= 0:
        return 0.0, 1.0
    if not 0 <= wins <= total:
        raise ValueError("wins 必须在 [0, total] 内")
    z = _NORMAL.inv_cdf(0.5 + confidence / 2)
    phat = wins / total
    denominator = 1 + z * z / total
    centre = (phat + z * z / (2 * total)) / denominator
    margin = z * math.sqrt(phat * (1 - phat) / total + z * z / (4 * total * total)) / denominator
    return max(0.0, centre - margin), min(1.0, centre + margin)


def _moments(returns: np.ndarray) -> tuple[float, float, float, float]:
    mean = float(returns.mean())
    std = float(returns.std(ddof=1))
    if std == 0:
        return mean, 0.0, 0.0, 3.0
    centred = (returns - mean) / std
    skew = float((centred**3).mean())
    kurt = float((centred**4).mean())
    return mean, std, skew, kurt


def probabilistic_sharpe_ratio(returns: Any, benchmark_sharpe: float = 0.0) -> float:
    """周期（非年化）夏普大于 ``benchmark_sharpe`` 的概率；样本不足或无波动返回 nan。"""

    values = np.asarray(returns, dtype=float)
    values = values[np.isfinite(values)]
    n = len(values)
    if n < 3:
        return float("nan")
    mean, std, skew, kurt = _moments(values)
    if std == 0:
        return float("nan")
    sharpe = mean / std
    variance_term = 1 - skew * sharpe + (kurt - 1) / 4 * sharpe**2
    if variance_term <= 0:
        return float("nan")
    statistic = (sharpe - benchmark_sharpe) * math.sqrt(n - 1) / math.sqrt(variance_term)
    return float(_NORMAL.cdf(statistic))


def expected_max_sharpe(trials: int, sharpe_variance: float) -> float:
    """N 次独立试验下，纯运气能得到的期望最大夏普（DSR 的基准）。"""

    if trials <= 1 or sharpe_variance <= 0:
        return 0.0
    sigma = math.sqrt(sharpe_variance)
    first = _NORMAL.inv_cdf(1 - 1 / trials)
    second = _NORMAL.inv_cdf(1 - 1 / (trials * math.e))
    return sigma * ((1 - _EULER_GAMMA) * first + _EULER_GAMMA * second)


def deflated_sharpe_ratio(returns: Any, trials: int, sharpe_variance_across_trials: float) -> float:
    """对参数搜索次数做惩罚后的 PSR。``trials`` 必须如实填写所有尝试过的参数/策略数量。"""

    benchmark = expected_max_sharpe(trials, sharpe_variance_across_trials)
    return probabilistic_sharpe_ratio(returns, benchmark)


def minimum_track_record_length(
    returns: Any, benchmark_sharpe: float = 0.0, confidence: float = 0.95
) -> float:
    """要在 ``confidence`` 下确认夏普 > 基准，至少需要多少个观测；无法估计返回 inf。"""

    values = np.asarray(returns, dtype=float)
    values = values[np.isfinite(values)]
    if len(values) < 3:
        return float("inf")
    mean, std, skew, kurt = _moments(values)
    if std == 0:
        return float("inf")
    sharpe = mean / std
    if sharpe <= benchmark_sharpe:
        return float("inf")
    variance_term = 1 - skew * sharpe + (kurt - 1) / 4 * sharpe**2
    if variance_term <= 0:
        return float("inf")
    z = _NORMAL.inv_cdf(confidence)
    return float(1 + variance_term * (z / (sharpe - benchmark_sharpe)) ** 2)


def sample_size_warnings(
    trade_count: int,
    trading_days: int,
    *,
    min_trades: int = 30,
    min_days: int = 252,
) -> list[str]:
    """把样本量不足转成中文提示；结果仅供研究，不构成实盘依据。"""

    warnings: list[str] = []
    if trade_count < min_trades:
        warnings.append(
            f"仅 {trade_count} 笔交易（<{min_trades}），胜率/盈亏比的置信区间很宽，不应据此判断策略有效"
        )
    if trading_days < min_days:
        warnings.append(
            f"回测仅 {trading_days} 个交易日（<{min_days}），不足一个完整年度，年化/夏普/卡玛仅作参考"
        )
    return warnings
