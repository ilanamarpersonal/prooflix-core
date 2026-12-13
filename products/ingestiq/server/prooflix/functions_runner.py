"""Runs published object functions in a separate process (started by ``object_functions.run``).

This file is executed on its own (``python -I functions_runner.py``), never imported by the
server. It reads one job from stdin, runs each function call, and talks to the server over
stdin/stdout in JSON lines: a function reads objects only by asking the server (``get``,
``links``, ``find``), which answers with the caller's access. Printouts of the function go to
stderr, so they can't break the protocol.

What function code sees (the ``prooflix_functions`` module)::

    from prooflix_functions import function

    @function(on="Customer", returns="number", label="Accounts over 10,000")
    def big_accounts(customer, objects):
        return sum(1 for a in objects.links(customer, "accounts") if (a.balance or 0) > 10_000)

    @function(on="Customer", returns="number", label="Total balance", schedule="0 2 * * *")  # stored nightly
    def balance_total(customer, objects):
        return sum(a.balance or 0 for a in objects.links(customer, "accounts"))

    @function(on="Customer", kind="action", label="Freeze all accounts", params={"note": "string"},
              allowed=["role:user"])
    def freeze_all(customer, objects, edits, note=""):
        for a in objects.links(customer, "accounts"):
            edits.set(a, "status", "frozen")
"""

from __future__ import annotations

import json
import sys
import time
import traceback
import types

MAX_REQUESTS = 500  # object reads one run may ask for
_proto_out = None


def _send(msg: dict) -> None:
    _proto_out.write(json.dumps(msg, default=str) + "\n")
    _proto_out.flush()


def _ask(op: str, **args):
    global _requests
    _requests += 1
    if _requests > MAX_REQUESTS:
        raise RuntimeError(f"too many object reads (at most {MAX_REQUESTS} per run)")
    _send({"op": op, **args})
    line = sys.stdin.readline()
    if not line:
        raise RuntimeError("the server stopped answering")
    reply = json.loads(line)
    if "error" in reply:
        raise LookupError(reply["error"])
    return reply["result"]


_requests = 0


class Obj:
    """An object: ``.type``, ``.key``, ``.title``, and its properties as attributes or items."""

    __slots__ = ("type", "key", "title", "properties")

    def __init__(self, d: dict):
        self.type = d["type"]
        self.key = d["key"]
        self.title = d.get("title")
        self.properties = dict(d.get("properties") or {})

    def __getattr__(self, name):
        try:
            return self.properties[name]
        except KeyError:
            raise AttributeError(f"{self.type} has no property {name}") from None

    def __getitem__(self, name):
        return self.properties[name]

    def get(self, name, default=None):
        return self.properties.get(name, default)

    def __repr__(self):
        return f"<{self.type} {self.key}>"


class Objects:
    """Reads objects through the server, with the caller's access."""

    def get(self, type: str, key) -> Obj | None:
        d = _ask("get", type=type, key=str(key))
        return Obj(d) if d else None

    def links(self, obj: Obj, link: str, limit: int = 1000) -> list[Obj]:
        return [Obj(d) for d in _ask("links", type=obj.type, key=str(obj.key), link=link, limit=int(limit))]

    def find(self, type: str, limit: int = 1000, **equals) -> list[Obj]:
        """Objects of a type whose properties equal the given values, e.g. find("Account", status="frozen")."""
        return [Obj(d) for d in _ask("find", type=type, equals={k: str(v) for k, v in equals.items()},
                                     limit=int(limit))]


class Edits:
    """What an action function changes: collected here, checked and applied by the server."""

    def __init__(self):
        self.items: list[dict] = []

    def set(self, obj: Obj, property: str, value) -> None:
        if len(self.items) >= 1000:
            raise RuntimeError("at most 1000 edits per run")
        self.items.append({"type": obj.type, "key": str(obj.key), "property": property, "value": value})


def function(on: str, kind: str = "read", returns: str = "string", label: str = "", description: str = "",
             params: dict | None = None, allowed: list | None = None, schedule: str = ""):
    """Marks an object function (the server reads these settings from the source, without running it)."""
    def mark(fn):
        fn.__prooflix_function__ = {"on": on, "kind": kind}
        return fn
    return mark


def main() -> None:
    global _proto_out
    _proto_out = sys.stdout
    sys.stdout = sys.stderr  # print() in a function goes to stderr (shown on a test run)
    job = json.loads(sys.stdin.readline())
    sdk = types.ModuleType("prooflix_functions")
    sdk.function, sdk.Obj, sdk.Objects, sdk.Edits = function, Obj, Objects, Edits
    sys.modules["prooflix_functions"] = sdk
    namespace: dict = {"__name__": f"prooflix_function_{job['module']}"}
    results = []
    try:
        exec(compile(job["code"], f"functions/{job['module']}.py", "exec"), namespace)
    except BaseException:  # noqa: BLE001 - a broken module fails every call
        err = traceback.format_exc(limit=5)
        _send({"done": True, "results": [{"error": err} for _ in job["calls"]]})
        return
    for call in job["calls"]:
        fn = namespace.get(call["function"])
        start = time.monotonic()
        if not callable(fn) or not hasattr(fn, "__prooflix_function__"):
            results.append({"error": f"no function {call['function']} in {job['module']}.py"})
            continue
        try:
            obj = Obj(call["object"])
            if call["kind"] == "action":
                edits = Edits()
                fn(obj, Objects(), edits, **call.get("params", {}))
                results.append({"edits": edits.items, "ms": round((time.monotonic() - start) * 1000)})
            else:
                value = fn(obj, Objects())
                json.dumps(value)  # must be JSON
                results.append({"value": value, "ms": round((time.monotonic() - start) * 1000)})
        except BaseException as e:  # noqa: BLE001
            tb = traceback.extract_tb(e.__traceback__)
            where = next((f"line {f.lineno}" for f in reversed(tb) if f.filename.startswith("functions/")), "")
            results.append({"error": f"{type(e).__name__}: {e}" + (f" ({where})" if where else "")})
    _send({"done": True, "results": results})


if __name__ == "__main__":
    main()
