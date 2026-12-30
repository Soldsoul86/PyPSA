# Response limits in PyPSA/PyPSA#2282

This folder contains the independent checks for [PyPSA/PyPSA#2282](https://github.com/PyPSA/PyPSA/pull/2282). The [proposed fix](https://github.com/Soldsoul86/PyPSA/commit/a0dc537bae7a4990ad5af3cc34e4d6a41ddb3674) applies to [c45a462](https://github.com/AoufNihed/PyPSA/commit/c45a462f1e55f6c2a67e728a1e18caa57c1c8a95). The code changes and regression tests are confined to that single commit. This validation branch is for reproduction only.

## Two small examples

1. A single bus needs 60 MW. After its main generator trips, only a 40 MW generator remains. With `limit_response=True`, the original implementation accepts this schedule when no passive branches exist. Adding a nonbinding line changes the result. The fix rejects both arrangements and accepts both with a 60 MW backup.
2. A cheap generator can meet 60 MW at unit cost 1. The two backups have capacities of 20 and 80 MW in one scenario, 60 and 40 MW in the other. Both pairs can cover the trip in proportion to their own capacities. On a network with a line, the original objective changes from 105 to 313.33 if the scenarios are reversed. Computing the shares per scenario gives 60 in either order.

## Results

All 182 targeted tests passed locally with HiGHS. The remaining checks use separate calculations of expected dispatch or post-trip feasibility. Counts below describe different experiments and should be read individually.

| Check | Cases | Disagreements before | Disagreements after |
|---|---:|---:|---:|
| Closed-form dispatch | 714 | 204 | 0 |
| Exact three-generator dispatch with varying bounds | 80 | 30 | 0 |
| SciGRID-DE, 24 hours, one generator | 24 | 0 | 0 |
| PyPSA-Eur British Isles, 96 hours, one generator and one link separately | 192 | 0 | 0 |
| PyPSA-Eur European bidding zones, 336 hours, one generator and one link separately | 672 | 336 | 0 |

[Machine-readable results](results.json) include the two revisions, source hashes, control cases, per-event counts and numerical residuals. The full-horizon comparison has **888 outage-hour checks**. In 762 checks before and 426 after, the tripped asset carried power above 0.0001 MW. Neither schedule shed load in these runs.

All 336 observed grid failures involved loss of the single `DE00-FR00-DC` link record. Under this response policy the corrected schedule left it idle. This result depends on the selected backup generators. It does not estimate the probability of a real interconnector failure.

For a separate active-transfer check, [ordered.py](ordered.py) fixes that link at 1,000 MW with the opposite record at zero, using German coal and French CCGT for response. In the British Isles it fixes a link at 100 MW. Both experiments vary efficiency from 95% to 98% between scenarios. On SciGRID-DE the largest gas unit is derated by 40% in one scenario and variable capacities are set to their two-hour available minimum. Each experiment uses the two highest-load hours. In both orders, all three joint objectives matched the means of the stand-alone solves within 0.0001 model units. Each tripped asset carried power in both hours.

## How the checks work

- [validate.py](validate.py) varies demand and available backup across two layouts. A third, expensive generator keeps its output fixed after the trip. Its optimal dispatch is `max(demand - backup capacity, 0)`.
- [checks.py](checks.py) uses exact fractions to enumerate feasible vertices for three generators and three independent trips per operating point. It also tests topology changes, reversed scenarios and fixed-weight controls.
- [grids.py](grids.py) reads the dispatch and resolved network parameters, removes the affected injections and rebalances each island using surviving gas and oil generators weighted by nameplate capacity. Artificial load-shedding generators receive no weight. It builds its own sparse incidence matrix, finds connected components and solves for bus angles using SciPy, including transformer taps and phase shifts. It verifies base flows first and then tests nodal balance, generator limits and passive branch ratings to 0.0001 MW. The zonal example has no passive branches. The checker never calls PyPSA's contingency factors or power-flow routines to decide feasibility.

These checks cover selected linear, lossless contingencies under fixed participation. They independently test the dispatch using the same input data. They cannot certify a live system or prove optimality on the large networks.

## Reproduce

Run from the validation branch on Linux with Git, Python 3.12 and internet access.

```bash
git clone --depth=1 --branch validation/2282-unit-response https://github.com/Soldsoul86/PyPSA.git review-2282
cd review-2282
bash validation/2282/reproduce.sh
```

The script uses a temporary checkout, a virtual environment and [pinned dependencies](constraints.txt). It prints the location of the fresh per-case CSV files and JSON results. [download.py](download.py) checks the SHA-256 digests of the [published example networks](https://docs.pypsa.org/latest/api/other/api-examples/). If a rolling URL changes, set `OUTAGE_TEST_DATA` to a directory containing the recorded files. Different solver versions and alternative optima can change individual schedules.

AI-assisted implementation and validation. The checks are independent mathematical calculations performed locally. External review is pending.
