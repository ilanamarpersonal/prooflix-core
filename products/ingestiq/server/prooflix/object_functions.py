"""Functions on objects: Python in the workspace's ``functions/`` folder, run in an isolated process.

A function is marked with ``@function(...)`` (see ``functions_runner.py`` for what its code can
use). **Read** functions compute a value from an object and its linked objects (shown on object
pages and as columns of object sets, search results and Studio tables, callable by AI Assist and
MCP). A read function with a ``schedule`` (cron, UTC) is computed for every object of its type on
that schedule and its values are stored (``function_schedule.py``): its column then shows the
stored value at once, and Studio tables can sort by it. **Action** functions compute edits (to any objects the user
sees), which the server checks and applies like an action's.

- The server reads each function's settings from the source with ``ast``: it never imports or runs
  workspace code to list it.
- Only **published** code runs: an admin publishes a module (its code is kept, versioned, in the
  object model's database), so editing the file changes nothing until it is published again.
  Admins can test-run the file as it is.
- Each run is a separate Python process (``functions_runner.py``) with no environment (so none of
  the server's secrets), a temporary working folder, CPU and memory limits, and a time limit. It
  reads objects only by asking the server, which answers with the caller's access and masking.
  It runs as the same operating-system user as the server, without network isolation: that is
  why only admins publish.
"""

from __future__ import annotations

import ast
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

FOLDER = "functions"
MODULE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
KINDS = ("read", "action")
RETURNS = ("number", "string", "boolean", "json")
PARAM_TYPES = ("string", "number", "boolean")
MAX_CODE = 200_000
TIME_LIMIT = 20  # seconds of wall time per run
CPU_LIMIT = 15  # seconds of CPU per run
MEMORY_LIMIT = 1024 * 1024 * 1024  # bytes (where the system enforces it)
MAX_OUTPUT = 10_000  # characters of printout kept for a test run
COLUMN_RETURNS = ("number", "string", "boolean")  # read functions that can be a column (and be scheduled)
RUNNER = Path(__file__).with_name("functions_runner.py")


class FunctionError(ValueError):
    """A function can't be listed or run (bad settings, no such function, a run that failed)."""


@dataclass
class FunctionDef:
    module: str
    name: str
    on: str
    kind: str = "read"
    returns: str = "string"
    label: str = ""
    description: str = ""
    params: dict[str, str] = field(default_factory=dict)
    allowed: list[str] = field(default_factory=list)
    schedule: str = ""  # cron (UTC): computed for every object of its type and stored
    line: int = 0

    def public(self) -> dict:
        return {"module": self.module, "name": self.name, "on": self.on, "kind": self.kind, "returns": self.returns,
                "label": self.label or self.name.replace("_", " ").capitalize(), "description": self.description,
                "params": self.params, "allowed": self.allowed, "schedule": self.schedule, "line": self.line}


def sha(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def parse(module: str, code: str) -> tuple[list[FunctionDef], list[str]]:
    """The functions a module defines, read from its source without running it, and its problems."""
    try:
        tree = ast.parse(code, filename=f"{FOLDER}/{module}.py")
    except SyntaxError as e:
        return [], [f"line {e.lineno}: {e.msg}"]
    found, problems = [], []
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        for dec in node.decorator_list:
            if not (isinstance(dec, ast.Call) and getattr(dec.func, "id", getattr(dec.func, "attr", None)) == "function"):
                continue
            try:
                settings = {k.arg: ast.literal_eval(k.value) for k in dec.keywords if k.arg}
                if dec.args:
                    settings.setdefault("on", ast.literal_eval(dec.args[0]))
            except ValueError:
                problems.append(f"line {dec.lineno}: @function settings must be plain values (text, lists, dicts)")
                continue
            try:
                found.append(_definition(module, node, settings))
            except FunctionError as e:
                problems.append(f"line {dec.lineno}: {node.name}: {e}")
    names = [f.name for f in found]
    problems += [f"{n} is defined twice" for n in sorted({n for n in names if names.count(n) > 1})]
    return found, problems


def _definition(module: str, node: ast.FunctionDef, s: dict) -> FunctionDef:
    if not NAME.match(node.name):
        raise FunctionError("a function's name is lowercase letters, digits and _")
    on, kind = s.get("on"), s.get("kind", "read")
    if not isinstance(on, str) or not re.match(r"^[A-Z][A-Za-z0-9]{0,63}$", on):
        raise FunctionError('give the object type it works on: @function(on="Customer")')
    if kind not in KINDS:
        raise FunctionError(f"kind is {' or '.join(KINDS)}")
    returns = s.get("returns", "string")
    if kind == "read" and returns not in RETURNS:
        raise FunctionError(f"returns is one of {', '.join(RETURNS)}")
    params = s.get("params") or {}
    if not isinstance(params, dict) or any(not NAME.match(str(k)) or v not in PARAM_TYPES for k, v in params.items()):
        raise FunctionError(f"params maps names to {', '.join(PARAM_TYPES)}")
    if kind == "read" and params:
        raise FunctionError("read functions take no params")
    allowed = s.get("allowed") or []
    if not isinstance(allowed, list) or any(not isinstance(p, str) or not re.match(r"^(role|user):.+$", p)
                                            for p in allowed):
        raise FunctionError('allowed lists principals like "role:user" or "user:dana"')
    if kind == "read" and allowed:
        raise FunctionError("read functions are for everyone who sees the type (allowed is for actions)")
    args = [a.arg for a in node.args.args]
    need = ["obj", "objects", "edits"] if kind == "action" else ["obj", "objects"]
    if len(args) < len(need):
        raise FunctionError(f"it takes ({', '.join(need)}{', ...params' if kind == 'action' else ''})")
    missing = [p for p in params if p not in args[len(need):] and not node.args.kwarg]
    if missing:
        raise FunctionError(f"params {', '.join(missing)} aren't arguments of the function")
    for key in ("label", "description", "schedule"):
        if not isinstance(s.get(key, ""), str):
            raise FunctionError(f"{key} is text")
    schedule = s.get("schedule", "").strip()
    if schedule:
        if kind != "read" or returns not in COLUMN_RETURNS:
            raise FunctionError(f"only read functions that return {', '.join(COLUMN_RETURNS)} can have a schedule")
        from .pipelines.cron import Cron, CronError

        try:
            schedule = Cron.parse(schedule).expression
        except CronError as e:
            raise FunctionError(f"schedule: {e}") from None
    return FunctionDef(module=module, name=node.name, on=on, kind=kind, returns=returns if kind == "read" else "",
                       label=s.get("label", "")[:100], description=s.get("description", "")[:1000],
                       params=dict(params), allowed=list(allowed), schedule=schedule, line=node.lineno)


def workspace_modules(root: Path) -> dict[str, str]:
    """The workspace's function modules: {module: code}."""
    folder = Path(root) / FOLDER
    out = {}
    if folder.is_dir():
        for p in sorted(folder.glob("*.py")):
            if MODULE.match(p.stem) and p.is_file():
                try:
                    out[p.stem] = p.read_text()[:MAX_CODE]
                except OSError as e:
                    log.warning("%s can't be read: %s", p, e)
    return out


class ModuleConflict(Exception):
    """The file isn't what the editor started from (someone else changed, created or removed it)."""


TEMPLATE = '''"""Functions on {type} objects."""

from prooflix_functions import function


@function(on="{type}", returns="string", label="Summary",
          description="A short description of the {lower}.")
def {lower}_summary({lower}, objects):
    return f"{{{lower}.title}} ({{{lower}.key}})"
'''


def template(type_name: str) -> str:
    """A starter module: one read function on ``type_name``."""
    lower = re.sub(r"(?<!^)(?=[A-Z])", "_", type_name).lower()
    return TEMPLATE.format(type=type_name, lower=lower if NAME.match(lower) else "obj")


def _module_path(root: Path, module: str) -> Path:
    if not MODULE.match(module):
        raise ValueError(f"{module} isn't a module name: lowercase letters, digits and _, starting with a letter")
    folder = Path(root) / FOLDER
    if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
        raise ValueError(f"the workspace's {FOLDER}/ isn't a plain folder")
    path = folder / f"{module}.py"
    if path.is_symlink():
        raise ValueError(f"{FOLDER}/{module}.py is a link: edit it where it points")
    return path


def save_module(root: Path, module: str, code: str, base: str | None) -> None:
    """Write ``functions/<module>.py``. ``base`` is the sha of the code the editor started from (None: a new
    module, which must not exist yet); ModuleConflict when the file isn't that any more. Atomic."""
    if len(code) > MAX_CODE:
        raise ValueError(f"a module is at most {MAX_CODE:,} characters")
    path = _module_path(root, module)
    current = path.read_text() if path.is_file() else None
    if base is None and current is not None:
        raise ModuleConflict(f"{FOLDER}/{module}.py already exists")
    if base is not None and (current is None or sha(current) != base):
        raise ModuleConflict(f"{FOLDER}/{module}.py changed since you opened it: reload it, then make your change "
                             "again")
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_name(f".{path.name}.saving")
    tmp.write_text(code)
    os.replace(tmp, path)  # a reader never sees half a file


def delete_module(root: Path, module: str, base: str) -> None:
    """Remove ``functions/<module>.py`` if it's still the code the editor saw (``base``)."""
    path = _module_path(root, module)
    if not path.is_file():
        raise ModuleConflict(f"{FOLDER}/{module}.py is already gone")
    if sha(path.read_text()) != base:
        raise ModuleConflict(f"{FOLDER}/{module}.py changed since you opened it: reload it first")
    path.unlink()


def coerce_param(kind: str, value):
    if value is None or value == "":
        return None
    if kind == "number":
        n = float(value)
        return int(n) if n.is_integer() else n
    if kind == "boolean":
        return value if isinstance(value, bool) else str(value).lower() in ("1", "true", "yes", "on")
    return str(value)[:2000]


def _limits():  # in the child, before it runs anything
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (CPU_LIMIT, CPU_LIMIT))
        try:
            resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT, MEMORY_LIMIT))
        except (ValueError, OSError):
            pass  # not enforced on every system (macOS)
    except ImportError:
        pass
    os.setsid()  # its own process group: killed with everything it starts


def run(module: str, code: str, calls: list[dict], serve: Callable[[dict], object]) -> tuple[list[dict], str]:
    """Run calls ([{function, kind, object, params}]) of one module's code in a new process. ``serve``
    answers its object reads ({op, ...} → result, raising LookupError to refuse). Returns each call's
    result ({value} or {edits} or {error}) and what the code printed."""
    with tempfile.TemporaryDirectory(prefix="prooflix-fn-") as tmp:
        env = {"PATH": "/usr/bin:/bin", "HOME": tmp, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
        try:
            proc = subprocess.Popen([sys.executable, "-I", "-S", str(RUNNER)], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=tmp, env=env, text=True,
                                    bufsize=1, preexec_fn=_limits if os.name == "posix" else None)
        except OSError as e:
            raise FunctionError(f"the function process can't start: {e}") from None
        killed = threading.Event()

        def kill():
            killed.set()
            try:
                os.killpg(proc.pid, 9) if os.name == "posix" else proc.kill()
            except OSError:
                pass

        timer = threading.Timer(TIME_LIMIT, kill)
        timer.start()
        err_chunks: list[str] = []
        err_reader = threading.Thread(target=lambda: err_chunks.append(proc.stderr.read(MAX_OUTPUT * 4)), daemon=True)
        err_reader.start()
        results = None
        try:
            proc.stdin.write(json.dumps({"module": module, "code": code, "calls": calls}, default=str) + "\n")
            proc.stdin.flush()
            for line in proc.stdout:
                msg = json.loads(line)
                if msg.get("done"):
                    results = msg["results"]
                    break
                try:
                    reply = {"result": serve(msg)}
                except LookupError as e:
                    reply = {"error": str(e)}
                proc.stdin.write(json.dumps(reply, default=str) + "\n")
                proc.stdin.flush()
        except (BrokenPipeError, ValueError, OSError):
            pass
        finally:
            timer.cancel()
            try:
                proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                kill()
            err_reader.join(timeout=2)
        output = "".join(err_chunks)[:MAX_OUTPUT]
        if results is None:
            reason = (f"it ran longer than {TIME_LIMIT} s" if killed.is_set()
                      else f"it stopped (exit code {proc.returncode})")
            tail = output.strip().splitlines()[-1:] if output.strip() else []
            raise FunctionError(f"The function didn't finish: {reason}" + (f": {tail[0][:300]}" if tail else ""))
        return results, output
