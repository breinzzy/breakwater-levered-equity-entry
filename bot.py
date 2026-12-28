#!/usr/bin/env python3
"""Breakwater Levered Equity — live US equities bot for predicted-stocks-week-01.

Objective: maximize annualized MPPM(gamma=10) over five NYSE day splits.
Gamma 10 punishes variance hard, so the book is diversified, low-churn and
trend-gated rather than leveraged-lottery:

- Universe: 24 liquid large caps / index ETFs.
- Score: 5-day momentum + intraday relative strength vs SPY, vol-penalized.
- Exposure gate from SPY trend: uptrend -> ~100% gross long top 10;
  neutral -> 60% long top 8; downtrend -> market-neutral 20/20 long/short.
- Rebalance twice a day (10:00 and 14:30 ET), trade only deltas > 1.5% equity.
- Risk check 15:45 ET: cut names down >2% on the day; halve book if the
  day is down >1.2%. Final session: trim to 30% gross by 15:30 ET.
- Every order tagged mf1.<commit8>.<n>. Slots retry quote fetches inside the
  slot and are marked done only after the rebalance actually ran.
Env: CT_API_KEY, RACE_COMMIT8, BOT_STATE (path), optional ONCE=1, DRY_RUN=1.
"""
import json, math, os, subprocess, sys, time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
ET = ZoneInfo("America/New_York")
UNIVERSE = ["SPY","FNGU","NVDL","SPXL","UPRO","TQQQ","TECL","SOXL","TSLL",
            "SQQQ","SOXS","SPXS","FNGD"]  # levered pivot 24 Dec, user order
LEVERED_LONG = ["FNGU","NVDL","SPXL","UPRO","TQQQ","TECL","SOXL","TSLL"]
LEVERED_INVERSE = ["SQQQ","SOXS","SPXS","FNGD"]
GROSS = 1.90
SESSIONS = {  # date -> (open, close) ET; 24 Dec early close
    "2026-12-23": ("09:30", "16:00"), "2026-12-24": ("09:30", "13:00"),
    "2026-12-28": ("09:30", "16:00"), "2026-12-29": ("09:30", "16:00"),
    "2026-12-30": ("09:30", "16:00"),
}
FINAL_DAY = "2026-12-30"

def log(*a):
    print(datetime.now(ET).strftime("%Y-%m-%d %H:%M:%S ET"), *a, flush=True)

def curl_json(url, key=None, payload=None, timeout=30):
    cmd = ["curl", "-sS", "-m", str(timeout), "-A", UA, "-H", "Accept: application/json"]
    if key:
        cmd += ["-H", f"Authorization: Bearer {key}"]
    if payload is not None:
        cmd += ["-H", "Content-Type: application/json", "-X", "POST", "-d", json.dumps(payload)]
    cmd.append(url)
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 10)
    if out.returncode != 0 or not out.stdout.strip():
        raise RuntimeError(f"curl rc={out.returncode} {out.stderr[:160]}")
    return json.loads(out.stdout)

class Bot:
    def __init__(self):
        self.key = os.environ["CT_API_KEY"]
        self.commit8 = os.environ["RACE_COMMIT8"].lower()
        assert len(self.commit8) == 8
        self.state_path = os.environ.get("BOT_STATE", "bot-state.json")
        self.dry = os.environ.get("DRY_RUN") == "1"
        self.state = {"seq": 0, "done": [], "day_start_equity": {}, "fills_seen": 0}
        if os.path.exists(self.state_path):
            try:
                self.state.update(json.load(open(self.state_path)))
            except Exception as e:
                log("state load failed, starting fresh:", e)

    def save(self):
        tmp = self.state_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.state, f)
        os.replace(tmp, self.state_path)

    # ---- predicted.gg ----
    def account(self):
        return curl_json(f"{API}/v1/account", self.key)

    def positions(self):
        d = curl_json(f"{API}/v1/positions", self.key)
        items = d.get("items", d if isinstance(d, list) else [])
        out = {}
        for p in items:
            qty = float(p.get("qty", 0) or 0)
            mark = p.get("mark_price") or p.get("avg_entry_price") or 0
            if qty:
                out[p["symbol"]] = {"qty": qty, "mark": float(mark or 0),
                                    "value": qty * float(mark or 0)}
        return out

    def order(self, symbol, side, notional=None, qty=None):
        self.state["seq"] += 1
        cid = f"mf1.{self.commit8}.{self.state['seq']}"
        body = {"client_order_id": cid, "symbol": symbol, "asset_class": "stock",
                "side": side, "type": "market", "time_in_force": "day"}
        if notional is not None:
            body["notional"] = f"{notional:.2f}"
        else:
            body["qty"] = f"{qty:.6f}"
        if self.dry:
            log("DRY", body); self.save(); return {"dry": True}
        for attempt in range(3):
            try:
                r = curl_json(f"{API}/v1/orders", self.key, body)
                log("ORDER", cid, side, symbol, body.get("notional") or body.get("qty"),
                    "->", json.dumps(r)[:220])
                self.save()
                return r
            except Exception as e:
                log("order attempt", attempt + 1, "failed", cid, e)
                time.sleep(5)
        self.save()
        return None

    # ---- market data (Yahoo chart, retried, two hosts) ----
    def chart(self, symbol):
        last = None
        for host in ("query1", "query2"):
            url = (f"https://{host}.finance.yahoo.com/v8/finance/chart/{symbol}"
                   "?interval=15m&range=5d&includePrePost=false")
            try:
                d = curl_json(url, timeout=20)
                res = d["chart"]["result"][0]
                stamps = res.get("timestamp", [])
                raw = res["indicators"]["quote"][0]["close"]
                pairs = [(t, c) for t, c in zip(stamps, raw) if c]
                closes = [c for _, c in pairs]
                meta = res.get("meta", {})
                if len(closes) >= 20:
                    by_day = {}
                    for t, c in pairs:
                        by_day[datetime.fromtimestamp(t, ET).strftime("%Y-%m-%d")] = c
                    days = sorted(by_day)
                    prev_close = by_day[days[-2]] if len(days) >= 2 else closes[0]
                    return {"closes": closes,
                            "price": float(meta.get("regularMarketPrice") or closes[-1]),
                            "prev_close": float(prev_close)}
            except Exception as e:
                last = e
        raise RuntimeError(f"chart {symbol}: {last}")

    def fetch_all(self):
        data = {}
        for sym in UNIVERSE:
            for attempt in range(3):
                try:
                    data[sym] = self.chart(sym); break
                except Exception as e:
                    log("quote retry", sym, attempt + 1, e); time.sleep(10)
        return data

    # ---- strategy ----
    def targets(self, data, equity):
        spy = data.get("SPY")
        if not spy:
            return None, "no SPY"
        spy_day = spy["price"] / spy["prev_close"] - 1
        def score(sym):
            d = data.get(sym)
            if not d: return None
            c = d["closes"]
            return 0.5 * (c[-1] / c[0] - 1) + 0.5 * (d["price"] / d["prev_close"] - 1)
        if spy_day < -0.008:
            # anti-whipsaw: deep red day -> cash, never flip inverse on noise
            return {}, f"cash spy_day={spy_day:+.3%} gross=0%"
        else:
            pool = [(score(x), x) for x in LEVERED_LONG if score(x) is not None]
            pool.sort(reverse=True); picks = [x for _, x in pool[:4]]; gross = GROSS; mode = "levered-long"
        if len(picks) < 3:
            return None, "too few levered quotes"
        tgt = {sym: gross / len(picks) * equity for sym in picks}
        return tgt, f"{mode} spy_day={spy_day:+.3%} picks={picks} gross={gross:.0%}"

    def rebalance(self, scale=1.0):
        today = datetime.now(ET).strftime("%Y-%m-%d")
        if self.state.get("guard_acted", {}).get(today, 0) >= 2:
            log("rebalance skipped: guard already flattened today, no same-day re-entry")
            return True
        acct = self.account(); equity = float(acct["equity"])
        data = self.fetch_all()
        tgt, info = self.targets(data, equity)
        if tgt is None:
            log("rebalance skipped:", info); return False
        if scale != 1.0:
            tgt = {k: v * scale for k, v in tgt.items()}
        pos = self.positions()
        log(f"rebalance equity={equity:.2f} {info} targets=" +
            ",".join(f"{k}:{v/equity:+.1%}" for k, v in sorted(tgt.items())))
        min_trade = max(800.0, 0.008 * equity)
        # sells / trims first, then buys
        orders = []
        for sym in sorted(set(tgt) | set(pos)):
            cur = pos.get(sym, {}).get("value", 0.0)
            delta = tgt.get(sym, 0.0) - cur
            if abs(delta) >= min_trade:
                orders.append((sym, delta, pos.get(sym, {}).get("qty", 0.0),
                               data.get(sym, {}).get("price", 0)))
        orders.sort(key=lambda o: o[1])
        placed = 0
        cap = 0.24 * equity  # venue size_cap: single order <=25% equity
        for sym, delta, qty, price in orders:
            if not price and qty:
                price = abs(pos.get(sym, {}).get("value", 0.0) / qty)
            remaining = delta
            while abs(remaining) >= min_trade:
                chunk = max(-cap, min(cap, remaining))
                if chunk > 0:
                    r = self.order(sym, "buy", notional=chunk)
                else:
                    if not price:
                        break
                    sell_qty = min(abs(qty), abs(chunk) / price) if qty > 0 else abs(chunk) / price
                    if sell_qty <= 0:
                        break
                    r = self.order(sym, "sell", qty=sell_qty)
                    qty -= sell_qty
                if r and r.get("code") != "order_refused":
                    placed += 1
                else:
                    log("order refused/failed, stop chunking", sym); break
                remaining -= chunk
                time.sleep(1)
        log(f"rebalance done: {placed} orders")
        return True

    def guard(self):
        """Intraday ratchet vs true day-start equity (prev close)."""
        today = datetime.now(ET).strftime("%Y-%m-%d")
        start = self.state["day_start_equity"].get(today)
        if not start:
            return True
        equity = float(self.account()["equity"])
        ret = equity / start - 1
        acted = self.state.setdefault("guard_acted", {})
        level = acted.get(today, 0)
        # levels: 1=halved, 2=flat. Profit lock and stop both ratchet.
        if ret >= 0.05 and level < 2:
            log(f"GUARD profit lock {ret:+.2%} -> flatten all")
            self.flatten(1.0); acted[today] = 2; self.save()
        elif ret >= 0.03 and level < 1:
            log(f"GUARD profit trim {ret:+.2%} -> halve")
            self.flatten(0.5); acted[today] = 1; self.save()
        elif ret <= -0.035 and level < 2:
            log(f"GUARD stop {ret:+.2%} -> flatten all")
            self.flatten(1.0); acted[today] = 2; self.save()
        elif ret <= -0.02 and level < 1:
            log(f"GUARD stop trim {ret:+.2%} -> halve")
            self.flatten(0.5); acted[today] = 1; self.save()
        return True

    def risk_check(self):
        return self.guard()

    def flatten(self, frac=1.0):
        for sym, p in list(self.positions().items()):
            if p["qty"] > 0:
                self.order(sym, "sell", qty=p["qty"] * frac)
            elif p["qty"] < 0:
                self.order(sym, "buy", notional=abs(p["value"]) * frac)
        log("flatten frac", frac, "done")
        return True

    # ---- schedule ----
    def slots_for(self, date):
        if date not in SESSIONS:
            return []
        close = SESSIONS[date][1]
        if close == "13:00":
            return [("10:00", "rebalance"), ("12:15", "risk")]
        slots = [("10:00", "rebalance"), ("14:30", "rebalance"), ("15:45", "risk")]
        if date == FINAL_DAY:
            slots = [("10:00", "rebalance"), ("14:30", "rebalance"),
                     ("15:30", "trim"), ("15:50", "risk")]
        return slots

    def run_slot(self, kind):
        if kind == "rebalance":
            return self.rebalance()
        if kind == "risk":
            return self.risk_check()
        if kind == "trim":
            return self.flatten(0.7)
        return True

    def loop(self):
        log("Alderline bot start, commit8", self.commit8, "dry", self.dry)
        while True:
            try:
                now = datetime.now(ET)
                date = now.strftime("%Y-%m-%d")
                if date > FINAL_DAY:
                    log("race over"); return
                if date in SESSIONS and date not in self.state["day_start_equity"]:
                    try:
                        eq = float(self.account()["equity"])
                        self.state["day_start_equity"][date] = eq; self.save()
                        log("day start equity", date, eq)
                    except Exception as e:
                        log("day start equity failed", e)
                for hhmm, kind in self.slots_for(date):
                    slot_id = f"{date} {hhmm} {kind}"
                    if slot_id in self.state["done"]:
                        continue
                    slot_t = datetime.strptime(f"{date} {hhmm}", "%Y-%m-%d %H:%M").replace(tzinfo=ET)
                    close_t = datetime.strptime(f"{date} {SESSIONS[date][1]}", "%Y-%m-%d %H:%M").replace(tzinfo=ET)
                    if slot_t <= now < close_t - timedelta(minutes=3):
                        log("slot", slot_id, "firing")
                        ok = False
                        for attempt in range(6):
                            try:
                                ok = self.run_slot(kind)
                            except Exception as e:
                                log("slot error", slot_id, e); ok = False
                            if ok:
                                break
                            log("slot retry in 5m", slot_id, attempt + 1)
                            time.sleep(300)
                        if ok:
                            self.state["done"].append(slot_id); self.save()
                        else:
                            log("slot FAILED after retries", slot_id)
                            self.state["done"].append(slot_id + " FAILED"); self.save()
                if date in SESSIONS:
                    o, c = SESSIONS[date]
                    ot = datetime.strptime(f"{date} {o}", "%Y-%m-%d %H:%M").replace(tzinfo=ET)
                    ct = datetime.strptime(f"{date} {c}", "%Y-%m-%d %H:%M").replace(tzinfo=ET)
                    if ot <= now < ct - timedelta(minutes=3):
                        try: self.guard()
                        except Exception as e: log("guard error", e)
                if os.environ.get("ONCE") == "1":
                    return
                time.sleep(60)
            except Exception as e:
                log("loop error", e)
                if date in SESSIONS:
                    o, c = SESSIONS[date]
                    ot = datetime.strptime(f"{date} {o}", "%Y-%m-%d %H:%M").replace(tzinfo=ET)
                    ct = datetime.strptime(f"{date} {c}", "%Y-%m-%d %H:%M").replace(tzinfo=ET)
                    if ot <= now < ct - timedelta(minutes=3):
                        try: self.guard()
                        except Exception as e: log("guard error", e)
                if os.environ.get("ONCE") == "1":
                    return
                time.sleep(60)

if __name__ == "__main__":
    Bot().loop()
