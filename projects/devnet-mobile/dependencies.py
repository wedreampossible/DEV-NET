"""Prepare checksum-locked Java libraries for the Android 8+ build."""
import hashlib
from pathlib import Path
import shutil
import sys
import tempfile
import urllib.request
import zipfile

work = Path(sys.argv[1])
cache = Path.home() / ".cache" / "devnet-mobile" / "maven"
cache.mkdir(parents=True, exist_ok=True)
work.mkdir()
for line in Path("dependencies.sha256").read_text().splitlines():
    digest, artifact = line.split()
    jar = cache / (digest + ".jar")
    if not jar.exists() or hashlib.sha256(jar.read_bytes()).hexdigest() != digest:
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as output:
            staged = Path(output.name)
        try:
            with urllib.request.urlopen("https://repo.maven.apache.org/maven2/" + artifact, timeout=45) as src, staged.open("wb") as dest:
                shutil.copyfileobj(src, dest)
            if hashlib.sha256(staged.read_bytes()).hexdigest() != digest:
                raise ValueError("Dependency checksum mismatch for " + artifact)
            staged.replace(jar)
        finally:
            staged.unlink(missing_ok=True)
    # D8 needs the base Java classes from multi-release JARs, not JVM-specific overlays.
    with zipfile.ZipFile(jar) as src, zipfile.ZipFile(work / Path(artifact).name, 'w') as dest:
        for entry in src.namelist():
            if entry.endswith(".class") and not entry.startswith("META-INF/") and entry != "module-info.class":
                dest.writestr(entry, src.read(entry))
