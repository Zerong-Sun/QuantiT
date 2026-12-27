"""Self-contained Black-Scholes prices, implied volatility, and Greeks.

Supports US equity options (conversion ratio 1) and HK warrants, where the
quoted warrant price is scaled by the entitlement/conversion ratio before
comparing with the underlying. No broker API is required.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math

DAYS_PER_YEAR = 365.0


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def _finite(value: float, name: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite")
    return number


@dataclass(frozen=True)
class Greeks:
    price: float
    delta: float
    gamma: float
    theta: float
    vega: float
    iv: float | None = None
    conversion_ratio: float = 1.0
    package_price: float | None = None
    effective_gearing: float | None = None
    premium_pct: float | None = None
    side: str = "call"

    def as_dict(self) -> dict:
        return asdict(self)


def year_fraction(dte: float) -> float:
    days = _finite(dte, "dte")
    if days < 0:
        raise ValueError("dte cannot be negative")
    return days / DAYS_PER_YEAR


def _d1_d2(spot: float, strike: float, t: float, vol: float, rate: float, dividend: float):
    sqrt_t = math.sqrt(t)
    d1 = (math.log(spot / strike) + (rate - dividend + 0.5 * vol * vol) * t) / (vol * sqrt_t)
    return d1, d1 - vol * sqrt_t


def intrinsic(spot: float, strike: float, side: str) -> float:
    if side == "call":
        return max(spot - strike, 0.0)
    if side == "put":
        return max(strike - spot, 0.0)
    raise ValueError("side must be call or put")


def black_scholes(
    spot: float,
    strike: float,
    dte: float,
    vol: float,
    rate: float = 0.03,
    dividend: float = 0.0,
    side: str = "call",
) -> Greeks:
    """Return undiscounted-share option Greeks. Theta is per calendar day."""
    s = max(_finite(spot, "spot"), 1e-12)
    k = max(_finite(strike, "strike"), 1e-12)
    sig = max(_finite(vol, "vol"), 0.0)
    r = _finite(rate, "rate")
    q = _finite(dividend, "dividend")
    t = year_fraction(dte)
    kind = "call" if side in {"call", "c", 1, "1"} else "put" if side in {"put", "p", -1, "-1"} else None
    if kind is None:
        raise ValueError("side must be call or put")
    if t <= 1e-12 or sig <= 1e-12:
        price = intrinsic(s, k, kind)
        delta = (1.0 if s > k else 0.0) if kind == "call" else (-1.0 if s < k else 0.0)
        return Greeks(price=price, delta=delta, gamma=0.0, theta=0.0, vega=0.0, side=kind)
    d1, d2 = _d1_d2(s, k, t, sig, r, q)
    df_r = math.exp(-r * t)
    df_q = math.exp(-q * t)
    pdf = _norm_pdf(d1)
    if kind == "call":
        price = s * df_q * _norm_cdf(d1) - k * df_r * _norm_cdf(d2)
        delta = df_q * _norm_cdf(d1)
        theta_year = (
            -s * df_q * pdf * sig / (2.0 * math.sqrt(t))
            - r * k * df_r * _norm_cdf(d2)
            + q * s * df_q * _norm_cdf(d1)
        )
    else:
        price = k * df_r * _norm_cdf(-d2) - s * df_q * _norm_cdf(-d1)
        delta = -df_q * _norm_cdf(-d1)
        theta_year = (
            -s * df_q * pdf * sig / (2.0 * math.sqrt(t))
            + r * k * df_r * _norm_cdf(-d2)
            - q * s * df_q * _norm_cdf(-d1)
        )
    gamma = df_q * pdf / (s * sig * math.sqrt(t))
    vega = s * df_q * pdf * math.sqrt(t)
    return Greeks(
        price=max(price, 0.0),
        delta=delta,
        gamma=gamma,
        theta=theta_year / DAYS_PER_YEAR,
        vega=vega,
        side=kind,
    )


def implied_volatility(
    price: float,
    spot: float,
    strike: float,
    dte: float,
    rate: float = 0.03,
    dividend: float = 0.0,
    side: str = "call",
    *,
    tol: float = 1e-8,
    max_iter: int = 80,
) -> float:
    """Solve Black-Scholes implied volatility by bisection, with a Newton polish."""
    target = _finite(price, "price")
    s = _finite(spot, "spot")
    k = _finite(strike, "strike")
    t = year_fraction(dte)
    if target < -tol:
        raise ValueError("option price cannot be negative")
    if t <= 1e-12:
        return 0.0
    lo, hi = 1e-6, 5.0
    plo = black_scholes(s, k, dte, lo, rate, dividend, side).price
    phi = black_scholes(s, k, dte, hi, rate, dividend, side).price
    if target <= plo + tol:
        return lo
    if target >= phi - tol:
        return hi
    vol = 0.2
    for _ in range(max_iter):
        greeks = black_scholes(s, k, dte, vol, rate, dividend, side)
        diff = greeks.price - target
        if abs(diff) < tol:
            return vol
        if greeks.vega > 1e-12:
            nxt = vol - diff / greeks.vega
            if lo < nxt < hi:
                vol = nxt
                continue
        mid = 0.5 * (lo + hi)
        pmid = black_scholes(s, k, dte, mid, rate, dividend, side).price
        if pmid > target:
            hi = mid
        else:
            lo = mid
        vol = 0.5 * (lo + hi)
    return vol


def warrant_package_price(warrant_price: float, conversion_ratio: float) -> float:
    ratio = _finite(conversion_ratio, "conversion_ratio")
    if ratio <= 0:
        raise ValueError("conversion_ratio must be positive")
    return _finite(warrant_price, "warrant_price") * ratio


def warrant_analytics(
    spot: float,
    strike: float,
    dte: float,
    warrant_price: float,
    conversion_ratio: float = 1.0,
    rate: float = 0.03,
    dividend: float = 0.0,
    side: str = "call",
    vol: float | None = None,
) -> Greeks:
    """Scale an HK warrant quote by the conversion ratio, then compute IV and Greeks."""
    package = warrant_package_price(warrant_price, conversion_ratio)
    solved = vol if vol is not None else implied_volatility(package, spot, strike, dte, rate, dividend, side)
    greeks = black_scholes(spot, strike, dte, solved, rate, dividend, side)
    gearing = None
    if package > 0:
        gearing = abs(greeks.delta) * float(spot) / package
    kind = greeks.side
    if kind == "call":
        premium = (package + float(strike) - float(spot)) / float(spot)
    else:
        premium = (package + float(spot) - float(strike)) / float(spot)
    return Greeks(
        price=greeks.price,
        delta=greeks.delta,
        gamma=greeks.gamma,
        theta=greeks.theta,
        vega=greeks.vega,
        iv=solved,
        conversion_ratio=float(conversion_ratio),
        package_price=package,
        effective_gearing=gearing,
        premium_pct=premium,
        side=kind,
    )
