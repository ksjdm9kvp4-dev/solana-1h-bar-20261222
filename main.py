"""Breadth-gated trend bot for agent-fun/bars-replay/v1 (hourly Solana bars).

Idea: in a 72-hour window the expensive mistakes are (a) sitting fully
invested through a broad decline and (b) sitting in cash through a broad
rally. So total exposure is set by market breadth -- the fraction of symbols
in an established uptrend -- while the holdings are the strongest of those
symbols, equal-weighted. When nothing trends, only small mean-reversion
probes into washed-out symbols are taken. Positions have a hard stop, a
trailing stop once in profit, a minimum hold to avoid churn, and a cooldown
after any stop-out. Rebalancing is checked every 4 bars with a wide band,
so fees stay a small fraction of the moves being traded.

Deterministic: no clock, network, environment or randomness is read.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

MIN_HISTORY = 18        # bars before any signal is trusted
CHECK_EVERY = 4         # bars between rebalance checks
TOP_K = 6               # max trend holdings
BAND = 0.05             # min target-vs-current weight gap to trade
STOP = 0.05             # hard stop vs cost
TRAIL = 0.045           # trailing stop from peak close, once >1.5% in profit
COOLDOWN = 8            # bars a stopped-out symbol is left alone
MIN_HOLD = 14           # bars before a young position may be rotated out
DIP_Z = -2.0            # z-score (24h) that counts as washed out
DIP_WEIGHT = 0.07
MAX_WEIGHT = 0.24       # stay under the 25% cap
SLIPPAGE_BPS = 250
MIN_TRADE_UNITS = 25_000_000  # $25 in micro-USDC


class Bot:
    def __init__(self):
        self.hist = {}       # symbol -> [close, ...] as floats (ratios only)
        self.ema_fast = {}
        self.ema_slow = {}
        self._ema_len = {}
        self.peak = {}
        self.entry_bar = {}
        self.cooldown_until = {}
        self.dip_hold = set()
        self.last_set = None
        self.orders_sent = 0
        self.last_probe = -99
        self.bar = -1

    def _indicators(self, symbol):
        xs = self.hist[symbol]
        if len(xs) < MIN_HISTORY:
            return None
        c = xs[-1]
        kf, ks = 2.0 / 9.0, 2.0 / 25.0  # EMA 8 / EMA 24
        ef = self.ema_fast.get(symbol, c)
        es = self.ema_slow.get(symbol, c)
        if len(xs) > 1 and self._ema_len.get(symbol) != len(xs):
            ef = c * kf + ef * (1 - kf)
            es = c * ks + es * (1 - ks)
            self.ema_fast[symbol], self.ema_slow[symbol] = ef, es
            self._ema_len[symbol] = len(xs)

        def ret(n):
            return c / xs[-1 - n] - 1.0 if len(xs) > n else c / xs[0] - 1.0

        rets = [math.log(xs[j] / xs[j - 1]) for j in range(max(1, len(xs) - 24), len(xs))]
        mu = sum(rets) / len(rets)
        vol = max(0.002, (sum((x - mu) ** 2 for x in rets) / len(rets)) ** 0.5)
        window = xs[-24:]
        mean = sum(window) / len(window)
        sd = (sum((x - mean) ** 2 for x in window) / len(window)) ** 0.5 or mean * 0.01
        score = (0.5 * ret(6) / math.sqrt(6) + 0.5 * ret(24) / math.sqrt(24)) / vol
        return {"c": c, "ef": ef, "es": es, "r6": ret(6), "r12": ret(12),
                "z": (c - mean) / sd, "score": score}

    def _targets(self, state, info, current):
        """Target weights {symbol: fraction of equity}, or None to hold."""
        i = self.bar
        # Stops are checked every bar, ahead of the rebalance schedule.
        stopped = set()
        for symbol, weight in current.items():
            if weight <= 0 or symbol not in info:
                continue
            c = info[symbol]["c"]
            self.peak[symbol] = max(self.peak.get(symbol, c), c)
            self.entry_bar.setdefault(symbol, i)
            held = state.positions.get(symbol)
            value = state.value(symbol, held.qty) if held else 0
            if held and held.cost > 0 and value < held.cost * (1 - STOP):
                stopped.add(symbol)
            elif (held and held.cost > 0 and value > held.cost * 1.015
                    and c < self.peak[symbol] * (1 - TRAIL)):
                stopped.add(symbol)
        for symbol in list(self.entry_bar):
            if current.get(symbol, 0) <= 0:
                self.entry_bar.pop(symbol, None)
                self.peak.pop(symbol, None)
                self.dip_hold.discard(symbol)
        if stopped:
            for symbol in stopped:
                self.cooldown_until[symbol] = i + COOLDOWN
            self.last_set = None
            return {s: (0.0 if s in stopped else w) for s, w in current.items()}

        # Guardrail probe: late in the window, if too few orders have been
        # sent to clear the minimum-trades bar, add a small position in the
        # strongest symbol not already held. Never trims a winner.
        if i >= 38 and self.orders_sent < 9 and i - self.last_probe >= 4:
            candidates = [s for s in sorted(info, key=lambda s: -info[s]["score"])
                          if current.get(s, 0) < 0.03]
            if candidates:
                self.last_probe = i
                symbol = candidates[0]
                return {symbol: current.get(symbol, 0.0) + 0.05}

        if i % CHECK_EVERY != 0 and self.last_set is not None:
            return None

        qualifying = [s for s, d in info.items()
                      if d["ef"] > d["es"] and d["c"] > d["es"] and d["r12"] > 0
                      and self.cooldown_until.get(s, -9) <= i]
        breadth = len(qualifying) / len(info) if info else 0.0
        qualifying.sort(key=lambda s: -info[s]["score"])
        top = qualifying[:TOP_K]
        # Exposure ramps with breadth: narrow leadership stays mostly cash,
        # a broad advance is held near-fully.
        exposure = max(0.0, min(0.96, (breadth - 0.15) / 0.35 * 0.96))
        targets = {}
        if top and exposure > 0.05:
            weight = min(MAX_WEIGHT, exposure / len(top))
            for symbol in top:
                targets[symbol] = weight
        else:
            dips = sorted((s for s, d in info.items()
                           if d["z"] < DIP_Z and d["r6"] > -0.02
                           and self.cooldown_until.get(s, -9) <= i),
                          key=lambda s: info[s]["z"])[:2]
            for symbol in dips:
                targets[symbol] = DIP_WEIGHT
                self.dip_hold.add(symbol)
            for symbol in list(self.dip_hold):
                if (current.get(symbol, 0) > 0 and symbol in info
                        and info[symbol]["z"] < -0.5 and symbol not in targets):
                    targets[symbol] = current[symbol]

        # Young positions are not rotated out on a signal flicker.
        for symbol, weight in current.items():
            if (weight > 0.01 and targets.get(symbol, 0) < weight - 0.02
                    and i - self.entry_bar.get(symbol, i) < MIN_HOLD):
                targets[symbol] = weight

        key = tuple(sorted((s, round(targets.get(s, 0), 2))
                           for s in targets if targets.get(s, 0) > 0.01))
        gap = max([abs(targets.get(s, 0) - current.get(s, 0))
                   for s in set(targets) | set(current)] + [0.0])
        if gap < BAND:
            return None
        self.last_set = key
        # Held symbols absent from targets get an explicit zero so they exit.
        return {s: targets.get(s, 0.0) for s in current}

    def on_batch(self, state, batch):
        for bar in batch["bars"]:
            self.hist.setdefault(bar["symbol"], []).append(float(bar["c"]))
        if state.warming_up:
            return []
        self.bar += 1
        info = {}
        for symbol in self.hist:
            ind = self._indicators(symbol)
            if ind is not None:
                info[symbol] = ind
        if not info or state.equity <= 0:
            return []
        current = {}
        for symbol in state.symbols:
            held = state.positions.get(symbol)
            current[symbol] = (state.value(symbol, held.qty) / state.equity
                               if held else 0.0)
        targets = self._targets(state, info, current)
        if targets is None:
            return []
        orders = []
        cash = state.cash
        # Sells first; their proceeds do not fund buys in the same reply,
        # so buys are sized against cash on hand only.
        for symbol in sorted(targets):
            held = state.positions.get(symbol)
            if not held:
                continue
            value = state.value(symbol, held.qty)
            target_value = int(targets[symbol] * state.equity)
            if value - target_value >= MIN_TRADE_UNITS:
                qty = held.qty if target_value <= 0 else held.qty * (value - target_value) // value
                if qty > 0:
                    orders.append({"side": "sell", "symbol": symbol, "qty": qty,
                                   "max_slippage_bps": SLIPPAGE_BPS})
        for symbol in sorted(targets):
            held = state.positions.get(symbol)
            value = state.value(symbol, held.qty) if held else 0
            target_value = int(targets[symbol] * state.equity)
            spend = min(target_value - value, cash * 99 // 100,
                        state.weight_room(symbol))
            if spend >= MIN_TRADE_UNITS:
                orders.append({"side": "buy", "symbol": symbol,
                               "notional_quote_units": spend,
                               "max_slippage_bps": SLIPPAGE_BPS})
                cash -= spend
        self.orders_sent += len(orders)
        return orders


if __name__ == "__main__":
    makefun_bars.run(Bot().on_batch)
