#!/usr/bin/env python3
"""Paper-trading bot for pumpfun-replay/v2 (pure stdlib, deterministic).

Strategy, chosen from local backtests on the kit's dev dataset and kept
deliberately simple to avoid overfitting one window:

* Only enter very young bonding curves (first ~4 minutes of slots) that
  have attracted several distinct buyers, meaningful buy volume and a
  clear price rise, with *no* sell prints in the recent window and no
  creator sell ever.  Chasing older momentum lost money in every dev
  slice; the young/no-sell filter was the only family close to breakeven
  after the ~1.25% per-side fees, with convex upside when a coin runs.
* Size is capped by the harness rule (<=1% of real reserves); we use
  0.9% of real reserves, at most 0.15 SOL, so a single rug is cheap.
* Exits: take-profit, stop-loss, trailing stop once in profit, a stall
  exit when nothing happens, a hard time cap, and an exit when recent
  sell flow overwhelms buys.
* A late-window fallback relaxes the filters only if fewer than the
  20 distinct round trips the guardrail needs look likely, so the bot
  still qualifies on a quiet final window.
"""
import json
import sys
from collections import deque

LAMPORTS = 1_000_000_000

# --- entry filters (slots are ~0.4s) ---
AGE_MAX = 600            # coin age at entry, slots
REAL_MIN = 0.5           # real SOL reserves band
REAL_MAX = 8.0
MIN_TRADES = 6
WINDOW = 75              # recent-flow window, slots
MIN_RECENT = 5
MIN_BUY_SOL = 0.7
MIN_UNIQ_BUYERS = 4
MOM_MIN = 0.32           # strong early rise; weaker momentum lost money
MOM_MAX = 2.0
MAX_PULLBACK = 0.18
MAX_SIZE_SOL = 0.15
SIZE_BPS_OF_REAL = 90    # 0.9% of real reserves (cap is 1%)

# --- exits ---
TAKE_PROFIT = 0.50
STOP_LOSS = 0.18
TRAIL_ARM = 0.25
TRAIL = 0.18
MAX_HOLD = 600
STALL_AFTER = 150
STALL_RET = 0.05
FLOW_EXIT_SOL = 0.6
FINAL_WINDOW_SEC = 6 * 3600

MAX_POSITIONS = 5
TARGET_TRIPS = 20        # guardrail needs 20 distinct round trips


class Coin:
    __slots__ = ("vs", "vt", "real", "first_slot", "create_slot", "trades",
                 "creator", "dev_sold", "complete", "hist", "last_slot")

    def __init__(self, slot):
        self.vs = 30 * LAMPORTS
        self.vt = 1_073_000_000_000_000
        self.real = 0
        self.first_slot = slot
        self.create_slot = None
        self.trades = 0
        self.creator = None
        self.dev_sold = False
        self.complete = False
        self.hist = deque()      # (slot, price, signed_sol, user)
        self.last_slot = slot

    def price(self):
        return self.vs / self.vt if self.vt else 0.0

    def age(self, slot):
        start = self.create_slot if self.create_slot is not None else self.first_slot
        return slot - start


class Bot:
    def __init__(self):
        self.coins = {}
        self.cash = 10 * LAMPORTS
        self.positions = {}      # mint -> dict(entry_slot, entry_price, peak, cost)
        self.pending = {}        # mint -> (side, slot_sent)
        self.done_mints = set()  # mints with a completed round trip
        self.counter = 0
        self.first_slot = None
        self.first_ts = None
        self.last_ts = None
        self.max_positions = MAX_POSITIONS

    # ---------- state updates ----------
    def coin(self, mint, slot):
        c = self.coins.get(mint)
        if c is None:
            c = self.coins[mint] = Coin(slot)
        return c

    def on_event(self, e, slot):
        mint = e.get("mint")
        if not mint:
            return
        c = self.coin(mint, slot)
        kind = e.get("event")
        if kind == "CreateEvent":
            c.create_slot = slot
            c.creator = e.get("creator") or e.get("user")
            c.vs = int(e.get("virtual_sol_reserves") or c.vs)
            c.vt = int(e.get("virtual_token_reserves") or c.vt)
        elif kind == "CompleteEvent":
            c.complete = True
        elif kind == "TradeEvent":
            c.vs = int(e.get("virtual_sol_reserves") or c.vs)
            c.vt = int(e.get("virtual_token_reserves") or c.vt)
            c.real = int(e.get("real_sol_reserves") or 0)
            c.trades += 1
            c.last_slot = slot
            amt = int(e.get("sol_amount") or 0) / LAMPORTS
            user = e.get("user")
            if e.get("is_buy"):
                c.hist.append((slot, c.price(), amt, user))
            else:
                c.hist.append((slot, c.price(), -amt, user))
                if c.creator and user == c.creator:
                    c.dev_sold = True
            while c.hist and c.hist[0][0] < slot - 900:
                c.hist.popleft()

    def on_fill(self, f, slot):
        mint = f.get("mint")
        self.pending.pop(mint, None)
        if f.get("status") != "filled":
            return
        if f.get("side") == "buy":
            c = self.coins.get(mint)
            self.positions[mint] = {
                "entry_slot": slot,
                "entry_price": c.price() if c else 0.0,
                "peak": c.price() if c else 0.0,
                "cost": int(f.get("quote_lamports") or 0),
                "tokens": int(f.get("token_amount") or 0),
            }
        elif f.get("side") == "sell":
            if mint in self.positions:
                del self.positions[mint]
                self.done_mints.add(mint)

    def sync_account(self, account):
        if not account:
            return
        self.cash = int(account.get("cash_lamports") or self.cash)
        held = {p["mint"]: p for p in account.get("positions", [])}
        for mint in list(self.positions):
            if mint not in held and mint not in self.pending:
                del self.positions[mint]
                self.done_mints.add(mint)
        for mint, p in held.items():
            if mint in self.positions:
                self.positions[mint]["tokens"] = int(p.get("token_amount") or 0)

    # ---------- decisions ----------
    def relaxation(self):
        """0 = strict filters. Higher levels only when the pace of
        completed+open distinct round trips projects below the
        guardrail minimum for a 6-hour final window."""
        if self.first_ts is None or self.last_ts is None:
            return 0
        elapsed = self.last_ts - self.first_ts
        if elapsed < 7200:            # first 2h: stay strict
            return 0
        have = len(self.done_mints) + len(self.positions)
        projected = have * FINAL_WINDOW_SEC / max(min(elapsed, FINAL_WINDOW_SEC), 1)
        if projected >= TARGET_TRIPS:
            return 0
        if elapsed > FINAL_WINDOW_SEC * 0.85 and have < TARGET_TRIPS:
            return 3
        if projected < TARGET_TRIPS * 0.55:
            return 2
        return 1

    def entry_candidates(self, slot, touched):
        level = self.relaxation()
        mom_min = (MOM_MIN, 0.20, 0.12, 0.05)[level]
        real_max = (REAL_MAX, 10.0, 12.0, 20.0)[level]
        age_max = (AGE_MAX, 900, 1500, 3600)[level]
        max_sells = (0, 0, 1, 2)[level]
        min_buy = (MIN_BUY_SOL, 0.6, 0.5, 0.4)[level]
        out = []
        for mint in touched:
            if mint in self.positions or mint in self.pending:
                continue
            if level < 3 and mint in self.done_mints:
                continue
            c = self.coins[mint]
            if c.complete or c.dev_sold or c.trades < MIN_TRADES:
                continue
            real = c.real / LAMPORTS
            if not (REAL_MIN <= real <= real_max):
                continue
            if c.age(slot) > age_max:
                continue
            recent = [h for h in c.hist if h[0] > slot - WINDOW]
            if len(recent) < MIN_RECENT:
                continue
            buys = sum(h[2] for h in recent if h[2] > 0)
            sells = -sum(h[2] for h in recent if h[2] < 0)
            sell_prints = sum(1 for h in recent if h[2] < 0)
            if buys < min_buy or sell_prints > max_sells:
                continue
            if sells > buys * 0.35:
                continue
            uniq = len({h[3] for h in recent if h[2] > 0})
            if uniq < MIN_UNIQ_BUYERS:
                continue
            price = c.price()
            first_price = recent[0][1]
            if not first_price:
                continue
            mom = price / first_price - 1.0
            if not (mom_min <= mom <= MOM_MAX):
                continue
            peak = max(h[1] for h in recent)
            if price < peak * (1.0 - MAX_PULLBACK):
                continue
            score = mom * 2.0 + min(buys, 5.0) * 0.1 + uniq * 0.02
            out.append((score, mint, real))
        out.sort(key=lambda x: (-x[0], x[1]))
        return out

    def exit_orders(self, slot):
        orders = []
        for mint in sorted(self.positions):
            if mint in self.pending:
                continue
            c = self.coins.get(mint)
            pos = self.positions[mint]
            if c is None or not pos.get("tokens"):
                continue
            price = c.price()
            if pos["entry_price"] <= 0:
                pos["entry_price"] = price
                pos["peak"] = price
                continue
            pos["peak"] = max(pos["peak"], price)
            ret = price / pos["entry_price"] - 1.0
            age = slot - pos["entry_slot"]
            flow = sum(h[2] for h in c.hist if h[0] > slot - 75)
            reason = (
                ret >= TAKE_PROFIT
                or ret <= -STOP_LOSS
                or (pos["peak"] / pos["entry_price"] - 1.0 >= TRAIL_ARM
                    and price <= pos["peak"] * (1.0 - TRAIL))
                or age >= MAX_HOLD
                or (age >= STALL_AFTER and ret < STALL_RET)
                or (age > 20 and flow < -FLOW_EXIT_SOL)
                or c.complete
            )
            if reason:
                orders.append(self.make_order("sell", mint,
                                              token_amount=pos["tokens"]))
        return orders

    def make_order(self, side, mint, quote_lamports=None, token_amount=None):
        self.counter += 1
        order = {"side": side, "client_id": "b%d" % self.counter,
                 "mint": mint, "max_slippage_bps": 1500}
        if side == "buy":
            order["quote_lamports"] = str(int(quote_lamports))
        else:
            order["token_amount"] = str(int(token_amount))
        return order

    def on_batch(self, msg):
        slot = int(msg.get("slot") or 0)
        if self.first_slot is None:
            self.first_slot = slot
        touched = set()
        for e in msg.get("events", []):
            ts = e.get("timestamp")
            if ts is not None:
                ts = int(ts)
                if self.first_ts is None:
                    self.first_ts = ts
                self.last_ts = max(self.last_ts or ts, ts)
            self.on_event(e, slot)
            if e.get("mint"):
                touched.add(e["mint"])
        for mark in msg.get("marks", []):
            c = self.coin(mark["mint"], slot)
            c.vs = int(mark.get("virtual_quote_reserves") or c.vs)
            c.vt = int(mark.get("virtual_token_reserves") or c.vt)
            c.real = int(mark.get("real_quote_reserves") or c.real)
            touched.add(mark["mint"])
        for f in msg.get("fills", []):
            self.on_fill(f, slot)
        self.sync_account(msg.get("account"))
        # expire stale pending orders so a lost fill cannot wedge a mint
        for mint in list(self.pending):
            if slot - self.pending[mint][1] > 60:
                del self.pending[mint]

        orders = self.exit_orders(slot)
        for o in orders:
            self.pending[o["mint"]] = ("sell", slot)

        room = self.max_positions - len(self.positions) - sum(
            1 for s, _ in self.pending.values() if s == "buy")
        if room > 0 and len(orders) < 16:
            for _score, mint, real in self.entry_candidates(slot, touched):
                if room <= 0 or len(orders) >= 16:
                    break
                size = min(MAX_SIZE_SOL, real * SIZE_BPS_OF_REAL / 10000.0,
                           self.cash / LAMPORTS / 6.0)
                if size < 0.02:       # round trip must clear 0.01 SOL
                    continue
                order = self.make_order("buy", mint,
                                        quote_lamports=size * LAMPORTS)
                orders.append(order)
                self.pending[mint] = ("buy", slot)
                room -= 1
        return {"type": "reply", "seq": msg.get("seq", 0), "orders": orders[:16]}


def main():
    bot = Bot()
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        kind = msg.get("type")
        if kind == "hello":
            caps = msg.get("caps") or {}
            bot.max_positions = int(caps.get("max_open_positions")
                                    or MAX_POSITIONS)
            capital = (msg.get("capital") or {}).get("lamports")
            if capital:
                bot.cash = int(capital)
        elif kind == "batch":
            reply = bot.on_batch(msg)
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
