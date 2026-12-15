# SPDX-License-Identifier: MIT
"""Dawn Momentum Scalper — selective pump.fun paper-trading bot.

Wire protocol (agent-fun/replay/v2): the harness opens with a single
hello line announcing capital, caps and fees, then streams batch
messages; every batch bundles the chain events of a slot (sometimes a
few) and expects exactly one reply carrying our orders for that slot.
The vendored shim speaks that protocol; everything below is judgement.

Why selectivity wins here: a fresh pump.fun coin is, by default, a
bleeding asset, and the fee stack (~1.25% a side plus a fixed tx fee)
means a round trip starts life about 2.7% underwater.  Spraying buys
at every launch pays that toll over and over.  So this bot sits on its
hands until a coin has already demonstrated demand in its own price
bars: several green bars in a row, a solid drift across the lookback,
fresh trades still arriving in the current batch, and a real
SOL reserve deep enough that the harness size cap (1% of real reserve)
does not shrink our order to dust, yet far from the ~85 SOL where the
curve completes and the game changes.

Exits are rules, not opinions: bank a strong move, cut a loser early,
trail a winner once it is meaningfully green, and free the slot on a
time stop or when the coin goes quiet.  At most one fresh buy per
batch, a cooldown between buys, and a ceiling on concurrent positions
keep fee churn from eating the account.

One guardrail shapes the late game: ranking requires a round trip of
at least 0.01 SOL on at least 20 distinct coins.  If the slot clock
runs long and completed round trips lag, the entry bar is lowered in
steps so the minimum is met instead of forfeited.  Buying stops well
before the 6-hour window ends and every position is flattened ahead
of the close, so no paper position is left to the harness's mercy.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- position sizing ------------------------------------------------------
BASE_STAKE = SOL * 12 // 100       # 0.12 SOL for a standard signal
HOT_STAKE = SOL * 16 // 100        # 0.16 SOL when drift is strong
SMALLEST_BUY = SOL // 50           # 0.02 SOL floor; guardrail needs 0.01
MAX_OPEN = 4                       # harness allows 5; keep a spare slot
COOLDOWN_SLOTS = 25                # minimum gap between two buys
LIFETIME_BUY_CAP = 70              # hard brake on fee churn

# --- entry filter ---------------------------------------------------------
RESERVE_FLOOR = 3 * SOL            # below this the 1% cap starves us
RESERVE_CEILING = 70 * SOL         # near completion (~85 SOL): too late
MIN_TRADES = 8                     # the coin needs a visible track record
MIN_GREEN = 3                      # consecutive rising bars
DRIFT_FLOOR = 0.15                 # at least +15% across the lookback
DRIFT_CEILING = 1.20               # already vertical: chasing is punished
LOOKBACK = 4                       # bars over which drift is measured
MAX_AGE_SLOTS = 9000               # old coins rarely restart cleanly
HOT_DRIFT = 0.20                   # drift that earns the bigger stake

# --- exit rules -----------------------------------------------------------
TAKE_PROFIT = 0.30                 # +30%: bank it
STOP_LOSS = -0.045                 # -4.5%: admit the mistake
TRAIL_ARM = 0.15                   # trailing stop arms at +15%
TRAIL_GIVEBACK = 0.08              # sell 8% below the peak once armed
MAX_HOLD_SLOTS = 2400              # ~16 minutes, then the slot is freed
QUIET_SLOTS = 1200                 # no trades this long = dead coin
SLIPPAGE_BPS = 1500

# --- window pacing --------------------------------------------------------
STOP_BUYING_AT = 47000             # of ~54000 slots in 6 hours
FLATTEN_AT = 52000
GUARDRAIL_COINS = 20


class Coin:
    """Everything we remember about one mint, built batch by batch."""

    __slots__ = (
        "mint", "born_slot", "bars", "trades",
        "last_trade_slot", "tried", "closed", "entry_slot",
        "peak_price", "buy_in_flight", "sell_in_flight",
    )

    def __init__(self, mint, slot):
        self.mint = mint
        self.born_slot = slot
        self.bars = []             # (slot, close price) once per batch
        self.trades = 0
        self.last_trade_slot = slot
        self.tried = False         # a buy was already sent for this mint
        self.closed = False        # a sell filled: round trip complete
        self.entry_slot = 0
        self.peak_price = 0.0
        self.buy_in_flight = False
        self.sell_in_flight = False


coins = {}
window_start = None
last_buy_slot = -10 ** 9
buys_sent = 0
round_trips = 0


def spot_price(curve):
    """SOL per token implied by the bonding curve's virtual reserves."""
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def green_run(bars):
    """How many of the latest bars each closed above the one before."""
    run = 0
    for i in range(len(bars) - 1, 0, -1):
        if bars[i][1] > bars[i - 1][1]:
            run += 1
        else:
            break
    return run


def drift_over(bars, lookback):
    if len(bars) <= lookback or bars[-1 - lookback][1] <= 0:
        return 0.0
    return bars[-1][1] / bars[-1 - lookback][1] - 1.0


def absorb_fills(batch):
    """Learn from the fills a batch reports back to us."""
    global round_trips
    for fill in batch["fills"]:
        coin = coins.get(fill["mint"])
        if coin is None:
            continue
        if fill["side"] == "buy":
            coin.buy_in_flight = False
            if fill["status"] != "filled":
                # One shot per coin: a refused buy is not retried, so we
                # never burn failed-tx fees chasing the same mint.
                coin.tried = True
        else:
            coin.sell_in_flight = False
            if fill["status"] == "filled" and not coin.closed:
                coin.closed = True
                round_trips += 1


def absorb_events(state, batch):
    """Fold this batch's events into per-coin bars; return touched mints."""
    touched = []
    for event in batch["events"]:
        mint = event["mint"]
        coin = coins.get(mint)
        if coin is None:
            coin = Coin(mint, event["slot"])
            coins[mint] = coin
        if event["event"] == "TradeEvent":
            coin.trades += 1
            coin.last_trade_slot = event["slot"]
            if mint not in touched:
                touched.append(mint)
    for mint in touched:
        coin = coins[mint]
        price = spot_price(state.curves.get(mint))
        if price <= 0:
            continue
        if coin.bars and coin.bars[-1][0] == batch["slot"]:
            coin.bars[-1] = (batch["slot"], price)
        else:
            coin.bars.append((batch["slot"], price))
        if len(coin.bars) > 40:
            del coin.bars[:-40]
    return touched


def exit_orders(state, batch, elapsed):
    """Sell orders for every holding that has hit one of the exit rules."""
    orders = []
    for mint, holding in state.positions.items():
        coin = coins.get(mint)
        if coin is None or coin.sell_in_flight:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        price = spot_price(curve)
        if price <= 0 or holding.token_amount <= 0:
            continue
        cost = holding.cost_lamports / holding.token_amount
        if cost <= 0:
            continue
        pnl = price / cost - 1.0
        if price > coin.peak_price:
            coin.peak_price = price
        peak_pnl = coin.peak_price / cost - 1.0 if coin.peak_price else pnl
        held = batch["slot"] - coin.entry_slot if coin.entry_slot else 0
        went_quiet = (
            batch["slot"] - coin.last_trade_slot > QUIET_SLOTS and pnl < 0.02
        )
        should_sell = (
            elapsed >= FLATTEN_AT
            or pnl >= TAKE_PROFIT
            or pnl <= STOP_LOSS
            or (peak_pnl >= TRAIL_ARM and pnl <= peak_pnl - TRAIL_GIVEBACK)
            or held >= MAX_HOLD_SLOTS
            or went_quiet
        )
        if should_sell:
            orders.append({
                "side": "sell",
                "mint": mint,
                "token_amount": holding.token_amount,
                "max_slippage_bps": SLIPPAGE_BPS,
            })
            coin.sell_in_flight = True
    return orders


def entry_order(state, batch, touched, elapsed):
    """The single best fresh buy this batch offers, or None to wait."""
    global last_buy_slot, buys_sent
    if buys_sent >= LIFETIME_BUY_CAP:
        return None
    if batch["slot"] - last_buy_slot < COOLDOWN_SLOTS:
        return None
    if state.committed_position_count() >= MAX_OPEN:
        return None

    # Guardrail pacing: if completed round trips lag the 20-coin
    # minimum as the window ages, loosen the filter in two steps and
    # let buying run a little later, rather than miss the bar entirely.
    still_needed = GUARDRAIL_COINS - round_trips - len(state.positions)
    min_green, min_drift, min_trades = MIN_GREEN, DRIFT_FLOOR, MIN_TRADES
    stop_after = STOP_BUYING_AT
    if still_needed > 0 and elapsed > 25000:
        min_green, min_drift = 2, 0.02
    if still_needed > 0 and elapsed > 38000:
        min_green, min_drift, min_trades = 1, 0.005, 3
        stop_after = 49500
    if elapsed >= stop_after:
        return None

    best = None
    for mint in touched:
        coin = coins[mint]
        if coin.tried or coin.buy_in_flight or mint in state.positions:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        if not (RESERVE_FLOOR <= curve.real_quote_reserves <= RESERVE_CEILING):
            continue
        if coin.trades < min_trades or len(coin.bars) < LOOKBACK + 1:
            continue
        if batch["slot"] - coin.born_slot > MAX_AGE_SLOTS:
            continue
        streak = green_run(coin.bars)
        if streak < min_green:
            continue
        drift = drift_over(coin.bars, LOOKBACK)
        if not (min_drift <= drift <= DRIFT_CEILING):
            continue
        # The newest bar must still be climbing, not rolling over.
        if coin.bars[-1][1] <= coin.bars[-2][1]:
            continue
        score = drift + 0.02 * streak
        if best is None or score > best[0]:
            best = (score, mint, drift)
    if best is None:
        return None

    _, mint, drift = best
    stake = HOT_STAKE if drift >= HOT_DRIFT else BASE_STAKE
    amount = min(stake, state.max_buy_lamports(mint))
    if amount < SMALLEST_BUY:
        return None
    if state.free_cash_lamports() < amount + state.tx_fee_lamports():
        return None

    coin = coins[mint]
    coin.tried = True
    coin.buy_in_flight = True
    coin.peak_price = spot_price(state.curves.get(mint))
    coin.entry_slot = batch["slot"]
    last_buy_slot = batch["slot"]
    buys_sent += 1
    return {
        "side": "buy",
        "mint": mint,
        "quote_lamports": amount,
        "max_slippage_bps": SLIPPAGE_BPS,
    }


def on_hello(state):
    # The hello fixes capital, caps and fees for the whole run; we only
    # note it.  Every decision after this is made per batch, from the
    # orders we answer each slot's events with.
    print(f"hello: capital={state.cash} caps={state.hello['caps']}",
          file=sys.stderr)


def on_batch(state, batch):
    global window_start
    if window_start is None:
        window_start = batch["slot"]
    elapsed = batch["slot"] - window_start
    absorb_fills(batch)
    touched = absorb_events(state, batch)
    orders = exit_orders(state, batch, elapsed)
    buy = entry_order(state, batch, touched, elapsed)
    if buy is not None:
        orders.append(buy)
    return orders[: state.hello["caps"]["max_orders_per_batch"]]


if __name__ == "__main__":
    makefun_bot.run(on_batch, on_hello=on_hello)
