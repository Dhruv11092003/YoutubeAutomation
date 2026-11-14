"""Small dependency-free statistics toolkit used by the learning engine."""
from __future__ import annotations

import math
from collections import Counter
from typing import Iterable, Sequence


def mean(xs: Sequence[float], w: Sequence[float] | None = None) -> float:
    if not xs:
        return float("nan")
    if w is None:
        return sum(xs) / len(xs)
    sw = sum(w)
    return sum(x * wi for x, wi in zip(xs, w)) / sw if sw else float("nan")


def sd(xs: Sequence[float]) -> float:
    if len(xs) < 2:
        return 0.0
    m = mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def median(xs: Sequence[float]) -> float:
    s = sorted(xs)
    n = len(s)
    if n == 0:
        return float("nan")
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def mad(xs: Sequence[float]) -> float:
    m = median(xs)
    return median([abs(x - m) for x in xs])


def robust_z(xs: Sequence[float]) -> list[float]:
    """Robust z-score via median absolute deviation (1.4826 makes it consistent with sd)."""
    m, d = median(xs), mad(xs) * 1.4826
    if d == 0:
        s = sd(xs)
        d = s if s > 0 else 1.0
    return [(x - m) / d for x in xs]


def zscores(xs: Sequence[float]) -> list[float]:
    m, s = mean(xs), sd(xs)
    s = s if s > 0 else 1.0
    return [(x - m) / s for x in xs]


def normal_cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def moving_average(xs: Sequence[float], window: int) -> list[float]:
    out = []
    for i in range(len(xs)):
        seg = xs[max(0, i - window + 1): i + 1]
        out.append(sum(seg) / len(seg))
    return out


def shrunk_level_estimate(values: Sequence[float], weights: Sequence[float], prior_mean: float, prior_sd: float,
                          prior_strength: float) -> dict:
    """Empirical-Bayes (normal-normal) estimate for one factor level.

    The prior is the channel baseline. With few videos, the estimate stays close to
    the baseline; it only moves away as evidence accumulates. `prob_above_baseline`
    is the posterior probability that this level's true mean exceeds the baseline.
    """
    n_eff = sum(weights)
    raw = mean(values, weights) if values else prior_mean
    sigma = prior_sd if prior_sd > 0 else 1.0
    post_mean = (n_eff * raw + prior_strength * prior_mean) / (n_eff + prior_strength)
    post_sd = sigma / math.sqrt(n_eff + prior_strength)
    p = normal_cdf((post_mean - prior_mean) / post_sd) if post_sd > 0 else 0.5
    return {
        "n": len(values), "n_effective": round(n_eff, 2), "raw_mean": raw, "shrunk_mean": post_mean,
        "effect": post_mean - prior_mean, "ci90": (post_mean - 1.645 * post_sd, post_mean + 1.645 * post_sd),
        "prob_above_baseline": p,
    }


def two_arm_probability(a: Sequence[float], b: Sequence[float], prior_sd: float, prior_strength: float = 2.0) -> dict:
    """P(mean(b) > mean(a)) under independent shrunk normal posteriors (both shrunk toward pooled mean)."""
    pooled = mean(list(a) + list(b)) if (a or b) else 0.0
    sigma = prior_sd if prior_sd > 0 else 1.0
    def post(xs):
        n = len(xs)
        m = (sum(xs) + prior_strength * pooled) / (n + prior_strength)
        return m, sigma / math.sqrt(n + prior_strength)
    ma, sa = post(a)
    mb, sb = post(b)
    diff, sdiff = mb - ma, math.sqrt(sa ** 2 + sb ** 2)
    return {"control_mean": ma, "variant_mean": mb, "difference": diff,
            "ci90": (diff - 1.645 * sdiff, diff + 1.645 * sdiff),
            "prob_variant_better": normal_cdf(diff / sdiff) if sdiff > 0 else 0.5,
            "n_control": len(a), "n_variant": len(b)}


def cramers_v(xs: Sequence[str], ys: Sequence[str]) -> float:
    """Association between two categorical variables (0 = independent, 1 = fully entangled)."""
    n = len(xs)
    if n == 0:
        return 0.0
    cx, cy, cxy = Counter(xs), Counter(ys), Counter(zip(xs, ys))
    k = min(len(cx), len(cy))
    if k < 2:
        return 0.0
    chi2 = 0.0
    for a in cx:
        for b in cy:
            exp = cx[a] * cy[b] / n
            chi2 += (cxy.get((a, b), 0) - exp) ** 2 / exp
    return math.sqrt(chi2 / (n * (k - 1)))


def ridge_regression(X: list[list[float]], y: list[float], lam: float, w: list[float] | None = None) -> list[float]:
    """Weighted ridge regression via normal equations (intercept = column 0, not penalised)."""
    p = len(X[0])
    w = w or [1.0] * len(y)
    A = [[0.0] * p for _ in range(p)]
    bvec = [0.0] * p
    for row, yi, wi in zip(X, y, w):
        for i in range(p):
            bvec[i] += wi * row[i] * yi
            for j in range(p):
                A[i][j] += wi * row[i] * row[j]
    for i in range(1, p):
        A[i][i] += lam
    return _solve(A, bvec)


def _solve(A: list[list[float]], b: list[float]) -> list[float]:
    n = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(M[r][col]))
        if abs(M[piv][col]) < 1e-12:
            continue
        M[col], M[piv] = M[piv], M[col]
        pv = M[col][col]
        M[col] = [v / pv for v in M[col]]
        for r in range(n):
            if r != col and M[r][col]:
                f = M[r][col]
                M[r] = [rv - f * cv for rv, cv in zip(M[r], M[col])]
    return [M[i][n] for i in range(n)]


def confidence_label(prob: float, n: int, min_n: int) -> str:
    """Human-readable confidence. `prob` = P(effect in the stated direction)."""
    if n < min_n:
        return "insufficient data"
    p = max(prob, 1 - prob)
    if p >= 0.95 and n >= 2 * min_n:
        return "high"
    if p >= 0.85:
        return "moderate"
    if p >= 0.70:
        return "low"
    return "no clear difference"


def pct(xs: Iterable[float], q: float) -> float:
    s = sorted(xs)
    if not s:
        return float("nan")
    k = (len(s) - 1) * q
    f, c = math.floor(k), math.ceil(k)
    return s[f] if f == c else s[f] + (s[c] - s[f]) * (k - f)
