"""Isolated execution backends.

Every analysis, reproduction, data profile and PDF extraction runs in a separate
process (or container) with time, CPU and memory limits, and without network access
where the platform allows it. Code never runs inside the API server process.

Backends, strongest first:
  docker   container: --network none, read-only rootfs, non-root, cgroup memory/CPU/pids limits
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

import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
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


@dataclass
class ExecResult:
    exit_code: int | None
    stdout: str
    stderr: str
    duration_s: float
    timed_out: bool = False
    killed_reason: str = ""


@dataclass
class BackendInfo:
    name: str
    label: str
    isolation: str  # "container" | "os-sandbox" | "process" | "none"
    network_blocked: bool
    filesystem_confined: bool
    description: str
    limits: dict = field(default_factory=dict)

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
        try:
            proc.wait(timeout=limits.timeout_s)
        except subprocess.TimeoutExpired:
            kill(f"time limit of {limits.timeout_s} s exceeded")
            proc.wait()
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


class DockerBackend(Backend):
    name = "docker"
    _cache: tuple[float, bool] | None = None

    def available(self) -> bool:
        now = time.monotonic()
        if DockerBackend._cache and now - DockerBackend._cache[0] < 30:
            return DockerBackend._cache[1]
        ok = False
        docker = shutil.which("docker")
        if docker:
            try:
                r = subprocess.run([docker, "image", "inspect", settings.docker_image],
                                   capture_output=True, timeout=5)
                ok = r.returncode == 0
            except (subprocess.SubprocessError, OSError):
                ok = False
        DockerBackend._cache = (now, ok)
        return ok

    def info(self, limits: Limits) -> BackendInfo:
        return BackendInfo(
            name=self.name, label="Docker container", isolation="container", network_blocked=True,
            filesystem_confined=True,
            description=f"Disposable container from image {settings.docker_image}: no network, read-only "
                        "root filesystem, non-root user, all capabilities dropped, memory/CPU/process limits.",
            limits=asdict(limits),
        )

    @staticmethod
    def _user() -> str:
        """Run as the server's own (non-root) uid so the mounted outputs folder is writable; never as root."""
        uid, gid = (os.getuid(), os.getgid()) if hasattr(os, "getuid") else (1000, 1000)
        return f"{uid}:{gid}" if uid != 0 else "65534:65534"

    def run(self, job_dir: Path, argv: list[str], limits: Limits) -> ExecResult:
        docker = shutil.which("docker") or "docker"
        name = f"ors-{job_dir.name}"
        job = job_dir.resolve()
        cmd = [
            docker, "run", "--rm", "--name", name,
            "--network", "none",
            "--memory", f"{limits.memory_mb}m", "--memory-swap", f"{limits.memory_mb}m",
            "--cpus", "1", "--pids-limit", "128",
            "--read-only", "--tmpfs", "/tmp:rw,size=256m",
            "--security-opt", "no-new-privileges", "--cap-drop", "ALL",
            "--user", self._user(),
            "-e", "HOME=/tmp", "-e", "MPLCONFIGDIR=/tmp", "-e", "PYTHONHASHSEED=0", "-e", "PYTHONUNBUFFERED=1", "-e", "OMP_NUM_THREADS=1",
            "-v", f"{job}/inputs:/job/inputs:ro",
            "-v", f"{job}/code:/job/code:ro",
            "-v", f"{job}/outputs:/job/outputs:rw",
            "-w", "/job",
            settings.docker_image, "python", "-I", "-u", *argv,
        ]
        start = time.monotonic()
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=limits.timeout_s + 15)  # noqa: S603
            return ExecResult(r.returncode, _truncate(r.stdout.decode(errors="replace")),
                              _truncate(r.stderr.decode(errors="replace")), round(time.monotonic() - start, 3),
                              killed_reason="memory limit exceeded (container OOM)" if r.returncode == 137 else "")
        except subprocess.TimeoutExpired:
            subprocess.run([docker, "kill", name], capture_output=True)
            return ExecResult(None, "", "", round(time.monotonic() - start, 3), timed_out=True,
                              killed_reason=f"time limit of {limits.timeout_s} s exceeded")


BACKENDS: dict[str, Backend] = {
    "docker": DockerBackend(),
    "macos": MacSandboxBackend(),
    "process": ProcessBackend(),
}


@dataclass
class Selection:
    backend: Backend | None
    reason: str


def select_backend(code_origin: str) -> Selection:
    """Choose where code of a given origin may run. Returns backend=None when it must not run."""
    mode = settings.sandbox
    docker = BACKENDS["docker"]

    if code_origin == "uploaded":
        if mode in {"auto", "docker"} and docker.available():
            return Selection(docker, "Uploaded code runs only in a disposable Docker container.")
        return Selection(None, "Code supplied with the paper is only executed inside a Docker container, and "
                               "Docker is not available here. Start Docker and build the worker image "
                               "(see README) to enable this. Nothing was executed.")

    if code_origin == "template" and mode == "demo":
        return Selection(None, "Execution is disabled (ORS_SANDBOX=demo). The plan and generated code are "
                               "shown, but nothing was executed.")

    order = {
        "docker": ["docker"],
        "macos": ["macos"],
        "process": ["process"],
    }.get(mode, ["docker", "macos", "process"])
    if mode == "demo":  # system scripts (profiling, PDF text extraction) still need to run
        order = ["docker", "macos", "process"]
    for name in order:
        b = BACKENDS[name]
        if b.available():
            return Selection(b, "")
    if code_origin == "system":
        return Selection(BACKENDS["process"], "Fell back to a separate process.")
    return Selection(None, f"The configured sandbox '{mode}' is not available on this machine. Nothing was "
                           "executed. Set ORS_SANDBOX=auto to use the best available option.")


def sandbox_status() -> dict:
    limits = Limits()
    out = {"configured": settings.sandbox, "backends": {}}
    for name, b in BACKENDS.items():
        out["backends"][name] = {"available": b.available(), **b.info(limits).to_dict()}
    for origin in ("system", "template", "uploaded"):
        sel = select_backend(origin)
        out[origin] = {"backend": sel.backend.name if sel.backend else None, "reason": sel.reason}
    return out


WORKER_SCRIPTS_DIR = BACKEND_DIR / "app" / "worker_scripts"
