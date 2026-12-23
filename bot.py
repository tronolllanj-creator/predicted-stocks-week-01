import os
import json
import time
import sys
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from urllib import request, error
from typing import Dict, List, Optional, Tuple, Any
from decimal import Decimal, ROUND_DOWN

import strategy

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s %(levelname)s %(message)s',
    datefmt='%Y-%m-%dT%H:%M:%S%z'
)
log = logging.getLogger(__name__)

ET = ZoneInfo('America/New_York')
UTC = timezone.utc

UNIVERSE = ['SPY', 'QQQ', 'AAPL', 'MSFT', 'NVDA', 'AMZN']
MAX_GROSS_EXPOSURE_PCT = 0.15
TARGET_GROSS_EXPOSURE_PCT = 0.12
MAX_PER_SYMBOL_PCT = 0.035
MIN_SLICES = 10
MAX_ORDERS_PER_CYCLE = 6
STOP_LOSS_PCT = -0.025
TAKE_PROFIT_PCT = 0.04
MAX_INTRADAY_DROP_PCT = -0.02
CYCLE_INTERVAL_SEC = 900
FLATTEN_START_ET = (15, 30)
DEADLINE_BUFFER_MIN = 30

YAHOO_CHART_URL = 'https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=1d&range=1mo'
STOOQ_DAILY_URL = 'https://stooq.com/q/d/l/?s={sym}.us&i=d'
USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
REQUEST_TIMEOUT = 15

DEFAULT_API_URL = 'https://api.predicted.gg'
DEFAULT_STATE_FILE = 'bot_state.json'
DEFAULT_DEADLINE_UTC = '2026-12-30T22:13:00Z'

class State:
    def __init__(self, path: str):
        self.path = path
        self.counter = 0
        self.peak_equity = 100000.0
        self.fills_estimate = 0
        self.last_cycle_time = None
        self.load()
    
    def load(self):
        try:
            with open(self.path, 'r') as f:
                data = json.load(f)
            self.counter = data.get('counter', 0)
            self.peak_equity = data.get('peak_equity', 100000.0)
            self.fills_estimate = data.get('fills_estimate', 0)
            self.last_cycle_time = data.get('last_cycle_time')
        except (FileNotFoundError, json.JSONDecodeError):
            pass
    
    def save(self):
        data = {
            'counter': self.counter,
            'peak_equity': self.peak_equity,
            'fills_estimate': self.fills_estimate,
            'last_cycle_time': self.last_cycle_time
        }
        tmp = self.path + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(data, f)
        os.replace(tmp, self.path)
    
    def next_order_id(self, commit8: str) -> str:
        self.counter += 1
        self.save()
        return f'mf1.{commit8}.{self.counter}'

def http_get(url: str, headers: Optional[Dict[str, str]] = None) -> bytes:
    hdr = {'User-Agent': USER_AGENT}
    if headers:
        hdr.update(headers)
    req = request.Request(url, headers=hdr)
    with request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
        return resp.read()

def http_post(url: str, body: Dict, token: str) -> Dict:
    data = json.dumps(body).encode()
    headers = {
        'User-Agent': USER_AGENT,
        'Authorization': f'Bearer {token}',
        'Content-Type': 'application/json'
    }
    req = request.Request(url, data=data, headers=headers, method='POST')
    with request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
        return json.loads(resp.read().decode())

def fetch_yahoo_daily(symbol: str) -> List[float]:
    url = YAHOO_CHART_URL.format(sym=symbol)
    try:
        raw = http_get(url)
        data = json.loads(raw.decode())
        result = data.get('chart', {}).get('result', [{}])[0]
        closes = result.get('indicators', {}).get('quote', [{}])[0].get('close', [])
        timestamps = result.get('timestamp', [])
        valid = [c for c in closes if c is not None]
        if len(valid) >= 20:
            return valid
    except Exception as e:
        log.warning(f'Yahoo fetch failed for {symbol}: {e}')
    try:
        url = STOOQ_DAILY_URL.format(sym=symbol.lower())
        raw = http_get(url).decode().strip().splitlines()
        if len(raw) > 1:
            closes = []
            for line in raw[1:]:
                parts = line.split(',')
                if len(parts) >= 5:
                    try:
                        closes.append(float(parts[4]))
                    except ValueError:
                        pass
            if len(closes) >= 20:
                return closes[::-1]
    except Exception as e:
        log.warning(f'Stooq fetch failed for {symbol}: {e}')
    return []

def fetch_yahoo_intraday_price(symbol: str) -> Optional[float]:
    url = f'https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1m&range=1d'
    try:
        raw = http_get(url)
        data = json.loads(raw.decode())
        result = data.get('chart', {}).get('result', [{}])[0]
        meta = result.get('meta', {})
        price = meta.get('regularMarketPrice')
        if price is not None:
            return float(price)
        closes = result.get('indicators', {}).get('quote', [{}])[0].get('close', [])
        for c in reversed(closes):
            if c is not None:
                return float(c)
    except Exception as e:
        log.warning(f'Intraday fetch failed for {symbol}: {e}')
    return None
def get_account(api_url: str, token: str) -> float:
    url = f'{api_url}/v1/account'
    try:
        raw = http_get(url, {'Authorization': f'Bearer {token}'})
        data = json.loads(raw.decode())
        equity = data.get('equity')
        if equity is not None:
            return float(equity)
        cash = float(data.get('cash', 0))
        positions = data.get('positions', [])
        pos_val = sum(float(p.get('market_value', 0)) for p in positions)
        return cash + pos_val
    except Exception as e:
        log.warning(f'Account fetch failed: {e}')
    return 100000.0

def get_positions(api_url: str, token: str) -> Dict[str, Dict]:
    url = f'{api_url}/v1/positions'
    try:
        raw = http_get(url, {'Authorization': f'Bearer {token}'})
        data = json.loads(raw.decode())
        items = data.get('items', [])
        pos = {}
        for item in items:
            sym = item.get('symbol')
            if not sym:
                continue
            qty = Decimal(item.get('qty', '0'))
            avg = item.get('avg_entry_price') or item.get('average_price')
            pos[sym] = {
                'qty': qty,
                'avg_price': Decimal(str(avg)) if avg else Decimal('0'),
                'market_value': Decimal(str(item.get('market_value', '0')))
            }
        return pos
    except Exception as e:
        log.warning(f'Positions fetch failed: {e}')
    return {}

def is_session_open(now_et: datetime) -> bool:
    if now_et.weekday() >= 5:
        return False
    date = now_et.date()
    if date == datetime(2026, 12, 25).date():
        return False
    session_start = now_et.replace(hour=9, minute=30, second=0, microsecond=0)
    if date == datetime(2026, 12, 24).date():
        session_end = now_et.replace(hour=13, minute=0, second=0, microsecond=0)
    else:
        session_end = now_et.replace(hour=16, minute=0, second=0, microsecond=0)
    return session_start <= now_et < session_end

def is_flatten_time(now_et: datetime, deadline_utc: datetime) -> bool:
    if now_et.date() == datetime(2026, 12, 30).date():
        flatten_start = now_et.replace(hour=FLATTEN_START_ET[0], minute=FLATTEN_START_ET[1], second=0, microsecond=0)
        if now_et >= flatten_start:
            return True
    now_utc = now_et.astimezone(UTC)
    if now_utc >= deadline_utc - timedelta(minutes=DEADLINE_BUFFER_MIN):
        return True
    return False

def compute_target_shares(equity: float, weights: Dict[str, float], prices: Dict[str, float]) -> Dict[str, int]:
    target = {}
    for sym, w in weights.items():
        if w <= 0:
            continue
        price = prices.get(sym)
        if not price or price <= 0:
            continue
        shares = int((equity * w) / price)
        if shares > 0:
            target[sym] = shares
    return target

def place_order(api_url: str, token: str, order_id: str, symbol: str, side: str, qty: int, dry_run: bool) -> bool:
    body = {
        'client_order_id': order_id,
        'symbol': symbol,
        'asset_class': 'stock',
        'side': side,
        'qty': str(qty),
        'type': 'market',
        'time_in_force': 'gtc'
    }
    if dry_run:
        log.info(f'DRY-RUN ORDER: {json.dumps(body)}')
        return True
    try:
        resp = http_post(f'{api_url}/v1/orders', body, token)
        log.info(f'Order placed: {order_id} {side} {qty} {symbol} -> {resp}')
        return True
    except error.HTTPError as e:
        log.error(f'Order failed {order_id}: {e.code} {e.read().decode()}')
    except Exception as e:
        log.error(f'Order error {order_id}: {e}')
    return False

def run_cycle(config: Dict, state: State, dry_run: bool) -> bool:
    now_et = datetime.now(ET)
    if not is_session_open(now_et):
        log.info(f'Outside session: {now_et.strftime("%Y-%m-%d %H:%M:%S %Z")}')
        return True
    
    deadline_utc = datetime.fromisoformat(config['deadline_utc'].replace('Z', '+00:00'))
    if is_flatten_time(now_et, deadline_utc):
        log.info('Flatten time reached')
        return False
    
    log.info(f'Cycle start: {now_et.strftime("%Y-%m-%d %H:%M:%S %Z")}')
    
    daily_closes = {}
    for sym in UNIVERSE:
        closes = fetch_yahoo_daily(sym)
        if len(closes) >= 20:
            daily_closes[sym] = closes
        else:
            log.warning(f'Insufficient data for {sym}: {len(closes)} bars')
    
    if len(daily_closes) < 2:
        log.warning('Too few symbols with data, skipping cycle')
        return True
    
    signals = {}
    for sym, closes in daily_closes.items():
        sig = strategy.trend_signal(closes)
        signals[sym] = sig
        log.info(f'{sym}: dir={sig["direction"]} strength={sig["strength"]:.3f} fast={sig["fast_ema"]:.2f} slow={sig["slow_ema"]:.2f} mom={sig["momentum"]:.4f} vol={sig["volatility"]:.4f}')
    
    weights = strategy.target_weights(signals)
    log.info(f'Target weights: {weights}')
    
    equity = get_account(config['api_url'], config['api_key'])
    state.peak_equity = max(state.peak_equity, equity)
    
    positions = get_positions(config['api_url'], config['api_key'])
    current_shares = {sym: int(pos['qty']) for sym, pos in positions.items() if pos['qty'] > 0}
    
    intraday_prices = {}
    prior_closes = {sym: closes[-1] for sym, closes in daily_closes.items()}
    for sym in UNIVERSE:
        price = fetch_yahoo_intraday_price(sym)
        if price:
            intraday_prices[sym] = price
    
    target_shares = compute_target_shares(equity, weights, intraday_prices or prior_closes)
    
    orders_placed = 0
    
    for sym, pos in positions.items():
        if orders_placed >= MAX_ORDERS_PER_CYCLE:
            break
        if pos['qty'] <= 0:
            continue
        avg_entry = pos['avg_price']
        mark = intraday_prices.get(sym) or prior_closes.get(sym)
        if not mark or avg_entry == 0:
            continue
        action = strategy.risk_check(float(avg_entry), float(mark), STOP_LOSS_PCT, TAKE_PROFIT_PCT)
        if action in ('stop', 'take'):
            shares = int(pos['qty'])
            if shares > 0:
                slices = strategy.slice_plan(shares, MIN_SLICES)
                for slice_qty in slices:
                    if orders_placed >= MAX_ORDERS_PER_CYCLE:
                        break
                    oid = state.next_order_id(config['commit8'])
                    if place_order(config['api_url'], config['api_key'], oid, sym, 'sell', slice_qty, dry_run):
                        orders_placed += 1
                        state.fills_estimate += 1
    
    for sym in UNIVERSE:
        if orders_placed >= MAX_ORDERS_PER_CYCLE:
            break
        target = target_shares.get(sym, 0)
        current = current_shares.get(sym, 0)
        diff = target - current
        if diff <= 0:
            continue
        mark = intraday_prices.get(sym)
        prior = prior_closes.get(sym)
        if mark and prior and prior > 0:
            if (mark - prior) / prior < MAX_INTRADAY_DROP_PCT:
                log.info(f'Skip {sym}: intraday drop {((mark-prior)/prior)*100:.2f}% > {MAX_INTRADAY_DROP_PCT*100:.1f}%')
                continue
        slices = strategy.slice_plan(diff, MIN_SLICES)
        for slice_qty in slices:
            if orders_placed >= MAX_ORDERS_PER_CYCLE:
                break
            oid = state.next_order_id(config['commit8'])
            if place_order(config['api_url'], config['api_key'], oid, sym, 'buy', slice_qty, dry_run):
                orders_placed += 1
                state.fills_estimate += 1
    
    gross_exposure = sum(intraday_prices.get(s, prior_closes.get(s, 0)) * positions.get(s, {}).get('qty', 0) for s in positions)
    if equity > 0 and gross_exposure / equity > MAX_GROSS_EXPOSURE_PCT:
        log.warning(f'Gross exposure {gross_exposure/equity*100:.1f}% exceeds {MAX_GROSS_EXPOSURE_PCT*100:.0f}%')
    
    state.last_cycle_time = now_et.isoformat()
    state.save()
    log.info(f'Cycle complete: orders={orders_placed} equity={equity:.2f}')
    return True

def flatten_all(config: Dict, state: State, dry_run: bool):
    log.info('Flattening all positions')
    positions = get_positions(config['api_url'], config['api_key'])
    for sym, pos in positions.items():
        if pos['qty'] > 0:
            shares = int(pos['qty'])
            slices = strategy.slice_plan(shares, MIN_SLICES)
            for slice_qty in slices:
                oid = state.next_order_id(config['commit8'])
                place_order(config['api_url'], config['api_key'], oid, sym, 'sell', slice_qty, dry_run)
                state.fills_estimate += 1
    state.save()

def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args()
    
    api_key = os.environ.get('CT_API_KEY')
    if not api_key:
        log.error('CT_API_KEY not set')
        sys.exit(1)
    commit8 = os.environ.get('RACE_COMMIT8')
    if not commit8:
        log.error('RACE_COMMIT8 not set')
        sys.exit(1)
    api_url = os.environ.get('PREDICTED_API_URL', DEFAULT_API_URL).rstrip('/')
    state_file = os.environ.get('STATE_FILE', DEFAULT_STATE_FILE)
    deadline_utc = os.environ.get('DEADLINE_UTC', DEFAULT_DEADLINE_UTC)
    
    config = {
        'api_key': api_key,
        'commit8': commit8,
        'api_url': api_url,
        'deadline_utc': deadline_utc
    }
    
    state = State(state_file)
    
    if args.dry_run:
        log.info('DRY-RUN MODE')
    
    if args.once:
        run_cycle(config, state, args.dry_run)
        return
    
    deadline_dt = datetime.fromisoformat(deadline_utc.replace('Z', '+00:00'))
    while datetime.now(UTC) < deadline_dt:
        try:
            now_et = datetime.now(ET)
            if is_flatten_time(now_et, deadline_dt):
                flatten_all(config, state, args.dry_run)
                break
            if is_session_open(now_et):
                if not run_cycle(config, state, args.dry_run):
                    flatten_all(config, state, args.dry_run)
                    break
            else:
                log.info(f'Waiting for session: {now_et.strftime("%Y-%m-%d %H:%M:%S %Z")}')
        except Exception as e:
            log.error(f'Cycle error: {e}')
        time.sleep(CYCLE_INTERVAL_SEC)
    
    log.info('Bot finished')

if __name__ == '__main__':
    main()
