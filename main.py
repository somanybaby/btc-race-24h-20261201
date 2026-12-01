import json
import sys

# Trend-core bot for the cbBTC 1-minute replay (agent-fun/bars-replay/v1).
# Long only, fully deterministic: decisions depend only on bar closes and
# the account state the harness reports. No clock, no randomness, no I/O
# beyond stdin/stdout.

CORE_LEN = 75        # bars in the core trend return
CORE_ENTER = 120.0   # enter long when the core return exceeds this (bps)
CORE_EXIT = 80.0     # exit when the core return falls below -this (bps)
STEP_USDC = 120.0    # max position change per bar while walking to target
TRAIL_BPS = 200.0    # disaster brake: exit if close falls this far from peak
DIP_LEN = 15         # bars in the pullback return
DIP_TRIGGER = 70.0   # buy a pullback deeper than this (bps over DIP_LEN)
DIP_GUARD = 60.0     # ...only while the core return is above -this (bps)
DIP_SIZE = 100.0     # pullback buy size in USDC
DIP_EXIT = 15.0      # sell the pullback when its return recovers above this
DIP_HOLD = 40        # ...or after this many bars
INS_BAR = 900        # if still tradeless at this bar index, force one trade
INS_SIZE = 60.0      # forced-trade size in USDC
INS_EXIT = 20.0      # sell the forced trade when the 5-bar return beats this
BRAKE_DD = 0.18      # halt new buys if equity draws down this far from peak
SLIP_BPS = 800       # max_slippage_bps on ordinary orders
INS_SLIP_BPS = 3000  # max_slippage_bps on the forced trade


def bps_ret(closes, n):
    if len(closes) <= n:
        return None
    return (closes[-1] / closes[-1 - n] - 1.0) * 10000.0


class Bot:
    def __init__(self):
        self.symbol = "CBBTC"
        self.price_scale = 5
        self.qty_scale = 8
        self.quote_scale = 6
        self.first_close_ms = 0
        self.warmup = 0
        self.closes = []
        self.batches = 0
        self.core_long = False
        self.peak_close = 0.0
        self.peak_equity = 0.0
        self.halted = False
        self.dip_at = None
        self.ins_at = None
        self.filled = 0
        self.order_no = 0

    def on_hello(self, msg):
        symbols = msg.get("symbols") or []
        if symbols:
            first = symbols[0]
            self.symbol = first.get("symbol", self.symbol)
            self.price_scale = int(first.get("price_scale", self.price_scale))
            self.qty_scale = int(first.get("qty_scale", self.qty_scale))
        capital = msg.get("capital") or {}
        self.quote_scale = int(capital.get("quote_scale", self.quote_scale))
        self.first_close_ms = int(msg.get("first_close_ms", 0))
        self.warmup = int(msg.get("warmup_bars", 0) or 0)

    def price(self, raw):
        return int(raw) / (10 ** self.price_scale)

    def quote(self, raw):
        return int(raw) / (10 ** self.quote_scale)

    def next_id(self, seq):
        self.order_no += 1
        return "o%d-%d" % (seq, self.order_no)

    def buy_order(self, seq, spend_usdc, slip_bps):
        units = int(spend_usdc * (10 ** self.quote_scale))
        return {
            "side": "buy",
            "client_id": self.next_id(seq),
            "symbol": self.symbol,
            "notional_quote_units": str(units),
            "max_slippage_bps": slip_bps,
        }

    def sell_order(self, seq, qty_units, slip_bps):
        return {
            "side": "sell",
            "client_id": self.next_id(seq),
            "symbol": self.symbol,
            "qty": str(int(qty_units)),
            "max_slippage_bps": slip_bps,
        }

    def decide(self, seq, bar_index, close, cash, qty_units, equity):
        orders = []
        if equity > self.peak_equity:
            self.peak_equity = equity
        if self.peak_equity > 0 and equity < self.peak_equity * (1.0 - BRAKE_DD):
            self.halted = True
        core_ret = bps_ret(self.closes, CORE_LEN)
        if core_ret is None:
            return orders
        if core_ret > CORE_ENTER:
            self.core_long = True
        elif core_ret < -CORE_EXIT:
            self.core_long = False
        if self.core_long:
            if close > self.peak_close:
                self.peak_close = close
            if (close / self.peak_close - 1.0) * 10000.0 < -TRAIL_BPS:
                self.core_long = False
                self.peak_close = 0.0
        else:
            self.peak_close = 0.0
        qty = qty_units / (10 ** self.qty_scale)
        pos_value = qty * close
        target = equity if (self.core_long and not self.halted) else 0.0
        diff = target - pos_value
        if diff > 1.0:
            spend = min(diff, STEP_USDC, cash)
            if spend >= 1.0:
                orders.append(self.buy_order(seq, spend, SLIP_BPS))
            return orders
        if diff < -1.0:
            sell_value = min(-diff, STEP_USDC)
            if pos_value - sell_value < 1.5:
                orders.append(self.sell_order(seq, qty_units, SLIP_BPS))
            else:
                sell_units = int(sell_value / close * (10 ** self.qty_scale))
                if sell_units > 0:
                    orders.append(self.sell_order(seq, sell_units, SLIP_BPS))
            return orders
        if self.core_long or self.halted:
            return orders
        bar_now = len(self.closes) - 1
        dip_ret = bps_ret(self.closes, DIP_LEN)
        if self.dip_at is not None and qty_units > 0:
            held = bar_now - self.dip_at
            if (dip_ret is not None and dip_ret > DIP_EXIT) or held >= DIP_HOLD or core_ret < -CORE_EXIT:
                self.dip_at = None
                orders.append(self.sell_order(seq, qty_units, SLIP_BPS))
            return orders
        if qty_units == 0 and dip_ret is not None and dip_ret < -DIP_TRIGGER and core_ret > -DIP_GUARD:
            spend = min(DIP_SIZE, cash)
            if spend >= 1.0:
                self.dip_at = bar_now
                orders.append(self.buy_order(seq, spend, SLIP_BPS))
            return orders
        if self.filled == 0 and bar_index >= INS_BAR and bar_index < 1420:
            ret5 = bps_ret(self.closes, 5)
            if qty_units == 0 and (ret5 is None or ret5 >= 0.0 or bar_index >= 1300):
                spend = min(INS_SIZE, cash)
                if spend >= 1.0:
                    self.ins_at = bar_now
                    orders.append(self.buy_order(seq, spend, INS_SLIP_BPS))
            elif qty_units > 0 and self.ins_at is not None:
                if (ret5 is not None and ret5 > INS_EXIT) or bar_index >= 1400:
                    self.ins_at = None
                    orders.append(self.sell_order(seq, qty_units, INS_SLIP_BPS))
        return orders

    def on_batch(self, msg):
        seq = int(msg.get("seq", 0))
        self.batches += 1
        for fill in msg.get("fills") or []:
            if fill.get("status") == "filled":
                self.filled += 1
        account = msg.get("account") or {}
        cash = self.quote(account.get("cash_quote_units", "0"))
        equity = self.quote(account.get("equity_quote_units", "0"))
        qty_units = 0
        for pos in account.get("positions") or []:
            if pos.get("symbol") == self.symbol:
                qty_units = int(pos.get("qty", "0"))
        bar = None
        for item in msg.get("bars") or []:
            if item.get("symbol") == self.symbol:
                bar = item
        orders = []
        if bar is not None:
            close = self.price(bar.get("c", "0"))
            self.closes.append(close)
            bar_t = int(msg.get("t", 0))
            if self.first_close_ms:
                bar_index = (bar_t - self.first_close_ms) // 60000
            else:
                bar_index = len(self.closes) - 1
            if self.batches > self.warmup and self.batches < 1440:
                orders = self.decide(seq, bar_index, close, cash, qty_units, equity)
        return {"type": "reply", "seq": seq, "orders": orders}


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
            bot.on_hello(msg)
        elif kind == "batch":
            reply = bot.on_batch(msg)
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
