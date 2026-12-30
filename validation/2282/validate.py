"""Compare the checked-out PyPSA code with closed-form dispatch and capacity bounds.

Run from the root of the checkout. This program never imports a model from the
other checkout. All inputs and expected results are generated locally.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.metadata
import json
import logging
import subprocess
import sys
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path.cwd().resolve()
REVISION = "c45a462f1e55f6c2a67e728a1e18caa57c1c8a95"
sys.path.insert(0, str(ROOT))
import pypsa
from pypsa.optimization import abstract

logging.disable(logging.WARNING)


def setup(demand, backup, line, third=False, snapshots=None):
    n = pypsa.Network()
    if snapshots is not None:
        n.set_snapshots(snapshots)
    n.add("Bus", "source", v_nom=220)
    if line:
        n.add("Bus", "sink", v_nom=220)
        n.add("Line", "wire", bus0="source", bus1="sink", x=1, s_nom=200)
    n.add("Load", "load", bus="sink" if line else "source", p_set=demand)
    n.add("Generator", "A", bus="source", p_nom=100, marginal_cost=1)
    n.add("Generator", "B", bus="source", p_nom=backup, marginal_cost=10)
    if third:
        n.add("Generator", "C", bus="source", p_nom=100, marginal_cost=20)
    return n


def solve(n, response, weights):
    status, condition = n.optimize.optimize_security_constrained(
        outages=pd.MultiIndex.from_tuples([("Generator", "A")]),
        slack_weights=weights,
        limit_response=response,
        solver_name="highs",
        solver_options={"threads": 1, "output_flag": False},
    )
    assert condition in ("infeasible", "optimal"), (status, condition)
    if condition == "optimal":
        assert status == "ok"
    bounds = [
        c
        for c in n.model.constraints
        if c.startswith("Generator-") and "-security-for-Generator-outage" in c
    ]
    return condition, bounds


def point_cases():
    """Two-generator feasibility and three-generator fixed-share optimum."""
    for line in (False, True):
        for cap, enabled, three in [
            (40, False, False),
            (40, True, False),
            (60, True, False),
            (30, True, True),
        ]:
            load = 100 if three else 60
            n = setup(load, cap, line, third=three)
            weights = {"B": 1, "C": 1} if three else "p_nom"
            condition, bounds = solve(n, enabled, weights)
            # Without C the surviving B must supply all demand. With a 50/50
            # split B + A/2 <= 30 implies A <= 60 - 2B. Minimizing
            # 2000 - 19A - 10B gives B=0, A=60, C=40 at cost 860.
            expected = (
                "infeasible" if enabled and not three and cap < load else "optimal"
            )
            target = [60, 0, 40] if three else [60, 0]
            match = condition == expected
            actual = after = cost = excess = None
            if condition == "optimal":
                actual = n.c.generators.dynamic.p.iloc[0].to_numpy().tolist()
                after = (
                    [0, actual[1] + actual[0] / 2, actual[2] + actual[0] / 2]
                    if three
                    else [0, actual[0] + actual[1]]
                )
                cost = float(n.objective)
                excess = max(0.0, after[1] - cap)
                assert abs(sum(actual) - load) < 1e-6 and abs(sum(after) - load) < 1e-6
                match &= bool(np.allclose(actual, target, atol=1e-6, rtol=0))
                match &= abs(cost - (860 if three else 60)) < 1e-6
                if enabled:
                    match &= excess < 1e-6
            yield dict(
                line=line,
                demand_MW=load,
                B_MW=cap,
                limit_response=enabled,
                three_generators=three,
                expected=expected,
                observed=condition,
                normal_MW=actual,
                after_trip_MW=after,
                B_excess_MW=excess,
                objective=cost,
                response_constraints=bounds,
                agrees=bool(match),
            )


def sweep():
    """Two runs of 357 independent snapshots. C makes every case solvable.

    C is an expensive generator that holds its dispatch after A fails. Only B
    responds. Thus A+B <= capacity of B and A+B+C=demand. A is cheapest and
    has enough capacity for every demand. B costs more than A, so optimal B=0,
    C=max(demand-capacity, 0) and A=demand-C. This is a different experiment
    from the two-generator feasibility check above.
    """
    pairs = list(product(range(20, 101, 5), range(0, 101, 5)))
    index = pd.RangeIndex(len(pairs))
    demand = pd.Series([d for d, _ in pairs], index=index)
    available = pd.Series([k for _, k in pairs], index=index)
    for line in (False, True):
        n = setup(demand, 100, line, third=True, snapshots=index)
        n.c.generators.dynamic.p_max_pu = pd.DataFrame(
            {"B": available / 100.0}, index=n.snapshots
        )
        condition, bounds = solve(n, True, {"B": 1})
        assert condition == "optimal"
        p = n.c.generators.dynamic.p[["A", "B", "C"]].to_numpy()
        assert len(p) == len(pairs)
        assert np.isclose(
            (p @ np.array([1, 10, 20])).sum(), n.objective, rtol=0, atol=1e-6
        )
        for (load, cap), (a, b, c) in zip(pairs, p, strict=True):
            target_c = max(0, load - cap)
            assert abs(a + b + c - load) < 1e-6
            match = np.allclose(
                [a, b, c], [load - target_c, 0, target_c], atol=1e-6, rtol=0
            )
            yield dict(
                line=line,
                demand_MW=load,
                available_B_MW=cap,
                normal_A_MW=a,
                normal_B_MW=b,
                normal_C_MW=c,
                expected_C_MW=target_c,
                post_B_MW=a + b,
                post_B_excess_MW=max(0, a + b - cap),
                response_bound_groups=len(bounds),
                agrees=bool(match),
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["before", "after"])
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    assert Path(pypsa.__file__).resolve() == ROOT / "pypsa/__init__.py"
    assert Path(abstract.__file__).resolve() == ROOT / "pypsa/optimization/abstract.py"
    rev = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    assert rev == (
        REVISION
        if args.stage == "before"
        else "a0dc537bae7a4990ad5af3cc34e4d6a41ddb3674"
    ), rev
    subprocess.run(["git", "diff", "--exit-code", "HEAD", "--", "pypsa"], check=True)
    points = list(point_cases())
    batch = list(sweep())
    with (out / f"{args.stage}-sweep.csv").open("w", newline="") as fd:
        writer = csv.DictWriter(fd, fieldnames=list(batch[0]))
        writer.writeheader()
        writer.writerows(batch)
    counts = {
        str(line): sum(not r["agrees"] for r in batch if r["line"] == line)
        for line in (False, True)
    }
    failed = [i for i, r in enumerate(points) if not r["agrees"]]
    report = dict(
        stage=args.stage,
        revision=rev,
        abstract_sha256=hashlib.sha256(
            Path(abstract.__file__).read_bytes()
        ).hexdigest(),
        python=sys.version.split()[0],
        versions={
            x: importlib.metadata.version(x)
            for x in (
                "numpy",
                "pandas",
                "linopy",
                "highspy",
                "xarray",
                "scipy",
                "pypsa",
            )
        },
        direct_results=points,
        direct_mismatch_indices=failed,
        compared_snapshots=len(batch),
        mismatches_by_line_presence=counts,
    )
    (out / f"{args.stage}-points.json").write_text(json.dumps(report, indent=2) + "\n")
    print(
        f"{args.stage}: 8 direct, mismatched indices {failed}. {len(batch)} snapshots, mismatches by line presence {counts}."
    )
    assert len(batch) == 714
    assert failed == ([1, 3] if args.stage == "before" else [])
    assert counts == {"False": 204 if args.stage == "before" else 0, "True": 0}


if __name__ == "__main__":
    main()
