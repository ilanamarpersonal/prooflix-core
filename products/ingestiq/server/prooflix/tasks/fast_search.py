"""Rebuild the Object Model's fast-search indexes: a flow's Rebuild fast search step.

``prooflix.tasks.fast_search:rebuild`` asks the server's indexer to bring each type's index up to date (all the
published types with Fast search on when ``types`` is empty), one after another, and waits for each. By default
it applies only the table's new Delta versions (the indexer builds from scratch when there is no index yet, the
definition changed or the changes can't be followed: the job's note says why); ``full`` always builds from
scratch. The step succeeds when every index is up to date, and fails when there is none to rebuild (no published
type has Fast search on); its output is how many objects each job went through. The builds show in
the Object Model like ones started there; stopping the run cancels the build in progress.
"""

from __future__ import annotations

import time

WAITING = ("queued", "running")
LOG_EVERY = 15  # seconds between progress lines


def rebuild(types: list[str] | None = None, full: bool = False, ctx=None) -> dict:
    if ctx is None:
        raise RuntimeError("prooflix.tasks.fast_search runs as a Prooflix task (it needs the server's indexer)")
    service = ctx.service("fast_search")
    available = service.types()
    names = list(types or sorted(available))
    unknown = [n for n in names if n not in available]
    if unknown:
        raise ValueError(f"No published type with Fast search on: {', '.join(unknown)}")
    if not names:
        raise RuntimeError("No published type has Fast search on: nothing to rebuild. Turn on Fast search for a type "
                           "in the Object Model and publish it, or remove this step")
    built: dict[str, int] = {}
    for name in names:
        job = service.rebuild(name, full)
        if job is None:
            raise RuntimeError("Fast search needs OpenSearch: set PROOFLIX_SEARCH_URL in Settings & Management → System")
        ctx.log(f"{name}: {'rebuilding its fast-search index from scratch' if full else 'applying new table changes'}")
        last = 0.0
        while job.state in WAITING:
            if ctx.wait(1):
                service.cancel(name)
                raise RuntimeError(f"stopped while rebuilding {name}")
            if time.monotonic() - last >= LOG_EVERY and job.state == "running":
                last = time.monotonic()
                total = f" of {job.total:,}" if job.total else ""
                ctx.log(f"{name}: {job.done:,}{total} objects")
        if job.state != "done":
            raise RuntimeError(f"{name}: the index wasn't built ({job.state}{': ' + job.error if job.error else ''})")
        built[name] = job.done
        how = "rebuilt from scratch" if job.kind == "full" else "updated from the table's changes"
        ctx.log(f"{name}: {how}, {job.done:,} objects" + (f" ({job.note})" if job.note else ""))
    return {"objects": sum(built.values()), "types": built}
