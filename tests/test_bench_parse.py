import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "benchmarks"))
from http_bench import parse_wrk, to_ms  # noqa: E402

# A '+/- Stdev' column ending in 50% used to be mistaken for the 50th percentile.
TRAP = """Running 10s test @ http://127.0.0.1:8791/health
  2 threads and 64 connections
  Thread Stats   Avg      Stdev     Max   +/- Stdev
    Latency    18.30ms    9.10ms 180.00ms   86.50%
    Req/Sec     1.80k   300.00     2.50k    71.50%
  Latency Distribution
     50%   16.00ms
     75%   22.00ms
     90%   30.00ms
     99%   55.25ms
  36000 requests in 10.02s, 5.00MB read
Requests/sec:   3593.00
Transfer/sec:    510.00KB
"""

WITH_ERRORS = TRAP.replace("Requests/sec:", "Non-2xx or 3xx responses: 9000\nRequests/sec:")


def test_parses_percentiles_despite_percent_in_stats_lines():
    r = parse_wrk(TRAP)
    assert r == {"rps": 3593.0, "p50": 16.0, "p99": 55.25, "non2xx_pct": 0.0}


def test_non_2xx_share():
    assert parse_wrk(WITH_ERRORS)["non2xx_pct"] == pytest.approx(25.0)


def test_microsecond_and_second_units():
    assert to_ms("850us") == pytest.approx(0.85)
    assert to_ms("1.20s") == pytest.approx(1200.0)
    out = TRAP.replace("16.00ms", "850.00us").replace("55.25ms", "1.20s")
    r = parse_wrk(out)
    assert r["p50"] == pytest.approx(0.85) and r["p99"] == pytest.approx(1200.0)


def test_missing_percentiles_fail_loudly():
    with pytest.raises(ValueError):
        parse_wrk("1 requests in 1s\nRequests/sec: 1.0\n")
