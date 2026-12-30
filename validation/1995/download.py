"""Fetch the public example datasets. Verify exact bytes, including cached files."""

import hashlib
from urllib.request import urlopen
from grid_inputs import DATA, HASH

DATA.mkdir(exist_ok=True, parents=True)
for name, digest in HASH.items():
    path = DATA / (name + ".nc")
    tag = "v1.4.0" if name == "scigrid_de" else "latest"
    uri = f"https://data.pypsa.org/networks/examples/{tag}/{name}.nc"
    if path.exists():
        data = path.read_bytes()
    else:
        with urlopen(uri, timeout=180) as src:
            data = src.read()
    if hashlib.sha256(data).hexdigest() != digest:
        raise RuntimeError(
            f"{name} differs from the measured version. Use DATA to provide the recorded copy."
        )
    if not path.exists():
        path.write_bytes(data)
    print(name, digest)
