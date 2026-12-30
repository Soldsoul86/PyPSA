"""Independent, fixed-capacity, hourly DC dispatch LP for the three supplied datasets.

No call to PyPSA optimisation, power flow, admittance, or linopy. Read network
tables only. Solve explicit angle equations, not PyPSA's cycle formulation.
"""

import numpy as np
from scipy import sparse as sp
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import splu
from scipy.optimize import linprog


def peak(x):
    return float(np.max(x, initial=0.0))


def cols(table, attr, times):
    # Start from static values and overlay only the supplied time series.
    x = np.tile(table.static[attr].to_numpy(dtype=float), (len(times), 1))
    d = table.dynamic.get(attr)
    if d is not None and len(d.columns):
        j = table.static.index.get_indexer(d.columns)
        assert (j >= 0).all()
        x[:, j] = d.iloc[times].to_numpy()
    assert np.isfinite(x).all()
    return x


class Reference:
    def __init__(self, n, times, initial=None):
        import pandas as pd

        times = np.asarray(times)
        self.times = times
        self.n = n
        T = len(times)
        buses = n.c.buses.static
        nb = len(buses)
        gen = n.c.generators
        link = n.c.links
        loads = n.c.loads
        su = n.c.storage_units
        ln, tr = n.c.lines, n.c.transformers
        g, h, s = gen.static, link.static, su.static
        ng, nh, ns = len(g), len(h), len(s)
        assert len(n.c.stores.static) == 0 and len(n.global_constraints) == 0
        assert (
            n.snapshot_weightings.eq(1.0).all().all() and (buses.carrier == "AC").all()
        )
        for tab in [g, h, s]:
            assert not tab.p_nom_extendable.any() and tab.active.all()
            assert (tab.marginal_cost_quadratic == 0).all()
        assert (
            (g.sign == 1).all()
            and (loads.static.sign == -1).all()
            and (s.sign == 1).all()
        )
        assert not g.committable.any() and not h.committable.any()
        assert (s.standing_loss == 0).all() and (s.spill_cost == 0).all()
        assert (s.marginal_cost_storage == 0).all()

        def D(c, a):
            return cols(c, a, times)

        def inc(bus):
            j = buses.index.get_indexer(bus)
            assert (j >= 0).all()
            return sp.csr_matrix(
                (np.ones(len(j)), (j, np.arange(len(j)))), shape=(nb, len(j))
            )

        branches = pd.concat([ln.static, tr.static])
        assert not branches.s_nom_extendable.any() and branches.active.all()
        A = inc(branches.bus0) - inc(branches.bus1)
        _, zones = connected_components(abs(A) @ abs(A).T, directed=False)
        keep = np.ones(nb, dtype=bool)
        keep[np.unique(zones, return_index=True)[1]] = False
        self.keep = keep
        k = keep.sum()
        lx = (
            ln.static.type.map(n.c.line_types.static.x_per_length)
            * ln.static.length
            / ln.static.num_parallel
        )
        assert (tr.static.type == "").all()
        x = np.r_[
            lx.fillna(ln.static.x) / ln.static.bus0.map(buses.v_nom) ** 2,
            tr.static.x * tr.static.tap_ratio / tr.static.s_nom,
        ]
        assert np.isfinite(x).all() and (x > 0).all()
        shift = np.deg2rad(np.r_[np.zeros(len(ln.static)), tr.static.phase_shift]) / x
        Y = sp.diags(1 / x, shape=(len(x), len(x)))
        # angles measured in milliradians for scaling
        F = (Y @ A.T[:, keep]) / 1000
        self.flow = F
        self.shift = shift
        lap = A @ F
        self.factor = splu(lap[keep].tocsc()) if k else None
        lim = np.hstack(
            [D(c, "s_max_pu") * c.static.s_nom.to_numpy() for c in (ln, tr)]
        )
        load = D(loads, "p_set") @ inc(loads.static.bus).T
        eff = D(link, "efficiency")
        assert np.allclose(eff, 1.0)
        self.eff = eff
        p = inc(s.bus)
        self.B = sp.hstack(
            [inc(g.bus), inc(h.bus1) - inc(h.bus0), p, -p, sp.csr_matrix((nb, 2 * ns))],
            format="csr",
        )
        self.demand = load - (A @ shift)
        balance = sp.hstack([self.B, -lap], format="csr")
        self.width = balance.shape[1]
        identity = sp.eye(T, format="csr")

        def repeat(a):
            return sp.kron(identity, a, format="csr")

        I_s = sp.eye(ns)
        storage = sp.hstack(
            [
                sp.csr_matrix((ns, ng + nh)),
                sp.diags(1 / s.efficiency_dispatch.to_numpy()),
                -sp.diags(s.efficiency_store.to_numpy()),
                I_s,
                I_s,
                sp.csr_matrix((ns, k)),
            ]
        )
        sel = sp.eye(self.width, format="csr")[ng + nh + 2 * ns : ng + nh + 3 * ns]
        cyclic = s.cyclic_state_of_charge.to_numpy()
        back = sp.eye(T, k=-1, format="csr")
        wrap = sp.csr_matrix(([1.0], ([0], [T - 1])), shape=(T, T))
        e = (
            repeat(storage)
            - sp.kron(back, sel, format="csr")
            - sp.kron(wrap, sp.diags(cyclic.astype(float)) @ sel, format="csr")
        )
        inflow = D(su, "inflow")
        rhs = inflow.copy()
        rhs[0] += np.where(cyclic, 0.0, s.state_of_charge_initial)
        self.eq = sp.vstack([repeat(balance), e], format="csr")
        self.rhs = np.r_[self.demand.ravel(), rhs.ravel()]
        gmax = g.p_nom.to_numpy()
        assert (D(gen, "p_min_pu") == 0).all()
        lower = np.hstack(
            [
                np.zeros((T, ng)),
                D(link, "p_min_pu") * h.p_nom.to_numpy(),
                np.zeros((T, 4 * ns)),
                np.full((T, k), -np.inf),
            ]
        )
        upper = np.hstack(
            [
                D(gen, "p_max_pu") * gmax,
                D(link, "p_max_pu") * h.p_nom.to_numpy(),
                D(su, "p_max_pu") * s.p_nom.to_numpy(),
                -D(su, "p_min_pu") * s.p_nom.to_numpy(),
                np.tile((s.p_nom * s.max_hours).to_numpy(), (T, 1)),
                inflow,
                np.full((T, k), np.inf),
            ]
        )
        assert not np.isnan(upper).any()
        self.lb = lower.ravel()
        self.ub = upper.ravel()
        self.cost = np.hstack(
            [
                D(gen, "marginal_cost"),
                D(link, "marginal_cost"),
                D(su, "marginal_cost"),
                np.zeros((T, 3 * ns + k)),
            ]
        ).ravel()
        limits = []
        if len(branches):
            lines = repeat(
                sp.hstack([sp.csr_matrix((len(branches), self.width - k)), F])
            )
            limits.extend(
                [(lines, (lim + shift).ravel()), (-lines, (lim - shift).ravel())]
            )
        self.ramp = None
        caps = np.r_[g.p_nom, h.p_nom]
        rates = np.r_[g.ramp_limit_up, h.ramp_limit_up]
        assert np.allclose(
            rates, np.r_[g.ramp_limit_down, h.ramp_limit_down], equal_nan=True
        )
        ix = np.flatnonzero(np.isfinite(rates))
        if len(ix):
            kw = sp.eye(self.width, format="csr")[ix]
            bound = np.tile(caps[ix] * rates[ix], (T, 1))
            step = identity - back
            offset = np.zeros_like(bound)
            if initial is None:
                step = step[1:]
                bound = bound[1:]
                offset = offset[1:]
            else:
                offset[0] = initial[ix]
            changes = sp.kron(step, kw, format="csr")
            self.ramp = (changes, offset.ravel(), bound.ravel())
            limits.extend(
                [
                    (changes, (bound + offset).ravel()),
                    (-changes, (bound - offset).ravel()),
                ]
            )
        self.le = (
            sp.vstack([a for a, b in limits], format="csr")
            if limits
            else sp.csr_matrix((0, len(self.lb)))
        )
        self.cap = np.concatenate([b for a, b in limits]) if limits else np.array([])

    def replay(self, d):
        assert np.array_equal(d["indices"], self.times)
        raw = np.hstack(
            [
                d[key]
                for key in (
                    "Generator_p",
                    "Link_p0",
                    "StorageUnit_p_dispatch",
                    "StorageUnit_p_store",
                    "StorageUnit_state_of_charge",
                    "StorageUnit_spill",
                )
            ]
        )
        inj = raw @ self.B.T - self.demand
        th = (
            self.factor.solve(inj[:, self.keep].T).T
            if self.factor
            else np.zeros((len(raw), 0))
        )
        x = np.hstack([raw, th]).ravel()
        assert len(x) == len(self.cost) and np.isfinite(x).all()
        residual = abs(self.eq @ x - self.rhs)
        eq = peak(residual)
        bounds = max(peak(x - self.ub), peak(self.lb - x))
        thermal = peak(
            abs(
                (th @ self.flow.T - self.shift)
                - np.hstack([d["Line_p0"], d["Transformer_p0"]])
            )
        )
        converter = peak(abs(d["Link_p1"] + d["Link_p0"] * self.eff))
        ramp = np.array([])
        if self.ramp:
            diff, start, lim = self.ramp
            ramp = abs(diff @ x - start) - lim
        value = float(self.cost @ x)
        shed = float(
            d["Generator_p"][:, self.n.c.generators.static.carrier.eq("load")].sum()
        )
        return dict(
            objective=float(d["objective"]),
            cost_error=abs(value - float(d["objective"])),
            eq_max=eq,
            box_max=bounds,
            flow_error=thermal,
            link_error=converter,
            ramp_count=len(ramp),
            ramp_violations=int((ramp > 1e-4).sum()),
            ramp_excess=peak(ramp),
            binding=int((abs(ramp) <= 1e-5).sum()),
            shed=shed,
            inequality_max=peak(self.le @ x - self.cap),
        )

    def optimum(self):
        opt = linprog(
            self.cost,
            self.le,
            self.cap,
            self.eq,
            self.rhs,
            bounds=np.column_stack([self.lb, self.ub]),
            method="highs-ipm",
            options={"primal_feasibility_tolerance": 1e-7},
        )
        if not opt.success:
            raise RuntimeError((opt.status, opt.message))
        return float(opt.fun)

    def clarify(self):
        # Additional solver check with a separate interior-point implementation.
        import clarabel as cb

        # Eliminate fixed variables and express power in GW. This avoids
        # coincident upper/lower barrier constraints for unavailable units.
        active = self.ub > self.lb
        fixed = np.where(active, 0.0, self.lb)
        n = int(active.sum())
        eye = sp.eye(n, format="csr")
        lo, hi = np.isfinite(self.lb[active]), np.isfinite(self.ub[active])
        left = self.eq[:, active].tocsr()
        live = left.getnnz(axis=1) > 0
        rhs = self.rhs - self.eq @ fixed
        assert peak(abs(rhs[~live])) < 1e-6
        right = self.le[:, active].tocsr()
        have = right.getnnz(axis=1) > 0
        cap = self.cap - self.le @ fixed
        assert peak(-cap[~have]) < 1e-6
        A = sp.vstack([left[live], right[have], -eye[lo], eye[hi]], format="csc")
        b = (
            np.r_[rhs[live], cap[have], -self.lb[active][lo], self.ub[active][hi]]
            / 1000.0
        )
        cones = [
            cb.ZeroConeT(int(live.sum())),
            cb.NonnegativeConeT(int(len(b) - live.sum())),
        ]
        settings = cb.DefaultSettings()
        settings.verbose = False
        settings.max_threads = 1
        settings.tol_gap_rel = 1e-9
        settings.tol_feas = 1e-9
        q = self.cost[active]
        sol = cb.DefaultSolver(sp.csc_matrix((n, n)), q, A, b, cones, settings).solve()
        if str(sol.status) not in ("Solved", "AlmostSolved"):
            raise RuntimeError(
                (str(sol.status), sol.obj_val * 1000, sol.r_prim, sol.r_dual)
            )
        return float(sol.obj_val * 1000 + self.cost @ fixed), str(sol.status)
