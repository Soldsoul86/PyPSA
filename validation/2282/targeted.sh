#!/usr/bin/env bash
set -euo pipefail
# Run from the checkout with an environment containing this checkout of PyPSA.
here="$(cd "$(dirname "$0")" && pwd)"
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 MPLBACKEND=Agg
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 POLARS_MAX_THREADS=2 NUMEXPR_NUM_THREADS=1 PYTHONHASHSEED=0
python - <<'PY'
from pathlib import Path
import pypsa
from pypsa.optimization import abstract
for p in (pypsa,abstract):
    print(Path(p.__file__))
    assert Path(p.__file__).resolve().is_relative_to(Path.cwd())
print(pypsa.__version__)
PY
python -m pytest -v --tb=short "$@" test/test_sclopf_unit_outages.py test/test_sclopf_scigrid.py test/test_lpf_ac_dc.py::test_lpf_contingency_unaffected_subnetwork test/test_optimization_scaling.py::test_security_constrained_objective_scaling "$here/test_single_bus_response.py"
