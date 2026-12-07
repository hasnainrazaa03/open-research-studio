"""Write worker/requirements.txt from backend/uv.lock, so the Docker worker image runs the same library versions
as the app's own environment (the macOS sandbox and separate-process runs use backend/.venv).

    backend/.venv/bin/python backend/scripts/worker_requirements.py          # rewrite the file
    backend/.venv/bin/python backend/scripts/worker_requirements.py --check  # exit 1 if it is out of date

Every package the analysis libraries need is pinned to the locked version, with the lock's hashes, so pip in the
image refuses anything that differs (``--require-hashes``). Markers are resolved for Linux, CPython 3.12.
"""
from __future__ import annotations

import sys
import tomllib
from pathlib import Path

from packaging.markers import Marker

BACKEND = Path(__file__).resolve().parents[1]
LOCK = BACKEND / "uv.lock"
OUT = BACKEND.parent / "worker" / "requirements.txt"

# What code in the sandbox imports: the worker scripts (profiling, PDF text) and the generated analyses.
TOP_LEVEL = ["pandas", "numpy", "scipy", "statsmodels", "scikit-learn", "pyarrow", "openpyxl", "defusedxml",
             "pdfplumber"]
ENVS = [{"sys_platform": "linux", "platform_system": "Linux", "os_name": "posix", "implementation_name": "cpython",
         "platform_python_implementation": "CPython", "python_version": "3.12", "python_full_version": "3.12.0",
         "platform_machine": machine} for machine in ("aarch64", "x86_64")]


def _applies(marker: str | None) -> bool:
    if not marker:
        return True
    results = {Marker(marker).evaluate(env) for env in ENVS}
    if len(results) > 1:
        raise SystemExit(f"Marker depends on the CPU type, which this script does not handle: {marker}")
    return results.pop()


def render() -> str:
    lock = tomllib.loads(LOCK.read_text())
    by_name: dict[str, list[dict]] = {}
    for pkg in lock["package"]:
        by_name.setdefault(pkg["name"], []).append(pkg)

    def pick(name: str, version: str | None) -> dict:
        options = by_name[name]
        if version:
            options = [p for p in options if p["version"] == version]
        if len(options) != 1:
            raise SystemExit(f"Could not pick one locked version of {name}: {[p['version'] for p in options]}")
        return options[0]

    # Start from the app's own dependency entries, so versions chosen by markers match backend/.venv.
    root = next(p for p in lock["package"] if "virtual" in p.get("source", {}))
    todo = [(d["name"], d.get("version")) for d in root["dependencies"]
            if d["name"] in TOP_LEVEL and _applies(d.get("marker"))]
    missing = set(TOP_LEVEL) - {name for name, _ in todo}
    if missing:
        raise SystemExit(f"Not dependencies of the app in uv.lock: {sorted(missing)}")
    chosen: dict[str, dict] = {}
    while todo:
        name, version = todo.pop()
        pkg = pick(name, version)
        if name in chosen:
            if chosen[name]["version"] != pkg["version"]:
                raise SystemExit(f"Two versions of {name} are needed: {chosen[name]['version']}, {pkg['version']}")
            continue
        chosen[name] = pkg
        for dep in pkg.get("dependencies", []):
            if _applies(dep.get("marker")):
                todo.append((dep["name"], dep.get("version")))

    lines = ["# Generated from backend/uv.lock by backend/scripts/worker_requirements.py: do not edit by hand.",
             "# The worker image installs exactly these versions (pip --require-hashes), the same as the app's own",
             "# environment, so a run gives the same result in Docker as in the macOS sandbox.", ""]
    for name in sorted(chosen):
        pkg = chosen[name]
        hashes = sorted({f["hash"] for f in pkg.get("wheels", [])} | ({pkg["sdist"]["hash"]} if "sdist" in pkg else set()))
        lines.append(f"{name}=={pkg['version']} \\")
        lines += [f"    --hash={h} \\" for h in hashes[:-1]] + [f"    --hash={hashes[-1]}"]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    text = render()
    if "--check" in sys.argv:
        if not OUT.is_file() or OUT.read_text() != text:
            print(f"{OUT} is out of date with uv.lock. Run: backend/.venv/bin/python backend/scripts/worker_requirements.py")
            sys.exit(1)
        print(f"{OUT.name} matches uv.lock")
    else:
        OUT.write_text(text)
        print(f"Wrote {OUT} ({text.count('==')} packages)")
