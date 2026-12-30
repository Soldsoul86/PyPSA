"""Rebuild each dispatch window from raw inputs and audit both PyPSA result sets."""

import csv
import sys
from pathlib import Path
import numpy as np
from grid_inputs import HASH, read
from reference import Reference

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
raw = Path(sys.argv[2])
cases = [
    ("free", 1, None, ["nominal_fresh", "nominal_gap"]),
    ("slower", 0.75, None, ["slower_fresh", "slower_gap"]),
    ("faster", 1.25, None, ["faster_fresh", "faster_gap"]),
    ("control", None, None, ["control_fresh", "control_gap"]),
    ("prefix", 1, None, ["prefix"]),
    ("longprefix", 1, None, ["longprefix"]),
    (
        "continuation",
        1,
        "prefix",
        ["adjacent", "seed_fresh", "seed_gap", "reload_nc", "reload_csv"],
    ),
    ("overlap", 1, "longprefix", ["overlap"]),
]
for grid in sys.argv[3:] or HASH:

    def load(rev, tag):
        return np.load(raw / rev / (grid + "_" + tag + ".npz"))

    with (out / (grid + "_windows.csv")).open("w", newline="") as f:
        writer = None
        n = read(grid)
        for label, scale, init, tags in cases:
            if scale != 1:
                n = read(grid, scale)
            times = load("base", tags[0])["indices"]
            initial = None
            if init:
                prior = load("base", init)
                assert all(
                    np.array_equal(prior[k], load("fix", init)[k]) for k in prior.files
                )
                initial = np.r_[prior["Generator_p"][5], prior["Link_p0"][5]]
            ref = Reference(n, times, initial)
            opt = ref.optimum()
            cb, status = ref.clarify()
            print(grid, label, opt, cb, status, flush=True)
            for tag in tags:
                for rev in ("base", "fix"):
                    r = ref.replay(load(rev, tag))
                    row = dict(
                        grid=grid,
                        case=tag,
                        revision=rev,
                        hours=len(times),
                        **r,
                        independent_cost=opt,
                        clarabel_cost=cb,
                        clarabel_status=status,
                        difference=r["objective"] - opt,
                    )
                    if writer is None:
                        writer = csv.DictWriter(f, fieldnames=list(row))
                        writer.writeheader()
                    writer.writerow(row)
                    f.flush()
            if scale != 1:
                n = read(grid)
