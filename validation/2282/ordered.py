"""Controlled sensitivities on two hours per supplied model. No investment decisions."""

import gc
import sys
import json
import pandas as pd
import numpy as np
from grids import read, responders, settings, verify, here, events

out = here / "evidence" / "orders"
out.mkdir(parents=True, exist_ok=True)


def run(grid, order):
    original = read(grid)
    ts = original.c.loads.dynamic.p_set.sum(axis=1).nlargest(2).index.sort_values()
    n = original.copy(snapshots=ts)
    del original
    if grid == "scigrid_de":
        case = events[grid]["generator"]
        # Only the minimum available capacity over these two hours can participate.
        # This removes zero-output solar etc. from nameplate-weighted reserve.
        profiles = n.c.generators.dynamic.p_max_pu
        n.c.generators.static.loc[profiles.columns, "p_nom"] *= profiles.min()
        profiles.loc[:, :] = 1.0
        weight = "p_nom"
        change = n.c.generators.static.query("carrier == 'Gas'").p_nom.idxmax()
        field = n.c.generators.static.at[change, "p_nom"]
    elif grid == "british_isles_grid":
        case = events[grid]["link"]
        weight = responders(n)
        change = case[0][1]
        n.c.links.static.loc[change, "p_set"] = 100.0
    else:
        case = events[grid]["link"]
        weight = pd.Series({"DE00 coal": 1.0, "FR00 CCGT": 1.0})
        change = case[0][1]
        n.c.links.static.loc[change, "p_set"] = 1000.0
        n.c.links.static.loc["FR00-DE00-DC", "p_set"] = 0.0
    if len(order) > 1:
        n.set_scenarios({k: 0.5 for k in order})
    for sc in order:
        idx = (sc, change) if len(order) > 1 else change
        if grid == "scigrid_de":
            n.c.generators.static.at[idx, "p_nom"] = field * (1.0 if sc == "a" else 0.6)
        else:
            n.c.links.static.at[idx, "efficiency"] = 0.95 if sc == "a" else 0.98
    n.consistency_check(strict=["scenario_invariant_attrs"])
    _, term = n.optimize.optimize_security_constrained(
        outages=pd.MultiIndex.from_tuples(case),
        slack_weights=weight,
        limit_response=True,
        **settings,
    )
    assert term == "optimal", (grid, order, term)
    obj = float(n.objective)
    n.model.solver_model = None
    print(grid, order, obj, flush=True)
    for sc in order:
        network = n.get_scenario(sc) if len(order) > 1 else n
        network.calculate_dependent_values()
        w = (
            network.c.generators.static.p_nom
            if grid == "scigrid_de"
            else weight.reindex(network.c.generators.static.index, fill_value=0.0)
        )
        row = verify(
            network, grid, order + "-" + sc, {"test": case}, w, out, joint_objective=obj
        )
        assert row["events"]["test"]["failed_hours"] == 0
        assert row["events"]["test"]["active_hours"] == 2
    return obj


if __name__ == "__main__":
    for grid in sys.argv[1:] or events:
        result = {}
        for order in ("a", "b", "ab", "ba"):
            result[order] = run(grid, order)
            gc.collect()
        mean = (result["a"] + result["b"]) / 2
        assert np.allclose([result["ab"], result["ba"]], mean, atol=1e-4, rtol=1e-8), (
            grid,
            result,
        )
        (out / (grid + ".json")).write_text(
            json.dumps(dict(objectives=result, mean=mean), indent=2)
        )
