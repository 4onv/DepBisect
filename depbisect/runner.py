"""Fresh venv and isolated working directory per candidate (not security sandbox)."""
import os
import pathlib
import shutil
import subprocess
import tempfile
import venv
from contextlib import contextmanager
from time import monotonic
from .core import Outcome, ProbeResult, apply

EXCLUDED = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".env",
            ".env.local", ".env.production", "node_modules", ".mypy_cache", ".tox",
            ".ssh", ".aws", ".npmrc", ".pypirc", "dist", "build"}
def copy_project(source, destination, *, wheelhouse=None):
    # No symlinks, no known private/build directories; copy only source selected by caller.
    def ignore(directory, names):
        parent = pathlib.Path(directory)
        ignored = {n for n in names if n in EXCLUDED or n.startswith(".env.") or
                   (parent / n).is_symlink()}
        # Runner resolves both paths. Prune only this child, never another directory of the same name.
        if wheelhouse is not None and parent == wheelhouse.parent:
            ignored.add(wheelhouse.name)
        return ignored
    shutil.copytree(source, destination, ignore=ignore)

class Runner:
    def __init__(self, good, project, wheelhouse, command, timeout, allow_index=False):
        self.good = good
        self.project = project.resolve()
        self.wheelhouse = wheelhouse.resolve() if wheelhouse else None
        self.command = command
        self.timeout = timeout
        self.allow_index = allow_index

    def __call__(self, changes):
        phase_seconds = {}
        outcome, reason = self._probe(apply(self.good, changes), phase_seconds)
        return ProbeResult(outcome, reason, phase_seconds)

    def _probe(self, pins, phase_seconds):
        phase = "environment setup"

        @contextmanager
        def timed(name):
            started = monotonic()
            try:
                yield
            finally:
                # A phase that times out or fails still took this long.
                phase_seconds[name] = monotonic() - started

        try:
            with tempfile.TemporaryDirectory(prefix="depbisect-") as root:
                root = pathlib.Path(root)
                with timed("setup"):
                    work = root / "project"
                    copy_project(self.project, work, wheelhouse=self.wheelhouse)
                    home = root / "home"
                    home.mkdir()
                    venv_dir = root / "venv"
                    # Match python -m venv. Copying a relocatable macOS interpreter
                    # can leave it unable to find libpython relative to the executable.
                    venv.EnvBuilder(with_pip=True, symlinks=os.name != "nt").create(venv_dir)
                    bindir = venv_dir / ("Scripts" if os.name == "nt" else "bin")
                    python = bindir / ("python.exe" if os.name == "nt" else "python")
                    env = {"PATH": str(bindir) + os.pathsep + os.defpath,
                           "HOME": str(home), "USERPROFILE": str(home),
                           "VIRTUAL_ENV": str(venv_dir), "PIP_CONFIG_FILE": os.devnull,
                           "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INPUT": "1",
                           "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
                           "TMPDIR": str(root), "TMP": str(root), "TEMP": str(root)}
                    for key in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT"):
                        if key in os.environ: env[key] = os.environ[key]
                    req = root / "pins.txt"
                    req.write_text("".join(f"{n}=={v}\n" for n, v in sorted(pins.items())))
                def run(args):
                    return subprocess.run(args, cwd=work, env=env,
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                          timeout=self.timeout, check=False).returncode
                if pins:
                    install = [str(python), "-m", "pip", "install", "--no-deps",
                               "--only-binary=:all:", "--no-input", "-r", str(req)]
                    if not self.allow_index:
                        install += ["--no-index"]
                    if self.wheelhouse:
                        install += ["--find-links", str(self.wheelhouse)]
                    phase = "package installation"
                    with timed("install"):
                        code = run(install)
                    if code:
                        return Outcome.UNKNOWN, "package installation failed"
                phase = "dependency check"
                with timed("dependency_check"):
                    code = run([str(python), "-m", "pip", "check"])
                if code:
                    return Outcome.UNKNOWN, "dependency constraints are inconsistent"
                command = [str(python) if self.command[0] in ("python", "python3") else self.command[0],
                           *self.command[1:]]
                phase = "test command"
                with timed("test"):
                    code = run(command)
                if code == 0:
                    return Outcome.PASS, "test exit 0"
                if code == 1:
                    return Outcome.FAIL, "test exit 1"
                return Outcome.UNKNOWN, f"test exit {code} (expected 0 or 1)"
        except subprocess.TimeoutExpired:
            return Outcome.UNKNOWN, f"{phase} timed out"
        except (OSError, subprocess.SubprocessError) as exc:
            return Outcome.UNKNOWN, type(exc).__name__
