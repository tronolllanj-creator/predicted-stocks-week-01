import urllib.request
import urllib.error
import json
import math
from datetime import datetime, date, timedelta
from typing import List, Dict, Tuple, Optional
import sys
import time

# Universe
SYMBOLS = ["SPY", "QQQ", "AAPL", "MSFT", "NVDA", "AMZN"]
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{}?interval=1d&range=3mo"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
FEE_RATE = 0.0002  # 0.02% per rebalance
GAMMA = 10.0
TRADING_DAYS_PER_YEAR = 252


def fetch_yahoo_daily(symbol: str) -> List[Tuple[date, float]]:
    """Fetch daily closes for last 3 months from Yahoo Finance chart API."""
    url = YAHOO_CHART_URL.format(symbol)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.load(resp)
    except Exception as e:
        print(f"Failed to fetch {symbol}: {e}", file=sys.stderr)
        return []
    try:
        result = data["chart"]["result"][0]
        timestamps = result["timestamp"]
        closes = result["indicators"]["quote"][0]["close"]
    except (KeyError, IndexError):
        print(f"Unexpected response structure for {symbol}", file=sys.stderr)
        return []
    out = []
    for ts, close in zip(timestamps, closes):
        if close is None:
            continue
        dt = datetime.utcfromtimestamp(ts).date()
        out.append((dt, float(close)))
    return out


def ema(values: List[float], period: int) -> List[float]:
    """Exponential moving average."""
    if not values or period <= 0:
        return []
    alpha = 2.0 / (period + 1)
    ema_vals = [values[0]]
    for v in values[1:]:
        ema_vals.append(alpha * v + (1 - alpha) * ema_vals[-1])
    return ema_vals


def momentum(closes: List[float], lookback: int) -> List[float]:
    """Momentum: (close / close[lookback]) - 1."""
    n = len(closes)
    mom = [0.0] * n
    for i in range(lookback, n):
        if closes[i - lookback] != 0:
            mom[i] = closes[i] / closes[i - lookback] - 1.0
    return mom


def realized_vol(closes: List[float], period: int = 20) -> List[float]:
    """Realized volatility (std of daily log returns) over period."""
    n = len(closes)
    vol = [0.0] * n
    if n < 2:
        return vol
    log_rets = [0.0] * n
    for i in range(1, n):
        if closes[i-1] > 0 and closes[i] > 0:
            log_rets[i] = math.log(closes[i] / closes[i-1])
    for i in range(period, n):
        window = log_rets[i-period+1:i+1]
        mean = sum(window) / period
        var = sum((x - mean) ** 2 for x in window) / period
        vol[i] = math.sqrt(var) * math.sqrt(TRADING_DAYS_PER_YEAR)  # annualized
    return vol


def trend_signal(closes: List[float]) -> Dict:
    """Return trend signal dict for a single symbol."""
    if len(closes) < 13:
        return {"direction": 0, "strength": 0.0, "fast_ema": 0.0, "slow_ema": 0.0, "momentum": 0.0, "volatility": 0.0}
    fast = ema(closes, 5)
    slow = ema(closes, 13)
    mom5 = momentum(closes, 5)
    vol = realized_vol(closes, 20)
    # Use latest values
    fast_now = fast[-1]
    slow_now = slow[-1]
    mom_now = mom5[-1]
    vol_now = vol[-1] if vol[-1] > 0 else 1e-6
    direction = 0
    if fast_now > slow_now and mom_now > 0:
        direction = 1
    # Strength: EMA gap normalized by volatility, clamped 0..1
    gap = (fast_now - slow_now) / slow_now if slow_now != 0 else 0.0
    strength = max(0.0, min(1.0, gap / (vol_now * 0.5)))  # scaling factor 0.5 arbitrary
    return {
        "direction": direction,
        "strength": strength,
        "fast_ema": fast_now,
        "slow_ema": slow_now,
        "momentum": mom_now,
        "volatility": vol_now
    }


def target_weights(signals: Dict[str, Dict]) -> Dict[str, float]:
    """Compute target weights per symbol."""
    # Filter positive direction
    candidates = {sym: sig for sym, sig in signals.items() if sig["direction"] == 1}
    if len(candidates) < 2:
        return {sym: 0.0 for sym in signals}
    # Raw weight proportional to strength / volatility
    raw = {}
    for sym, sig in candidates.items():
        vol = sig["volatility"]
        if vol <= 0:
            vol = 1e-6
        raw[sym] = sig["strength"] / vol
    total_raw = sum(raw.values())
    if total_raw == 0:
        return {sym: 0.0 for sym in signals}
    # Normalize to sum <= 0.12, per symbol <= 0.035
    weights = {sym: (raw[sym] / total_raw) * 0.12 for sym in raw}
    # Cap per symbol
    for sym in weights:
        if weights[sym] > 0.035:
            weights[sym] = 0.035
    # Renormalize if sum > 0.12 after capping
    sum_w = sum(weights.values())
    if sum_w > 0.12:
        factor = 0.12 / sum_w
        for sym in weights:
            weights[sym] *= factor
    # Zero out symbols not in candidates
    result = {sym: 0.0 for sym in signals}
    for sym, w in weights.items():
        result[sym] = w
    return result


def align_dates(all_data: Dict[str, List[Tuple[date, float]]]) -> List[date]:
    """Return sorted list of dates present in all symbols."""
    if not all_data:
        return []
    sets = [set(d for d, _ in data) for data in all_data.values()]
    common = set.intersection(*sets)
    return sorted(common)


def extract_closes_up_to(data: List[Tuple[date, float]], target_date: date) -> List[float]:
    """Return list of closes up to and including target_date."""
    closes = []
    for d, c in data:
        if d <= target_date:
            closes.append(c)
        else:
            break
    return closes


def compute_mppm(daily_returns: List[float], gamma: float = GAMMA) -> float:
    """Annualized MPPM with given gamma."""
    if not daily_returns:
        return 0.0
    n = len(daily_returns)
    mppm_daily = sum(r - 0.5 * gamma * r * r for r in daily_returns) / n
    return mppm_daily * TRADING_DAYS_PER_YEAR


def main() -> None:
    print("Fetching data...", file=sys.stderr)
    all_data = {}
    for sym in SYMBOLS:
        data = fetch_yahoo_daily(sym)
        if not data:
            print(f"No data for {sym}, exiting.", file=sys.stderr)
            sys.exit(1)
        all_data[sym] = data
        time.sleep(0.2)  # be nice
    
    common_dates = align_dates(all_data)
    if len(common_dates) < 30:
        print("Insufficient common dates", file=sys.stderr)
        sys.exit(1)
    
    # We need at least 13 days for slow EMA, so start from index 13
    start_idx = 13
    equity = 100000.0
    equity_curve = [equity]
    daily_returns = []
    trades = 0
    prev_weights = {sym: 0.0 for sym in SYMBOLS}
    
    for i in range(start_idx, len(common_dates) - 1):  # -1 because we need next day return
        current_date = common_dates[i]
        next_date = common_dates[i + 1]
        
        # Compute signals using data up to current_date
        signals = {}
        for sym in SYMBOLS:
            closes = extract_closes_up_to(all_data[sym], current_date)
            signals[sym] = trend_signal(closes)
        
        weights = target_weights(signals)
        
        # Count trades: number of symbols with weight change > 1e-6
        for sym in SYMBOLS:
            if abs(weights[sym] - prev_weights[sym]) > 1e-6:
                trades += 1
        prev_weights = weights.copy()
        
        # Compute portfolio return for next day
        port_ret = 0.0
        for sym in SYMBOLS:
            w = weights[sym]
            if w == 0:
                continue
            # Find close on current_date and next_date
            # Since data aligned, we can search
            cur_close = None
            nxt_close = None
            for d, c in all_data[sym]:
                if d == current_date:
                    cur_close = c
                if d == next_date:
                    nxt_close = c
            if cur_close is not None and nxt_close is not None and cur_close > 0:
                ret = nxt_close / cur_close - 1.0
                port_ret += w * ret
        
        # Apply fee
        port_ret -= FEE_RATE
        
        equity *= (1.0 + port_ret)
        equity_curve.append(equity)
        daily_returns.append(port_ret)
    
    # Metrics
    total_return_pct = (equity / 100000.0 - 1.0) * 100.0
    # Max drawdown
    peak = equity_curve[0]
    max_dd = 0.0
    for eq in equity_curve:
        if eq > peak:
            peak = eq
        dd = (peak - eq) / peak * 100.0
        if dd > max_dd:
            max_dd = dd
    
    mppm = compute_mppm(daily_returns)
    
    result = {
        "total_return_pct": round(total_return_pct, 4),
        "max_drawdown_pct": round(max_dd, 4),
        "trades": trades,
        "mppm_gamma10": round(mppm, 4)
    }
    print(json.dumps(result))

if __name__ == "__main__":
    main()
