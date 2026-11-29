"""The user's thesis calls: append-only, hash-chained, separate from the frozen rules' paper log.

A call is recorded from the Daily thesis tab (long, short or flat; instrument; horizon in sessions; what would
invalidate it; why). Scores are computed from saved daily prices whenever the page or API reads the log; nothing
is written back. Entry is the next regular-session open after the call (a call made before 9:30 AM ET on a
session day enters that morning), and the exit is the close `horizon` sessions later, or, for a call recorded
with an exit level ("invalid if [ETF] closes below / above [price]", schema 2 since 2026-11-18), the next open
after the first daily close that breaks it, if that comes first. Each call is compared with
simply holding the same ETF over the same days ("always long"), so the scoreboard shows whether the calls added
anything beyond owning the market.

Never edit data/thesis/calls.jsonl by hand: a broken chain is reported and blocks new records.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import threading
from pathlib import Path

import pandas as pd

from .data import NY

LOG = Path("data/thesis/calls.jsonl")
INSTRUMENTS = ("SPY", "QQQ", "IWM", "UPRO", "SPXU", "TQQQ", "SQQQ")
DIRECTIONS = ("long", "short", "flat")
BASIS = ("signal", "regime", "event", "news", "levels", "other")  # what the call leaned on (optional tags)
MAX_HORIZON = 60
MAX_TEXT = {"invalidation": 600, "reason": 1500}
OPEN = pd.Timedelta(hours=9, minutes=30)
_LOCK = threading.Lock()
CONTRACT_VERSION = 1
ROUND_TRIP_COST_BPS = 2.0
MODEL_FILL = ("Daily open/close model prices, not verified fills. A close-dependent exit requires a separately "
              "validated order policy; no executable return is claimed.")


def _sessions(start, end) -> pd.DatetimeIndex:
    from validation import equity_sessions
    return equity_sessions(start, end)


def _next_entry(now: pd.Timestamp) -> pd.Timestamp:
    local = now.tz_convert(NY)
    day = local.normalize().tz_localize(None)
    start = day if local - local.normalize() < OPEN else day + pd.Timedelta(days=1)
    following = _sessions(start, start + pd.Timedelta(days=14))[0]
    return following.tz_localize(NY) + OPEN


def registered_policy(state: dict, symbol: str, rules: list[dict] | None = None) -> dict | None:
    """Canonical, immutable model contract for a single ETF plan; never a claim about actual execution.

    Mixed exit rules cannot describe one position. They require an explicit discretionary decision instead.
    The saved page is checked again by append(), including its deadline, before a contract is recorded.
    """
    from . import eligibility, opportunity
    from .paper_book import MAX_SESSIONS
    latest = state.get("latest_close")
    source = state.get("evidence_source") or {}
    evidence = source.get("sha256") or ""
    if (not latest or symbol not in eligibility.SYMBOLS or source.get("status") != "ok"
            or not re.fullmatch(r"[0-9a-f]{64}", evidence)
            or (state.get("evidence_check") or {}).get("usable") is not True
            or (state.get("stance") or {}).get("direction") != "long"):
        return None
    if (source.get("costs_round_trip_bps") or {}).get("etf") != ROUND_TRIP_COST_BPS:
        return None  # this scoring version must not silently borrow a different cost model
    available = {(s.get("signal"), e.get("exit")) for s in state.get("signals") or []
                 if s.get("symbol") == symbol and s.get("fired")
                 for e in eligibility.open_leads(s)}
    selected = {(r.get("signal"), r.get("exit")) for r in rules} if rules is not None else available
    exits = {e for _, e in selected}
    if not selected or not selected.issubset(available) or len(exits) != 1:
        return None
    exit_name = next(iter(exits))
    if exit_name not in MAX_SESSIONS:
        return None
    try:
        day = pd.Timestamp(latest)
        if day.tzinfo or day != day.normalize() or len(_sessions(day, day)) != 1:
            return None
        entry = _sessions(day + pd.Timedelta(days=1), day + pd.Timedelta(days=14))[0].tz_localize(NY) + OPEN
    except (TypeError, ValueError, IndexError):
        return None
    body = {"version": CONTRACT_VERSION, "kind": "registered_rule", "instrument": symbol,
            "signal_day": f"{day:%Y-%m-%d}", "entry_policy": "next_open",
            "expected_entry_et": entry.isoformat(), "exit": exit_name, "max_sessions": MAX_SESSIONS[exit_name],
            "round_trip_cost_bps": ROUND_TRIP_COST_BPS, "evidence_sha256": evidence,
            "rules": sorted(r for r, _ in selected),
            "opportunity_ids": sorted(opportunity.oid(latest, symbol, r, "next_open", evidence) for r, _ in selected),
            "fill_assumption": MODEL_FILL}
    return {**body, "plan_id": _digest(body)}


def _saved_plan(root: Path, call: dict, now: pd.Timestamp) -> dict:
    """Reject stale, altered or forged page contracts before any append-only record is written."""
    proposed = call.get("execution_policy")
    if not isinstance(proposed, dict):
        raise ValueError("A registered-rule call requires the current page's execution policy. Refresh Review.")
    try:
        state = json.loads((Path(root) / "output" / "thesis_state.json").read_text(encoding="utf-8"))
        selected = [{"signal": r, "exit": proposed.get("exit")} for r in proposed.get("rules") or []]
        canonical = registered_policy(state, call["instrument"], selected)
    except (OSError, ValueError, TypeError, AttributeError):
        canonical = None
    if canonical is None or proposed != canonical:
        raise ValueError("The plan or its evidence changed or is unavailable. Refresh Review before recording it.")
    from .signals import load_export
    _, current_source = load_export(as_of=now)
    if current_source.get("sha256") != canonical["evidence_sha256"] or current_source.get("status") != "ok":
        raise ValueError("The evidence export has changed. Rebuild Review before recording this plan.")
    deadline = pd.Timestamp(canonical["expected_entry_et"])
    if now >= deadline:
        raise ValueError("This plan's next-open entry has passed. Record a discretionary view; do not backfill a plan.")
    if _next_entry(now) != deadline:
        raise ValueError("The plan's entry is not the next available session. Refresh Review.")
    if (call["direction"] != "long" or call["horizon_sessions"] != canonical["max_sessions"]
            or call.get("exit_level") is not None
            or (call.get("context") or {}).get("latest_close") != canonical["signal_day"]):
        raise ValueError("A changed direction, horizon, level or entry is a discretionary view, not the registered plan.")
    return canonical


def _digest(body: dict) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def read(root: Path, log: Path = LOG) -> list[dict]:
    path = Path(root) / log
    if not path.exists():
        return []
    rows, previous = [], ""
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        body = {k: v for k, v in row.items() if k != "hash"}
        if row.get("previous_hash") != previous or row.get("hash") != _digest(body):
            raise ValueError(f"{path.name} hash chain is broken at line {number}; do not edit the file by hand")
        previous = row["hash"]
        rows.append(row)
    return rows


def verify(root: Path, log: Path = LOG) -> dict:
    try:
        return {"ok": True, "calls": len(read(root, log))}
    except (ValueError, OSError) as exc:
        return {"ok": False, "reason": str(exc)}


def validate(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("A JSON object is required.")
    instrument = str(payload.get("instrument", "")).upper()
    direction = str(payload.get("direction", "")).lower()
    if instrument not in INSTRUMENTS:
        raise ValueError(f"Instrument must be one of {', '.join(INSTRUMENTS)}.")
    if direction not in DIRECTIONS:
        raise ValueError("Direction must be long, short or flat.")
    try:
        horizon = int(payload.get("horizon_sessions"))
    except (TypeError, ValueError):
        raise ValueError("Horizon must be a whole number of sessions.") from None
    if not 1 <= horizon <= MAX_HORIZON:
        raise ValueError(f"Horizon must be 1 to {MAX_HORIZON} sessions.")
    texts = {}
    for key, limit in MAX_TEXT.items():
        value = str(payload.get(key) or "").strip()
        if len(value) > limit:
            raise ValueError(f"{key.capitalize()} is limited to {limit} characters.")
        texts[key] = value
    contract = payload.get("scoring_contract", "discretionary")
    if contract not in ("registered_rule", "discretionary"):
        raise ValueError("Choose a registered rule or a discretionary call.")
    if direction != "flat" and not texts["invalidation"] and contract != "registered_rule":
        raise ValueError("Say what would invalidate a long or short call.")
    context = payload.get("context") if isinstance(payload.get("context"), dict) else {}
    keep = {k: context[k] for k in ("suggestion", "page_as_of", "latest_close") if k in context}
    raw = payload.get("basis") or []
    raw = raw if isinstance(raw, list) else [raw]
    basis = [b for b in BASIS if b in {str(x).lower() for x in raw}]
    if len(basis) != len({str(x).lower() for x in raw}):
        raise ValueError("Basis must be chosen from " + ", ".join(BASIS) + ".")
    return {"instrument": instrument, "direction": direction, "horizon_sessions": horizon, **texts, "context": keep,
            "basis": basis, "exit_level": exit_level(payload, instrument, direction),
            "scoring_contract": contract, "execution_policy": payload.get("execution_policy") if contract == "registered_rule" else None}


def exit_level(payload: dict, instrument: str, direction: str) -> dict | None:
    """Optional "invalid if [ETF] closes below / above [price]" (user, 2026-11-18). Recorded with the call, before
    entry; calls.jsonl is append-only, so it can never be added or changed afterwards."""
    given = payload.get("exit_level") if isinstance(payload.get("exit_level"), dict) else {}
    price = payload.get("exit_price", given.get("price"))
    if price in (None, ""):
        return None
    if direction == "flat":
        raise ValueError("A flat call has no exit level.")
    try:
        price = float(price)
    except (TypeError, ValueError):
        raise ValueError("The exit level must be a price.") from None
    if not 0 < price < 1e6:
        raise ValueError("The exit level must be a positive price.")
    side = str(payload.get("exit_side") or given.get("side") or ("below" if direction == "long" else "above")).lower()
    if side not in ("below", "above"):
        raise ValueError("The exit level is a close below or above a price.")
    level_instrument = str(payload.get("exit_instrument") or given.get("instrument") or instrument).upper()
    if level_instrument not in INSTRUMENTS:
        raise ValueError(f"The exit level's ETF must be one of {', '.join(INSTRUMENTS)}.")
    return {"instrument": level_instrument, "side": side, "price": price}


def append(root: Path, payload: dict, now: pd.Timestamp | None = None) -> dict:
    call = validate(payload)
    now = (now or pd.Timestamp.now(tz="UTC")).tz_convert("UTC")
    path = Path(root) / LOG
    policy = _saved_plan(root, call, now) if call["scoring_contract"] == "registered_rule" else None
    from . import opportunity, stance_log
    try:  # review B6: which of the page's opportunities this call takes, vetoes or overrides
        link = opportunity.link_call(read(root, stance_log.LOG), call)
    except ValueError:  # a broken stance log never blocks a call
        link = {"opportunity_ids": [], "relation": "unlinked"}
    if policy:
        link = {"opportunity_ids": policy["opportunity_ids"], "relation": "take"}
    elif link["relation"] == "take":
        link["relation"] = "override"
    latest = (call.get("context") or {}).get("latest_close")
    if not policy and latest:
        from refresh_guard import entry_time
        if now >= entry_time(pd.Timestamp(latest)):
            link = {"opportunity_ids": [], "relation": "own view"}
    with _LOCK:
        rows = read(root)
        if policy and any(all(r["execution_policy"].get(k) == policy[k] for k in ("instrument", "signal_day", "entry_policy"))
                          for r in rows if isinstance(r.get("execution_policy"), dict)):
            raise ValueError("This plan has already been recorded. Add a journal note instead of a duplicate trade.")
        # schema 2 (2026-11-18): every new call carries "exit_level" (null when none was given) and its
        # opportunity link; schema 1 calls stay as written.
        body = {"schema": 3, "id": len(rows) + 1, "recorded_utc": now.isoformat(timespec="seconds"),
                "recorded_et": now.tz_convert(NY).isoformat(timespec="seconds"), **call, **link,
                "previous_hash": rows[-1]["hash"] if rows else ""}
        row = {**body, "hash": _digest(body)}
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")
    return row


def entry_position(index: pd.DatetimeIndex, recorded_et: pd.Timestamp) -> int | None:
    day = recorded_et.normalize().tz_localize(None)
    before_open = recorded_et - recorded_et.normalize() < OPEN
    for position, session in enumerate(index):
        if session > day or (session == day and before_open):
            return position
    return None


LEVEL_EXIT = ("A call with an exit level ends at the next session's open after the first daily close that breaks "
              "the level (from the entry day on), or at the horizon's close, whichever comes first.")


def _level_break(level: dict, frame: pd.DataFrame, level_frame: pd.DataFrame | None, start: int, end: int) -> int | None:
    """Position (in the call's ETF) of the first close from entry to the horizon's end that breaks the level."""
    if level_frame is None or level_frame.empty:
        return None
    closes = level_frame["close"]
    for position in range(start, min(end, len(frame) - 1) + 1):
        day = frame.index[position]
        if day not in closes.index:
            continue
        close = float(closes.loc[day])
        if (close < level["price"]) if level["side"] == "below" else (close > level["price"]):
            return position
    return None


def score(call: dict, frame: pd.DataFrame | None, frames: dict | None = None) -> dict:
    """The call's result under its own exit (its level or its horizon), plus the fixed-horizon result beside it."""
    level = call.get("exit_level")
    out = {"id": call["id"], "recorded_et": call["recorded_et"], "instrument": call["instrument"],
           "direction": call["direction"], "horizon_sessions": call["horizon_sessions"],
           "invalidation": call.get("invalidation"), "reason": call.get("reason"),
           "basis": call.get("basis") or [], "exit_level": level, "relation": call.get("relation"),
           "opportunity_ids": call.get("opportunity_ids") or [],
           "suggestion": (call.get("context") or {}).get("suggestion")}
    if call.get("schema", 1) >= 3 and call.get("scoring_contract") == "registered_rule":
        return _score_registered(call, frame, out)
    out.update(return_basis="gross_discretionary" if call.get("schema", 1) >= 3 else "gross_legacy",
               scoring_label="Discretionary: level or horizon, before costs" if call.get("schema", 1) >= 3
               else "Legacy: level or horizon, before costs")
    if frame is None or frame.empty:
        return {**out, "status": "no_data"}
    recorded = pd.Timestamp(call["recorded_et"]).tz_convert(NY)
    start = entry_position(frame.index, recorded)
    if start is None:
        return {**out, "status": "pending", "detail": "Waiting for the entry session's prices."}
    end = start + call["horizon_sessions"] - 1
    entry = float(frame["open"].iloc[start])
    done = end < len(frame)
    last = end if done else len(frame) - 1
    move = float(frame["close"].iloc[last]) / entry - 1
    sign = {"long": 1, "short": -1, "flat": 0}[call["direction"]]
    result = {**out, "status": "scored" if done else "open", "entry_date": f"{frame.index[start]:%Y-%m-%d}",
              "entry_open": entry, "through_date": f"{frame.index[last]:%Y-%m-%d}",
              "exit_due": None if done else f"{call['horizon_sessions'] - (last - start + 1)} more sessions",
              "instrument_return": move, "call_return": sign * move, "always_long_return": move,
              "versus_always_long": sign * move - move, "ended_by": "horizon" if done else None,
              "fixed_horizon_return": sign * move if done else None}
    if level:
        level_frame = frame if level["instrument"] == call["instrument"] else (frames or {}).get(level["instrument"])
        broke = _level_break(level, frame, level_frame, start, end)
        if broke is not None and broke < end:  # broken on the horizon's last close: the horizon exit comes first
            result["level_broken_on"] = f"{frame.index[broke]:%Y-%m-%d}"
            if broke + 1 < len(frame):
                exit_price = float(frame["open"].iloc[broke + 1])
                moved = exit_price / entry - 1
                result.update(status="scored", ended_by="exit level", exit_due=None,
                              through_date=f"{frame.index[broke + 1]:%Y-%m-%d}", exit_open=exit_price,
                              instrument_return=moved, call_return=sign * moved, always_long_return=moved,
                              versus_always_long=sign * moved - moved)
            else:
                result.update(status="open", exit_due="exits at the next open (exit level broken)")
    return result


def _score_registered(call, frame, out):
    from .paper_book import simulate
    policy = call["execution_policy"]
    out.update(return_basis="net_registered_model", scoring_label="Registered rule model, after 2 bp costs",
               execution_policy=policy, detail=policy["fill_assumption"])
    if frame is None or frame.empty:
        return {**out, "status": "no_data"}
    expected = pd.Timestamp(policy["expected_entry_et"]).tz_localize(None).normalize()
    if expected not in frame.index:
        return {**out, "status": "pending" if frame.index[-1] < expected else "no_data",
                "detail": "Waiting for the exact entry session; a later open cannot substitute."}
    day = pd.Timestamp(policy["signal_day"])
    trade = simulate(frame, policy["signal_day"], policy["exit"], "next_open")
    through = trade.get("exit_date") or trade.get("through") or frame.index[-1]
    window = _sessions(day - pd.Timedelta(days=14), through)
    # Require four closes before the entry and every session through the observed horizon.
    prior = window[window <= day][-4:]
    needed = prior.append(window[window > day][:policy["max_sessions"]])
    if len(prior) < 4 or not needed.isin(frame.index).all():
        return {**out, "status": "no_data", "detail": "Daily history has missing sessions; rule scoring is unavailable."}
    gross = trade.get("gross")
    cost = policy["round_trip_cost_bps"] / 1e4
    net = (1 + gross) * (1 - cost) - 1 if gross is not None else None
    status = "scored" if trade["status"] == "closed" else trade["status"]
    return {**out, "status": status, "entry_date": trade.get("entry_date"), "entry_open": trade.get("entry_price"),
            "through_date": trade.get("exit_date") or trade.get("through"), "instrument_return": gross,
            "call_return": net, "always_long_return": net, "versus_always_long": 0.0 if net is not None else None,
            "fixed_horizon_return": None, "ended_by": trade.get("exit_reason"),
            "exit_due": None if status == "scored" else f"{trade.get('sessions_left', '?')} sessions or the registered exit"}


def scoreboard(scored: list[dict]) -> dict:
    bases = {s.get("return_basis", "gross_legacy") for s in scored}
    if len(bases) > 1:
        return {"calls": len(scored), "scored": sum(s.get("status") == "scored" for s in scored),
                "open": sum(s.get("status") == "open" for s in scored),
                "pending": sum(s.get("status") == "pending" for s in scored),
                "groups": {b: scoreboard([s for s in scored if s.get("return_basis", "gross_legacy") == b]) for b in sorted(bases)},
                "note": "Different execution and cost conventions are shown separately; their returns are not pooled."}
    final = [s for s in scored if s.get("status") == "scored"]
    directional = [s for s in final if s["direction"] != "flat"]
    mean = lambda xs: sum(xs) / len(xs) if xs else None  # noqa: E731
    result = {"calls": len(scored), "scored": len(final), "open": sum(s.get("status") == "open" for s in scored),
            "pending": sum(s.get("status") == "pending" for s in scored),
            "directional_scored": len(directional),
            "hit_rate": mean([1.0 if s["call_return"] > 0 else 0.0 for s in directional]),
            "mean_call_return": mean([s["call_return"] for s in final]),
            "mean_always_long": mean([s["always_long_return"] for s in final]),
            # Review B7 (2026-11-18, user: "yes, add the exit level to calls"): a call ends at its exit level or its
            # horizon; the fixed-horizon result stays beside it so calls compare with the stance log.
            "mean_fixed_horizon_return": mean([s["fixed_horizon_return"] for s in scored
                                               if s.get("fixed_horizon_return") is not None]),
            "fixed_horizon_scored": sum(s.get("fixed_horizon_return") is not None for s in scored),
            "ended_by_level": sum(s.get("ended_by") == "exit level" for s in final),
            "scoring": "exit_level_or_horizon",
            "note": LEVEL_EXIT + " Calls without one are held to the horizon. The free-text invalidation is shown "
                    "but not applied. The fixed-horizon result (held to the horizon whatever happens) is kept "
                    "beside it, so calls stay comparable with the stance log. Returns are per call, unlevered, "
                    "before costs. A handful of calls says little; the sample size is shown so it can't look more "
                    "certain than it is."}
    if bases == {"net_registered_model"}:
        result["note"] = "Registered model plans scored to their frozen dynamic exit after 2 bp costs. " + MODEL_FILL
    return result


def summary(root: Path, etfs: dict) -> dict:
    check = verify(root)
    if not check["ok"]:
        return {"status": "broken", "reason": check["reason"], "calls": [], "scoreboard": scoreboard([])}
    scored = [score(c, etfs.get(c["instrument"]), etfs) for c in read(root)]
    final = [s for s in scored if s.get("status") == "scored"]
    by_basis = []
    for tag, basis in [(t, b) for t in BASIS for b in sorted({s.get("return_basis", "gross_legacy") for s in final})]:
        mine = [s for s in final if tag in (s.get("basis") or []) and s.get("return_basis", "gross_legacy") == basis]
        if mine:
            by_basis.append({"basis": tag, "return_basis": basis, "scored": len(mine),
                             "mean_call_return": sum(s["call_return"] for s in mine) / len(mine),
                             "mean_versus_always_long": sum(s["versus_always_long"] for s in mine) / len(mine)})
    return {"status": "ok", "calls": list(reversed(scored)), "scoreboard": scoreboard(scored),
            "instruments": list(INSTRUMENTS), "max_horizon": MAX_HORIZON, "basis_options": list(BASIS),
            "by_basis": by_basis}
