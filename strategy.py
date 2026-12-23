from __future__ import annotations

import math
from typing import Dict, List, Sequence
MAX_EXPOSURE_AFTER_LOSS = 0.5  # Cap total exposure at 50% after a losing day


def ema(values: Sequence[float], period: int) -> List[float]:
    """Exponential Moving Average.
    Returns list of same length; first (period-1) values are NaN."""
    if period <= 0:
        raise ValueError("period must be positive")
    n = len(values)
    if n == 0:
        return []
    alpha = 2.0 / (period + 1.0)
    result = [float('nan')] * n
    # seed with first value
    result[0] = values[0]
    for i in range(1, n):
        if math.isnan(result[i - 1]):
            result[i] = values[i]
        else:
            result[i] = alpha * values[i] + (1.0 - alpha) * result[i - 1]
    # first (period-1) are not reliable; set to NaN
    for i in range(min(period - 1, n)):
        result[i] = float('nan')
    return result


def momentum(closes: Sequence[float], lookback: int) -> List[float]:
    """Momentum: (close / close[lookback ago]) - 1.
    Returns list of same length; first lookback values are NaN."""
    if lookback <= 0:
        raise ValueError("lookback must be positive")
    n = len(closes)
    result = [float('nan')] * n
    for i in range(lookback, n):
        prev = closes[i - lookback]
        if prev != 0:
            result[i] = closes[i] / prev - 1.0
    return result


def realized_vol(closes: Sequence[float]) -> List[float]:
    """Realized volatility (standard deviation of daily log returns) over 20-day window.
    Returns list of same length; first 20 values are NaN."""
    n = len(closes)
    if n < 2:
        return [float('nan')] * n
    log_rets = [float('nan')] * n
    for i in range(1, n):
        if closes[i - 1] > 0 and closes[i] > 0:
            log_rets[i] = math.log(closes[i] / closes[i - 1])
    window = 20
    result = [float('nan')] * n
    for i in range(window, n):
        window_rets = log_rets[i - window + 1:i + 1]
        valid = [r for r in window_rets if not math.isnan(r)]
        if len(valid) >= 2:
            mean = sum(valid) / len(valid)
            var = sum((r - mean) ** 2 for r in valid) / (len(valid) - 1)
            result[i] = math.sqrt(var) * math.sqrt(252.0)  # annualized
    return result


def trend_signal(closes: Sequence[float]) -> Dict:
    """Compute trend signal for a single symbol.
    Returns dict with keys: direction (+1/0), strength (0..1), fast_ema, slow_ema,
    momentum_5d, volatility (annualized)."""
    if len(closes) < 20:
        return {
            'direction': 0,
            'strength': 0.0,
            'fast_ema': float('nan'),
            'slow_ema': float('nan'),
            'momentum_5d': float('nan'),
            'volatility': float('nan'),
        }
    fast = ema(closes, 5)
    slow = ema(closes, 13)
    mom5 = momentum(closes, 5)
    vol = realized_vol(closes)
    
    # Use latest values
    fast_now = fast[-1]
    slow_now = slow[-1]
    mom_now = mom5[-1]
    vol_now = vol[-1]
    
    direction = 0
    strength = 0.0
    
    if not (math.isnan(fast_now) or math.isnan(slow_now) or math.isnan(mom_now)):
        if fast_now > slow_now and mom_now > 0:
            direction = 1
            if not math.isnan(vol_now) and vol_now > 0:
                # EMA gap normalized by volatility
                gap = (fast_now - slow_now) / slow_now
                strength = min(1.0, max(0.0, gap / vol_now))
            else:
                strength = 0.5
    
    return {
        'direction': direction,
        'strength': strength,
        'fast_ema': fast_now,
        'slow_ema': slow_now,
        'momentum_5d': mom_now,
        'volatility': vol_now,
    }


def target_weights(signals: Dict[str, Dict]) -> Dict[str, float]:
    """Compute target portfolio weights from trend signals.
    - Only symbols with direction +1 get weight
    - Weight proportional to strength / volatility
    - Per-symbol cap 0.035 (3.5%)
    - Sum of weights capped at 0.12 (12%)
    - If fewer than 2 names trend up, all weights zero
    """
    # Filter positive trend
    positive = {sym: sig for sym, sig in signals.items() if sig.get('direction', 0) == 1}
    if len(positive) < 2:
        return {sym: 0.0 for sym in signals.keys()}
    
    # Compute raw scores: strength / volatility
    scores = {}
    for sym, sig in positive.items():
        strength = sig.get('strength', 0.0)
        vol = sig.get('volatility', float('nan'))
        if strength > 0 and not math.isnan(vol) and vol > 0:
            scores[sym] = strength / vol
        else:
            scores[sym] = 0.0
    
    if not scores or all(v == 0 for v in scores.values()):
        return {sym: 0.0 for sym in signals.keys()}
    
    # Normalize to sum to 1, then scale to 0.12 with per-symbol cap 0.035
    total_score = sum(scores.values())
    if total_score == 0:
        return {sym: 0.0 for sym in signals.keys()}
    
    raw_weights = {sym: (score / total_score) * 0.12 for sym, score in scores.items()}
    
    # Apply per-symbol cap iteratively
    capped = {}
    remaining_symbols = set(raw_weights.keys())
    remaining_budget = 0.12
    
    while remaining_symbols:
        # Find symbols that would exceed cap
        exceeded = {sym for sym in remaining_symbols if raw_weights[sym] > 0.035}
        if not exceeded:
            # Distribute remaining budget proportionally
            total_raw = sum(raw_weights[sym] for sym in remaining_symbols)
            if total_raw > 0:
                for sym in remaining_symbols:
                    capped[sym] = raw_weights[sym] / total_raw * remaining_budget
            break
        
        # Cap exceeded symbols
        for sym in exceeded:
            capped[sym] = 0.035
            remaining_budget -= 0.035
            remaining_symbols.remove(sym)
        
        if remaining_budget <= 0 or not remaining_symbols:
            break
        
        # Redistribute remaining budget among uncapped
        total_raw = sum(raw_weights[sym] for sym in remaining_symbols)
        if total_raw > 0:
            for sym in remaining_symbols:
                raw_weights[sym] = raw_weights[sym] / total_raw * remaining_budget
    
    # Build final dict with all symbols
    result = {sym: 0.0 for sym in signals.keys()}
    for sym, w in capped.items():
        result[sym] = w
    
    return result


def slice_plan(target_qty: int, slices: int) -> List[int]:
    """Split integer target_qty into near-equal integer slices.
    Returns list of slice quantities summing to target_qty.
    """
    if slices <= 0:
        raise ValueError("slices must be positive")
    if target_qty <= 0:
        return []
    base = target_qty // slices
    remainder = target_qty % slices
    plan = [base + 1 if i < remainder else base for i in range(slices)]
    # Remove any zero slices (should not happen if target_qty >= slices)
    return [q for q in plan if q > 0]


def risk_check(entry_price: float, mark_price: float,
               stop_pct: float = -0.025, take_pct: float = 0.04) -> str:
    """Check risk levels.
    Returns 'stop' if mark <= entry * (1 + stop_pct),
    'take' if mark >= entry * (1 + take_pct),
    else 'hold'.
    """
    if entry_price <= 0:
        return 'hold'
    pnl_pct = (mark_price - entry_price) / entry_price
    if pnl_pct <= stop_pct:
        return 'stop'
    if pnl_pct >= take_pct:
        return 'take'
    return 'hold'
