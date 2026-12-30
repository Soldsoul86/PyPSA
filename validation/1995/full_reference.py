import numpy as np
import json
import gc
import sys
from pathlib import Path
from grid_inputs import HASH, read
from reference import Reference

out = Path(sys.argv[1])
out.mkdir(exist_ok=True, parents=True)
for name in HASH:
    n = read(name)
    ref = Reference(n, np.arange(len(n.snapshots)))
    rows = {}
    for rev in ("base", "fix"):
        d = np.load(Path(sys.argv[2]) / rev / (name + "_full.npz"))
        rows[rev] = ref.replay(d)
        print(name, rev, rows[rev], flush=True)
    rows["scipy"] = ref.optimum()
    print(name, rows["scipy"], flush=True)
    (out / (name + "_full.json")).write_text(json.dumps(rows, indent=2) + "\n")
    del ref, n
    gc.collect()
