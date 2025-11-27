import json
from collections import defaultdict
from datetime import datetime
from typing import List, Dict, Optional
import sys
from pathlib import Path

class HeartbeatMonitor:
    """
    I created this HeartbeatMonitor class to encapsulate the entire heartbeat monitoring logic.
    I decided to use a class-based structure instead of purely functional code because it allows for better organization,
    state management if needed in the future (e.g., for streaming events), and easier testing of individual methods.
    This keeps the code modular: the constructor handles configuration, the main method processes events,
    and helper methods handle specific tasks like parsing and miss calculation.
    I chose to keep all dependencies as stdlib (json, datetime, etc.) to ensure zero external deps beyond pytest for tests,
    making setup trivial with uv.
    """

    def __init__(
        self,
        expected_interval_seconds: int = 60,
        allowed_misses: int = 3,
        events_file: Optional[str] = "events.json"
    ):
        """
        I initialize the monitor with default parameters based on the problem spec: 60-second interval and 3 allowed misses.
        I made these optional with defaults so the class is flexible for different configs without changing code.
        I added events_file as a param for easy switching of input files during testing or CLI use.
        I store them as instance vars for access in methods, promoting encapsulation.
        """
        self.expected_interval_seconds = expected_interval_seconds
        self.allowed_misses = allowed_misses
        self.events_file = events_file
        # I decided not to load events here to keep init lightweight; loading happens in process_events() for lazy eval.

    def _parse_timestamp(self, ts_str: Optional[str]) -> Optional[datetime]:
        """
        I wrote this private helper to parse ISO timestamps with 'Z' suffix.
        I chose to replace 'Z' with '+00:00' because datetime.fromisoformat() expects explicit timezone offset,
        and 'Z' is shorthand for UTC but not natively handled in strict mode.
        I return None on failure to gracefully skip invalid events, as per requirements—no crashes.
        I used a small epsilon check later for float precision, but here it's pure parsing.
        """
        if not ts_str:
            return None
        try:
            # I handle the 'Z' by replacing it to ensure UTC parsing without errors.
            return datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        except ValueError:
            # I catch ValueError specifically since it's thrown on invalid ISO formats.
            return None

    def _filter_and_group_events(self, events: List[Dict]) -> Dict[str, List[datetime]]:
        """
        I implemented this method to filter valid events and group by service.
        I decided to use defaultdict(list) for simplicity—no need to check if key exists before appending.
        Validation: I check isinstance(dict) first because JSON can sometimes yield non-dicts if malformed,
        then require str service and non-empty timestamp str, then valid parse.
        I skip everything else silently to avoid crashes, aligning with "gracefully skip malformed."
        This keeps the pipeline clean: invalid events are dropped early.
        """
        groups: Dict[str, List[datetime]] = defaultdict(list)
        for event in events:
            if not isinstance(event, dict):
                # I skip non-dict events as they can't have the required keys.
                continue
            service = event.get("service")
            timestamp_str = event.get("timestamp")
            if not isinstance(service, str) or not timestamp_str:
                # I require both fields present; missing ones are invalid per spec.
                continue
            ts = self._parse_timestamp(timestamp_str)
            if ts:
                groups[service].append(ts)
        return groups

    def _calculate_misses_and_alerts(
        self, times: List[datetime], service: str
    ) -> List[Dict[str, str]]:
        """
        I crafted this method to compute misses between sorted heartbeats and trigger alerts.
        I sort times here (after grouping) to handle unordered input, as required—O(n log n) is fine for small n.
        I iterate pairwise: for each consecutive pair, compute delta_seconds.
        Miss calculation: I use int(delta / interval) for full missed slots, but subtract 1 if exact multiple
        because the arrival HB covers the last slot—no miss there. (E.g., 180s on 60s = 3x exact → 2 misses.)
        I use 1e-9 epsilon for % check due to float precision in total_seconds().
        If delta <=0 (dupe/early), I skip with 0 misses and update last_hb to avoid false gaps.
        Alert only if num_missed >= allowed; append at current_hb time.
        I return list of alerts per service, collected globally in main method.
        I chose <2 times to skip (no gaps) for efficiency.
        """
        if len(times) < 2:
            return []
        times.sort()  # I sort chronologically to handle unordered events.
        alerts: List[Dict[str, str]] = []
        last_hb = times[0]
        for current_hb in times[1:]:
            delta_seconds = (current_hb - last_hb).total_seconds()
            if delta_seconds <= 0:
                # I treat non-positive delta as no gap (dupe or rewind); update last to current.
                last_hb = current_hb
                continue
            num_missed = int(delta_seconds / self.expected_interval_seconds)
            remainder = delta_seconds % self.expected_interval_seconds
            if abs(remainder) < 1e-9:  # I use epsilon for float equality due to precision issues.
                num_missed -= 1
            if num_missed >= self.allowed_misses:
                # I format alert_at as original ISO+Z for consistency with input/output spec.
                alert_time = current_hb.strftime("%Y-%m-%dT%H:%M:%SZ")
                alerts.append({"service": service, "alert_at": alert_time})
            last_hb = current_hb  # I always update last_hb to chain gaps correctly.
        return alerts

    def process_events(self) -> List[Dict[str, str]]:
        """
        I made this the core public method: loads events, filters/groups, calculates, aggregates alerts.
        I use Path for file handling—more robust than raw open(), handles missing file with FileNotFoundError.
        I load with json.load() assuming valid JSON array; if not, it raises JSONDecodeError (I let it propagate as setup error).
        Then pipeline: filter/group → for each service, calc alerts → collect all.
        I return the full list of alerts, sorted by service/alert_at implicitly via iteration order.
        This method is callable standalone for testing.
        """
        file_path = Path(self.events_file)
        if not file_path.exists():
            raise FileNotFoundError(f"I require the events file '{self.events_file}' to exist for processing.")
        with open(file_path, "r") as f:
            events = json.load(f)
        if not isinstance(events, list):
            raise ValueError("I expect events to be a list of dicts from JSON.")
        
        groups = self._filter_and_group_events(events)
        all_alerts: List[Dict[str, str]] = []
        for service, times in groups.items():
            service_alerts = self._calculate_misses_and_alerts(times, service)
            all_alerts.extend(service_alerts)
        # I sort alerts by alert_at for deterministic output, though spec doesn't require it.
        all_alerts.sort(key=lambda a: a["alert_at"])
        return all_alerts

    def run(self):
        """
        I added this run() method as a convenience entry point: processes and prints JSON output.
        I use json.dumps with indent=2 for readable CLI output, as in the original functional version.
        I catch and print exceptions for user-friendly errors (e.g., file missing).
        This keeps the class executable via __main__ without exposing internals.
        """
        try:
            alerts = self.process_events()
            print(json.dumps(alerts, indent=2))
        except Exception as e:
            print(f"Error during monitoring: {e}", file=sys.stderr)
            sys.exit(1)


def main():
    """
    I kept a simple main() for the __name__ == "__main__" block to instantiate and run the class.
    I hardcoded defaults here, but they can be overridden via class init if extended to CLI args later.
    This ensures the file runs standalone like the original main.py: python main.py → prints alerts.
    """
    monitor = HeartbeatMonitor()  # I use defaults: 60s interval, 3 misses, events.json
    monitor.run()


if __name__ == "__main__":
    main()
