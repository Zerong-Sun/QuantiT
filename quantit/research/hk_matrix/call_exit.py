"""Close-only AA call decision, for execution at the next available session."""
from math import isclose, isfinite

WINDOW = 10
STOP = .15
ARM = .25
TRAIL = .10
FLEX = "call_flex10"
FIXED = "call_fixed10"  # offline control only


def _at_most(price, threshold):
    # Quoted decimal ticks can land on opposite sides of a float boundary.
    return price <= threshold or isclose(price, threshold, rel_tol=1e-12)


def decide(buy, peak, close, age):
    """Return running peak and first exit reason. Entry session T has age 1.

    Pass None on a no-trade day. Once a reason is returned, the caller must
    carry that decision until execution, even if the price later rebounds.
    """
    if age < 1 or not isfinite(buy) or buy <= 0:
        raise ValueError("Invalid call entry or age")
    if peak is None:
        peak = buy
    if not isfinite(peak) or peak <= 0:
        raise ValueError("Invalid call peak")
    if close is not None:
        if not isfinite(close) or close <= 0:
            raise ValueError("Invalid traded call close")
        peak = max(peak, close)
        if _at_most(close, buy * (1 - STOP)):
            return peak, "stop"
        if _at_most(buy * (1 + ARM), peak) and _at_most(close, peak * (1 - TRAIL)):
            return peak, "trail"
    return peak, "limit" if age >= WINDOW else None
