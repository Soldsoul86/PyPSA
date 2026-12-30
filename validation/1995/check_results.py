"""Check the recorded results in the standard library. No solver or downloads."""

from pathlib import Path
import csv
import json
import math
import sys

if not __debug__:
    raise RuntimeError("Enable assertions.")
root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "results"


def data(name):
    return json.loads((root / name).read_text())


def rows(name):
    with (root / name).open(newline="") as stream:
        return list(csv.DictReader(stream))


def match(v, w):
    return math.isclose(float(v), float(w), rel_tol=1e-7, abs_tol=1e-3)


def feasible(row):
    for k in [
        "eq_max",
        "box_max",
        "flow_error",
        "link_error",
        "ramp_excess",
        "inequality_max",
        "shed",
    ]:
        assert float(row[k]) <= 1e-4, (k, row)
    assert float(row["cost_error"]) < 1e-3
    assert int(row["ramp_violations"]) == 0


legacy = data("legacy_results.json")
assert legacy["old_csv_all_equal"] and legacy["old_nc_datasets_identical"]
for fmt in ["csv", "history.nc"]:
    for name, expected in {
        "zero": [10, 20],
        "gap": [100, 100],
        "nonzero": [35, 45],
    }.items():
        assert legacy["coreread"][f"core/{name}/{fmt}"] == expected
        assert legacy["coreread"][f"old/{name}/{fmt}"] == [100, 100]
        if name != "gap":
            assert legacy["coreread"][f"explicit/{name}/{fmt}"] == expected
print("Restart controls matched in CSV and NetCDF.")
hours = transitions = 0
all_rows = []
old = data("compression_base.json")
new = data("compression_core.json")
for grid in ["scigrid_de", "british_isles_grid", "europe_bidding_zones"]:
    record = data(grid + "_full.json")
    assert record["fix"] == record["base"]
    feasible(record["fix"])
    assert match(record["fix"]["objective"], record["scipy"])
    transitions += record["fix"]["ramp_count"]
    hours += new[grid]["network_snapshots"]
    assert match(old[grid]["cost"], new[grid]["cost"])
    assert match(new[grid]["restart_cost_default"], new[grid]["restart_cost_level9"])
    for key in ["nc", "nc_zip", "csv", "csv_zip"]:
        change = 100 * (new[grid][key] / old[grid][key] - 1)
        print(grid, key, f"{change:+.2f}%")
    w = rows(grid + "_windows.csv")
    assert len(w) == 32
    all_rows.extend(w)
assert (hours, transitions) == (456, 46231)
print(hours, "hours,", transitions, "transitions checked")
for rev, badcost, violations in [("base", 12, 21), ("fix", 0, 0)]:
    w = [r for r in all_rows if r["revision"] == rev] + rows(
        "sensitivity_" + rev + ".csv"
    )
    assert len(w) == 56
    assert all(
        r["clarabel_status"] == "Solved"
        and match(r["independent_cost"], r["clarabel_cost"])
        for r in w
    )
    assert sum(not match(r["objective"], r["independent_cost"]) for r in w) == badcost
    if rev == "fix":
        for row in w:
            feasible(row)
    bounds = [r for r in rows("boundary.csv") if r["revision"] == rev]
    assert len(bounds) == 449
    assert all(
        math.isclose(
            float(r["absolute_change_MW"]),
            abs(float(r["MW_after"]) - float(r["MW_before"])),
            abs_tol=1e-6,
        )
        for r in bounds
    )
    assert (
        sum(
            float(r["absolute_change_MW"]) > float(r["limit_MW"]) + 1e-4 for r in bounds
        )
        == violations
    )
    print(
        rev,
        badcost,
        "cost mismatches of 56,",
        violations,
        "violations of 449 initial limits",
    )
