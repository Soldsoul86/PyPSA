#!/usr/bin/env bash
# Use a fresh Python 3.12 environment with the dependencies in README.md.
set -euo pipefail
cd "$(dirname "$0")"
out="$(mktemp -d)"
echo "Output directory $out"
base=715ffe853adb176d95b4e0f955997d8e32e9c6df
fix=288b0e93a6c07a48caf4ac7c6e7013a8eaca0989
git init -q "$out/base"
git -C "$out/base" fetch --depth=2 https://github.com/Soldsoul86/PyPSA.git "$fix"
test "$(git -C "$out/base" rev-parse "$fix^")" = "$base"
git -C "$out/base" checkout --detach "$base"
git -C "$out/base" worktree add --detach "$out/fix" "$fix"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 POLARS_MAX_THREADS=2 NUMEXPR_NUM_THREADS=1
export MPLBACKEND=Agg PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
export DATA="${DATA:-$out/data}"
mkdir -p "$out/results"
export PYTHONPATH="$out/fix"
(cd "$out/fix" && python -m pytest -q test/test_optimization_history.py)
python legacy_proof.py "$out/base" "$out/fix" > "$out/results/legacy_results.json"
python download.py
for rev in base fix; do
    export PYTHONPATH="$out/$rev"
    python -c 'import os, pathlib, pypsa; assert pathlib.Path(pypsa.__file__).resolve().parent.parent==pathlib.Path(os.environ["PYTHONPATH"]).resolve()'
    python grid_inputs.py "$out/runs/$rev"
    python grid_runs.py "$out/runs/$rev"
    python sensitivity.py "$out/results" "$rev"
    label="$rev"
    if [[ "$rev" == fix ]]; then label=core; fi
    python compression.py "$out/results/compression_$label.json"
done
python limits.py "$out/results" "$out/runs"
python window_reference.py "$out/results" "$out/runs"
python full_reference.py "$out/results" "$out/runs"
python check_results.py "$out/results"
if [[ "${UPSTREAM:-0}" = 1 ]]; then
    bash upstream.sh "$out/fix" test/test_optimization_history.py
fi
