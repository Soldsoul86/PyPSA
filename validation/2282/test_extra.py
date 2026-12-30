"""Additional edge cases for the patched checkout. Kept out of the small PR diff."""

import pandas as pd
import pytest
import pypsa

GEN = pd.MultiIndex.from_tuples([("Generator", "A")])
LINK = pd.MultiIndex.from_tuples([("Link", "L")])


def single(backup=40):
    n = pypsa.Network()
    n.add("Bus", "x")
    n.add("Generator", "A", bus="x", p_nom=100, marginal_cost=1)
    n.add("Generator", "B", bus="x", p_nom=backup, marginal_cost=10)
    n.add("Load", "d", bus="x", p_set=60)
    return n


def secure(n, outages=GEN, weights="p_nom", **kwargs):
    return n.optimize.optimize_security_constrained(
        outages=outages,
        slack_weights=weights,
        limit_response=True,
        solver_name="highs",
        **kwargs,
    )[1]


@pytest.mark.parametrize(
    ("backup", "minimum", "expected"),
    [(40, 0, "infeasible"), (60, 0, "optimal"), (60, 0.1, "infeasible")],
)
def test_lossy_link_only(backup, minimum, expected):
    n = single(backup)
    n.add("Bus", "y")
    n.c.generators.static.loc["A", "bus"] = "y"
    n.c.generators.static.loc["A", "p_min_pu"] = minimum
    n.add("Link", "L", bus0="y", bus1="x", p_nom=100, efficiency=0.8)
    # With L down, A must reach zero and B must replace the 60 MW delivered.
    assert secure(n, LINK) == expected
    if expected == "optimal":
        assert n.c.links.dynamic.p0["L"].iloc[0] == pytest.approx(75)


@pytest.mark.parametrize(("backup", "expected"), [(40, "infeasible"), (60, "optimal")])
def test_stochastic(backup, expected):
    n = single(backup)
    n.set_scenarios({"s1": 0.5, "s2": 0.5})
    assert secure(n) == expected


def test_extendable_backup():
    n = single(0)
    n.c.generators.static.loc["B", "p_nom_extendable"] = True
    n.c.generators.static.loc["B", "capital_cost"] = 3.0
    assert secure(n, weights={"B": 1}) == "optimal"
    assert n.c.generators.static.loc["B", "p_nom_opt"] == pytest.approx(60)


@pytest.mark.parametrize(("backup", "expected"), [(40, "infeasible"), (60, "optimal")])
def test_line_only_in_second_period(backup, expected):
    n = single(backup)
    n.add("Bus", "y")
    n.add("Generator", "C", bus="y", p_nom=100, marginal_cost=20)
    n.add("Line", "new", bus0="x", bus1="y", x=1, s_nom=200, build_year=2030)
    n.set_investment_periods([2020, 2030])
    # C cannot help before the line is built. Both periods need secure dispatch.
    assert secure(n, multi_investment_periods=True) == expected


@pytest.mark.parametrize(
    ("weights", "message"),
    [
        (None, "require .*slack_weights"),
        ({"A": 1}, "can balance the outage"),
        ({"B": -1}, "must not be negative"),
    ],
)
def test_invalid_weights(weights, message):
    with pytest.raises(ValueError, match=message):
        secure(single(), weights=weights)


def test_no_outages_uses_normal_dispatch():
    n = single()
    assert n.optimize.optimize_security_constrained(limit_response=True) == (
        "ok",
        "optimal",
    )
    assert n.objective == pytest.approx(60)
    assert all("security" not in k for k in n.model.constraints)
