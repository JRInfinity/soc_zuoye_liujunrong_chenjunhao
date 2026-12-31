"""Recheck the read-only input fingerprint ledger from Ubuntu Linux."""

import csv
import hashlib
from pathlib import Path


def main():
    ledger = Path(__file__).with_name("input_hashes.csv")
    with ledger.open(encoding="utf-8", newline="") as source:
        inputs = list(csv.DictReader(source))
    for record in inputs:
        path = Path(record["path"])
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else digest_file(stream)
        if path.stat().st_size != int(record["bytes"]) or digest != record["sha256"]:
            raise ValueError(f"Input differs from the fingerprint ledger: {path}")
    print(f"Input and simulator fingerprints rechecked: {len(inputs)}")


def digest_file(stream):
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(block)
    return digest.hexdigest()


if __name__ == "__main__":
    main()
