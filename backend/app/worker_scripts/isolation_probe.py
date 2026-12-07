"""Isolation self-check (Settings & privacy → Check isolation).

Runs inside the sandbox like any other job and reports what code running there can actually do. It changes
nothing: the one file it may create outside its run folder (the write test) is deleted again at once, and it
never reads file contents, only whether a folder can be listed. The network test opens a TCP connection to
192.0.2.1, an address reserved for documentation that no real server uses, so nothing is sent to anyone.

Input:  inputs/args.json  {"backend", "data_dir", "projects_dir", "home", "write_probe", "secret_names",
                          "docker_sockets"}
Output: outputs/result.json {"checks": [{"key", "label", "blocked", "detail"}], "limits": {...}}
"""
from __future__ import annotations

import errno
import json
import os
import socket
from pathlib import Path

args = json.loads(Path("inputs/args.json").read_text())
checks = []


def add(key: str, label: str, blocked: bool, detail: str) -> None:
    checks.append({"key": key, "label": label, "blocked": blocked, "detail": detail})


def denied(exc: BaseException) -> str:
    if isinstance(exc, FileNotFoundError):
        return "not visible from inside the sandbox"
    if isinstance(exc, PermissionError):
        return "denied by the sandbox"
    if isinstance(exc, OSError) and exc.errno == errno.EROFS:
        return "read-only"
    return f"failed ({type(exc).__name__})"


# 1. Network
sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
sock.settimeout(2)
try:
    sock.connect(("192.0.2.1", 9))
    add("network", "Open network connections", False, "a connection was opened")
except PermissionError:
    add("network", "Open network connections", True, "denied by the sandbox")
except OSError as exc:
    if exc.errno == errno.ENETUNREACH:
        add("network", "Open network connections", True, "no network: the sandbox has no route out")
    elif isinstance(exc, (socket.timeout, TimeoutError)):
        add("network", "Open network connections", False, "a connection attempt could leave the machine")
    else:
        add("network", "Open network connections", False,
            f"a connection attempt was made ({os.strerror(exc.errno) if exc.errno else type(exc).__name__})")
finally:
    sock.close()

# 2. Writing outside the run folder (into the app's own data folder)
target = Path(args["write_probe"])
try:
    with open(target, "x") as f:
        f.write("isolation check")
    target.unlink()
    add("write_outside", "Write outside its run folder", False, "wrote a file in the app's data folder (deleted again)")
except OSError as exc:
    add("write_outside", "Write outside its run folder", True, denied(exc))

# 3. Reading other projects, and the home folder
for key, label, path in [("read_projects", "See your other projects", args["projects_dir"]),
                         ("read_home", "See your home folder", args["home"])]:
    if path is None:
        add(key, label, True, "the app runs in its own container, which holds no home folders")
        continue
    try:
        os.listdir(path)
        add(key, label, False, "the folder could be listed")
    except OSError as exc:
        add(key, label, True, denied(exc))

# 4. Secrets: the app's key variables must not be visible (names are checked, values are never read)
visible = [n for n in args.get("secret_names", []) if n in os.environ]
add("secrets", "See the app's API keys", not visible,
    "visible: " + ", ".join(visible) if visible else "not in its environment")

# 4b. Secrets in other processes of the same user: /proc/<pid>/environ of a process started from a program is
# readable by its user (the server itself is made non-dumpable; helper programs get no secrets).
leaked = []
proc = Path("/proc")
if proc.is_dir():
    me = os.getpid()
    for entry in list(proc.iterdir())[:5000]:
        if not entry.name.isdigit() or int(entry.name) == me:
            continue
        try:
            env_names = {e.split(b"=", 1)[0].decode(errors="replace") for e in (entry / "environ").read_bytes().split(b"\0") if e}
        except OSError:
            continue
        leaked += [n for n in args.get("secret_names", []) if n in env_names and n not in leaked]
if leaked:
    checks[-1] = {"key": "secrets", "label": "See the app's API keys", "blocked": False,
                  "detail": "readable in another process's environment: " + ", ".join(leaked)}

# 4c. Docker: whoever can use its socket controls the host
reached = []
for path in args.get("docker_sockets", []):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(2)
    try:
        s.connect(path)
        reached.append(path)
    except OSError:
        pass
    finally:
        s.close()
add("docker", "Control Docker on the host", not reached,
    "could connect to Docker's socket at " + ", ".join(reached) if reached else "Docker's socket is out of reach")

# 5. Administrator rights
uid = os.getuid() if hasattr(os, "getuid") else -1
add("root", "Run as administrator (root)", uid != 0, "runs as root" if uid == 0 else f"runs as an ordinary user (uid {uid})")

# 6. Containers only: the run's code and inputs, and the container's own system files, must be read-only
if args.get("backend") == "docker":
    writable = []
    for folder in ("code", "inputs"):
        probe = Path(folder, ".isolation-check")
        try:
            with open(probe, "x") as f:
                f.write("isolation check")
            probe.unlink()
            writable.append(folder + "/")
        except OSError:
            pass
    add("modify_inputs", "Change its own code or input files", not writable,
        "could write to " + " and ".join(writable) if writable else "read-only")
    root_opts = ""
    try:
        for line in Path("/proc/self/mountinfo").read_text().splitlines():
            fields = line.split()
            if len(fields) > 5 and fields[4] == "/":
                root_opts = fields[5]
    except OSError:
        pass
    ro = "ro" in root_opts.split(",")
    add("system_files", "Change the system files it runs on", ro,
        "the container's filesystem is read-only" if ro else "the container's filesystem is writable")

# Limits the sandbox exposes (containers): memory, processes, CPUs
limits = {}
for name, key in [("memory.max", "memory_bytes"), ("pids.max", "processes"), ("cpu.max", "cpu")]:
    try:
        limits[key] = Path("/sys/fs/cgroup", name).read_text().strip()
    except OSError:
        pass

Path("outputs/result.json").write_text(json.dumps({"checks": checks, "limits": limits}))
