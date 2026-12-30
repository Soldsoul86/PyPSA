"""Download published examples, or copy a user's exact cached files, with digest verification."""

import hashlib
import os
from pathlib import Path
from urllib.request import urlopen
from grids import fingerprints, here, pypsa

target = here / "data"
target.mkdir(exist_ok=True)
local = os.environ.get("OUTAGE_TEST_DATA")
for name, digest in fingerprints.items():
    file = name + ".nc"
    if local:
        data = (Path(local) / file).read_bytes()
    else:
        version = "v1.4.0" if name == "scigrid_de" else "latest"
        url = f"https://data.pypsa.org/networks/examples/{version}/{file}"
        with urlopen(url, timeout=120) as f:
            data = f.read()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(
            f"{name} has changed. Supply the recorded version via OUTAGE_TEST_DATA."
        )
    (target / file).write_bytes(data)
    if name == "scigrid_de":
        cache = pypsa.examples._cache_root() / "v1.4.0" / file
        cache.parent.mkdir(exist_ok=True, parents=True)
        cache.write_bytes(data)
    print(file, digest)
