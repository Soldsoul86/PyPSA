"""Build the public summary from the per-case JSON and hourly CSV results."""

import csv
import json
import math
import re
import sys
from pathlib import Path

if not __debug__:
    raise RuntimeError("Checks require Python assertions")

source = Path(sys.argv[1])
log = Path(sys.argv[2]).read_text()
passed = re.search(r"\b(\d+) passed\b", log)
assert passed and " FAILED" not in log and " ERROR" not in log
result = {"targeted_tests_passed": int(passed[1])}


def get(path):
    return json.loads((source / path).read_text())


def csv_rows(path):
    with (source / path).open() as f:
        return list(csv.DictReader(f))


for stage, kind in (("before", "original"), ("after", "core")):
    d = get(stage + "-points.json")
    cases = csv_rows(stage + "-sweep.csv")
    e = get(stage + "-exact.json")
    assert len(cases) == 714 and len(e["results"]) == 22
    assert d["revision"] == e["head"] and d["abstract_sha256"] == e["abstract_sha256"]
    assert sum(c["agrees"] == "False" for c in cases) == sum(
        d["mismatches_by_line_presence"].values()
    )
    if stage == "after":
        assert all(x["match"] for x in e["results"])
    grids = {}
    total = failed = active = 0
    for grid, hours in (
        ("scigrid_de", 24),
        ("british_isles_grid", 96),
        ("europe_bidding_zones", 336),
    ):
        filename = f"grids/{grid}_{kind}"
        r = get(filename + ".json")
        rows = csv_rows(filename + ".csv")
        assert (
            len({(x["snapshot"], x["event"]) for x in rows})
            == len(rows)
            == hours * len(r["events"])
        )
        assert abs(r["shed_MWh"]) < 0.0001 and r["pre_flow_difference"] < 0.0001
        for event, metrics in r["events"].items():
            chosen = [x for x in rows if x["event"] == event]
            assert len(chosen) == hours
            for x in chosen:
                values = [
                    float(x[k])
                    for k in ("balance_MW", "thermal_MW", "lower_MW", "upper_MW")
                ]
                assert all(math.isfinite(v) and v >= 0 for v in values)
                assert (max(values) > 0.0001) == (x["failed"] == "True")
            assert sum(x["failed"] == "True" for x in chosen) == metrics["failed_hours"]
            assert (
                sum(float(x["sum_abs_output_MW"]) > 0.0001 for x in chosen)
                == metrics["active_hours"]
            )
            if event == "base":
                assert metrics["failed_hours"] == 0
                continue
            total += hours
            failed += metrics["failed_hours"]
            active += metrics["active_hours"]
        grids[grid] = r
    assert total == 888 and (stage == "before" or failed == 0)
    result[stage] = dict(
        revision=d["revision"],
        abstract_sha256=d["abstract_sha256"],
        dispatch_sweep={
            "count": len(cases),
            "mismatches_by_line_presence": d["mismatches_by_line_presence"],
        },
        direct_mismatch_indices=d["direct_mismatch_indices"],
        exact_and_control_results=e["results"],
        grid_checks=total,
        active_grid_checks=active,
        failed_grid_checks=failed,
        grids=grids,
    )
    if stage == "after":
        result["python"] = d["python"]
        result["versions"] = {k: v for k, v in d["versions"].items() if k != "pypsa"}
result["order_checks"] = {}
for grid in grids:
    entry = get("orders/" + grid + ".json")
    mean = (entry["objectives"]["a"] + entry["objectives"]["b"]) / 2
    for order in ("a", "b", "ab", "ba"):
        if len(order) == 2:
            assert math.isclose(
                entry["objectives"][order], mean, rel_tol=1e-8, abs_tol=1e-4
            )
        for scenario in order:
            event = get(f"orders/{grid}_{order}-{scenario}.json")["events"]["test"]
            assert event["active_hours"] == 2 and event["failed_hours"] == 0
    result["order_checks"][grid] = entry
print(json.dumps(result, indent=2, allow_nan=False))
