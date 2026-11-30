import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from thesis import calls, evidence_contract, review
from today.watchlist import describe
from validation import equity_sessions
from test_review import state


class DecisionIntegrityTests(unittest.TestCase):
    def test_trade_list_identity_rejects_changed_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exports = root / "exports"
            exports.mkdir()
            (exports / "run.csv").write_text("changed", encoding="utf-8")
            (exports / "trade_simulation.json").write_text(json.dumps({"trade_list": "exports/run.csv",
                                                                       "trade_list_sha256": "0" * 64}), encoding="utf-8")
            rows, reason = review.load_trades(exports)
            self.assertIsNone(rows)
            self.assertIn("SHA-256", reason)

    def test_live_receipt_is_after_the_network_fetch(self):
        import live_minute
        from intraday import store
        from test_live_minute import Clock, OPEN, frame
        clock = Clock(OPEN + pd.Timedelta(seconds=61))
        count = []
        def fetch(symbols):
            if count:
                raise KeyboardInterrupt
            count.append(True)
            clock.sleep(150)
            return {"SPY": frame(1)}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(KeyboardInterrupt):
                live_minute.run(root, now=clock.now, sleep=clock.sleep, fetch=fetch,
                                symbols=["SPY"], busy=lambda: False, say=lambda _: None)
            observed = store.load_bars(root, "SPY", as_of=clock.now().isoformat())
            self.assertEqual(observed[0]["availability_basis"], "retrieved_archive")
            self.assertGreaterEqual(pd.Timestamp(observed[0]["available_at"]), OPEN + pd.Timedelta(seconds=211))

    def test_next_open_expires_at_the_deadline_even_with_an_old_page(self):
        for timestamp, expected in [("2026-11-23T09:29:59-05:00", True),
                                    ("2026-11-23T09:30:00-05:00", False),
                                    ("2026-11-23T12:00:00-05:00", False)]:
            with self.subTest(timestamp=timestamp), tempfile.TemporaryDirectory() as tmp:
                out = review.build(state(), Path(tmp), Path(tmp), now=timestamp)
                p = out["today"]["plan"][0]
                self.assertEqual(p["actionable"], expected)
                self.assertEqual(out["thesis"]["prefill"] is not None, expected)
                self.assertEqual(review.plan_callout(p, state())["level"], "act" if expected else "watch")

    def fixture(self, root):
        s = state()
        s["evidence_source"] = {"status": "ok", "sha256": "a" * 64, "costs_round_trip_bps": {"etf": 2}}
        s["evidence_check"]["usable"] = True
        (root / "output").mkdir()
        (root / "output/thesis_state.json").write_text(json.dumps(s), encoding="utf-8")
        policy = calls.registered_policy(s, "QQQ", [{"signal": "bollinger_lower_close", "exit": "close_above_sma5"}])
        return {"instrument": "QQQ", "direction": "long", "horizon_sessions": 10,
                "scoring_contract": "registered_rule", "execution_policy": policy,
                "context": {"latest_close": s["latest_close"]}, "reason": "Fixture"}

    def test_registered_plan_rejects_duplicate_expired_and_changed_policy(self):
        with tempfile.TemporaryDirectory() as tmp, patch("thesis.signals.load_export", return_value=(None, {"status": "ok", "sha256": "a" * 64})):
            root = Path(tmp)
            payload = self.fixture(root)
            before = pd.Timestamp("2026-11-23T09:29:00-05:00")
            saved = calls.append(root, payload, before)
            self.assertEqual((saved["schema"], saved["relation"]), (3, "take"))
            original = (root / calls.LOG).read_bytes()
            with self.assertRaisesRegex(ValueError, "already"):
                calls.append(root, payload, before)
            with self.assertRaisesRegex(ValueError, "passed"):
                calls.append(root, payload, pd.Timestamp("2026-11-23T09:30:00-05:00"))
            with self.assertRaisesRegex(ValueError, "discretionary"):
                calls.append(root, {**payload, "horizon_sessions": 5}, before)
            changed = copy.deepcopy(payload)
            changed["execution_policy"]["round_trip_cost_bps"] = 0
            with self.assertRaisesRegex(ValueError, "changed"):
                calls.append(root, changed, before)
            self.assertEqual((root / calls.LOG).read_bytes(), original)

    def test_dynamic_exit_is_scored_instead_of_the_ten_day_horizon(self):
        dates = equity_sessions("2026-11-02", "2026-11-20")
        closes = [104, 104, 104, 104, 100, 98, 102] + [95] * (len(dates) - 7)
        frame = pd.DataFrame({"close": closes, "open": [100] * len(dates)}, index=dates)
        call = {"id": 1, "schema": 3, "recorded_et": "2026-11-06T18:00:00-05:00", "instrument": "QQQ",
                "direction": "long", "horizon_sessions": 10, "scoring_contract": "registered_rule",
                "execution_policy": {"signal_day": "2026-11-06", "expected_entry_et": "2026-11-09T09:30:00-05:00",
                    "exit": "close_above_sma5", "max_sessions": 10, "round_trip_cost_bps": 2, "fill_assumption": calls.MODEL_FILL}}
        scored = calls.score(call, frame)
        self.assertEqual((scored["status"], scored["through_date"]), ("scored", "2026-11-10"))
        self.assertAlmostEqual(scored["call_return"], 1.02 * .9998 - 1)
        self.assertEqual(calls.score(call, frame.drop(frame.index[-1]))["status"], "scored")
        legacy = calls.score({**call, "schema": 2}, frame)
        self.assertAlmostEqual(legacy["call_return"], -.05)
        self.assertEqual(len(calls.scoreboard([scored, legacy])["groups"]), 2)
        missing = calls.score(call, frame.drop(pd.Timestamp("2026-11-09")))
        self.assertEqual(missing["status"], "no_data")

    def test_future_evidence_and_mismatched_cards_fail_closed(self):
        self.assertIsNotNone(evidence_contract.availability_reason("2026-11-23T18:00:00Z", "2026-11-23T14:00:00Z"))
        self.assertIsNotNone(evidence_contract.cards_reason({"cards": []}, {"status": "unavailable"}))


def bars():
    days = equity_sessions("2026-10-01", "2026-11-02")[-21:]
    rows = []
    for i, day in enumerate(days):
        opened = day.tz_localize("America/New_York") + pd.Timedelta(hours=9, minutes=30)
        for minute in range(20):
            ts = opened + pd.Timedelta(minutes=minute)
            close = 105 if i == 20 and minute == 19 else 100 + minute / 100
            rows.append({"symbol": "QQQ", "timestamp": ts.isoformat(), "available_at": (ts + pd.Timedelta(seconds=65)).isoformat(),
                         "interval_seconds": 60, "open": 100, "high": max(101, close), "low": 99, "close": close,
                         "volume": 300 if i == 20 else 100, "source": "synthetic", "availability_basis": "observed_live"})
    return rows, opened + pd.Timedelta(minutes=20, seconds=5)


def level_bars():
    """A complete prior session (Nov 2), then Nov 3 pre-market from 8:00 ET and the first 30 regular minutes."""
    def bar(ts, o, h, l, c, v, **extra):
        return {"symbol": "SPY", "timestamp": ts.isoformat(), "available_at": (ts + pd.Timedelta(seconds=65)).isoformat(),
                "interval_seconds": 60, "open": o, "high": h, "low": l, "close": c, "volume": v,
                "source": "synthetic", "availability_basis": "observed_live", **extra}
    rows = []
    prior_open = pd.Timestamp("2026-11-02 09:30", tz="America/New_York")
    for minute in range(390):
        high = 102 if minute == 100 else 101.5
        low = 98 if minute == 200 else 99.5
        rows.append(bar(prior_open + pd.Timedelta(minutes=minute), 100, high, low, 101 if minute == 389 else 100, 500))
    pre_start = pd.Timestamp("2026-11-03 08:00", tz="America/New_York")
    for minute in range(90):
        high = 102.6 if minute == 10 else 102.2
        low = 95.0 if minute == 40 else 101.4 if minute == 60 else 101.8
        rows.append(bar(pre_start + pd.Timedelta(minutes=minute), 102, high, low, 102, 50, premarket=True))
    opened = pd.Timestamp("2026-11-03 09:30", tz="America/New_York")
    for minute in range(30):
        high = 102.5 if minute == 5 else 102.25
        low = 101.5 if minute == 7 else 101.75
        rows.append(bar(opened + pd.Timedelta(minutes=minute), 102, high, low, 102, 1000))
    return rows, opened + pd.Timedelta(minutes=30, seconds=70)


class WatchlistTests(unittest.TestCase):
    def test_same_clock_statistics_and_freshness_control_attention(self):
        records, now = bars()
        result = describe("QQQ", records, now)
        self.assertEqual(result["comparisons"], 20)
        self.assertEqual(result["relative_volume"], 3)
        self.assertTrue(result["interesting"])
        self.assertFalse(result["actionable"])
        stale = describe("QQQ", records, now + pd.Timedelta(minutes=10))
        self.assertFalse(stale["interesting"])
        self.assertEqual(stale["status"], "stale")
        archive = describe("QQQ", [{**r, "availability_basis": "retrieved_archive"} for r in records], now)
        self.assertFalse(archive["interesting"])

    def test_key_levels_and_volume_come_from_the_same_snapshot(self):
        records, now = level_bars()
        levels = describe("SPY", records, now)["levels"]
        self.assertEqual(levels["prior_session"], "2026-11-02")
        self.assertTrue(levels["prior_complete"])
        self.assertEqual((levels["prior_high"], levels["prior_low"], levels["prior_close"]), (102, 98, 101))
        # The 95.00 low is a one-minute bad print (more than 1% from both neighbouring closes) and is excluded.
        self.assertEqual((levels["premarket_high"], levels["premarket_low"]), (102.6, 101.4))
        self.assertEqual(levels["premarket_bars"], 90)
        self.assertFalse(levels["premarket_coverage_verified"])
        self.assertAlmostEqual(levels["gap"], 102 / 101 - 1)
        self.assertTrue(levels["opening_range_complete"])
        self.assertEqual((levels["opening_range_high"], levels["opening_range_low"]), (102.5, 101.5))
        self.assertAlmostEqual(levels["vwap"], 102)  # equal volumes: the mean typical price
        self.assertEqual(levels["session_volume"], 30 * 1000)
        self.assertEqual(levels["last_bar_volume"], 1000)
        self.assertIsNone(levels["relative_volume"])  # 1 of 20 same-time sessions: withheld, not estimated
        self.assertIsNone(levels["same_time_median_volume"])

    def test_levels_not_known_yet_stay_unknown(self):
        records, now = level_bars()
        early = pd.Timestamp("2026-11-03 09:40:05", tz="America/New_York")
        levels = describe("SPY", [r for r in records if pd.Timestamp(r["available_at"]) <= early], early)["levels"]
        self.assertFalse(levels["opening_range_complete"])
        self.assertIsNone(levels["opening_range_high"])
        no_premarket = describe("SPY", [r for r in records if not r.get("premarket")], now)["levels"]
        self.assertIsNone(no_premarket["premarket_high"])
        self.assertEqual(no_premarket["premarket_bars"], 0)

    def test_incomplete_sessions_and_future_receipts_are_not_samples(self):
        records, now = bars()
        records.pop(5)
        records[25]["available_at"] = (now + pd.Timedelta(days=1)).isoformat()
        result = describe("QQQ", records, now)
        self.assertEqual(result["comparisons"], 18)
        self.assertNotIn("move_percentile", result)
        self.assertNotIn("relative_volume", result)


if __name__ == "__main__":
    unittest.main()
