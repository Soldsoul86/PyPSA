"""Audit the PyPSA checkout in the working directory. No installed source fallback."""

import hashlib
import itertools as it
import json
import logging
import random
import subprocess
import sys
from fractions import Fraction as F
from pathlib import Path

import numpy as np
import pandas as pd

root = Path.cwd().resolve()
sys.path.insert(0, str(root))
import pypsa
from pypsa.optimization import abstract

assert Path(abstract.__file__).resolve() == root / "pypsa/optimization/abstract.py"
revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
fixed = "a0dc537bae7a4990ad5af3cc34e4d6a41ddb3674"
assert revision in ("c45a462f1e55f6c2a67e728a1e18caa57c1c8a95", fixed)
identity = hashlib.sha256(Path(abstract.__file__).read_bytes()).hexdigest()
logging.disable(logging.WARNING)
for name in pypsa.options.future._children:
    if pypsa.options.get_option(f"future.{name}") is None:
        pypsa.options.set_option(f"future.{name}", False)
rows = []


def solve(n, units, weights="p_nom", **kw):
    n.consistency_check(strict=["scenario_invariant_attrs"])
    _, term = n.optimize.optimize_security_constrained(
        outages=pd.MultiIndex.from_tuples(units),
        slack_weights=weights,
        limit_response=True,
        solver_name="highs",
        solver_options={"threads": 1, "output_flag": False},
        **kw,
    )
    assert term in ("infeasible", "optimal"), term
    return term


def report(test, expected, actual, **data):
    match = (
        actual == expected
        if isinstance(expected, str)
        else (isinstance(actual, (int, float)) and abs(expected - actual) < 1e-6)
    )
    rows.append(
        dict(test=test, expected=expected, actual=actual, match=bool(match), **data)
    )
    print(test, expected, actual, "PASS" if match else "MISMATCH", flush=True)


def scenario_order():
    # A scenario's data are identical in each ordering.
    for wires in (False, True):
        for kind in ("link", "generator", "link-control", "generator-control"):
            for order in [("low", "high"), ("high", "low")]:
                n = pypsa.Network()
                n.add("Bus", "x")
                if kind.startswith("link"):
                    n.add("Bus", "y")
                    if wires:
                        n.add("Bus", ["x2", "y2"])
                        n.add(
                            "Line",
                            ["l1", "l2"],
                            bus0=["x", "y"],
                            bus1=["x2", "y2"],
                            s_nom=300,
                            x=1.0,
                        )
                    n.add(
                        "Generator",
                        ["A", "B"],
                        bus=["x", "y"],
                        p_nom=[150, 40],
                        marginal_cost=[1.0, 10.0],
                    )
                    n.add(
                        "Link",
                        "L",
                        bus0="x2" if wires else "x",
                        bus1="y2" if wires else "y",
                        p_nom=150,
                        efficiency=1.0,
                    )
                    n.add("Load", "d", bus="y", p_set=60.0)
                    n.set_scenarios({k: 0.5 for k in order})
                    if kind == "link":
                        n.c.links.static.loc[("low", "L"), "efficiency"] = 0.5
                    n.c.loads.static.loc[("low", "d"), "p_set"] = 30.0
                    # Once L fails only 40 MW remain in y, with high demand 60.
                    expected = "infeasible"
                    result = solve(n, [("Link", "L")])
                else:
                    if wires:
                        n.add("Bus", "y")
                        n.add("Line", "l", bus0="x", bus1="y", x=1, s_nom=200)
                    n.add(
                        "Generator",
                        ["A", "B", "C"],
                        bus="x",
                        p_nom=[100.0, 60.0, 40.0],
                        marginal_cost=[1, 10, 20],
                    )
                    n.add("Load", "d", bus="y" if wires else "x", p_set=60.0)
                    n.set_scenarios({k: 0.5 for k in order})
                    n.c.generators.static.loc[("low", "B"), "p_nom"] = 20.0
                    n.c.generators.static.loc[("low", "C"), "p_nom"] = 80.0
                    # Each scenario has 100 MW of reserve. With that scenario's
                    # p_nom shares or the explicit 1:2 weights, A=60 is secure.
                    weights = "p_nom" if kind == "generator" else {"B": 1.0, "C": 2.0}
                    expected = 60.0
                    result = solve(n, [("Generator", "A")], weights)
                    if result == "optimal":
                        result = float(n.objective)
                report(
                    f"{kind}/{'lines' if wires else 'no lines'}/{order[0]} first",
                    expected,
                    result,
                )


def topology():
    for periods in [[2020], [2030], [2040], [2020, 2030, 2040]]:
        n = pypsa.Network()
        n.add("Bus", ["x", "y"])
        n.add("Load", "d", bus="x", p_set=60.0)
        n.add(
            "Generator",
            ["A", "B", "C"],
            bus=["x", "x", "y"],
            p_nom=[100.0, 40.0, 80.0],
            marginal_cost=[1, 10, 20],
        )
        n.add(
            "Line",
            "retiring",
            bus0="x",
            bus1="y",
            x=1,
            s_nom=200,
            build_year=2020,
            lifetime=5,
        )
        n.add("Line", "new", bus0="x", bus1="y", x=1, s_nom=200, build_year=2040)
        n.set_snapshots([0])
        n.set_investment_periods([2020, 2030, 2040])
        sns = n.snapshots[n.snapshots.get_level_values(0).isin(periods)]
        # In 2030 B is alone after the trip. C is reachable in 2020 and 2040.
        term = solve(
            n, [("Generator", "A")], multi_investment_periods=True, snapshots=sns
        )
        report(
            f"islanding/{periods}", "infeasible" if 2030 in periods else "optimal", term
        )


def exact(load, lo, hi):
    # Eliminate C=load-A-B. Enumerate feasible vertices of the remaining
    # polygon exactly with rational arithmetic, without an LP solver.
    # Variables before the outage and after each independent single outage.
    x = [(1, 0, 0), (0, 1, 0), (-1, -1, load)]
    weights = [2, 5, 3]
    bounds = []

    def bound(expr, i):
        a, b, c = expr
        bounds.extend([(a, b, hi[i] - c), (-a, -b, c - lo[i])])

    for i in range(3):
        bound(x[i], i)
        for trip in range(3):
            if i == trip:
                continue
            part = F(weights[i], sum(weights) - weights[trip])
            bound(tuple(u + part * v for u, v in zip(x[i], x[trip])), i)
    bounds = list(set(bounds))
    costs = []
    for (a, b, c), (d, e, f) in it.combinations(bounds, 2):
        det = a * e - b * d
        if det:
            A, B = F(c * e - b * f, det), F(a * f - c * d, det)
            if all(t * A + u * B <= v for t, u, v in bounds):
                costs.append(A + 11 * B + 31 * (load - A - B))
    return min(costs, default=None)


def varied_limits():
    rng = random.Random(2282)
    cases = []
    while len(cases) < 40:
        hi = [rng.randint(40, 100) for _ in range(3)]
        lo = [rng.randint(0, 8) for _ in range(3)]
        demand = rng.randint(55, 140)
        cost = exact(demand, lo, hi)
        if cost is not None:
            cases.append((demand, lo, hi, cost))
    for wires in (False, True):
        n = pypsa.Network()
        n.set_snapshots(range(len(cases)))
        n.add("Bus", "x")
        if wires:
            n.add("Bus", "y")
            n.add("Line", "wire", bus0="x", bus1="y", x=1, s_nom=200)
        n.add("Load", "d", bus="y" if wires else "x", p_set=[r[0] for r in cases])
        names = ["A", "B", "C"]
        n.add("Generator", names, bus="x", p_nom=100, marginal_cost=[1, 11, 31])
        for field, index in [("p_min_pu", 1), ("p_max_pu", 2)]:
            n.c.generators.dynamic[field] = (
                pd.DataFrame(
                    [r[index] for r in cases], columns=names, index=n.snapshots
                )
                / 100
            )
        w = np.array([2, 5, 3])
        term = solve(n, [("Generator", i) for i in names], dict(zip(names, w)))
        if term != "optimal":
            report(f"varying/lines={wires}", "optimal", term)
            continue
        dispatch = n.c.generators.dynamic.p[names].to_numpy()
        expected = np.array([float(r[3]) for r in cases])
        actual = dispatch @ np.array([1, 11, 31])
        viol = []
        for t, (d, lower, upper, _) in enumerate(cases):
            p = dispatch[t]
            worst = abs(sum(p) - d)
            for j in range(3):
                keep = np.arange(3) != j
                after = p[keep] + p[j] * w[keep] / sum(w[keep])
                worst = max(
                    worst,
                    abs(sum(after) - d),
                    *(after - np.array(upper)[keep]),
                    *(np.array(lower)[keep] - after),
                )
            viol.append(worst)
        failed = int(
            ((np.abs(expected - actual) > 1e-6) | (np.array(viol) > 1e-6)).sum()
        )
        report(
            f"varying/lines={wires}",
            0,
            failed,
            points=len(cases),
            max_post_trip_violation=float(max(viol)),
            max_cost_error=float(max(abs(actual - expected))),
        )


if __name__ == "__main__":
    for fn in (varied_limits, topology, scenario_order):
        fn()
    assert len(rows) == 22
    if revision == fixed:
        assert all(item["match"] for item in rows)
    Path(sys.argv[1]).write_text(
        json.dumps(
            dict(head=revision, abstract_sha256=identity, results=rows), indent=2
        )
        + "\n"
    )
    print("disagreements", sum(not item["match"] for item in rows), flush=True)
