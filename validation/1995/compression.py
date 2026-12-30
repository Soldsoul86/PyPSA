"""Size and restart checks on six-hour prefixes of the three example grids."""

import json
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

import numpy as np
import pypsa
from grid_inputs import HASH, OPTIONS, read

settings = {"zlib": True, "complevel": 9}
report = {}
for name in HASH:
    n = read(name)
    assert n.optimize(n.snapshots[:6], **OPTIONS)[1] == "optimal"
    case = {"cost": n.objective, "network_snapshots": len(n.snapshots)}
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        n.export_to_netcdf(root / "default.nc")
        n.export_to_netcdf(root / "level9.nc", compression=settings)
        with ZipFile(root / "netcdf.zip", "w", compression=ZIP_DEFLATED) as z:
            z.write(root / "default.nc", "default.nc")
        with ZipFile(root / "netcdf.zip") as z:
            assert z.read("default.nc") == (root / "default.nc").read_bytes()
        case["nc_zip"] = (root / "netcdf.zip").stat().st_size
        n.export_to_csv_folder(root / "csv")
        files = sorted((root / "csv").iterdir())
        with ZipFile(root / "csv.zip", "w", compression=ZIP_DEFLATED) as z:
            for f in files:
                z.write(f, f.name)
        with ZipFile(root / "csv.zip") as z:
            assert z.testzip() is None
            z.extractall(root / "copy")
        assert all(
            f.read_bytes() == (root / "copy" / f.name).read_bytes() for f in files
        )
        case["csv"] = sum(f.stat().st_size for f in files)
        case["csv_zip"] = (root / "csv.zip").stat().st_size
        case["nc"] = (root / "default.nc").stat().st_size
        case["nc_level9"] = (root / "level9.nc").stat().st_size
        a = pypsa.Network(root / "default.nc")
        b = pypsa.Network(root / "level9.nc")
        assert n.snapshots.equals(a.snapshots) and a.snapshots.equals(b.snapshots)
        for c in a.components:
            for k, t in c.dynamic.items():
                assert t.equals(b.c[c.name].dynamic[k]), (c.name, k)
        if hasattr(n, "_optimized_snapshots"):
            assert (
                a._optimized_snapshots == b._optimized_snapshots == set(n.snapshots[:6])
            )
            for m in [a, b]:
                assert m.optimize(m.snapshots[6:12], **OPTIONS)[1] == "optimal"
            np.testing.assert_allclose(a.objective, b.objective, rtol=1e-10)
            for component, attr in [
                ("Generator", "p"),
                ("Link", "p0"),
                ("Line", "p0"),
                ("StorageUnit", "state_of_charge"),
            ]:
                assert (
                    a.c[component].dynamic[attr].equals(b.c[component].dynamic[attr])
                ), (component, attr)
            case["restart_cost_default"] = a.objective
            case["restart_cost_level9"] = b.objective
    report[name] = case
    print(name, case, flush=True)
Path(sys.argv[1]).write_text(json.dumps(report, indent=2) + "\n")
