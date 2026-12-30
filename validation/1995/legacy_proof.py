"""Check indistinguishable histories and migration between two local PyPSA checkouts.

Run with the PyPSA dependencies installed. No network data or web access needed.
python legacy_proof.py path/to/unmodified path/to/patched
"""

import hashlib
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def worker(code, root, which, stage):
    sys.path.insert(0, str(code))
    import pypsa

    assert Path(pypsa.__file__).resolve().parent.parent == code
    logging.disable(logging.WARNING)
    options = dict(
        solver_name="highs",
        io_api="direct",
        solver_options={"output_flag": False, "threads": 1},
    )
    cases = {"zero": (0, 0), "gap": (4, 0), "nonzero": (0, 25)}
    results = {}
    if stage == "write":
        for name, (start, demand) in cases.items():
            out = root / which / name
            out.mkdir(parents=True)
            n = pypsa.Network(snapshots=range(6))
            n.add("Bus", "b")
            n.add("Load", "d", bus="b", p_set=[demand, demand, 100, 100, 0, 0])
            n.add(
                "Generator",
                "base",
                bus="b",
                p_nom=100,
                p_init=100,
                marginal_cost=0,
                ramp_limit_up=0.1,
            )
            n.add("Generator", "peak", bus="b", p_nom=100, marginal_cost=100)
            assert n.optimize(n.snapshots[start : start + 2], **options)[1] == "optimal"
            n.export_to_csv_folder(out / "csv")
            n.export_to_netcdf(out / "history.nc")
            assert n.optimize(n.snapshots[2:4], **options)[1] == "optimal"
            results[name] = n.c.generators.dynamic.p["base"].iloc[2:4].tolist()
    else:
        for writer in ("old", "core"):
            for name in cases:
                for fmt in ("csv", "history.nc"):
                    n = pypsa.Network(root / writer / name / fmt)
                    assert n.snapshots.tolist() == list(range(6))
                    assert n.optimize(n.snapshots[2:4], **options)[1] == "optimal"
                    power = n.c.generators.dynamic.p["base"]
                    results[f"{writer}/{name}/{fmt}"] = power.iloc[2:4].tolist()
        if which == "core":
            for name, initial in (("zero", 0), ("nonzero", 25)):
                for fmt in ("csv", "history.nc"):
                    n = pypsa.Network(root / "old" / name / fmt)
                    n.c.generators.static.at["base", "p_init"] = initial
                    assert n.optimize(n.snapshots[2:4], **options)[1] == "optimal"
                    power = n.c.generators.dynamic.p["base"]
                    results[f"explicit/{name}/{fmt}"] = power.iloc[2:4].tolist()
    (root / (which + stage + ".json")).write_text(json.dumps(results))


def run(old, core):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        report = {}
        for stage in ("write", "read"):
            for tag, code in (("old", old), ("core", core)):
                subprocess.run(
                    [sys.executable, __file__, "worker", str(code), tmp, tag, stage],
                    check=True,
                    cwd=root,
                    env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
                    stdout=subprocess.DEVNULL,
                )
                report[tag + stage] = json.loads(
                    (root / (tag + stage + ".json")).read_text()
                )
        zero = root / "old" / "zero"
        gap = root / "old" / "gap"

        def contents(path):
            return {
                f.name: f.read_bytes() for f in (path / "csv").iterdir() if f.is_file()
            }

        csv_equal = contents(zero) == contents(gap)
        a, b = ((p / "history.nc").read_bytes() for p in (zero, gap))
        report["old_csv_files"] = sorted(contents(zero))
        report["old_csv_all_equal"] = csv_equal
        report["old_nc_sha256"] = [hashlib.sha256(data).hexdigest() for data in (a, b)]
        report["old_nc_bytes_equal"] = a == b
        assert csv_equal
        # Some HDF5 libraries add creation timestamps. Report the byte comparison
        # as observed and check the decoded datasets independently as well.
        import xarray as xr

        with (
            xr.open_dataset(zero / "history.nc") as x,
            xr.open_dataset(gap / "history.nc") as y,
        ):
            xr.testing.assert_identical(x, y)
        report["old_nc_datasets_identical"] = True
        expected = {"gap": [100, 100], "zero": [10, 20], "nonzero": [35, 45]}
        assert report["corewrite"] == expected
        for label, actual in report["coreread"].items():
            writer, case, fmt = label.split("/")
            assert actual == ([100, 100] if writer == "old" else expected[case])
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable Python assertions to run this test.")
    if sys.argv[1] == "worker":
        worker(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], sys.argv[5])
    else:
        run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
