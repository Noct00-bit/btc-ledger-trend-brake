# BTC Ledger bot v2: conservative trend-following on ETH/SOL/RAY quoted in BTC.
# Protocol agent-fun/btc-ledger/v1: one JSON candle line in, one JSON decision line out, flushed, until EOF.
# Strategy: multi-horizon momentum z-score entry with EMA trend filter, volatility-scaled trailing/hard stops,
# a trend exit that recycles capital when the trend breaks, a portfolio drawdown brake that exits and halts,
# limited position count/size, and a late forced small trade so the entry always clears the one-filled-trade
# bar. Deterministic; standard library only.
import json
import math
import sys

STEP_MS = 15 * 60_000
P = dict(
    ema_fast=20, ema_slow=48, mom_lb=24, mom_lb2=16, vol_lb=96,
    z_entry=1.7, z_entry2=0.4, buy_pct=25, max_pos=3,
    trail_k=14.0, trail_floor=0.025, trail_cap=0.08,
    hard_k=9.5, hard_floor=0.013,
    trend_exit=1, min_hold=16, cooldown=24,
    dd_brake=0.02, halt_steps=48,
    warmup=40, last_entry=250, force_step=216,
    rank_top=0, max_hold=288, vol_cap=0.01,
    ext_cap=1.0, add_on=1, add_profit=0.015, size_by_vol=0, vol_ref=0.004, exp_cap=0.95,
)
TOTAL_STEPS = 288
HOLD = {"action": "hold"}


def value(q, p):
    return q * p // 10**12


def after_fee(x):
    return x * 9970 // 10000


class Bot:
    def __init__(self):
        self.t0 = None
        self.btc = 10**12
        self.trades = 0
        self.peak_eq = 10**12
        self.halt_until = -1
        self.A = {}

    def _a(self, asset):
        return self.A.setdefault(asset, dict(
            closes=[], rets=[], ema_f=None, ema_s=None, qty=0, pending=None,
            entry_px=0, entry_step=-1, peak=0, cooldown_until=-1, forced=False, vol=0.004, buys=0))

    def _equity(self):
        e = self.btc
        for st in self.A.values():
            if st["qty"] > 0 and st["closes"]:
                e += value(st["qty"], st["closes"][-1])
        return e

    def _positions(self):
        return sum(1 for st in self.A.values() if st["qty"] > 0)

    def _buy_pct(self, st):
        if P["size_by_vol"]:
            pct = int(round(P["buy_pct"] * P["vol_ref"] / max(st["vol"], 0.001)))
            return max(20, min(70, pct))
        return P["buy_pct"]

    def _mom_z(self, st, lb):
        cs = st["closes"]
        if len(cs) <= lb:
            return None
        return math.log(cs[-1] / cs[-1 - lb]) / (st["vol"] * math.sqrt(lb))

    def decide(self, line):
        try:
            c = json.loads(line)
        except (ValueError, RecursionError):
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset, t, open_s, close_s = c.get("asset"), c.get("t"), c.get("open"), c.get("close")
        if not isinstance(asset, str) or type(t) is not int:
            return HOLD
        if not (isinstance(open_s, str) and open_s.isascii() and open_s.isdigit()
                and isinstance(close_s, str) and close_s.isascii() and close_s.isdigit()):
            return HOLD
        if len(open_s) > 20 or len(close_s) > 20:
            return HOLD
        o, cl = int(open_s), int(close_s)
        if o <= 0 or cl <= 0:
            return HOLD
        p = P
        if self.t0 is None:
            self.t0 = t
        step = (t - self.t0) // STEP_MS
        if step < 0:
            step = 0
        st = self._a(asset)
        pend = st["pending"]
        if pend is not None:
            if t == pend["t"] + STEP_MS:
                if pend["side"] == "buy":
                    q = after_fee(pend["amt"]) * 10**12 // o
                    if q > 0:
                        self.btc -= pend["amt"]
                        if st["qty"] > 0:
                            st["entry_px"] = (st["entry_px"] * st["qty"] + o * q) // (st["qty"] + q)
                        else:
                            st["entry_px"] = o
                            st["entry_step"] = step
                            st["peak"] = cl
                            st["buys"] = 0
                        st["qty"] += q
                        st["buys"] += 1
                        self.trades += 1
                        if pend.get("forced"):
                            st["forced"] = True
                else:
                    gross = value(pend["amt"], o)
                    self.btc += after_fee(gross)
                    st["qty"] -= pend["amt"]
                    self.trades += 1
                    if st["qty"] <= 0:
                        st["qty"] = 0
                        st["forced"] = False
                        st["buys"] = 0
            st["pending"] = None
        cs = st["closes"]
        if cs:
            st["rets"].append(math.log(cl / cs[-1]))
            lb = p["vol_lb"]
            if len(st["rets"]) > lb:
                st["rets"] = st["rets"][-lb:]
            r = st["rets"]
            m = sum(r) / len(r)
            st["vol"] = max((sum((x - m) ** 2 for x in r) / len(r)) ** 0.5, 0.0008)
        cs.append(cl)
        if len(cs) > 400:
            st["closes"] = cs[-400:]
        af = 2 / (p["ema_fast"] + 1)
        asl = 2 / (p["ema_slow"] + 1)
        st["ema_f"] = cl if st["ema_f"] is None else st["ema_f"] + af * (cl - st["ema_f"])
        st["ema_s"] = cl if st["ema_s"] is None else st["ema_s"] + asl * (cl - st["ema_s"])
        if st["qty"] > 0 and cl > st["peak"]:
            st["peak"] = cl
        eq = self._equity()
        if eq > self.peak_eq:
            self.peak_eq = eq
        dd = 1 - eq / self.peak_eq if self.peak_eq > 0 else 0
        if dd > p["dd_brake"] and step > self.halt_until:
            self.halt_until = step + p["halt_steps"]
        halted = step <= self.halt_until
        holding = st["qty"] > 0
        vol = st["vol"]
        if holding and st["pending"] is None:
            trail = min(p["trail_cap"], max(p["trail_floor"], p["trail_k"] * vol))
            hard = max(p["hard_floor"], p["hard_k"] * vol)
            held = step - st["entry_step"]
            exit_now = False
            if st["peak"] > 0 and cl <= st["peak"] * (1 - trail):
                exit_now = True
            if st["entry_px"] > 0 and cl <= st["entry_px"] * (1 - hard):
                exit_now = True
            if halted:
                exit_now = True
            if st["forced"] and held >= 4:
                exit_now = True
            if p["trend_exit"] and held >= p["min_hold"]:
                z2 = self._mom_z(st, p["mom_lb2"])
                if st["ema_f"] < st["ema_s"] and z2 is not None and z2 < 0:
                    exit_now = True
            if held >= p["max_hold"]:
                exit_now = True
            if exit_now:
                st["pending"] = dict(side="sell", amt=st["qty"], t=t)
                st["cooldown_until"] = step + p["cooldown"]
                return {"action": "sell", "pct": 100}
            return HOLD
        if holding:
            if p["add_on"] and st["pending"] is None and st["buys"] < 2 and not halted and step <= p["last_entry"]:
                z = self._mom_z(st, p["mom_lb"])
                exposure = sum(value(s2["qty"], s2["closes"][-1]) for s2 in self.A.values()
                               if s2["qty"] > 0 and s2["closes"]) / eq if eq > 0 else 0
                if z is not None and z >= p["z_entry"] and cl > st["entry_px"] * (1 + p["add_profit"]) and exposure < p["exp_cap"]:
                    pct = self._buy_pct(st)
                    want = eq * pct // 100
                    waiting = sum(s2["pending"]["amt"] for s2 in self.A.values()
                                  if s2["pending"] and s2["pending"]["side"] == "buy")
                    if want <= self.btc - waiting:
                        st["pending"] = dict(side="buy", amt=want, t=t)
                        return {"action": "buy", "pct": pct}
            return HOLD
        if self.trades == 0 and step >= p["force_step"] and st["pending"] is None and step < TOTAL_STEPS - 4:
            vols = {a: s["vol"] for a, s in self.A.items() if s["closes"]}
            if vols and asset == min(vols, key=vols.get):
                st["pending"] = dict(side="buy", amt=eq * 20 // 100, t=t, forced=True)
                return {"action": "buy", "pct": 20}
            return HOLD
        if st["pending"] is not None:
            return HOLD
        if step < p["warmup"] or step > p["last_entry"]:
            return HOLD
        if halted or step <= st["cooldown_until"]:
            return HOLD
        if self._positions() >= p["max_pos"]:
            return HOLD
        if vol > p["vol_cap"]:
            return HOLD
        if st["ema_f"] is None or st["ema_s"] is None or st["ema_f"] <= st["ema_s"]:
            return HOLD
        if st["ema_s"] and cl / st["ema_s"] - 1 > p["ext_cap"]:
            return HOLD
        exposure = sum(value(s2["qty"], s2["closes"][-1]) for s2 in self.A.values()
                       if s2["qty"] > 0 and s2["closes"]) / eq if eq > 0 else 0
        if exposure >= p["exp_cap"]:
            return HOLD
        z = self._mom_z(st, p["mom_lb"])
        z2 = self._mom_z(st, p["mom_lb2"])
        if z is None or z < p["z_entry"]:
            return HOLD
        if z2 is None or z2 < p["z_entry2"]:
            return HOLD
        if p["rank_top"]:
            zs = {}
            for a, s in self.A.items():
                zz = self._mom_z(s, p["mom_lb"])
                if zz is not None:
                    zs[a] = zz
            if zs and asset != max(zs, key=zs.get):
                return HOLD
        pct = self._buy_pct(st)
        want = eq * pct // 100
        waiting = sum(s["pending"]["amt"] for s in self.A.values()
                      if s["pending"] and s["pending"]["side"] == "buy")
        if want > self.btc - waiting:
            pct = 20
            want = eq * 20 // 100
            if want > self.btc - waiting:
                return HOLD
        st["pending"] = dict(side="buy", amt=want, t=t)
        return {"action": "buy", "pct": pct}


def main():
    bot = Bot()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(bot.decide(line), separators=(",", ":")) + "\n")
        out.flush()


main()
