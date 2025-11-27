# Heartbeat Monitor Service

A robust, production-ready monitoring utility designed to track service availability and alert on missing heartbeats.

## 📋 Overview

This system processes a stream of heartbeat events to detect service interruptions. It is designed to be fault-tolerant, handling malformed data gracefully while enforcing strict alerting rules based on time intervals.

### Key Features
* **Chronological Sorting:** Handles out-of-order event ingestion.
* **Graceful Degradation:** Skips malformed or corrupted event data without crashing.
* **Precision Timing:** Handles UTC timestamps and floating-point precision edge cases.
* **Zero-Dependency Runtime:** Core logic relies solely on the Python Standard Library for maximum portability.

---

## 🚀 Quick Start

This project uses [uv](https://github.com/astral-sh/uv) for modern, fast Python package management.

### Prerequisites
* Python 3.11+
* `uv` installed

### 1. Setup & Installation
Clone the repository and sync the environment:

```bash
uv sync
```

### 2. Running the Monitor
Ensure you have an `events.json` file in the root directory (or modify the default in `main.py`).

```bash
uv run main.py
```

**Sample Output:**
```json
[
  {
    "service": "email",
    "alert_at": "2025-08-04T10:06:00Z"
  }
]
```

### 3. Running Tests
The project includes a comprehensive test suite using `pytest`.

```bash
uv run pytest -v
```

---

## 🛠 Architecture & Design Decisions

### 1. Class-Based Structure vs. Functional script
While a simple script could solve the prompt, I implemented a `HeartbeatMonitor` class.
* **Why:** This encapsulates the state (configuration) separate from the logic (processing). It makes the code easier to extend (e.g., adding different output formats or changing alert thresholds) and significantly easier to unit test.

### 2. Timezone Handling
The ISO timestamps provided included the `Z` suffix (UTC). Python's `datetime.fromisoformat` in earlier versions (and strictly speaking) prefers `+00:00`.
* **Solution:** Implemented a robust parsing helper that normalizes `Z` to `+00:00` to ensure strictly timezone-aware arithmetic, preventing bugs related to local time differences.

### 3. Algorithmic Approach
The core logic sorts events per service ((N \log N)$) and iterates linearly.
* **Miss Calculation:** `int(delta / interval)`.
* **Edge Case:** If the time gap is an exact multiple (e.g., 180s gap on a 60s interval), the math suggests 3 intervals. However, the arrival of the heartbeat "closes" the 3rd interval. Therefore, we subtract 1 miss in exact scenarios to prevent false positives.

### 4. Dependency Management
I chose `uv` for this project.
* **Why:** It provides deterministic builds via `uv.lock` and significantly faster environment setup compared to standard pip/venv, demonstrating modern Python tooling practices.

---

## ✅ Test Coverage

The solution is tested against the following scenarios:
1.  **Standard Alert:** 3+ misses trigger an alert.
2.  **Near Miss:** 2 misses do *not* trigger an alert.
3.  **Unordered Input:** Events arriving out of sequence are sorted correctly before processing.
4.  **Data Integrity:**
    * Missing fields (service/timestamp).
    * Malformed timestamps.
    * Non-JSON dictionary objects.
    * Duplicate timestamps (idempotency).

---

## 📂 Project Structure

```text
.
├── events.json       # Sample input data
├── __init__.py
├── main.py           # Core logic (HeartbeatMonitor class)
├── pyproject.toml    # Project configuration & dependencies
├── README.md         # Documentation
├── tests              # Pytest suite
│   ├── __init__.py
│   └── test_main.py
└── uv.lock           # Dependency lockfile
```
