"""Supplementary tests of a single NordLink and of other high-output hours."""

import csv
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
from grid_inputs import read, OPTIONS, capture
from reference import Reference

out = Path(sys.argv[1])
out.mkdir(exist_ok=True, parents=True)
what = sys.argv[2]
cases = [
    ("british_isles_grid", "late", 90, 0),
    ("europe_bidding_zones", "one_cable", 6, 18),
    ("scigrid_de", "evening", 14, 0),
    ("europe_bidding_zones", "evening", 14, 0),
]


def prepare(name, variant):
    n = read(name)
    if variant == "one_cable":
        n.remove("Link", "NOS0-DE00-DC")
        h = n.c.links.static
        assert h.at["DE00-NOS0-DC", "p_nom"] == 1400
        h.loc["DE00-NOS0-DC", ["ramp_limit_up", "ramp_limit_down"]] = 600 / 1400
    return n


with (out / ("sensitivity_" + what + ".csv")).open("w", newline="") as f:
    writer = None
    for name, variant, start, other in cases:
        original = prepare(name, variant)
        ref = Reference(original, np.arange(start, start + 6))
        optimum = ref.optimum()
        cb, status = ref.clarify()
        for strategy in ["fresh", "gap"]:
            n = prepare(name, variant)
            if strategy == "gap":
                assert (
                    n.optimize(n.snapshots[other : other + 3], **OPTIONS)[1]
                    == "optimal"
                )
            times = n.snapshots[start : start + 6]
            assert n.optimize(times, **OPTIONS)[1] == "optimal"
            with TemporaryDirectory() as tmp:
                path = Path(tmp) / "dispatch.npz"
                capture(n, times, path)
                result = ref.replay(np.load(path))
            print(
                what, name, variant, strategy, optimum, result["objective"], flush=True
            )
            record = dict(
                revision=what,
                grid=name,
                variant=variant,
                start=start,
                other=other,
                strategy=strategy,
                independent_cost=optimum,
                clarabel_cost=cb,
                clarabel_status=status,
                **result,
            )
            if writer is None:
                writer = csv.DictWriter(f, fieldnames=list(record))
                writer.writeheader()
            writer.writerow(record)
            f.flush()
