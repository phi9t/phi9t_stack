"""Materialize a single pinned dependency graph without root Cargo overrides."""

import argparse
import fcntl
import hashlib
import os
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEST = ROOT / ".upstream"
VERSION = "0.8.0"
CHECKSUMS = {
    "storage": "eee89cc341a234c21192d8cca9f068542e9f22c3195205e95627d0b4459fdb44",
    "projection": "5acd509ccfcf3fea5ab2fbbc78cf4988d00a447e278d1c1f96fe9e9db98f9cfd",
    "runtime": "8e7fae661671bb643cadc680e82cf14c396586f4bfff6f0e76b864ab11ea988b",
    "edge": "646c863636d19991961c05fbb807c82df77e6b9d3c7d3d232fa586eb9f2d214c",
    "engine": "c08509bb4ee9fe1cb57a3f9ade11d66374f28d5b30673f0b48d208e5a570a79c",
}


def directory(part: str) -> str:
    return f"tokeira-{part}-{VERSION}"


def materialize(staging: Path, part: str, offline: bool) -> None:
    home = Path(os.environ.get("CARGO_HOME", Path.home() / ".cargo"))
    name = directory(part) + ".crate"
    archive = next((home / "registry/cache").glob(f"*/{name}"), None)
    if archive is None:
        if offline:
            raise SystemExit(f"missing cached {name} in {home}")
        archive = staging / name
        url = f"https://static.crates.io/crates/tokeira-{part}/{name}"
        subprocess.run(
            ["curl", "-fsSL", "--retry", "3", "--max-time", "90", url, "-o", archive],
            check=True,
        )
    if hashlib.sha256(archive.read_bytes()).hexdigest() != CHECKSUMS[part]:
        raise SystemExit(f"checksum mismatch for {name}")
    with tarfile.open(archive) as package:
        package.extractall(staging, filter="data")
    crate = staging / directory(part)
    patches = {"storage": ["tokeira-storage"], "engine": ["tokeira-engine", "listener"]}
    for patch in patches.get(part, []):
        subprocess.run(
            ["patch", "-f", "-F", "0", "-p1", "-i", ROOT / f"{patch}.patch"],
            cwd=crate,
            check=True,
        )
    if part == "storage":
        shutil.copyfile(ROOT / "sqlite.rs", crate / "src/memory/sqlite.rs")

    # Cargo only reads [patch] from the final application's workspace root.
    # Keep every path to the same StoreState and Engine inside this crate.
    manifest = crate / "Cargo.toml"
    text = manifest.read_text()
    for dep in CHECKSUMS:
        header = f"[dependencies.tokeira-{dep}]"
        if header in text:
            text = text.replace(header, f'{header}\npath = "../{directory(dep)}"')
    manifest.write_text(text)
    if archive.parent == staging:
        archive.unlink()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="use only cached crates")
    args = parser.parse_args()
    digest = hashlib.sha256()
    for path in [
        ROOT / "prepare.py",
        ROOT / "sqlite.rs",
        *sorted(ROOT.glob("*.patch")),
    ]:
        digest.update(path.read_bytes())
    stamp = digest.hexdigest()
    lock = os.open(ROOT, os.O_RDONLY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if DEST.exists():
            if (DEST / ".prepared").read_text() != stamp:
                raise SystemExit(
                    f"inputs changed, move {DEST} aside before preparing again"
                )
            return
        with tempfile.TemporaryDirectory(dir=ROOT, prefix=".prepare-") as scratch:
            staging = Path(scratch)
            for part in CHECKSUMS:
                materialize(staging, part, args.offline)
            (staging / ".prepared").write_text(stamp)
            staging.rename(DEST)
    finally:
        os.close(lock)


if __name__ == "__main__":
    main()
