"""Small, read-only checks for independently published backtester files.

Optional detail must not borrow credibility from a different simulation. An old file
can still be inspected in the backtester, but is not merged into the current thesis.
"""
from __future__ import annotations

import pandas as pd


def availability_reason(generated_at, as_of) -> str | None:
    """Unknown or future publication cannot be used in a point-in-time view."""
    if as_of is None:
        return None
    try:
        made, cutoff = pd.Timestamp(generated_at), pd.Timestamp(as_of)
        if pd.isna(made) or made.tzinfo is None or cutoff.tzinfo is None:
            raise ValueError("missing timezone")
    except (ValueError, TypeError):
        return "The evidence publication time is missing or invalid."
    if made > cutoff:
        return "Not available at this replay time: the evidence was published later."
    return None


def strategy_versions(payload: dict) -> list[dict]:
    return [{k: row.get(k) for k in ("symbol", "signal", "signal_version", "exit", "exit_version", "mode", "verdict")}
            for row in payload.get("strategies") or []]


def cards_reason(payload: dict, source: dict | None) -> str | None:
    source = source or {}
    if source.get("status") != "ok":
        return "Cards require an available, valid trade-simulation export."
    origin = (payload.get("generated_from") or {}).get("trade_simulation") or {}
    for field in ("generated_at", "data_fingerprint", "code"):
        if not origin.get(field) or not source.get(field) or origin[field] != source[field]:
            return f"Cards do not match the trade simulation's {field}."
    if origin.get("sha256") and origin["sha256"] != source.get("sha256"):
        return "Cards do not match the trade simulation's SHA-256."
    for field in ("data_through", "trade_list"):
        if source.get(field) is not None and payload.get(field) != source[field]:
            return f"Cards do not match the trade simulation's {field}."
    expected = source.get("strategy_versions") or []
    if not expected:
        return "The trade simulation has no strategy identities for checking cards."
    versions = {(r["symbol"], f"{r['signal']}@{r.get('signal_version') or 'v1'}",
                 f"{r['exit']}@{r.get('exit_version') or 'v1'}", r["mode"]): r for r in expected}
    development = (source.get("periods") or {}).get("development")
    for card in payload["cards"]:
        row = versions.get((card["symbol"], card["signal"], card["exit"], card["entry"]))
        if row is None or row.get("verdict") != card.get("verdict"):
            return "A card has a different rule version, exit version, entry or verdict from the trade simulation."
        if development and card.get("development") != development:
            return "A card has a different development window from the trade simulation."
    return None


def filters_reason(payload: dict, source: dict | None, as_of=None) -> str | None:
    """Filter exports are separate runs; require compatible inputs and definitions."""
    source = source or {}
    if source.get("status", "ok") != "ok" or not source:
        return "Filter tests require an available trade simulation."
    if payload.get("kind") != "filter_tests" or payload.get("schema") != 1 or not isinstance(payload.get("tests"), list):
        return "Unexpected filter-test format."
    why = availability_reason(payload.get("generated_at"), as_of)
    if why:
        return why
    for field in ("data_fingerprint", "code"):
        if not payload.get(field) or not source.get(field) or payload[field] != source[field]:
            return f"Filter tests do not match the trade simulation's {field}; refresh compatible tests."
    development = (source.get("periods") or {}).get("development")
    if not development or payload.get("development") != development:
        return "Filter tests do not match the trade simulation's development window."
    versions = source.get("strategy_versions") or strategy_versions(source)
    if any(r.get("signal_version", "v1") != "v1" or r.get("exit_version", "v1") != "v1" for r in versions):
        return "Filter tests do not declare compatibility with these rule versions."
    keys = {f"{r['symbol']}:{r['signal']}+{r['exit']}|{r['mode']}" for r in versions}
    if not keys or any(str(row.get("strategy", "")).replace("@v1", "") not in keys for row in payload["tests"]):
        return "A filter test refers to a strategy absent from the trade simulation."
    return None
