# SPDX-FileCopyrightText: PyPSA Contributors
#
# SPDX-License-Identifier: MIT
"""Independent checks for PyPSA/PyPSA#2282."""

import pandas as pd
import pytest

import pypsa


def make_network(backup_mw, demand, with_line):
    n = pypsa.Network()
    n.add("Bus", "supply", v_nom=220)
    if with_line:
        n.add("Bus", "delivery", v_nom=220)
        n.add("Line", "wire", bus0="supply", bus1="delivery", s_nom=200, x=1.0)
    n.add("Load", "load", bus="delivery" if with_line else "supply", p_set=demand)
    n.add("Generator", "A", bus="supply", p_nom=100, marginal_cost=1)
    n.add("Generator", "B", bus="supply", p_nom=backup_mw, marginal_cost=10)
    return n


def solve(n, *, enforce, weights="p_nom"):
    return n.optimize.optimize_security_constrained(
        outages=pd.MultiIndex.from_tuples([("Generator", "A")]),
        slack_weights=weights,
        limit_response=enforce,
        solver_name="highs",
    )


@pytest.mark.parametrize("with_line", [False, True], ids=["one_bus", "with_line"])
@pytest.mark.parametrize(
    ("capacity", "enforce", "condition"),
    [(40, False, "optimal"), (40, True, "infeasible"), (60, True, "optimal")],
)
def test_response_capacity(capacity, enforce, condition, with_line):
    """A nonbinding line must not change the backup capacity requirement."""
    n = make_network(capacity, 60, with_line)
    status, term = solve(n, enforce=enforce)
    assert term == condition
    if term == "optimal":
        assert status == "ok"
        p = n.c.generators.dynamic.p.iloc[0]
        assert [p["A"], p["B"]] == pytest.approx([60, 0], abs=1e-6)
        if enforce:
            assert p["B"] + p["A"] <= capacity + 1e-6


@pytest.mark.parametrize("with_line", [False, True], ids=["one_bus", "with_line"])
def test_response_changes_dispatch(with_line):
    """A feasible case where equal shares constrain the least-cost dispatch."""
    n = make_network(30, 100, with_line)
    n.add("Generator", "C", bus="supply", p_nom=100, marginal_cost=20)
    weights = pd.Series({"A": 1.0, "B": 1.0, "C": 1.0})
    assert solve(n, enforce=True, weights=weights) == ("ok", "optimal")
    p = n.c.generators.dynamic.p.iloc[0]
    assert p.loc[["A", "B", "C"]].tolist() == pytest.approx([60, 0, 40], abs=1e-6)
    assert n.objective == pytest.approx(860.0)
    assert p["B"] + 0.5 * p["A"] == pytest.approx(30.0)
    assert p["C"] + 0.5 * p["A"] == pytest.approx(70.0)
