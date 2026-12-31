"""Build the nine RV64 guests, regenerate matrix inputs and compile the patched simulator."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
HW = REPO / "simulation/hardware"
PROJECT = REPO / "simulation/project"
CONFIG = PROJECT / "5.7F"
REV = "c8222cc67a399bfc01e8658dd14b30d5bfd634f9"
UPSTREAM = "https://github.com/gem5/gem5.git"
PATCH = HW / "gem5-final.patch"
EXTRA = HW / "soc_final_npu"
GUESTS = HERE / "builds.json"
PLAN = HERE / "planned.jsonl"
OPT = "build/RISCV/gem5.opt"
MATRICES = {
    "matrices.in.bin": (2601213380, "d812d9daf661bd1d41a0f964b5598d649c04f84108f7cf23f1043e4d4aad792d"),
    "matrices1.in.bin": (2601213381, "bbe369628a3a8673151e4c201e32b98148709fa42199ef4ec8bb1b16c9395630"),
}


def sha(file):
    h = hashlib.sha256()
    with file.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def save(path, data):
    temp = path.with_suffix(path.suffix + ".part")
    temp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def source_id():
    files = [PATCH, GUESTS, PLAN, PROJECT/"matrices.py", PROJECT/"check_run.py",
             CONFIG/"upstream/calibration.csv", *CONFIG.glob("*.py"),
             *(f for f in EXTRA.iterdir() if f.is_file())]
    h = hashlib.sha256(REV.encode())
    for path in sorted(files):
        h.update((path.relative_to(REPO).as_posix() + ":" + sha(path)).encode())
    return h.hexdigest()


def asm_file(entry):
    folder = {"pointer-O": PROJECT/"4.4C/seeds/e", "phase-main": PROJECT/"5.5/inputs"}
    return folder.get(entry["target"], CONFIG/"firmwareF") / entry["source"]


def build_entries():
    require(sha(GUESTS) == "c72ab2d8214179a0005ed01a70c9f9161e3558c4fd6c153f19b7fe1ea750a17e",
            "Changed guest build recipe. Use a clean LF checkout.")
    recipes = json.loads(GUESTS.read_bytes())
    require(len(recipes) == 9, "Expected nine guest programs")
    for recipe in recipes:
        source = asm_file(recipe)
        require(sha(source) == recipe["source_sha256"], f"Source mismatch: {source}")
    return recipes


def make_matrices(folder):
    for name, (seed, digest) in MATRICES.items():
        dest = folder/name
        subprocess.run([sys.executable, "-B", PROJECT/"matrices.py", dest, "--seed", str(seed)],
                       check=True)
        require(dest.stat().st_size == 768 and sha(dest) == digest, f"Bad input {name}")


def guests(work, tools):
    inputs = work/"inputs"
    inputs.mkdir(parents=True, exist_ok=True)
    make_matrices(inputs)
    env = dict(os.environ, LC_ALL="C")
    if tools:
        env["PATH"] = str(tools/"bin") + os.pathsep + env["PATH"]
        lib = str(tools/"lib/x86_64-linux-gnu")
        env["LD_LIBRARY_PATH"] = lib + (os.pathsep+env["LD_LIBRARY_PATH"]
                                         if env.get("LD_LIBRARY_PATH") else "")
    for name in ("as", "ld"):
        exe = "riscv64-linux-gnu-" + name
        require(shutil.which(exe, path=env["PATH"]), f"Missing {exe}. Install binutils-riscv64-linux-gnu")
        print(subprocess.check_output([exe, "--version"], env=env, text=True).splitlines()[0])
    for spec in build_entries():
        name = spec["target"]
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            assembler = spec["as"][:-1]+[str(asm_file(spec))]
            for cmd in (assembler, spec["ld"]):
                subprocess.run(cmd, cwd=tmp, env=env, check=True)
            program = Path(tmp)/name
            digest = sha(program)
            require(digest == spec["elf_sha256"],
                    f"{name}: ELF mismatch ({digest}). Use Ubuntu 22.04 GNU binutils 2.38, "
                    "or --binutils /path/to/extracted/usr.")
            program.replace(inputs/name)
        print("Guest OK:", name, digest[:12], flush=True)
    return {f.name: sha(f) for f in sorted(inputs.iterdir()) if f.is_file()}


def git(src, *args, capture=False):
    cmd = ["git", "-C", str(src), *args]
    if capture:
        return subprocess.check_output(cmd, text=True).strip()
    subprocess.run(cmd, check=True)


def upstream(src, origin):
    """Only this new build tree is patched. Do not edit an existing user's clone."""
    first = not src.exists()
    if first:
        src.mkdir(parents=True)
        git(src, "init", "-q")
        git(src, "remote", "add", "origin", origin)
    require((src/".git").is_dir() and git(src, "remote", "get-url", "origin", capture=True) == origin,
            f"Unexpected source directory {src}. Choose a new --work directory.")
    if not (src/"SConstruct").exists():
        git(src, "fetch", "--depth=1", "origin", REV)
        git(src, "checkout", "--detach", REV)
    require(git(src, "rev-parse", "HEAD", capture=True) == REV, "Wrong gem5 revision")
    entries = re.findall(r"^diff --git a/(\S+) b/\S+\nindex ([a-f0-9]{40})\.\.([a-f0-9]{40})",
                         PATCH.read_text(encoding="utf-8"), re.M)
    require(len(entries) == 7, "Invalid gem5 patch")
    def exact(position):
        return all(git(src, "hash-object", e[0], capture=True) == e[position] for e in entries)
    if exact(1):
        git(src, "apply", "--check", str(PATCH))
        git(src, "apply", str(PATCH))
    require(exact(2), "Patched gem5 files differ from the seven frozen revisions")
    tracked = set(git(src, "diff", "HEAD", "--name-only", capture=True).splitlines())
    require(tracked == {e[0] for e in entries}, "Unexpected edits in gem5 checkout")


def build(work, jobs, tools=None, origin=UPSTREAM, linker=None):
    require(not any(c.isspace() for c in str(REPO)+str(work)), "Use paths without spaces")
    work.mkdir(exist_ok=True, parents=True)
    sources = source_id()
    artifacts = guests(work, tools)
    src = work/"gem5"
    upstream(src, origin)
    cmd = ["scons", OPT, f"EXTRAS={EXTRA}", "--ignore-style", f"-j{jobs}"]
    if linker:
        cmd.append("--linker="+linker)
    subprocess.run(cmd, check=True, cwd=src)
    require((src/OPT).is_file(), "gem5 build incomplete")
    info = {"revision": REV, "source_id": sources, "gem5": sha(src/OPT),
            "inputs": artifacts, "jobs": jobs, "linker": linker}
    save(work/"build.json", info)
    print("Built", src/OPT, "SHA-256", info["gem5"], flush=True)


def checked_build(work):
    stamp = work/"build.json"
    require(stamp.is_file(), f"Build first. Missing {stamp}")
    info = json.loads(stamp.read_bytes())
    require(info["source_id"] == source_id() and info["revision"] == REV, "Source changed; rerun build")
    require(sha(work/"gem5"/OPT) == info["gem5"], "gem5 executable changed")
    for name, digest in info["inputs"].items():
        require(sha(work/"inputs"/name) == digest, "Build input changed: "+name)
    return info
