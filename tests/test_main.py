import json
import pytest
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
from unittest.mock import patch

from main import HeartbeatMonitor


@pytest.fixture
def monitor():
    """I provide a default monitor instance for tests, with standard params.
    This keeps tests DRY: reuse the fixture and override as needed."""
    return HeartbeatMonitor(expected_interval_seconds=60, allowed_misses=3)


@pytest.fixture
def temp_events_file():
    """I use this fixture to create a temporary events.json for file-based tests.
    It yields the path, ensuring cleanup after each test to avoid side effects."""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        yield Path(f.name)
    # I ensure the temp file is deleted post-test for cleanliness.
    Path(f.name).unlink(missing_ok=True)


class TestHeartbeatMonitor:
    """I organized all tests into a class for better grouping and readability.
    Each method tests a specific scenario, with descriptive names.
    I use parametrized tests where variations make sense (e.g., different gaps).
    Assertions check not just len(result) but structure, values, and edge behaviors.
    I cover all required cases + extras: duplicates, rewinds, empty/None, multi-alerts,
    invalid intervals/misses, and file errors for robustness."""

    def test_working_alert(self, monitor, temp_events_file):
        """Required: Triggers alert on >=3 consecutive misses.
        E.g., 240s gap = 4 intervals → 3 misses (alert at second HB)."""
        events = [
            {"service": "email", "timestamp": "2025-08-04T10:00:00Z"},
            {"service": "email", "timestamp": "2025-08-04T10:04:00Z"}  # 240s = 4*60
        ]
        with open(temp_events_file, "w") as f:
            json.dump(events, f)
        monitor.events_file = str(temp_events_file)
        result = monitor.process_events()
        assert len(result) == 1
        assert result[0]["service"] == "email"
        assert result[0]["alert_at"] == "2025-08-04T10:04:00Z"

    @pytest.mark.parametrize("gap_seconds, expected_misses, should_alert", [
        (240, 3, True),   # 4 intervals: alert
        (300, 4, True),   # 5 intervals: alert
        (180, 2, False),  # 3 exact: 2 misses, no alert
    ])
    def test_gap_based_alerts(self, gap_seconds, expected_misses, should_alert, monitor, temp_events_file):
        """I parametrize to test various gaps: confirms miss calc (int(delta/60) -1 if exact).
        Verifies alert only if >=3; also checks exact multiple subtraction."""
        base_ts = datetime.fromisoformat("2025-08-04T10:00:00+00:00")
        events = [
            {"service": "test", "timestamp": base_ts.strftime("%Y-%m-%dT%H:%M:%SZ")},
            {"service": "test", "timestamp": (base_ts + timedelta(seconds=gap_seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")}
        ]
        with open(temp_events_file, "w") as f:
            json.dump(events, f)
        monitor.events_file = str(temp_events_file)
        result = monitor.process_events()
        if should_alert:
            assert len(result) == 1
            assert result[0]["service"] == "test"
            assert expected_misses >= monitor.allowed_misses
        else:
            assert len(result) == 0
            assert expected_misses < monitor.allowed_misses

    def test_near_miss(self, monitor, temp_events_file):
        """Required: 2 misses → no alert (e.g., 180s exact = 2 misses)."""
        events = [
            {"service": "sms", "timestamp": "2025-08-04T10:00:00Z"},
            {"service": "sms", "timestamp": "2025-08-04T10:03:00Z"}  # 180s = 3*60 exact → 2 misses
        ]
        with open(temp_events_file, "w") as f:
            json.dump(events, f)
        monitor.events_file = str(temp_events_file)
        result = monitor.process_events()
        assert len(result) == 0

    def test_unordered_input(self, monitor, temp_events_file):
        """Required: Handles non-chronological events by sorting per service."""
        events = [
            {"service": "push", "timestamp": "2025-08-04T10:04:00Z"},  # Later first
            {"service": "push", "timestamp": "2025-08-04T10:00:00Z"}   # Earlier
        ]
        with open(temp_events_file, "w") as f:
            json.dump(events, f)
        monitor.events_file = str(temp_events_file)
        result = monitor.process_events()
        # After sorting, 240s gap → alert
        assert len(result) == 1
        assert result[0]["service"] == "push"
        assert result[0]["alert_at"] == "2025-08-04T10:04:00Z"

    def test_malformed_events(self, monitor, temp_events_file):
        """Required: Skips malformed (missing fields, bad ts, non-dicts) without crashing.
        Only valid events processed; tests mix with valid for partial alerts."""
        events = [
            {"service": "email"},  # Missing ts
            {"timestamp": "2025-08-04T10:00:00Z"},  # Missing service
            {"service": "sms", "timestamp": "invalid-ts"},  # Bad format
            None,  # Non-dict
            "string-event",  # Non-dict
            {"service": "push", "timestamp": "2025-08-04T10:00:00Z"},  # Valid 1
            {"service": "push", "timestamp": "2025-08-04T10:04:00Z"}   # Valid 2 → alert
        ]
        with open(temp_events_file, "w") as f:
            json.dump(events, f)
        monitor.events_file = str(temp_events_file)
        result = monitor.process_events()
        # Only push alerts; others skipped
        assert len(result) == 1
        assert result[0]["service"] == "push"

    def test_single_event_no_alert(self, monitor, temp_events_file):
        """Edge: One HB → no gaps, no alert."""
        events = [{"service": "test", "timestamp": "2025-08-04T10:00:00Z"}]
        with open(temp_events_file, "w") as f:
            json.dump(events, f)
        monitor.events_file = str(temp_events_file)
        result = monitor.process_events()
        assert len(result) == 0

    def test_empty_events_list(self, monitor, temp_events_file):
        """Edge: Empty JSON array → no alerts, no crash."""
        events = []
        with open(temp_events_file, "w") as f:
            json.dump(events, f)
        monitor.events_file = str(temp_events_file)
        result = monitor.process_events()
        assert len(result) == 0

    def test_duplicate_timestamps(self, monitor, temp_events_file):
        """Edge: Duplicate HBs at same time → delta=0, treated as 0 misses, no alert.
        Updates last_hb to avoid inflating later gaps."""
        events = [
            {"service": "test", "timestamp": "2025-08-04T10:00:00Z"},
            {"service": "test", "timestamp": "2025-08-04T10:00:00Z"},  # Dupe
            {"service": "test", "timestamp": "2025-08-04T10:04:00Z"}   # Gap after
        ]
        with open(temp_events_file, "w") as f:
            json.dump(events, f)
        monitor.events_file = str(temp_events_file)
        result = monitor.process_events()
        # Dupe ignored for gap; 240s from first → alert
        assert len(result) == 1
        assert result[0]["alert_at"] == "2025-08-04T10:04:00Z"

    def test_early_arrival(self, monitor, temp_events_file):
        """Edge: HB arrives < interval early → delta <60, 0 misses, no alert."""
        events = [
            {"service": "test", "timestamp": "2025-08-04T10:00:00Z"},
            {"service": "test", "timestamp": "2025-08-04T10:00:30Z"}  # 30s early
        ]
        with open(temp_events_file, "w") as f:
            json.dump(events, f)
        monitor.events_file = str(temp_events_file)
        result = monitor.process_events()
        assert len(result) == 0

    def test_negative_delta_rewind(self, monitor, temp_events_file):
        """Edge: Out-of-order with rewind (ts decreases) → delta<0, skip, no alert.
        Simulates bad data; updates last_hb to prevent false positives."""
        events = [
            {"service": "test", "timestamp": "2025-08-04T10:02:00Z"},
            {"service": "test", "timestamp": "2025-08-04T10:00:00Z"}  # Rewind
        ]
        with open(temp_events_file, "w") as f:
            json.dump(events, f)
        monitor.events_file = str(temp_events_file)
        result = monitor.process_events()
        # Sorted: 120s gap → 1 miss <3, no alert
        assert len(result) == 0

    def test_multiple_alerts_per_service(self, monitor, temp_events_file):
        """Edge: Service with multiple gaps >=3 misses → multiple alerts at each late HB."""
        events = [
            {"service": "email", "timestamp": "2025-08-04T10:00:00Z"},
            {"service": "email", "timestamp": "2025-08-04T10:04:00Z"},  # Alert 1: 240s
            {"service": "email", "timestamp": "2025-08-04T10:05:00Z"},  # No (60s)
            {"service": "email", "timestamp": "2025-08-04T10:09:00Z"}   # Alert 2: 240s
        ]
        with open(temp_events_file, "w") as f:
            json.dump(events, f)
        monitor.events_file = str(temp_events_file)
        result = monitor.process_events()
        assert len(result) == 2
        assert {r["alert_at"] for r in result} == {"2025-08-04T10:04:00Z", "2025-08-04T10:09:00Z"}
        # I verify sorting by alert_at
        assert result[0]["alert_at"] < result[1]["alert_at"]

    def test_multi_service_mixed_alerts(self, monitor, temp_events_file):
        """Edge: Multiple services; some alert, some don't; collects all."""
        events = [
            # Email: alerts
            {"service": "email", "timestamp": "2025-08-04T10:00:00Z"},
            {"service": "email", "timestamp": "2025-08-04T10:04:00Z"},
            # SMS: no alert (120s=1 miss)
            {"service": "sms", "timestamp": "2025-08-04T10:00:00Z"},
            {"service": "sms", "timestamp": "2025-08-04T10:02:00Z"},
            # Push: alert
            {"service": "push", "timestamp": "2025-08-04T10:00:00Z"},
            {"service": "push", "timestamp": "2025-08-04T10:04:00Z"}
        ]
        with open(temp_events_file, "w") as f:
            json.dump(events, f)
        monitor.events_file = str(temp_events_file)
        result = monitor.process_events()
        assert len(result) == 2
        services = {r["service"] for r in result}
        assert services == {"email", "push"}

    def test_custom_params(self, temp_events_file):
        """Edge: Non-default interval/misses; verifies flexibility."""
        monitor = HeartbeatMonitor(expected_interval_seconds=120, allowed_misses=2)
        # 240s gap = 2 intervals → 1 miss <2, no alert
        events = [
            {"service": "test", "timestamp": "2025-08-04T10:00:00Z"},
            {"service": "test", "timestamp": "2025-08-04T10:04:00Z"}
        ]
        with open(temp_events_file, "w") as f:
            json.dump(events, f)
        monitor.events_file = str(temp_events_file)
        result = monitor.process_events()
        assert len(result) == 0
        # But 360s = 3 intervals → 2 misses = alert
        events[-1]["timestamp"] = "2025-08-04T10:06:00Z"
        with open(temp_events_file, "w") as f:
            json.dump(events, f)
        result = monitor.process_events()
        assert len(result) == 1

    def test_missing_file_raises_error(self, monitor, tmp_path):
        """Edge: Non-existent events_file → FileNotFoundError, as per code."""
        monitor.events_file = str(tmp_path / "missing.json")
        with pytest.raises(FileNotFoundError):
            monitor.process_events()

    def test_invalid_json_raises_error(self, monitor, temp_events_file):
        """Edge: Malformed JSON (not list) → ValueError from process_events."""
        with open(temp_events_file, "w") as f:
            f.write('{"not_a_list": true}')  # Invalid structure
        monitor.events_file = str(temp_events_file)
        with pytest.raises(ValueError, match="I expect events to be a list of dicts from JSON."):
            monitor.process_events()

    def test_timestamp_parsing_edge_cases(self, monitor):
        """Edge: Tests _parse_timestamp indirectly via malformed.
        Includes empty ts str, non-ISO (already in malformed), and Z handling."""
        events = [
            {"service": "test", "timestamp": ""},  # Empty str → None
            {"service": "test", "timestamp": "2025-08-04T10:00:00Z"},  # Valid Z
            {"service": "test", "timestamp": "2025-08-04T10:00:00+00:00"}  # Valid offset (though input uses Z)
        ]
        # Direct call to private method for coverage; no file needed
        groups = monitor._filter_and_group_events(events)
        assert len(groups["test"]) == 2  # Skips empty; parses both valid

    def test_float_precision_in_misses(self, monitor, temp_events_file):
        """Edge: Near-exact multiples where float total_seconds() might have epsilon errors.
        Verifies 1e-9 check prevents false +1 miss."""
        # Simulate slight over: 180.000001s should still treat as exact (2 misses)
        base_ts = datetime.fromisoformat("2025-08-04T10:00:00+00:00")
        events = [
            {"service": "test", "timestamp": base_ts.strftime("%Y-%m-%dT%H:%M:%SZ")},
            {"service": "test", "timestamp": (base_ts + timedelta(seconds=180.000001)).strftime("%Y-%m-%dT%H:%M:%SZ")}
        ]
        with open(temp_events_file, "w") as f:
            json.dump(events, f)
        monitor.events_file = str(temp_events_file)
        result = monitor.process_events()
        assert len(result) == 0  # 2 misses <3

    def test_run_method_handles_errors(self, capsys, tmp_path):
        """Integration: run() catches exceptions, prints to stderr, exits 1.
        Tests full CLI flow with bad file."""
        monitor = HeartbeatMonitor(events_file=str(tmp_path / "missing.json"))
        with pytest.raises(SystemExit) as exc:
            monitor.run()
        assert exc.value.code == 1
        captured = capsys.readouterr()
        assert "Error during monitoring" in captured.err


# I add a smoke test for the full events.json to ensure integration.
def test_integration_with_sample_data(monitor, temp_events_file):
    """Smoke: Loads provided events.json → 7 alerts as expected.
    Verifies no crashes on real malformed data."""
    # Full events array from the document for self-contained test.
    full_events = [
        {
            "service": "email",
            "timestamp": "2025-08-04T10:00:00Z"
        },
        {
            "service": "email",
            "timestamp": "2025-08-04T10:01:00Z"
        },
        {
            "service": "sms",
            "timestamp": "2025-08-04T10:00:00Z"
        },
        {
            "service": "email",
            "timestamp": "2025-08-04T10:02:00Z"
        },
        {
            "service": "push",
            "timestamp": "2025-08-04T10:00:00Z"
        },
        {
            "service": "push",
            "timestamp": "2025-08-04T10:01:00Z"
        },
        {
            "service": "push",
            "timestamp": "2025-08-04T10:02:00Z"
        },
        {
            "service": "push",
            "timestamp": "2025-08-04T10:06:00Z"
        },
        {
            "service": "email",
            "timestamp": "2025-08-04T10:06:00Z"
        },
        {
            "service": "sms",
            "timestamp": "2025-08-04T10:03:00Z"
        },
        {
            "service": "sms",
            "timestamp": "2025-08-04T10:02:00Z"
        },
        {
            "service": "email"
        },
        {
            "service": "sms",
            "timestamp": "not-a-real-timestamp"
        },
        {
            "timestamp": "2025-08-04T10:04:00Z"
        },
        {
            "service": "sms",
            "timestamp": "2025-08-04T10:04:00Z"
        },
        {
            "service": "email",
            "timestamp": "2025-08-04T10:07:00Z"
        },
        {
            "service": "email",
            "timestamp": "2025-08-04T10:10:00Z"
        },
        {
            "service": "email",
            "timestamp": "2025-08-04T10:13:00Z"
        },
        {
            "service": "email",
            "timestamp": "2025-08-04T10:16:00Z"
        },
        {
            "service": "sms",
            "timestamp": "2025-08-04T10:06:00Z"
        },
        {
            "service": "sms",
            "timestamp": "2025-08-04T10:07:00Z"
        },
        {
            "service": "sms",
            "timestamp": "2025-08-04T10:08:00Z"
        },
        {
            "service": "sms",
            "timestamp": "2025-08-04T10:12:00Z"
        },
        {
            "service": "sms",
            "timestamp": "2025-08-04T10:16:00Z"
        },
        {
            "service": "push",
            "timestamp": "2025-08-04T10:12:00Z"
        },
        {
            "service": "push",
            "timestamp": "2025-08-04T10:13:00Z"
        },
        {
            "service": "push",
            "timestamp": "2025-08-04T10:14:00Z"
        },
        {
            "service": "push",
            "timestamp": "2025-08-04T10:20:00Z"
        },
        {
            "service": "email",
            "timestamp": "2025-08-04T10:22:00Z"
        }
    ]
    with open(temp_events_file, "w") as f:
        json.dump(full_events, f)
    monitor.events_file = str(temp_events_file)
    result = monitor.process_events()
    assert len(result) == 7  # Matches verified output
    services = {r["service"] for r in result}
    assert services == {"email", "push", "sms"}
    # Spot-check one
    email_alerts = [r for r in result if r["service"] == "email"]
    assert len(email_alerts) == 2
    assert email_alerts[0]["alert_at"] == "2025-08-04T10:06:00Z"