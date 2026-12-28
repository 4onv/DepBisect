"""Fresh venv and isolated working directory per candidate (not security sandbox)."""
import os
import pathlib
import shutil
import subprocess
import tempfile
import venv
from .core import Outcome, apply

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

class ProbeResult(tuple):
    """Keep the (outcome, reason) pair for callers that unpack or compare it."""

    def __new__(cls, outcome, reason, phase, reason_code):
        result = super().__new__(cls, (outcome, reason))
        result.phase = phase
        result.reason_code = reason_code
        return result

    def __getnewargs__(self):
        return (*self, self.phase, self.reason_code)


class Runner:
    def __init__(self, good, project, wheelhouse, command, timeout, allow_index=False,
                 *, project_subdir=None):
        self.good = good
        self.project = project.resolve()
        self.wheelhouse = wheelhouse.resolve() if wheelhouse else None
        self.command = command
        self.timeout = timeout
        self.allow_index = allow_index
        self.project_subdir = project_subdir
        self._test_cwd(self.project)

    def _test_cwd(self, project):
        if self.project_subdir is None:
            return project
        subdir = pathlib.Path(self.project_subdir)
        message = "--project-subdir must be a relative directory in the project copy"
        if not self.project_subdir or subdir.anchor:
            raise ValueError(message)
        try:
            target = (project / subdir).resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise ValueError(message) from exc
        if not target.is_relative_to(project.resolve()) or not target.is_dir():
            raise ValueError(message)
        return target

    def __call__(self, changes):
        pins = apply(self.good, changes)
        phase = "setup"
        try:
            with tempfile.TemporaryDirectory(prefix="depbisect-") as root:
                root = pathlib.Path(root)
                work = root / "project"
                copy_project(self.project, work, wheelhouse=self.wheelhouse)
                # The copy can omit directories that exist in the checkout.
                test_cwd = self._test_cwd(work)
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
                def run(args, *, cwd=work):
                    return subprocess.run(args, cwd=cwd, env=env,
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                          timeout=self.timeout, check=False).returncode
                if pins:
                    install = [str(python), "-m", "pip", "install", "--no-deps",
                               "--only-binary=:all:", "--no-input", "-r", str(req)]
                    if not self.allow_index:
                        install += ["--no-index"]
                    if self.wheelhouse:
                        install += ["--find-links", str(self.wheelhouse)]
                    phase = "install"
                    if run(install):
                        return ProbeResult(Outcome.UNKNOWN, "package installation failed",
                                           phase, "install_failed")
                phase = "dependency_check"
                if run([str(python), "-m", "pip", "check"]):
                    return ProbeResult(Outcome.UNKNOWN, "dependency constraints are inconsistent",
                                       phase, "inconsistent_dependencies")
                command = [str(python) if self.command[0] in ("python", "python3") else self.command[0],
                           *self.command[1:]]
                # Windows resolves a relative executable from the caller, ignoring cwd.
                if (
                    os.name == "nt"
                    and self.project_subdir is not None
                    and os.path.dirname(command[0])
                    and not pathlib.Path(command[0]).anchor
                ):
                    command[0] = str(test_cwd / command[0])
                phase = "test"
                code = run(command, cwd=test_cwd)
                if code == 0:
                    return ProbeResult(Outcome.PASS, "test exit 0", phase, "test_passed")
                if code == 1:
                    return ProbeResult(Outcome.FAIL, "test exit 1", phase, "test_failed")
                return ProbeResult(Outcome.UNKNOWN, f"test exit {code} (expected 0 or 1)",
                                   phase, "unexpected_exit")
        except subprocess.TimeoutExpired:
            label = {"setup": "environment setup", "install": "package installation",
                     "dependency_check": "dependency check", "test": "test command"}[phase]
            return ProbeResult(Outcome.UNKNOWN, f"{label} timed out", phase, "timeout")
        except (OSError, subprocess.SubprocessError) as exc:
            code = "os_error" if isinstance(exc, OSError) else "subprocess_error"
            return ProbeResult(Outcome.UNKNOWN, type(exc).__name__, phase, code)
