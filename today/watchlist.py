"""Read-only intraday attention list. Observed unusualness is not expected profit."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from intraday.calendar import session
from intraday.features import complete_grid, snapshot
from intraday.store import load_bars
from intraday_collect import utc
from terminal_config import active_symbols

SYMBOLS = ("SPY", "QQQ", "IWM")
MIN_COMPARISONS = 20


def key_levels(snap, regular, prior, vwap, out, volumes):
    """Reference levels and volume for one row, from the same snapshot the row's other fields use.

    Levels are descriptive reference prices, not triggers. A level that isn't known yet (an opening range still
    forming, an incomplete prior session, no extended-hours bars) is None with its state, never estimated.
    """
    levels = snap.get("levels") or {}
    premarket = levels.get("premarket_observed") or {}
    orb = snap.get("orb") or {}
    median_volume = float(np.median(volumes)) if volumes else None
    return {
        "prior_session": prior.get("session"),
        "prior_complete": bool(prior.get("complete")),
        "prior_high": prior.get("high"), "prior_low": prior.get("low"), "prior_close": prior.get("close"),
        "premarket_high": premarket.get("high"), "premarket_low": premarket.get("low"),
        "premarket_bars": premarket.get("bars", 0), "premarket_coverage_verified": False,
        "premarket_label": premarket.get("label") or "No pre-market bars observed for this session.",
        "gap": out.get("gap"),
        "vwap": vwap, "vs_vwap": out.get("vs_vwap"),
        "opening_range_minutes": 15, "opening_range_complete": bool(orb.get("complete")),
        "opening_range_high": orb.get("high"), "opening_range_low": orb.get("low"),
        "session_volume": int(sum(r["volume"] for r in regular)),
        "last_bar_volume": int(regular[-1]["volume"]),
        "same_time_median_volume": median_volume,
        "relative_volume": out.get("relative_volume"),
        "note": "Reference levels, not entries. Free Yahoo bars are indicative; pre-market coverage is unverified; "
                "VWAP uses bar typical price; relative volume needs 20 complete same-time sessions.",
    }


def describe(symbol, records, as_of):
    """Compare the displayed move/volume with complete prior sessions at the same clock time."""
    now = utc(as_of)
    snap = snapshot(records, now.isoformat())
    bounds = snap.get("session") or {}
    today = session(now.tz_convert("America/New_York").strftime("%Y-%m-%d"))
    regular = [r for r in snap.get("bars", []) if bounds.get("open") and
               utc(bounds["open"]) <= utc(r["timestamp"]) and
               utc(r["timestamp"]) + pd.Timedelta(seconds=r["interval_seconds"]) <= utc(bounds["close"])]
    out = {"symbol": symbol, "status": "unavailable", "session": bounds.get("date"),
           "actionable": False, "interesting": False, "reasons": [], "comparisons": 0,
           "sample_required": MIN_COMPARISONS, "limitations": snap.get("quality", {}).get("reasons", [])}
    if not regular:
        out["reasons"] = ["No completed regular-session bars are available."]
        return out
    last = regular[-1]
    end = utc(last["timestamp"]) + pd.Timedelta(seconds=last["interval_seconds"])
    lag = (now - end).total_seconds()
    market_open = bool(today.get("is_session") and utc(today["open"]) <= now < utc(today["close"]))
    current = bounds.get("date") == today.get("date")
    quality = snap.get("quality") or {}
    fresh = market_open and current and 0 <= lag <= 120 and quality.get("coverage", {}).get("complete")
    live = fresh and quality.get("forward_eligible") is True
    out.update(status="live observation" if live else "indicative observation" if fresh else
               "stale" if market_open else "market closed", price=last["close"], bar_end=end.isoformat(),
               age_seconds=lag, availability_bases=quality.get("availability_bases", []),
               from_open=last["close"] / regular[0]["open"] - 1)
    elapsed = end - utc(bounds["open"])
    by_day = {}
    for r in records:
        if utc(r["available_at"]) > now:
            continue
        day = utc(r["timestamp"]).tz_convert("America/New_York").strftime("%Y-%m-%d")
        if day < bounds["date"]:
            by_day.setdefault(day, []).append(r)
    moves, volumes = [], []
    for day in sorted(by_day)[-60:]:
        b = session(day)
        if not b.get("is_session"):
            continue
        start, stop = utc(b["open"]), utc(b["open"]) + elapsed
        if stop > utc(b["close"]):
            continue
        rows = sorted((r for r in by_day[day] if r["interval_seconds"] == 60 and start <= utc(r["timestamp"]) < stop),
                      key=lambda r: r["timestamp"])
        if not rows or not complete_grid(rows, start, stop)["complete"]:
            continue
        moves.append(rows[-1]["close"] / rows[0]["open"] - 1)
        volumes.append(sum(r["volume"] for r in rows))
    moves, volumes = moves[-20:], volumes[-20:]
    n = len(moves)
    out["comparisons"] = n
    if n >= MIN_COMPARISONS and quality.get("coverage", {}).get("complete"):
        absolute = abs(out["from_open"])
        out["move_percentile"] = sum(abs(m) <= absolute for m in moves) / n
        median_volume = float(np.median(volumes))
        out["relative_volume"] = sum(r["volume"] for r in regular) / median_volume if median_volume > 0 else None
        if out["move_percentile"] >= 0.9:
            out["reasons"].append("Move from the open is in the largest 10% of the last 20 comparable sessions.")
        if out.get("relative_volume") is not None and out["relative_volume"] >= 1.5:
            out["reasons"].append("Volume is at least 1.5 times the median at this time of day.")
    else:
        out["limitations"].append(f"Same-time history: {n}/{MIN_COMPARISONS} complete comparison sessions; unusualness unavailable.")
    points = snap.get("vwap") or []
    vwap = points[-1].get("value") if points else None
    out["vs_vwap"] = last["close"] / vwap - 1 if vwap else None
    levels = snap.get("levels") or {}
    prior = levels.get("prior_session") or {}
    out["gap"] = regular[0]["open"] / prior["close"] - 1 if prior.get("close") else None
    out["levels"] = key_levels(snap, regular, prior, vwap, out, volumes if "relative_volume" in out else None)
    if prior.get("high") and last["close"] > prior["high"]:
        out["reasons"].append("Price is above the previous complete session's high.")
    if prior.get("low") and last["close"] < prior["low"]:
        out["reasons"].append("Price is below the previous complete session's low.")
    signal = snap.get("signal") or {}
    if live and signal.get("state") == "candidate":
        out["reasons"].append(signal["reason"])
    out["interesting"] = bool(live and out["reasons"])
    if not out["reasons"]:
        out["reasons"] = ["No attention condition is present." if live else "Historical context only; wait for fresh session observations."]
    return out


def build(root, as_of=None):
    root, now = Path(root), utc(as_of)
    rows = []
    active = active_symbols(root)
    for symbol in SYMBOLS:
        if symbol not in active:
            continue
        try:
            rows.append(describe(symbol, load_bars(root, symbol, as_of=now.isoformat()), now))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            rows.append({"symbol": symbol, "status": "unavailable", "actionable": False,
                         "interesting": False, "comparisons": 0, "reasons": [str(exc)]})
    rows.sort(key=lambda r: (not r["interesting"], SYMBOLS.index(r["symbol"])))
    return {"as_of": now.isoformat(), "rows": rows,
            "note": "Attention conditions are descriptive, not validated trade signals. Ranked by fresh observations needing review, "
                    "not predicted returns. Same-time comparisons use up to 20 complete prior sessions. "
                    "One row per underlying: leveraged and inverse ETFs are expressions of the same exposure. "
                    "Open a row to inspect its chart, evidence, entry, invalidation and data-quality gates."}
