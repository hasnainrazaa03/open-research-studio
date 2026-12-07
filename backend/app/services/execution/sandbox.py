"""Isolated execution backends.

Every analysis, reproduction, data profile and PDF extraction runs in a separate
process (or container) with time, CPU and memory limits, and without network access
where the platform allows it. Code never runs inside the API server process.

Backends, strongest first:
  docker   container: --network none, read-only rootfs, non-root, cgroup memory/CPU/pids limits. The default
           whenever Docker is running and the worker image for this version is built (make worker-image).
  macos    sandbox-exec profile: network denied, process exec denied, writes confined to the job
           folder, reads of other projects / home directory denied; CPU + memory + wall-clock limits
  process  plain subprocess with rlimits. Network is NOT blocked. Used only for code that this
           application generated from its own templates, and labeled "reduced isolation".
  demo     nothing is executed; the run is recorded as "not executed".

Code-origin policy (see ``select_backend``):
  system    fixed scripts shipped with the app (profiling, PDF extraction) -> docker | macos | process
  template  code generated from vetted templates with validated parameters -> docker | macos | process
            (unless ORS_SANDBOX=demo)
  uploaded  code supplied by a user or paper authors -> docker only; otherwise not executed
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Callable
from datetime import datetime
from pathlib import Path

from ...config import BACKEND_DIR, REPO_ROOT, settings

try:  # psutil is used to enforce memory limits where RLIMIT_AS is not available (macOS)
    import psutil
except ImportError:  # pragma: no cover
    psutil = None


@dataclass
class Limits:
    timeout_s: int = settings.run_timeout_s
    memory_mb: int = settings.run_memory_mb
    cpu_s: int = settings.run_cpu_s
    max_file_mb: int = 512
    max_output_mb: int = 1024  # everything a run writes to outputs/, together
    max_output_files: int = 5000


@dataclass
class ExecResult:
    exit_code: int | None
    stdout: str
    stderr: str
    duration_s: float
    timed_out: bool = False
    killed_reason: str = ""
    setup_error: str = ""  # the sandbox itself could not start the run (nothing of the run's code executed)


@dataclass
class BackendInfo:
    name: str
    label: str
    isolation: str  # "container" | "os-sandbox" | "process" | "none"
    network_blocked: bool
    filesystem_confined: bool
    description: str
    limits: dict = field(default_factory=dict)
    image: str | None = None  # container backends: the image name and id, recorded with every run
    image_id: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


MAX_LOG_CHARS = 200_000


def _truncate(text: str) -> str:
    if len(text) <= MAX_LOG_CHARS:
        return text
    half = MAX_LOG_CHARS // 2
    return text[:half] + "\n\n... [log truncated] ...\n\n" + text[-half:]


def _minimal_env(job_dir: Path) -> dict:
    """Environment for the child: no secrets, no user configuration."""
    tmp = job_dir / "tmp"
    tmp.mkdir(exist_ok=True)
    return {
        "PATH": "/usr/bin:/bin",
        "HOME": str(job_dir),
        "TMPDIR": str(tmp),
        "MPLCONFIGDIR": str(tmp),
        "MPLBACKEND": "Agg",
        "PYTHONHASHSEED": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
        # (Runs start Python with -I, which ignores PYTHON* variables: "-u" in the command keeps output unbuffered,
        # so progress lines reach the log even when a run is stopped at its time limit.)
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
    }


def outputs_size(out_dir: Path) -> tuple[int, int]:
    """Total bytes and number of files under outputs/, without following links."""
    total = count = 0
    for root, _dirs, names in os.walk(out_dir, followlinks=False):
        for name in names:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
                count += 1
            except OSError:
                pass
    return total, count


def watch_outputs(out_dir: Path, limits: Limits, done: threading.Event, stop: Callable[[str], None]) -> None:
    """Stop a run whose outputs grow past the limit, so code cannot fill this machine's disk. Checked twice a
    second; a run writing very fast can overshoot by what it writes in half a second."""
    cap = limits.max_output_mb * 2**20
    while not done.wait(0.5):
        total, count = outputs_size(out_dir)
        if total > cap:
            stop(f"limit of {limits.max_output_mb:,} MB for all of its output files exceeded")
            return
        if count > limits.max_output_files:
            stop(f"limit of {limits.max_output_files:,} output files exceeded")
            return


class Backend:
    name = "base"

    def info(self, limits: Limits) -> BackendInfo:  # pragma: no cover - interface
        raise NotImplementedError

    def available(self) -> bool:  # pragma: no cover - interface
        raise NotImplementedError

    def run(self, job_dir: Path, argv: list[str], limits: Limits) -> ExecResult:  # pragma: no cover
        raise NotImplementedError


def _run_local(cmd: list[str], job_dir: Path, limits: Limits, use_rlimit_as: bool) -> ExecResult:
    """Run a local child process with rlimits, wall-clock timeout and RSS watchdog."""

    def preexec() -> None:  # runs in the child before exec
        import resource

        os.setsid()
        resource.setrlimit(resource.RLIMIT_CPU, (limits.cpu_s, limits.cpu_s + 5))
        fsize = limits.max_file_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_FSIZE, (fsize, fsize))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        if use_rlimit_as:
            mem = limits.memory_mb * 1024 * 1024
            try:
                resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
            except (ValueError, OSError):
                pass

    start = time.monotonic()
    out_path = job_dir / ".stdout"
    err_path = job_dir / ".stderr"
    killed = {"reason": ""}
    with out_path.open("wb") as out_f, err_path.open("wb") as err_f:
        proc = subprocess.Popen(  # noqa: S603 - argv is constructed by this module, never by a user
            cmd, cwd=job_dir, env=_minimal_env(job_dir), stdout=out_f, stderr=err_f,
            stdin=subprocess.DEVNULL, preexec_fn=preexec, close_fds=True,
        )

        def kill(reason: str) -> None:
            if not killed["reason"]:
                killed["reason"] = reason
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass

        def watchdog() -> None:
            if psutil is None:
                return
            limit = limits.memory_mb * 1024 * 1024
            try:
                p = psutil.Process(proc.pid)
            except psutil.Error:
                return
            while proc.poll() is None:
                try:
                    rss = p.memory_info().rss + sum(c.memory_info().rss for c in p.children(recursive=True))
                    if rss > limit:
                        kill(f"memory limit of {limits.memory_mb} MB exceeded")
                        return
                except psutil.Error:
                    return
                time.sleep(0.2)

        threading.Thread(target=watchdog, daemon=True).start()
        done = threading.Event()
        threading.Thread(target=watch_outputs, args=(job_dir / "outputs", limits, done, kill), daemon=True).start()
        try:
            proc.wait(timeout=limits.timeout_s)
        except subprocess.TimeoutExpired:
            kill(f"time limit of {limits.timeout_s} s exceeded")
            proc.wait()
        finally:
            done.set()
    duration = time.monotonic() - start
    stdout = out_path.read_text(errors="replace")
    stderr = err_path.read_text(errors="replace")
    out_path.unlink(missing_ok=True)
    err_path.unlink(missing_ok=True)
    code = proc.returncode
    if code is not None and code < 0 and not killed["reason"]:
        if -code == signal.SIGXCPU:
            killed["reason"] = f"CPU time limit of {limits.cpu_s} s exceeded"
        elif -code == signal.SIGXFSZ:
            killed["reason"] = f"output file size limit of {limits.max_file_mb} MB exceeded"
    return ExecResult(
        exit_code=code, stdout=_truncate(stdout), stderr=_truncate(stderr), duration_s=round(duration, 3),
        timed_out="time limit" in killed["reason"], killed_reason=killed["reason"],
    )


class MacSandboxBackend(Backend):
    name = "macos"

    def available(self) -> bool:
        return sys.platform == "darwin" and shutil.which("sandbox-exec") is not None

    def info(self, limits: Limits) -> BackendInfo:
        return BackendInfo(
            name=self.name, label="macOS sandbox", isolation="os-sandbox", network_blocked=True,
            filesystem_confined=True,
            description="Separate process under a sandbox-exec profile: no network, no launching other "
                        "programs, writes confined to the run folder, other projects and the home folder "
                        "unreadable. CPU, memory and wall-clock limits enforced.",
            limits=asdict(limits),
        )

    def _profile(self, job_dir: Path) -> str:
        py = Path(sys.executable)
        real_py = py.resolve()
        venv = Path(sys.prefix).resolve()
        base = Path(sys.base_prefix).resolve()
        job = job_dir.resolve()
        data = settings.data_dir.resolve()
        home = Path.home().resolve()

        def q(p: Path | str) -> str:
            return '"' + str(p).replace("\\", "\\\\").replace('"', '\\"') + '"'

        return "\n".join([
            "(version 1)",
            "(allow default)",
            "(deny network*)",
            "(deny process-exec*)",
            f"(allow process-exec (literal {q(py)}) (literal {q(real_py)}))",
            "(deny process-fork)",
            "(deny file-write*)",
            f"(allow file-write* (subpath {q(job)}) (literal \"/dev/null\") (literal \"/dev/stdout\") "
            "(literal \"/dev/stderr\") (literal \"/dev/dtracehelper\"))",
            f"(deny file-read-data (subpath {q(home)}) (subpath {q(data)}) (subpath {q(REPO_ROOT.resolve())}))",
            f"(allow file-read-data (subpath {q(venv)}) (subpath {q(base)}) (subpath {q(job)}))",
        ])

    def run(self, job_dir: Path, argv: list[str], limits: Limits) -> ExecResult:
        profile_path = job_dir / ".sandbox.sb"
        profile_path.write_text(self._profile(job_dir))
        cmd = ["/usr/bin/sandbox-exec", "-f", str(profile_path), sys.executable, "-I", "-u", *argv]
        return _run_local(cmd, job_dir, limits, use_rlimit_as=False)


class ProcessBackend(Backend):
    """Plain subprocess. Used only when no stronger isolation exists (and never for uploaded code)."""

    name = "process"

    def available(self) -> bool:
        return True

    def _unshare(self) -> str | None:
        return shutil.which("unshare") if sys.platform.startswith("linux") else None

    def info(self, limits: Limits) -> BackendInfo:
        net = self._unshare() is not None
        return BackendInfo(
            name=self.name, label="Separate process (reduced isolation)", isolation="process",
            network_blocked=net, filesystem_confined=False,
            description="Separate process with CPU, memory and wall-clock limits and no secrets in its "
                        "environment. " + ("Network blocked via a user namespace." if net else
                                           "Network is not blocked on this platform.")
                        + " Only used for code generated from this app's templates.",
            limits=asdict(limits),
        )

    def run(self, job_dir: Path, argv: list[str], limits: Limits) -> ExecResult:
        cmd = [sys.executable, "-I", "-u", *argv]
        unshare = self._unshare()
        if unshare:
            cmd = [unshare, "--net", "--map-root-user", *cmd]
        return _run_local(cmd, job_dir, limits, use_rlimit_as=sys.platform.startswith("linux"))


WORKER_DIR = REPO_ROOT / "worker"
OWNER_LABEL = "org.openresearchstudio.owner"
SESSION_LABEL = "org.openresearchstudio.session"
SESSION_ID = uuid.uuid4().hex[:12]  # this server process; cleanup removes only containers of earlier processes
PIDS_LIMIT = 128
# Allowance on top of the run's time limit for the container to start and stop. The limit itself is enforced
# exactly inside the container (coreutils `timeout`); the host only steps in if Docker stops responding.
CONTAINER_GRACE_S = 30


def expected_worker_image() -> str:
    """The image built from this version's worker recipe. scripts/build-worker.sh computes the same tag
    (SHA-256 over worker/Dockerfile followed by worker/requirements.txt, first 12 hex digits)."""
    digest = hashlib.sha256((WORKER_DIR / "Dockerfile").read_bytes() + (WORKER_DIR / "requirements.txt").read_bytes())
    return f"ors-worker:{digest.hexdigest()[:12]}"


def _docker_cli() -> str | None:
    found = shutil.which("docker")
    if found:
        return found
    # A server started outside a login shell may not have Docker Desktop's folder on its PATH.
    for cand in ("/usr/local/bin/docker", "/opt/homebrew/bin/docker",
                 "/Applications/Docker.app/Contents/Resources/bin/docker"):
        if os.access(cand, os.X_OK):
            return cand
    return None


def _quiet(cmd: list[str], timeout: float = 10) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)  # noqa: S603 - fixed argv
    except (subprocess.SubprocessError, OSError):
        return None


def _owner_id() -> str:
    """Labels this installation's containers (by its data folder), so cleanup never touches another app's."""
    return hashlib.sha256(str(settings.data_dir.resolve()).encode()).hexdigest()[:12]


class DockerBackend(Backend):
    name = "docker"
    _cache: tuple[float, dict] | None = None

    @staticmethod
    def image() -> str:
        return settings.docker_image or expected_worker_image()

    def status(self, refresh: bool = False) -> dict:
        """Whether runs can use Docker now, and if not, why and what to do. Cached for 30 seconds."""
        now = time.monotonic()
        if not refresh and DockerBackend._cache and now - DockerBackend._cache[0] < 30:
            return DockerBackend._cache[1]
        st = self._check()
        DockerBackend._cache = (time.monotonic(), st)
        return st

    def _check(self) -> dict:
        image = self.image()
        base = {"available": False, "image": image, "custom_image": bool(settings.docker_image)}
        docker = _docker_cli()
        if ":" in str(settings.data_dir):
            return base | {"state": "unusable_path", "reason": f"The data folder's path ({settings.data_dir}) contains "
                           "':', which Docker cannot mount. Set ORS_DATA_DIR in .env to a folder whose path has no ':'."}
        if not docker:
            return base | {"state": "not_installed", "reason": "Docker is not installed. Install Docker Desktop (or "
                           "Docker Engine) to run code in disposable containers."}
        fmt = "{{.Id}}|{{.Created}}|{{range .Config.Env}}{{.}};{{end}}"
        r = _quiet([docker, "image", "inspect", "--format", fmt, image], timeout=10)
        if r is not None and r.returncode == 0:
            image_id, created, env = (r.stdout.strip().split("|") + ["", ""])[:3]
            py = next((e.split("=", 1)[1] for e in env.split(";") if e.startswith("PYTHON_VERSION=")), "")
            return base | {"available": True, "state": "ready", "reason": "", "image_id": image_id[:19],
                           "created": created[:19], "python": py}
        info = _quiet([docker, "info", "--format", "{{.ServerVersion}}"], timeout=10)
        if info is None or info.returncode != 0 or not info.stdout.strip():
            return base | {"state": "not_running", "reason": "Docker is installed but not running. Start Docker "
                           "Desktop; the app notices within 30 seconds (or press Check isolation in Settings & "
                           "privacy)."}
        if settings.docker_image:
            return base | {"state": "image_missing", "reason": f"Docker is running, but the image {image} (set by "
                           "ORS_DOCKER_IMAGE) does not exist. Build it, or remove ORS_DOCKER_IMAGE from .env to use "
                           "the standard worker image (make worker-image)."}
        older = _quiet([docker, "image", "ls", "-q", "ors-worker"], timeout=10)
        if older is not None and older.stdout.strip():
            return base | {"state": "image_outdated", "reason": "Docker is running, but the worker image was built "
                           "for an earlier version of the app. Run make worker-image in the project folder to "
                           "rebuild it (about a minute)."}
        return base | {"state": "image_missing", "reason": "Docker is running, but the worker image has not been "
                       "built yet. Run make worker-image in the project folder (about a minute the first time)."}

    def available(self) -> bool:
        return bool(self.status()["available"])

    def info(self, limits: Limits) -> BackendInfo:
        st = self.status()
        return BackendInfo(
            name=self.name, label="Docker container", isolation="container", network_blocked=True,
            filesystem_confined=True,
            description=f"Disposable container from image {st['image']}: no network, read-only root filesystem, "
                        "non-root user, all capabilities dropped, memory/CPU/process limits. Only the run's outputs "
                        "folder is writable; its inputs and code are read-only.",
            limits=asdict(limits) | {"cpus": 1, "processes": PIDS_LIMIT},
            image=st["image"], image_id=st.get("image_id") or None,
        )

    @staticmethod
    def _user() -> str:
        """Run as the server's own (non-root) uid so the mounted outputs folder is writable; never as root."""
        uid, gid = (os.getuid(), os.getgid()) if hasattr(os, "getuid") else (1000, 1000)
        return f"{uid}:{gid}" if uid != 0 else "65534:65534"

    def command(self, job_dir: Path, argv: list[str], limits: Limits, name: str) -> list[str]:
        job = job_dir.resolve()
        if ":" in str(job):
            raise ValueError("The data folder's path contains ':', which Docker cannot mount. Set ORS_DATA_DIR to a "
                             "path without ':'.")
        fsize = limits.max_file_mb * 1024 * 1024
        # USER/LOGNAME: the server's uid has no account in the image, and getpass.getuser() reads these first.
        env = {"HOME": "/tmp", "TMPDIR": "/tmp", "MPLCONFIGDIR": "/tmp", "MPLBACKEND": "Agg", "OMP_NUM_THREADS": "1",
               "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1", "LC_ALL": "C.UTF-8", "LANG": "C.UTF-8",
               "USER": "sandbox", "LOGNAME": "sandbox"}
        return [
            # --pull never: only ever run the image built on this machine, never one fetched from a registry.
            _docker_cli() or "docker", "run", "--pull", "never", "--init", "--name", name,
            "--label", f"{OWNER_LABEL}={_owner_id()}",
            "--label", f"{SESSION_LABEL}={SESSION_ID}", "--network", "none", "--hostname", "sandbox",
            "--memory", f"{limits.memory_mb}m", "--memory-swap", f"{limits.memory_mb}m",
            "--cpus", "1", "--pids-limit", str(PIDS_LIMIT),
            "--ulimit", f"cpu={limits.cpu_s}:{limits.cpu_s + 5}", "--ulimit", f"fsize={fsize}:{fsize}",
            "--ulimit", "core=0:0",
            "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=256m",
            "--security-opt", "no-new-privileges", "--cap-drop", "ALL",
            "--user", self._user(),
            *[x for k, v in env.items() for x in ("-e", f"{k}={v}")],
            "-v", f"{job}/inputs:/job/inputs:ro", "-v", f"{job}/code:/job/code:ro",
            "-v", f"{job}/outputs:/job/outputs:rw",
            "-w", "/job", self.image(),
            # The time limit, enforced inside the container: SIGTERM at the limit, SIGKILL 5 s later.
            # Python: -E ignore PYTHON* variables, -s no user site-packages, -u unbuffered (output survives a stop),
            # -B no .pyc files. Unlike -I, the script's own folder (code/) stays importable, so authors' scripts
            # split across several uploaded files work.
            "timeout", "-k", "5", str(limits.timeout_s), "python", "-E", "-s", "-u", "-B", *argv,
        ]

    def run(self, job_dir: Path, argv: list[str], limits: Limits) -> ExecResult:
        docker = _docker_cli() or "docker"
        name = f"ors-{job_dir.name}"
        try:
            cmd = self.command(job_dir, argv, limits, name)
        except ValueError as exc:
            return ExecResult(None, "", "", 0.0, setup_error=str(exc))
        out_path, err_path = job_dir / ".stdout", job_dir / ".stderr"
        killed = ""
        stopped: dict[str, str] = {}
        done = threading.Event()

        def stop(reason: str) -> None:
            stopped.setdefault("reason", reason)
            _quiet([docker, "kill", name], timeout=15)

        start = time.monotonic()
        try:
            with out_path.open("wb") as out_f, err_path.open("wb") as err_f:
                # Output goes straight to files, so what a run printed is kept even when it is stopped.
                try:
                    proc = subprocess.Popen(cmd, stdout=out_f, stderr=err_f,  # noqa: S603 - argv built here
                                            stdin=subprocess.DEVNULL, close_fds=True)
                except OSError as exc:  # the docker program itself is gone
                    DockerBackend._cache = None
                    return ExecResult(None, "", "", 0.0, setup_error=f"The container could not be started: {exc}")
                threading.Thread(target=watch_outputs, args=(job_dir / "outputs", limits, done, stop),
                                 daemon=True).start()
                try:
                    proc.wait(timeout=limits.timeout_s + CONTAINER_GRACE_S)
                except subprocess.TimeoutExpired:  # Docker itself stopped responding: stop the container
                    killed = f"time limit of {limits.timeout_s} s exceeded"
                    _quiet([docker, "kill", name], timeout=15)
                    try:
                        proc.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
            fmt = "{{.State.OOMKilled}}|{{.State.StartedAt}}|{{.State.FinishedAt}}"
            state = _quiet([docker, "inspect", "--format", fmt, name], timeout=10)
        finally:
            done.set()
            _quiet([docker, "rm", "-f", name], timeout=15)
        killed = killed or stopped.get("reason", "")
        duration = round(time.monotonic() - start, 3)
        stdout = out_path.read_text(errors="replace")
        stderr = err_path.read_text(errors="replace")
        out_path.unlink(missing_ok=True)
        err_path.unlink(missing_ok=True)
        code = proc.returncode
        oom, ran_s = False, None
        if state is not None and state.returncode == 0:
            oom_s, started, finished = (state.stdout.strip().split("|") + ["", ""])[:3]
            oom = oom_s == "true"
            ran_s = _seconds_between(started, finished)
        started_ok = ran_s is not None  # Docker records a start time only if the container actually started
        setup_error = ""
        if not killed:
            if not started_ok and code not in (0, None):
                # Docker could not start the container (daemon gone, image removed, mount refused): nothing ran.
                DockerBackend._cache = None
                detail = scrub_docker(stderr)
                setup_error = "The container could not be started" + (f": {detail}" if detail else ".")
            elif oom:
                killed = f"memory limit of {limits.memory_mb} MB exceeded"
            elif code in (124, 137) and ran_s is not None and ran_s >= limits.timeout_s - 0.5:
                # 124: stopped by `timeout` at the limit; 137: it ignored that and was killed 5 s later. A script
                # that merely exits with 124 before the limit is not a time-out.
                killed = f"time limit of {limits.timeout_s} s exceeded"
            elif code == 128 + signal.SIGXCPU and ran_s is not None and ran_s >= limits.cpu_s * 0.95:
                # On one CPU, CPU time cannot exceed the time the container ran.
                killed = f"CPU time limit of {limits.cpu_s} s exceeded"
            elif code == 128 + signal.SIGXFSZ and outputs_largest(job_dir / "outputs") >= limits.max_file_mb * 2**20:
                killed = f"output file size limit of {limits.max_file_mb} MB exceeded"
        return ExecResult(
            exit_code=code, stdout=_truncate(stdout), stderr=_truncate(stderr), duration_s=duration,
            timed_out="time limit" in killed, killed_reason=killed, setup_error=setup_error,
        )


def outputs_largest(out_dir: Path) -> int:
    largest = 0
    for root, _dirs, names in os.walk(out_dir, followlinks=False):
        for name in names:
            try:
                largest = max(largest, os.lstat(os.path.join(root, name)).st_size)
            except OSError:
                pass
    return largest


def _parse_docker_time(text: str) -> datetime | None:
    """Docker's RFC 3339 times have nanoseconds; an unset time is year 1."""
    m = re.match(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:\d{2})$", text.strip())
    if not m or m.group(1).startswith("0001"):
        return None
    frac = (m.group(2) or "0")[:6].ljust(6, "0")
    return datetime.fromisoformat(f"{m.group(1)}.{frac}{'+00:00' if m.group(3) == 'Z' else m.group(3)}")


def _seconds_between(started: str, finished: str) -> float | None:
    a, b = _parse_docker_time(started), _parse_docker_time(finished)
    return (b - a).total_seconds() if a and b else None


def scrub_docker(stderr: str) -> str:
    """Docker's own error line, without the CLI's prefix."""
    lines = [ln.strip() for ln in stderr.strip().splitlines() if ln.strip()]
    line = next((ln for ln in lines if "Error" in ln or "error" in ln), lines[-1] if lines else "")
    return line.replace("docker: ", "").replace("Error response from daemon: ", "")[:300]


def cleanup_containers() -> int:
    """Remove stopped containers this installation left behind (for example when the server stopped mid-run).
    Containers of other installations, such as a test server with its own data folder, carry another label and
    are left alone."""
    docker = _docker_cli()
    if not docker:
        return 0
    # Only stopped containers: a running one finishes by itself (the time limit is enforced inside it), and it may
    # belong to another server process that shares this data folder.
    r = _quiet([docker, "ps", "-a", "--filter", f"label={OWNER_LABEL}={_owner_id()}",
                "--filter", "status=exited", "--filter", "status=created", "--filter", "status=dead",
                "--format", "{{.ID}} {{.Label \"" + SESSION_LABEL + "\"}}"], timeout=10)
    rows = [ln.split() for ln in r.stdout.splitlines()] if r is not None and r.returncode == 0 else []
    ids = [row[0] for row in rows if row and (len(row) < 2 or row[1] != SESSION_ID)]
    if ids:
        _quiet([docker, "rm", "-f", *ids], timeout=30)
    return len(ids)


BACKENDS: dict[str, Backend] = {
    "docker": DockerBackend(),
    "macos": MacSandboxBackend(),
    "process": ProcessBackend(),
}


@dataclass
class Selection:
    backend: Backend | None
    reason: str


def select_backend(code_origin: str, exclude: frozenset[str] = frozenset()) -> Selection:
    """Choose where code of a given origin may run. Returns backend=None when it must not run. ``exclude`` names
    backends that just failed to start a run, so a retry moves on to the next one."""
    mode = settings.sandbox
    docker = BACKENDS["docker"]

    def usable(name: str) -> bool:
        return name not in exclude and BACKENDS[name].available()

    if code_origin == "uploaded":
        if mode in {"auto", "docker"} and usable("docker"):
            return Selection(docker, "Uploaded code runs only in a disposable Docker container.")
        if mode not in {"auto", "docker"}:
            why = f"ORS_SANDBOX is set to '{mode}', so Docker is not used. Set ORS_SANDBOX=auto in .env to allow it."
        else:
            why = docker.status()["reason"]
        return Selection(None, "Code supplied with the paper is only executed inside a Docker container. "
                               f"{why} Nothing was executed.")

    if code_origin == "template" and mode == "demo":
        return Selection(None, "Execution is disabled (ORS_SANDBOX=demo). The plan and generated code are "
                               "shown, but nothing was executed.")

    strongest_first = ["docker", "macos", "process"]
    order = {"docker": ["docker"], "macos": ["macos"], "process": ["process"]}.get(mode, strongest_first)
    if mode == "demo":  # system scripts (profiling, PDF text extraction) still need to run
        order = strongest_first
    for name in order:
        if usable(name):
            return Selection(BACKENDS[name], "")
    if code_origin == "system":  # the app's own fixed scripts: use the strongest option there is
        b = next((BACKENDS[n] for n in strongest_first if usable(n)), BACKENDS["process"])
        return Selection(b, f"The configured sandbox '{mode}' is not available, so the app's own scripts use the "
                            f"{b.info(Limits()).label}.")
    return Selection(None, f"The configured sandbox '{mode}' is not available on this machine. Nothing was "
                           "executed. Set ORS_SANDBOX=auto to use the best available option.")


def sandbox_status(refresh: bool = False) -> dict:
    limits = Limits()
    docker = BACKENDS["docker"].status(refresh=refresh)
    out = {"configured": settings.sandbox, "backends": {}, "docker": docker}
    unavailable = {"docker": docker["reason"], "macos": "Only available on macOS.", "process": ""}
    for name, b in BACKENDS.items():
        ok = b.available()
        out["backends"][name] = {"available": ok, "reason": "" if ok else unavailable[name], **b.info(limits).to_dict()}
    for origin in ("system", "template", "uploaded"):
        sel = select_backend(origin)
        out[origin] = {"backend": sel.backend.name if sel.backend else None, "reason": sel.reason}
    return out


WORKER_SCRIPTS_DIR = BACKEND_DIR / "app" / "worker_scripts"
