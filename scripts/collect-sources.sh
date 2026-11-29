#!/usr/bin/env sh
# Run in a disposable container created from the exact production image.
set -eu
destination=${1:?Supply a writable bundle directory}
mkdir -p "$destination/debian" "$destination/python" "$destination/recipes"
dpkg-query -W -f='${source:Package} ${source:Version}\n' |
    LC_ALL=C sort -u > "$destination/debian-packages.txt"
sed -i 's/^Types: deb$/Types: deb deb-src/' /etc/apt/sources.list.d/debian.sources
apt-get update
cd "$destination/debian"
while read -r package version; do
    test -n "$package" && test -n "$version"
    apt-get source --download-only "$package=$version"
done < "$destination/debian-packages.txt"
python - "$destination/python" "$destination/recipes" <<'PY'
import hashlib
import importlib.metadata
import json
import os
import shutil
import sys
from pathlib import Path
from urllib.request import urlopen

python_sources, recipes = map(Path, sys.argv[1:])

def fetch(url, path, expected=None):
    with urlopen(url, timeout=90) as source, path.open("wb") as target:
        shutil.copyfileobj(source, target)
    if expected:
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError("Source hash mismatch for " + path.name)

version = os.environ["PYTHON_VERSION"]
fetch(f"https://www.python.org/ftp/python/{version}/Python-{version}.tar.xz",
      python_sources / f"Python-{version}.tar.xz", os.environ["PYTHON_SHA256"])
for distribution in sorted(importlib.metadata.distributions(), key=lambda item: item.name.lower()):
    url = f"https://pypi.org/pypi/{distribution.name}/{distribution.version}/json"
    with urlopen(url, timeout=45) as response:
        release = json.load(response)
    source = next(item for item in release["urls"] if item["packagetype"] == "sdist")
    name = source["filename"]
    if Path(name).name != name:
        raise ValueError("Unexpected source filename")
    fetch(source["url"], python_sources / name, source["digests"]["sha256"])
recipe = "https://raw.githubusercontent.com/docker-library/python/3d7e95597e56a415d9e4abc0f15877e005d2cb2e/3.12/slim-trixie/Dockerfile"
fetch(recipe, recipes / "upstream-python.Dockerfile")
PY
