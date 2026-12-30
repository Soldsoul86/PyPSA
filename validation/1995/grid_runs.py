"""Run the same labelled windows before and after the change."""

import gc
from pathlib import Path
import sys
import tempfile
import time
import pypsa
from grid_inputs import read, fields, capture, HASH, OPTIONS

out = Path(sys.argv[1])
out.mkdir(exist_ok=True, parents=True)
print(pypsa.__file__, flush=True)


def solve(n, window, tag=None):
    sns = n.snapshots[window]
    result = n.optimize(sns, **OPTIONS)
    print(
        tag,
        str(sns[0]),
        result,
        round(float(n.objective), 5) if result == ("ok", "optimal") else "",
        flush=True,
    )
    if result != ("ok", "optimal"):
        raise RuntimeError((tag, result))
    if tag:
        capture(n, sns, out / (grid + "_" + tag + ".npz"))


def reopen(n, kind):
    with tempfile.TemporaryDirectory() as d:
        f = Path(d)
        if kind == "nc":
            f = f / "results.nc"
            n.export_to_netcdf(f)
        else:
            n.export_to_csv_folder(f)
        return pypsa.Network(f)


def run(grid):
    # Target six hours with an unsolved gap before them. Targeted hours are
    # identical between schedules. Storage initial and cyclic inputs stay fixed.
    target = slice(6, 12)
    for name, scale in [
        ("nominal", 1.0),
        ("slower", 0.75),
        ("faster", 1.25),
        ("control", None),
    ]:
        n = read(grid, scale)
        solve(n, target, name + "_fresh")
        n = read(grid, scale)
        solve(n, slice(18, 21))
        solve(n, target, name + "_gap")
        del n
        gc.collect()
    # Adjacent runs get actual previous dispatch. The same boundary is also
    # supplied as p_init to a model which has no preceding solution.
    n = read(grid)
    solve(n, slice(0, 6), "prefix")
    initial = [c.dynamic[a].iloc[5].reindex(c.static.index) for c, a in fields(n)]
    for kind in ("nc", "csv"):
        again = reopen(n, kind)
        assert again.snapshots.equals(n.snapshots)
        solve(again, target, "reload_" + kind)
        del again
    solve(n, target, "adjacent")
    for gap in (False, True):
        n = read(grid)
        if gap:
            solve(n, slice(18, 21))
        for (c, a), value in zip(fields(n), initial):
            ids = c.static.ramp_limit_up.notna()
            c.static.loc[ids, "p_init"] = value[ids]
        solve(n, target, "seed_gap" if gap else "seed_fresh")
    # An overlap reoptimizes hours 7 and 8 after solving hours 1-8.
    n = read(grid)
    solve(n, slice(0, 8), "longprefix")
    solve(n, target, "overlap")


for grid in sys.argv[2:] or HASH:
    t = time.monotonic()
    print(grid, flush=True)
    run(grid)
    print("Completed", grid, round(time.monotonic() - t, 2), flush=True)
    gc.collect()
