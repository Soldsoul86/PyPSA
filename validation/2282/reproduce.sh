#!/usr/bin/env bash
# Work in a new directory and use the immutable commits listed in README.md.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
tmp="$(mktemp -d)"
printf 'New results will be in %s/evidence\n' "$tmp"
cp "$here"/*.py "$here"/constraints.txt "$here"/targeted.sh "$tmp/"
base=c45a462f1e55f6c2a67e728a1e18caa57c1c8a95
fix=a0dc537bae7a4990ad5af3cc34e4d6a41ddb3674
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 POLARS_MAX_THREADS=2 NUMEXPR_NUM_THREADS=1 PYTHONHASHSEED=0
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 MPLBACKEND=Agg XDG_CACHE_HOME="$tmp/cache"
export GIT_TERMINAL_PROMPT=0
unset PYTHONPATH PYTHONOPTIMIZE
git init -q "$tmp/PyPSA"
cd "$tmp/PyPSA"
git fetch --no-tags --depth=182 https://github.com/Soldsoul86/PyPSA.git "$fix"
git fetch --no-tags --depth=1 https://github.com/PyPSA/PyPSA.git refs/tags/v1.4.0:refs/tags/v1.4.0
test "$(git rev-parse "$fix^")" = "$base"
git checkout -q --detach "$base"
python3.12 -m venv "$tmp/venv"
export PATH="$tmp/venv/bin:$PATH"
python -m pip install -c "$tmp/constraints.txt" -e . pytest
python -m pip check
python "$tmp/download.py"
python "$tmp/validate.py" before "$tmp/evidence"
python "$tmp/checks.py" "$tmp/evidence/before-exact.json"
python "$tmp/grids.py" original
git checkout -q --detach "$fix"
python "$tmp/validate.py" after "$tmp/evidence"
python "$tmp/checks.py" "$tmp/evidence/after-exact.json"
python "$tmp/grids.py" core
python "$tmp/ordered.py"
bash "$tmp/targeted.sh" "$tmp/test_extra.py" test/test_committable_extendable.py test/test_lopf_unit_commitment.py | tee "$tmp/tests.log"
python "$tmp/summarize.py" "$tmp/evidence" "$tmp/tests.log" > "$tmp/results.json"
printf 'Summary in %s/results.json\n' "$tmp"
