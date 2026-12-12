"""Filesystem and Git boundaries for the local CLI (macOS and Linux)."""
import errno
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

BASE = Path(__file__).resolve().parent
ENGINE = BASE / ".build" / "engine"
MAX_CONFIG = 1024 * 1024
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE_FLAGS = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW


class InputError(ValueError):
    """An actionable, safe-to-display configuration or usage error."""


class OperationError(ValueError):
    """A runtime failure with a safe public message."""


def local_path(value, *, absolute=False):
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise InputError("Use a nonempty, printable local path")
    if value.startswith("//"):
        raise InputError("Use a local path with a single leading slash")
    path = Path(value)
    if absolute and not path.is_absolute():
        raise InputError("Use absolute paths in REPOMIND_HOME and repos.json")
    if ".." in path.parts:
        raise InputError("Use a direct path without '..' components")
    path = path.absolute()
    # macOS supplies /var/folders/... in TMPDIR and aliases /tmp to /private/tmp.
    if sys.platform == "darwin" and path.parts[1:2] in (("var",), ("tmp",)):
        path = Path("/private", *path.parts[1:])
    for component in (*reversed(path.parents), path):
        try:
            info = component.lstat()
        except FileNotFoundError:
            break
        except OSError as exc:
            raise InputError("Cannot inspect path. Check parent directories and permissions") from exc
        if stat.S_ISLNK(info.st_mode):
            raise InputError("Use a physical path without symbolic links")
    return path


def expand_home(value):
    if value == "~" or value.startswith("~/"):
        return os.path.expanduser(value)
    return value


def overlaps(a, b):
    return a.is_relative_to(b) or b.is_relative_to(a)


def state_path():
    value = os.environ.get("REPOMIND_HOME", "~/.repomind-local")
    state = local_path(expand_home(value), absolute=True)
    if overlaps(state, BASE):
        raise InputError("Set REPOMIND_HOME outside the tool checkout")
    for parent in (state, *state.parents):
        try:
            (parent / ".git").lstat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise InputError("Check REPOMIND_HOME directory permissions") from exc
        raise InputError("Set REPOMIND_HOME to a private directory outside Git checkouts")
    return state


def check_private(path, *, directory=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    valid = stat.S_ISDIR(info.st_mode) if directory else (
        stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    mode = 0o700 if directory else 0o600
    if not valid or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != mode:
        raise InputError(f"Use your own non-symlink {'directory' if directory else 'file'} "
                         f"with mode {mode:04o} for {'REPOMIND_HOME' if directory else path.name}")
    return True


def ensure_state(state):
    if not check_private(state, directory=True):
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        check_private(state, directory=True)


def database_path(state, lexical):
    ensure_state(state)
    db = state / ("lexical.db" if lexical else "hybrid.db")
    for suffix in ("-wal", "-shm", "-journal"):
        check_private(state / (db.name + suffix))
    if not check_private(db):
        os.close(os.open(db, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600))
    return db


def check_alias(alias):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,47}", alias):
        raise InputError("Use a 1–48 character alias starting with a letter or digit, then letters, digits, _ . -")


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InputError("Duplicate alias in repos.json. Keep one entry per repository")
        result[key] = value
    return result


def read_registry(state):
    if not check_private(state, directory=True):
        return {}
    cfg = state / "repos.json"
    if not check_private(cfg):
        return {}
    with os.fdopen(os.open(cfg, FILE_FLAGS), "rb") as stream:
        data = stream.read(MAX_CONFIG + 1)
    if len(data) > MAX_CONFIG:
        raise InputError("Reduce repos.json to at most 1 MiB")
    try:
        repos = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object)
    except (ValueError, RecursionError) as exc:
        raise InputError("Fix repos.json. Use UTF-8 JSON with unique aliases and absolute Git roots") from exc
    if not isinstance(repos, dict):
        raise InputError("Use a JSON object mapping aliases to absolute Git roots in repos.json")
    seen = set()
    for alias, value in repos.items():
        check_alias(alias)
        root = local_path(value, absolute=True)
        if overlaps(root, state) or overlaps(root, BASE) or root in seen:
            raise InputError("Use distinct roots in repos.json separate from state and the tool checkout")
        seen.add(root)
        repos[alias] = str(root)
    return repos


def write_registry(state, repos):
    data = (json.dumps(repos, indent=2) + "\n").encode()
    if len(data) > MAX_CONFIG:
        raise InputError("Registry would exceed 1 MiB. Use a separate REPOMIND_HOME")
    ensure_state(state)
    with tempfile.NamedTemporaryFile(dir=state, delete_on_close=False) as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
        os.replace(stream.name, state / "repos.json")


def git(root, *args, output=subprocess.PIPE):
    env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR") if k in os.environ}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1")
    try:
        return subprocess.run(
            ["git", "--no-optional-locks", "-c", "core.fsmonitor=false",
             "-c", "core.hooksPath=" + os.devnull, "-C", str(root), *args],
            cwd=BASE, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL,
            env=env, timeout=60, check=True).stdout
    except FileNotFoundError as exc:
        raise OperationError("Git is required. Check PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise OperationError("Git exceeded 60 seconds. Check the local checkout") from exc
    except subprocess.CalledProcessError as exc:
        raise OperationError("Git failed. Check checkout ownership, permissions and index") from exc


def tracked_paths(root, state):
    """Spool Git output privately so its timeout excludes parsing and inference."""
    with tempfile.TemporaryFile(dir=state) as stream:
        git(root, "ls-files", "-z", output=stream)
        stream.seek(0)
        tail = b""
        previous = b""
        while block := stream.read(65536):
            paths = (tail + block).split(b"\0")
            tail = paths.pop()
            if len(tail) > 65536:
                raise OperationError("Overlong Git index path")
            for raw in paths:
                if raw < previous:
                    raise OperationError("Unexpected Git path order. Check the index")
                if raw != previous:
                    yield os.fsdecode(raw)
                previous = raw
        if tail:
            raise OperationError("Truncated Git path listing")


def validate(root, state):
    if (overlaps(root, state) or overlaps(root, BASE) or not root.is_dir()
            or (root / ".git").is_symlink() or not (root / ".git").exists()):
        raise InputError("Use an exact, accessible Git root separate from state and the tool checkout")
    actual = os.fsdecode(git(root, "rev-parse", "--show-toplevel")).removesuffix("\n")
    if not actual or Path(actual) != root:
        raise InputError("Use the exact physical Git working tree root")


def engine_available():
    if ENGINE.parent.is_symlink() or ENGINE.is_symlink():
        raise InputError("Remove linked build paths and rerun ./setup.sh")
    if not ENGINE.exists():
        return False
    info = ENGINE.stat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o022
            or info.st_uid != os.getuid() or not os.access(ENGINE, os.X_OK)):
        raise InputError("Unsafe engine. Rebuild with ./setup.sh")
    return True


def read_source(root, path, limit, *, metadata=False):
    """Walk from an open root, refusing links even if entries change during sync."""
    if path.is_absolute() or ".." in path.parts or not path.name:
        return None
    directory = os.open(root, DIR_FLAGS)
    try:
        for component in path.parts[:-1]:
            child = os.open(component, DIR_FLAGS, dir_fd=directory)
            os.close(directory)
            directory = child
        info = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
            return None
        if metadata:
            return repr((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))
        with os.fdopen(os.open(path.name, FILE_FLAGS, dir_fd=directory), "rb") as stream:
            info = os.fstat(stream.fileno())
            if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                return stream.read(limit + 1)
    except OSError as exc:
        if exc.errno not in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
            raise
    finally:
        os.close(directory)
    return None
