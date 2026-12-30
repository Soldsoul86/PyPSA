"""Pinned example data and operational assumptions shared by both runs."""

from pathlib import Path
import hashlib
import logging
import os
import numpy as np
import pandas as pd
import pypsa

logging.disable(logging.WARNING)
DATA = Path(os.environ.get("DATA", Path(__file__).parent / "data"))
HASH = {
    "scigrid_de": "284850c8e922414f9da69ffda0623431148e0c28a3380ba370e4135ac5236500",
    "british_isles_grid": "b5f3bf2aa821116615efe8ef0c1c48ee07138675cc80853117b413c02afeeaa5",
    "europe_bidding_zones": "2ca641cd95fdf2d48938242732db03aed18e9d5b8aea211824531d96f4b51d65",
}
# PyPSA-Eur, data/unit_commitment.csv at d2824381b76b30d3a2ad8049d51a3c46089752fb.
RATES = {
    "nuclear": 0.30,
    "lignite": 0.60,
    "brown coal": 0.60,
    "coal": 0.90,
    "hard coal": 0.90,
    "ccgt": 1.0,
    "ocgt": 1.0,
    "gas": 1.0,
}
# EirGrid/SONI 2022 equal share of 5 MW/min for EWIC. The two bidirectional
# rows for DE-NO2 share a 600 MW/h benchmark equally, a sufficient net bound.
CABLES = {
    "scigrid_de": {},
    "british_isles_grid": {"relation/8184641-200-DC": 300.0},
    "europe_bidding_zones": {"DE00-NOS0-DC": 300.0, "NOS0-DE00-DC": 300.0},
}
OPTIONS = dict(
    solver_name="highs",
    io_api="direct",
    solver_options={"threads": 1, "output_flag": False},
)


def read(grid, scale=1.0):
    path = DATA / (grid + ".nc")
    assert hashlib.sha256(path.read_bytes()).hexdigest() == HASH[grid]
    n = pypsa.Network(path)
    assert n.snapshots.to_series().diff().dropna().eq(pd.Timedelta("1h")).all()
    assert n.snapshot_weightings.eq(1).all().all()
    if scale is None:
        return n
    g, h = n.c.generators.static, n.c.links.static
    for rule in ["ramp_limit_up", "ramp_limit_down"]:
        assert g[rule].isna().all() and h[rule].isna().all()
        g[rule] = (g.carrier.str.lower().map(RATES) * scale).clip(upper=1)
        for name, limit in CABLES[grid].items():
            assert h.at[name, "p_min_pu"] == -1 and h.at[name, "efficiency"] == 1
            h.at[name, rule] = limit * scale / h.at[name, "p_nom"]
    return n


def fields(n):
    return [(n.c.generators, "p"), (n.c.links, "p0")]


def capture(n, sns, path):
    cols = {}
    for c, attrs in [
        (n.c.generators, ["p"]),
        (n.c.links, ["p0", "p1"]),
        (n.c.lines, ["p0"]),
        (n.c.transformers, ["p0"]),
        (n.c.storage_units, ["p_dispatch", "p_store", "state_of_charge", "spill"]),
    ]:
        for a in attrs:
            d = c.dynamic[a].reindex(index=sns, columns=c.static.index, fill_value=0.0)
            assert np.isfinite(d.to_numpy()).all()
            cols[f"{c.name}_{a}"] = d.to_numpy(dtype=float)
    np.savez_compressed(
        path, indices=n.snapshots.get_indexer(sns), objective=n.objective, **cols
    )


if __name__ == "__main__":
    import sys
    import gc
    import time

    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    print(pypsa.__file__, flush=True)
    for grid in HASH:
        ts = time.monotonic()
        n = read(grid)
        print(
            grid,
            [(c.name, c.static.ramp_limit_up.count()) for c, a in fields(n)],
            flush=True,
        )
        result = n.optimize(**OPTIONS)
        print(grid, result, round(time.monotonic() - ts, 1), flush=True)
        if result == ("ok", "optimal"):
            print(n.objective, flush=True)
            capture(n, n.snapshots, out / (grid + "_full.npz"))
        del n
        gc.collect()
