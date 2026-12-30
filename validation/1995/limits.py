"""Identify every boundary violation in seeded runs, using only nameplate inputs."""

import sys
import csv
from pathlib import Path
import numpy as np
from grid_inputs import HASH, read, fields

out = Path(sys.argv[1])
raw = Path(sys.argv[2])
with (out / "boundary.csv").open("w", newline="") as f:
    writer = csv.writer(f)
    writer.writerow(
        [
            "grid",
            "revision",
            "component",
            "name",
            "carrier",
            "MW_before",
            "MW_after",
            "absolute_change_MW",
            "limit_MW",
            "excess_MW",
        ]
    )
    for grid in HASH:
        n = read(grid)
        for rev in ["base", "fix"]:
            old = np.load(raw / rev / (grid + "_prefix.npz"))
            new = np.load(raw / rev / (grid + "_seed_gap.npz"))
            for c, a in fields(n):
                previous = old[c.name + "_" + a][-1]
                actual = new[c.name + "_" + a][0]
                for i, (name, r) in enumerate(c.static.iterrows()):
                    if not np.isfinite(r.ramp_limit_up):
                        continue
                    limit = r.p_nom * r.ramp_limit_up
                    delta = abs(previous[i] - actual[i])
                    writer.writerow(
                        [
                            grid,
                            rev,
                            c.name,
                            name,
                            r.carrier,
                            previous[i],
                            actual[i],
                            delta,
                            limit,
                            max(0, delta - limit),
                        ]
                    )
