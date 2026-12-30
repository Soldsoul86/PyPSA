# Partial optimization history in PyPSA

Local validation for [PyPSA #1995](https://github.com/PyPSA/PyPSA/issues/1995) comparing [715ffe8](https://github.com/PyPSA/PyPSA/commit/715ffe853adb176d95b4e0f955997d8e32e9c6df) with [288b0e9](https://github.com/Soldsoul86/PyPSA/commit/288b0e93a6c07a48caf4ac7c6e7013a8eaca0989). AI-assisted code, tests and write-up.

## Shortest check

From the patched checkout, run `python -m pytest -q test/test_optimization_history.py`. Six of the nine cases failed on the base revision. All nine passed on the patch, including with the sparse Linopy backend and future options enabled. The same patch applied to [#2319 at 68d3cbf](https://github.com/PyPSA/PyPSA/pull/2319). All nine cases and that branch’s six new export cases passed. On the patched base revision, the targeted suite had 775 passes including these nine and 39 skips. Of those, 35 were file comparisons disabled for stability on this interpreter and four were pandapower cases skipped with pandas 3.1.

## Why the marker matters

Take a 100 MW generator with a 10 MW upward ramp limit and an initial value of 100 MW. Demand is zero except in hours 2 and 3, when it is 100 MW. Zero-based hours are used throughout. The generator has zero marginal cost in this control.

| First solve | Required output in hours 2 and 3 | After CSV or NetCDF reload with the patch |
|---|---|---|
| Hours 0 and 1, solved at zero | 10, 20 MW | 10, 20 MW |
| Hours 4 and 5, leaving hour 1 unsolved | 100, 100 MW | 100, 100 MW |

Unpatched exports of these two histories had identical bytes, including all eight CSV-folder files and the NetCDF file. See [the paired export test](legacy_proof.py) and [results](results/legacy_results.json). Binary equality may vary with the HDF5 library. The test also compares decoded datasets.

**Resuming older files.** An unmarked file uses initial attributes, even when some output rows contain genuine nonzero dispatch. Supply the last known dispatch as `p_init` and set `up_time_before` or `down_time_before` where relevant. A 25 MW prior dispatch gave 35 and 45 MW after supplying that value. Without it the original 100 MW input gave 100 and 100 MW. If history is unknown, re-solve from a known starting point, then save with the patched version. Simply re-exporting the old file cannot recover the history. Separate storage solves still need their own initial energy.

## Grid checks

| Comparison | Base | Patch |
|---|---:|---:|
| Window costs outside reference tolerance, 56 cases | 12 | 0 |
| Initial ramp violations with explicit starting values, 449 checks | 21 | 0 |
| Inter-hour violations in uninterrupted runs, 46,231 checks | 0 | 0 |

The uninterrupted schedules were unchanged across 24 hours of SciGRID-DE, 96 of the PyPSA-Eur British Isles example and 336 of the European bidding zones example. Of the 21 initial violations, 19 were generator rows and two were link rows representing the same corridor. The 56 cases reuse some schedules and include controls, reloads, overlapping windows, different ramp limits and eight supplementary runs. These are simulations. The examples had no ramp limits set.

[Inputs and hashes](grid_inputs.py) include [PyPSA-Eur ramp assumptions](https://github.com/PyPSA/pypsa-eur/blob/d2824381b76b30d3a2ad8049d51a3c46089752fb/data/unit_commitment.csv). The GB–Ireland link uses 300 MW/h from a historical [EirGrid/SONI](https://cms.eirgrid.ie/sites/default/files/publications/S2-LFC-Block-Operational-Agreement-for-Ireland-and-Northern-Ireland-29.09.2022.pdf) assumption. Two opposing Germany–Norway rows share a [historical 600 MW/h allowance](https://www.statnett.no/for-aktorer-i-kraftbransjen/nyhetsarkiv/development-of-ramping-restrictions-for-hvdc-cables/) equally. A sensitivity uses one row with the full allowance.

The [independent linear model](reference.py) uses the same input tables and explicit bus-angle equations. SciPy/HiGHS solves this formulation. Clarabel cross-checks the window costs. Relative cost tolerance is 1e-7 with a 0.001 absolute floor. The feasibility tolerance is 1e-4. The checks cover linear power flow with fixed capacities.

## File sizes

After a six-hour prefix, retaining default-valued history increased storage by the following percentages. Each ZIP figure compares a zipped patched export with a zipped baseline export.

| Dataset | CSV | CSV in ZIP | NetCDF | NetCDF in ZIP |
|---|---:|---:|---:|---:|
| SciGRID-DE | 5.18% | 0.63% | 2.33% | 1.16% |
| British Isles | 10.93% | 0.74% | 3.85% | 1.73% |
| European bidding zones | 3.05% | 0.07% | 0.25% | 0.25% |

[Compression checks](compression.py) verified byte-for-byte recovery of archived exports. Use normal files for active runs and unzip archives before importing. NetCDF already uses zlib level 4 at this revision. Raising it to 9 saved less than 1% of patched file size here. The next six hours had identical dispatch and costs at both levels.

## Reproduction

From this directory, `python check_results.py` checks the [saved numbers](results) with the standard library. For a fresh calculation, use Python 3.12 in a new environment with Git and internet access. The wheel provides dependencies and package metadata. The driver imports the two pinned source checkouts and checks the input hashes. Use DATA to point at local copies if the floating example URLs change. Set UPSTREAM=1 to include the wider test suite. The driver collects the steps run individually during validation.

```bash
python -m pip install -c constraints.txt pypsa==1.4.0 pytest clarabel tables openpyxl python-calamine
bash reproduce.sh
```
