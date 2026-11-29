"""Today's state of the backtester's registered oversold rules, with that app's evidence (ETF pricing only).

The rules are recomputed here from the saved daily data, so this app never needs the backtester to run. The
backtester's export lists every date each rule fired; the dates are compared over the common history so a
definition drift between the two apps shows up as a mismatch instead of silently wrong evidence. If the export
is missing, the evidence says "unavailable".
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

# Sibling folder: <workspace>/trading-backtester (works wherever both apps sit side by side)
DEFAULT_EXPORT = Path(__file__).resolve().parents[2] / "trading-backtester" / "exports" / "trade_simulation.json"
SYMBOLS = ("SPY", "QQQ", "IWM")
EVIDENCE_SYMBOLS = ("SPY", "QQQ")  # the backtester simulated these two (long histories)
EXIT_LABELS = {"hold_5": "Hold 5 sessions", "close_above_sma5": "First close above the 5-day average (max 10)"}
MODE_LABELS = {"etf_close": "Buy at the signal close", "etf_next_open": "Buy at the next open"}


def rsi(close: pd.Series, n: int) -> pd.Series:
    """Wilder RSI, identical to the backtester's definition (blank until its full lookback)."""
    change = close.diff()
    gain = change.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    loss = (-change.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    out = 100 - 100 / (1 + gain / loss)
    return out.where(loss != 0, 100.0).where(gain.notna())


def lower_band(close: pd.Series, n: int = 20, width: float = 2.0) -> pd.Series:
    mid = close.rolling(n, min_periods=n).mean()
    return mid - close.rolling(n, min_periods=n).std(ddof=0) * width


RULES = {
    "rsi2_below_10": ("RSI(2) below 10", lambda c: rsi(c, 2) < 10, lambda c: rsi(c, 2)),
    "rsi14_below_30": ("RSI(14) below 30", lambda c: rsi(c, 14) < 30, lambda c: rsi(c, 14)),
    "bollinger_lower_close": ("Close below the lower Bollinger band (20, 2)", lambda c: c < lower_band(c),
                              lambda c: lower_band(c)),
}


def export_path() -> Path:
    return Path(os.environ.get("THESIS_BACKTESTER_EXPORT") or DEFAULT_EXPORT)


def validate_export(payload: dict) -> None:
    """Raise ValueError unless the export has every field this app reads (a damaged file must not crash a build)."""
    strategies, days = payload.get("strategies"), payload.get("signal_days")
    if not isinstance(strategies, list) or not strategies:
        raise ValueError("it has no strategies")
    if not isinstance(days, dict) or not days:
        raise ValueError("it has no signal days")
    for row in strategies:
        if not isinstance(row, dict) or any(not isinstance(row.get(k), str) for k in ("symbol", "signal", "exit", "mode", "verdict")):
            raise ValueError("a strategy row is missing its symbol, signal, exit, mode or verdict")
        for period in ("development", "holdout"):
            result = row.get(period)
            if result is None and period == "holdout":
                continue
            if (not isinstance(result, dict) or "trades" not in result or not isinstance(result.get("strategy"), dict)
                    or not isinstance(result.get("matched"), dict)):
                raise ValueError(f"a strategy row has an incomplete {period} result")
    for key, entry in days.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("dates"), list) or not entry.get("last_date"):
            raise ValueError(f"signal days for {key} are incomplete")
        pd.Timestamp(entry["last_date"])


def load_export(path: Path | None = None, as_of=None) -> tuple[dict | None, dict]:
    path = Path(path or export_path())
    if not path.exists():
        return None, {"status": "unavailable", "path": str(path),
                      "reason": "The backtester's trade-simulation export was not found. Run 'Run trade simulation' "
                                "in the Trading Backtester app."}
    raw = path.read_bytes()
    try:
        payload = json.loads(raw)
        if payload.get("kind") != "trade_simulation" or payload.get("schema") != 1:
            raise ValueError("unexpected export format")
        validate_export(payload)
        from .evidence_contract import availability_reason
        why = availability_reason(payload.get("generated_at"), as_of)
        if why:
            raise ValueError(why)
    except (ValueError, AttributeError, TypeError, KeyError) as exc:
        return None, {"status": "invalid", "path": str(path), "reason": f"Export unreadable: {exc}"}
    from .evidence_contract import strategy_versions
    return payload, {"status": "ok", "path": str(path), "sha256": hashlib.sha256(raw).hexdigest(),
                     "strategy_versions": strategy_versions(payload), "periods": payload.get("periods"),
                     "costs_round_trip_bps": payload.get("costs_round_trip_bps"),
                     "generated_at": payload.get("generated_at"), "code": payload.get("code"),
                     "data_fingerprint": payload.get("data_fingerprint"), "report": payload.get("report"),
                     # Lead v2 exports (2026-11-14) say which verdict they use; older ones are v1. v3 (2026-11-18)
                     # fixes the development window's end; later trades are the backtester's forward record.
                     "verdict_version": payload.get("verdict_version") or "v1",
                     "verdict_definition": payload.get("verdict_definition"),
                     "development_end": payload.get("development_end"),
                     "data_through": payload.get("data_through"), "trade_list": payload.get("trade_list")}


def trigger_close(close: pd.Series, rule, tolerance: float = 1e-4) -> float | None:
    """Highest next close that would make the rule fire, found with the rule itself (bisection)."""
    last = float(close.iloc[-1])
    next_day = close.index[-1] + pd.Timedelta(days=1)

    def fires(price: float) -> bool:
        return bool(rule(pd.concat([close, pd.Series([price], index=[next_day])])).iloc[-1])

    low, high = last * 0.5, last * 1.5
    if not fires(low):
        return None
    if fires(high):
        return high
    while high - low > last * tolerance:
        mid = (low + high) / 2
        low, high = (mid, high) if fires(mid) else (low, mid)
    return low


TIE = 1e-5  # relative change to a day's close within which a rule's verdict counts as a rounding tie


def on_threshold(close: pd.Series, rule, day: str, tie: float = TIE) -> bool:
    """True if the rule's verdict on `day` flips when that day's close moves by `tie` either way.

    Each Yahoo re-download moves adjusted prices by about a part per million, so a rule sitting exactly at its
    threshold can fire in one copy of the data and not in another (backtester review, 2026-11-18: the QQQ
    2013-12-12 and SPY 1993-07-22 signals)."""
    upto = close.loc[:pd.Timestamp(day)]
    if not len(upto) or f"{upto.index[-1]:%Y-%m-%d}" != day:
        return False  # a date this data doesn't have is a real difference
    verdicts = set()
    for factor in (1 - tie, 1 + tie):
        moved = upto.copy()
        moved.iloc[-1] *= factor
        verdicts.add(bool(rule(moved).fillna(False).iloc[-1]))
    return len(verdicts) == 2


def crosscheck(local: pd.Series, exported: dict | None, close: pd.Series | None = None, rule=None) -> dict:
    """Do this app's fired dates match the backtester's? A date that differs only because the rule sits on its
    threshold (a rounding tie, see on_threshold) is tolerated and listed, not a mismatch."""
    if not exported:
        return {"status": "unavailable"}
    end = pd.Timestamp(exported["last_date"])
    mine = {f"{d:%Y-%m-%d}" for d in local.index[local.fillna(False).to_numpy(bool)] if d <= end}
    theirs = set(exported.get("dates", []))
    differ = sorted(mine ^ theirs)
    ties = [d for d in differ if close is not None and rule is not None and on_threshold(close, rule, d)]
    real = [d for d in differ if d not in ties]
    return {"status": "match" if not real else "mismatch", "checked_through": exported["last_date"],
            "dates_checked": len(mine | theirs), "differences": real[:10], "ties": ties[:10]}


def _evidence(payload: dict | None, symbol: str, signal: str) -> list[dict]:
    if not payload:
        return []
    rows = [s for s in payload.get("strategies", []) if s["symbol"] == symbol and s["signal"] == signal]
    for row in rows:
        row["exit_label"], row["mode_label"] = EXIT_LABELS.get(row["exit"], row["exit"]), MODE_LABELS.get(row["mode"], row["mode"])
    return rows


def build(etfs: dict, payload: dict | None = None) -> dict:
    out = []
    for symbol in SYMBOLS:
        frame = etfs.get(symbol)
        if frame is None or len(frame) < 60:
            continue
        close = frame["close"]
        for name, (label, rule, value) in RULES.items():
            fired = rule(close)
            dates = close.index[fired.fillna(False).to_numpy(bool)]
            exported = (payload or {}).get("signal_days", {}).get(f"{symbol}:{name}")
            level = value(close).iloc[-1]
            out.append({"symbol": symbol, "signal": name, "label": label, "date": f"{close.index[-1]:%Y-%m-%d}",
                        "fired": bool(fired.iloc[-1]), "value": float(level) if np.isfinite(level) else None,
                        "close": float(close.iloc[-1]),
                        "last_fired": f"{dates[-1]:%Y-%m-%d}" if len(dates) else None,
                        # firing dates within the last 15 sessions: a rule trade from one of them can still be open
                        "recent_fired": [f"{d:%Y-%m-%d}" for d in dates if d >= close.index[max(0, len(close) - 15)]],
                        "times_fired_1y": int((dates > close.index[-1] - pd.DateOffset(years=1)).sum()),
                        "trigger_close": trigger_close(close, rule),
                        "sma5": float(close.iloc[-5:].mean()),
                        # The 5-day-average exit fires on the first close x above the average that includes x:
                        # x > (sum of the last 4 closes + x) / 5, i.e. x > the mean of the last 4 closes (review v2).
                        "exit_close": float(close.iloc[-4:].mean()),
                        "evidence": _evidence(payload, symbol, name) if symbol in EVIDENCE_SYMBOLS else [],
                        "evidence_note": None if symbol in EVIDENCE_SYMBOLS else
                        "Not simulated: the backtester's trade simulation covers SPY and QQQ. IWM's daily history goes back "
                        "to 2000 since 2026-11-18, for a pre-2010 check once it is simulated.",
                        "crosscheck": crosscheck(fired, exported, close, rule) if symbol in EVIDENCE_SYMBOLS else {"status": "not_applicable"}})
    return {"signals": out}
