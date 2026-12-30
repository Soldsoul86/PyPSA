#!/bin/bash
set -euo pipefail
cd "$1"
shift
python -m pytest -q --tb=short -rs --disable-warnings "$@" test/{test_lopf_unit_commitment,test_lopf_modularity,test_lopf_multiinvest,test_lopf_ramp_costs,test_lopf_rolling_horizon,test_lopf_storage,test_lopf_process,test_lopf_multilink,test_lopf_basic_constraints,test_lopf_varying_inputs,test_lopf_activity_mask,test_committable_extendable,test_network,test_network_index,test_io,test_stochastic,test_optimization_common,test_snapshot_weightings}.py
