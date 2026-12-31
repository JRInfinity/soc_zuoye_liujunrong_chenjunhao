"""Verify the source path table and optionally materialize every mapped file."""
import argparse
import csv
import hashlib
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent
COUNTS = (1661, 865, 796)


def relative(value, roots):
    p = PurePosixPath(value)
    if (not p.parts or p.parts[0] not in roots or p.is_absolute()
            or ".." in p.parts or "\\" in value or ":" in value or p.as_posix() != value):
        raise ValueError(f"Invalid source path: {value!r}")
    return p


def verified_sources():
    paths, payloads, originals = {}, {}, {}
    with (ROOT / "source-index.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    folded = set()
    for row in rows:
        name = relative(row["path"], {"project", "hardware"})
        source = relative(row["source"], {"archive", "simulation"})
        if str(name).casefold() in folded:
            raise ValueError(f"Repeated path: {name}")
        folded.add(str(name).casefold())
        if row["kind"] == "source":
            if source in originals or name != PurePosixPath(*source.parts[1:]):
                raise ValueError(f"Unexpected source path: {name}")
            originals[source] = name
        elif row["kind"] != "alias":
            raise ValueError(f"Unknown entry type: {name}")
        if source not in payloads:
            f = ROOT / source
            if not f.resolve().is_relative_to(ROOT) or f.is_symlink():
                raise ValueError(f"Not a regular project file: {source}")
            # A Windows checkout can have CRLF even when Git stores LF.
            payloads[source] = f.read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(payloads[source]).hexdigest() != row["sha256"]:
            raise ValueError(f"Source checksum mismatch: {name} -> {source}")
        paths[name] = source

    counts = len(paths), len(originals), len(paths) - len(originals)
    if counts != COUNTS or set(originals) != set(payloads):
        raise ValueError(f"Missing entries or unreferenced sources: {counts}")
    with (ROOT / "archive/aliases.csv").open(encoding="utf-8-sig", newline="") as stream:
        aliases = list(csv.DictReader(stream))
    published = {relative(r["alias"], {"project", "hardware"}):
                 relative(r["canonical"], {"project", "hardware"}) for r in aliases}
    if len(published) != 777 or len(aliases) != len(published):
        raise ValueError("Unexpected archive alias count")
    for name, reference in published.items():
        if name == reference or name not in paths or originals[paths[name]] != reference:
            raise ValueError(f"Invalid archive alias: {name}")
    for name, source in paths.items():
        if name != originals[source] and name not in published:
            f = ROOT / "simulation" / name
            if f.read_bytes().replace(b"\r\n", b"\n") != payloads[source]:
                raise ValueError(f"Core mirror mismatch: {name}")
    return {path: payloads[src] for path, src in paths.items()}


def materialize(destination, paths):
    # Use a new directory only. Never overwrite a previous checkout or build.
    destination.mkdir(parents=True, exist_ok=False)
    for name, data in paths.items():
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(data)
    for name, data in paths.items():
        if (destination / name).read_bytes() != data:
            raise ValueError(f"Write validation failed: {name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, help="write 1,661 source paths to a new directory")
    args = parser.parse_args()
    sources = verified_sources()
    print("PASS: 1661 source paths, 865 original entries, 796 aliases")
    if args.export:
        materialize(args.export, sources)
        print(f"Exported and verified {len(sources)} files in {args.export}")
