"""Replay selected failures on the complete published dispatch horizons. Run from the checkout."""

import csv
import gc
import hashlib
import json
import logging
import sys
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix, diags
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import splu

sys.path.insert(0, str(Path.cwd()))
import pypsa
from pypsa.optimization import abstract

assert (
    Path(abstract.__file__).resolve() == Path.cwd() / "pypsa/optimization/abstract.py"
)
logging.disable(logging.WARNING)
here = Path(__file__).resolve().parent
settings = dict(
    solver_name="highs",
    io_api="direct",
    solver_options={"threads": 1, "output_flag": False},
)
tol = 1.0e-4
# One independent trip per named event.
events = {
    "scigrid_de": {"generator": [("Generator", "396 Nuclear")]},
    "british_isles_grid": {
        "generator": [("Generator", "GB relation/19169705-400 nuclear")],
        "link": [("Link", "relation/6914309-500-DC")],
    },
    "europe_bidding_zones": {
        "generator": [("Generator", "DE00 coal")],
        "link": [("Link", "DE00-FR00-DC")],
    },
}
fingerprints = {
    "scigrid_de": "284850c8e922414f9da69ffda0623431148e0c28a3380ba370e4135ac5236500",
    "british_isles_grid": "b5f3bf2aa821116615efe8ef0c1c48ee07138675cc80853117b413c02afeeaa5",
    "europe_bidding_zones": "2ca641cd95fdf2d48938242732db03aed18e9d5b8aea211824531d96f4b51d65",
}


def read(grid):
    f = here / "data" / (grid + ".nc")
    assert hashlib.sha256(f.read_bytes()).hexdigest() == fingerprints[grid]
    return pypsa.Network(f)


def responders(n):
    g = n.c.generators.static
    return g.p_nom.where(g.carrier.isin(["Gas", "Oil", "CCGT", "OCGT", "oil"]), 0.0)


def dense(c, attr):
    # Read raw attribute tables independently of the optimizer's dense-array helpers.
    s = c.static[attr].copy()
    x = np.broadcast_to(s.to_numpy(float), (len(c.n.snapshots), len(s))).copy()
    v = c.dynamic.get(attr)
    if v is not None and len(v.columns):
        x[:, s.index.get_indexer(v.columns)] = v.to_numpy(float)
    assert np.isfinite(x).all()
    return x


def matrix(names, columns):
    ids = columns.get_indexer(names)
    assert min(ids, default=0) >= 0
    return csr_matrix(
        (np.ones(len(ids)), (np.arange(len(ids)), ids)), shape=(len(ids), len(columns))
    )


def frame(c, attr):
    x = (
        c.dynamic[attr]
        .reindex(index=c.n.snapshots, columns=c.static.index)
        .to_numpy(float)
    )
    assert np.isfinite(x).all()
    return x


def peak(x):
    return float(np.max(x, initial=0.0))


def verify(n, grid, mode, tests, weights, out, joint_objective=None):
    # No PyPSA contingency factors, LPF, or sub-network membership are used here.
    buses = n.c.buses.static
    L, T = n.c.lines, n.c.transformers
    lines, t = L.static, T.static
    b = pd.concat([lines, t])
    A = matrix(b.bus0, buses.index) - matrix(b.bus1, buses.index)
    islands, labels = connected_components(abs(A).T @ abs(A), directed=False)
    keep = np.ones(len(buses), dtype=bool)
    keep[np.unique(labels, return_index=True)[1]] = False
    assert (buses.carrier == "AC").all(), buses.carrier.unique()
    reactance = np.r_[
        lines.x / lines.bus0.map(buses.v_nom) ** 2, t.x * t.tap_ratio / t.s_nom
    ]
    assert np.isfinite(reactance).all() and (reactance > 0).all()
    y = 1 / reactance
    phase = np.deg2rad(np.r_[np.zeros(len(lines)), t.phase_shift])
    if len(b):
        lap = A.T @ diags(y) @ A
        factor = splu(lap[keep, :][:, keep].tocsc())
    branch_max = np.hstack(
        [dense(c, "s_max_pu") * c.static.s_nom.to_numpy() for c in (L, T)]
    )

    def flow(p):
        theta = np.zeros_like(p.T)
        if len(b):
            theta[keep] = factor.solve((p.T + (A.T @ (y * phase))[:, None])[keep])
        f = (y[:, None] * (A @ theta - phase[:, None])).T
        assert np.isfinite(f).all()
        return f

    G, S, H, D = n.c.generators, n.c.storage_units, n.c.links, n.c.loads
    assert (
        len(n.c.stores.static) == 0
        and G.static.sign.eq(1.0).all()
        and S.static.sign.eq(1.0).all()
        and D.static.sign.eq(-1.0).all()
    )
    assert G.static.p_nom_extendable.sum() == 0 and not G.static.committable.any()
    assert n.snapshot_weightings.generators.eq(1.0).all()
    gv, sv, hv = frame(G, "p"), frame(S, "p"), frame(H, "p0")
    gi, si = matrix(G.static.bus, buses.index), matrix(S.static.bus, buses.index)
    h0, h1 = matrix(H.static.bus0, buses.index), matrix(H.static.bus1, buses.index)
    eff = dense(H, "efficiency")
    load = dense(D, "p_set") @ matrix(D.static.bus, buses.index)
    assert peak(abs(frame(H, "p1") + hv * eff)) < tol
    gmax = G.static.p_nom.to_numpy()
    regular = np.isfinite(gmax) & G.static.carrier.ne("load").to_numpy()
    assert (G.static.carrier.to_numpy()[~regular] == "load").all()
    gmin = dense(G, "p_min_pu")[:, regular] * gmax[regular]
    gupper = dense(G, "p_max_pu")[:, regular] * gmax[regular]
    shed = gv[:, ~regular]
    assert peak(abs(shed)) < tol, ("load shed", peak(abs(shed)))
    assert (
        peak(hv - dense(H, "p_max_pu") * H.static.p_nom.to_numpy()) < tol
        and peak(dense(H, "p_min_pu") * H.static.p_nom.to_numpy() - hv) < tol
    )
    inj = gv @ gi + sv @ si + (hv * eff) @ h1 - hv @ h0 - load
    reference = np.hstack([frame(L, "p0"), frame(T, "p0")])
    diff = peak(abs(flow(inj) - reference))
    assert diff < tol, ("pre-event flow mismatch", diff)
    row = dict(
        grid=grid,
        mode=mode,
        hours=len(gv),
        buses=len(buses),
        lines=len(lines),
        transformers=len(t),
        generators=len(gmax),
        storage_units=len(S.static),
        links=len(H.static),
        islands=int(islands),
        cost=float(n.objective if joint_objective is None else joint_objective),
        shed_MWh=float(np.sum(shed)),
        pre_flow_difference=diff,
        events={},
    )
    records = []
    for event, units in {"base": [], **tests}.items():
        g, s, h = gv.copy(), sv.copy(), hv.copy()
        w = weights.reindex(G.static.index).to_numpy().copy()
        loss = np.zeros(len(g))
        all_active = np.ones(len(g), dtype=bool)
        for kind, name in units:
            a, c = {"Generator": (g, G), "Link": (h, H)}[kind]
            j = c.static.index.get_loc(name)
            loss += np.abs(a[:, j])
            all_active &= np.abs(a[:, j]) > tol
            a[:, j] = 0
            if kind == "Generator":
                w[j] = 0
        p = g @ gi + s @ si + (h * eff) @ h1 - h @ h0 - load
        delta = np.zeros_like(g)
        # Rebalance the actual removed bus injections using a separate graph traversal.
        for k in range(islands):
            shortfall = (inj - p)[:, labels == k].sum(axis=1)
            use = (labels[buses.index.get_indexer(G.static.bus)] == k) & (w > 0.0)
            if np.any(use):
                delta[:, use] = shortfall[:, None] * w[use] / w[use].sum()
            else:
                assert peak(abs(shortfall)) < tol
        g += delta
        p += delta @ gi
        f = flow(p)
        assert np.isfinite(g).all() and np.isfinite(p).all()

        def excess(a):
            return np.max(a, axis=1, initial=0.0)

        nodal = excess(abs(p - f @ A))
        over = excess(abs(f) - branch_max)
        lower = excess(gmin - g[:, regular])
        upper = excess(g[:, regular] - gupper)
        violation = np.maximum.reduce([nodal, over, lower, upper])
        result = dict(
            members=units,
            active_hours=int((loss > tol).sum()),
            all_active_hours=int(all_active.sum()),
            peak_sum_abs_output_MW=peak(loss),
            failed_hours=int((violation > tol).sum()),
            network_fail_hours=int((over > tol).sum()),
            response_fail_hours=int((np.maximum(lower, upper) > tol).sum()),
            balance_MW=peak(nodal),
            thermal_MW=peak(over),
            lower_MW=peak(lower),
            upper_MW=peak(upper),
        )
        row["events"][event] = result
        print(
            grid,
            mode,
            event,
            result["active_hours"],
            result["failed_hours"],
            [
                round(result[x], 7)
                for x in ["balance_MW", "thermal_MW", "lower_MW", "upper_MW"]
            ],
            flush=True,
        )
        if event == "base" or mode != "original":
            assert peak(violation) < tol, result
        for i, ts in enumerate(n.snapshots):
            records.append(
                [
                    ts,
                    event,
                    loss[i],
                    all_active[i],
                    nodal[i],
                    over[i],
                    lower[i],
                    upper[i],
                    violation[i] > tol,
                ]
            )
    out.mkdir(exist_ok=True, parents=True)
    with (out / (grid + "_" + mode + ".csv")).open("w") as fp:
        writer = csv.writer(fp)
        writer.writerow(
            [
                "snapshot",
                "event",
                "sum_abs_output_MW",
                "all_active",
                "balance_MW",
                "thermal_MW",
                "lower_MW",
                "upper_MW",
                "failed",
            ]
        )
        writer.writerows(records)
    (out / (grid + "_" + mode + ".json")).write_text(json.dumps(row, indent=2))
    return row


def run(grid, mode, out):
    n = read(grid)
    weights = responders(n)
    assert mode in ("core", "original")
    tests = events[grid]
    _, term = n.optimize.optimize_security_constrained(
        outages=pd.MultiIndex.from_tuples([v[0] for v in tests.values()]),
        slack_weights=weights,
        limit_response=True,
        **settings,
    )
    assert term == "optimal", term
    print(grid, mode, n.objective, flush=True)
    return verify(n, grid, mode, tests, weights, out)


if __name__ == "__main__":
    mode = sys.argv[1]
    for grid in sys.argv[2:] or events:
        run(grid, mode, here / "evidence" / "grids")
        gc.collect()
