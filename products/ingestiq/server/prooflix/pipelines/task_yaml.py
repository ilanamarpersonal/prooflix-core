"""Add, replace or remove one task in a pipeline's YAML text.

Only the lines of that task (and the ``depends_on`` of the tasks around it) change: every other
line, comments included, stays as it is, like ``schedule_yaml`` does for the schedule. Each edit is
checked by reading the text back: when it doesn't hold exactly what was asked, nothing is returned.
"""

from __future__ import annotations

import copy
from typing import Any

import yaml


class TaskEditError(ValueError):
    """The file is laid out in a way these edits don't handle: edit its YAML."""


def _tasks_node(source: str) -> yaml.SequenceNode:
    root = yaml.compose(source, Loader=yaml.SafeLoader)
    if isinstance(root, yaml.MappingNode):
        for key, value in root.value:
            if key.value == "tasks" and isinstance(value, yaml.SequenceNode) and not value.flow_style and value.value:
                if all(isinstance(t, yaml.MappingNode) for t in value.value):
                    return value
    raise TaskEditError("tasks isn't written as a list with one '- ' per task: edit it in the YAML tab")


def _last_line(node: yaml.Node) -> int:
    """The line after the node's last one. (A block collection's own end mark is the next token's start, past
    blank lines and comments that belong to what follows, so its last child is used.)"""
    if isinstance(node, yaml.CollectionNode) and not node.flow_style and node.value:
        last = node.value[-1]
        return _last_line(last[1] if isinstance(last, tuple) else last)
    mark = node.end_mark
    return mark.line if mark.column == 0 and mark.line > node.start_mark.line else mark.line + 1


def _dash(lines: list[str], node: yaml.Node) -> tuple[int, int]:
    """Line and column of the '- ' that starts a task."""
    line = node.start_mark.line
    column = lines[line].find("-")
    if column < 0 or lines[line][:column].strip() or column >= node.start_mark.column:
        raise TaskEditError("a task doesn't start on the line of its '- ': edit it in the YAML tab")
    return line, column


def _key_of(node: yaml.MappingNode) -> str | None:
    return next((v.value for k, v in node.value if k.value == "key"), None)


def _find(source: str, key: str) -> tuple[int, yaml.MappingNode]:
    for i, node in enumerate(_tasks_node(source).value):
        if _key_of(node) == key:
            return i, node
    raise TaskEditError(f"no task '{key}'")


def _render(task: dict[str, Any], column: int) -> list[str]:
    text = yaml.safe_dump([task], sort_keys=False, default_flow_style=None, width=110, allow_unicode=True)
    return [" " * column + line if line else line for line in text.rstrip("\n").split("\n")]


def _splice(source: str, start: int, end: int, new: list[str]) -> str:
    lines = source.split("\n")
    lines[start:end] = new
    return "\n".join(lines)


def _tasks(source: str) -> list[dict[str, Any]]:
    return copy.deepcopy(yaml.safe_load(source)["tasks"])  # deepcopy: YAML aliases share objects


def _checked(before: str, after: str, tasks: list[dict[str, Any]]) -> str:
    """``after``, once it reads back as ``before`` with these tasks."""
    try:
        same = yaml.safe_load(after) == {**yaml.safe_load(before), "tasks": tasks}
    except yaml.YAMLError:
        same = False
    if not same:
        raise TaskEditError("the file's layout can't be edited here: edit it in the YAML tab")
    return after


def _tasks_line(source: str) -> tuple[int, str, str, yaml.Node]:
    """The ``tasks:`` line: its number, its text up to the colon, the comment after it, and its value."""
    root = yaml.compose(source, Loader=yaml.SafeLoader)
    for key, value in root.value if isinstance(root, yaml.MappingNode) and not root.flow_style else []:
        if key.value == "tasks" and isinstance(value, yaml.SequenceNode):
            line = key.start_mark.line
            text = source.split("\n")[line]
            colon = text.index(":", key.end_mark.column) + 1
            after = text[value.end_mark.column:] if value.end_mark.line == line else text[colon:]
            return line, text[:colon], f"  {after.strip()}" if after.strip().startswith("#") else "", value
    raise TaskEditError("tasks isn't written as a list with one '- ' per task: edit it in the YAML tab")


def insert_task(source: str, task: dict[str, Any], index: int) -> str:
    """The YAML with ``task`` at position ``index`` (after the last one when past the end)."""
    if yaml.safe_load(source).get("tasks") == []:
        line, start, comment, value = _tasks_line(source)
        return _checked(source, _splice(source, line, value.end_mark.line + 1,
                                        [start + comment, *_render(task, 2)]), [task])
    nodes = _tasks_node(source).value
    lines = source.split("\n")
    index = max(0, min(index, len(nodes)))
    first, column = _dash(lines, nodes[0])
    ends = [_last_line(n) for n in nodes]
    # blank lines between the tasks: the new one gets one too
    spaced = len(nodes) < 2 or any(not lines[e].strip() for e in ends[:-1] if e < len(lines))
    new = _render(task, column)
    if index:
        at = ends[index - 1]
        new = ([""] if spaced else []) + new
    else:
        at = first
        while at > 0 and lines[at - 1].lstrip().startswith("#"):  # above the comment that introduces the first task
            at -= 1
        new = new + ([""] if spaced else [])
    tasks = _tasks(source)
    tasks.insert(index, copy.deepcopy(task))
    return _checked(source, _splice(source, at, at, new), tasks)


def replace_task(source: str, key: str, task: dict[str, Any]) -> str:
    """The YAML with the task ``key`` replaced by ``task`` (comments inside it go; those around it stay)."""
    index, node = _find(source, key)
    start, column = _dash(source.split("\n"), node)
    tasks = _tasks(source)
    tasks[index] = copy.deepcopy(task)
    return _checked(source, _splice(source, start, _last_line(node), _render(task, column)), tasks)


def remove_task(source: str, key: str) -> str:
    """The YAML without the task ``key`` and the comment lines right above it."""
    index, node = _find(source, key)
    lines = source.split("\n")
    if len(_tasks(source)) == 1:  # the only one: tasks: []
        line, start, comment, value = _tasks_line(source)
        return _checked(source, _splice(source, line, _last_line(value), [f"{start} []{comment}"]), [])
    start, _ = _dash(lines, node)
    end = _last_line(node)
    while start > 0 and lines[start - 1].lstrip().startswith("#"):
        start -= 1
    if start > 0 and not lines[start - 1].strip() and (end >= len(lines) or not lines[end].strip()):
        start -= 1  # don't leave two blank lines behind
    elif index == 0 and end < len(lines) and not lines[end].strip():
        end += 1  # nor one right under "tasks:"
    tasks = _tasks(source)
    del tasks[index]
    return _checked(source, _splice(source, start, end, []), tasks)


def set_depends_on(source: str, key: str, depends_on: list[str]) -> str:
    """The YAML with the task's ``depends_on`` set (removed when empty)."""
    index, node = _find(source, key)
    tasks = _tasks(source)
    if list(tasks[index].get("depends_on") or []) == depends_on:
        return source
    if depends_on:
        tasks[index]["depends_on"] = list(depends_on)
    else:
        tasks[index].pop("depends_on", None)
    lines = source.split("\n")
    dash_line, dash_column = _dash(lines, node)
    if node.flow_style:
        return _checked(source, _splice(source, dash_line, _last_line(node), _render(tasks[index], dash_column)), tasks)
    text = f"depends_on: [{', '.join(depends_on)}]"
    found = next(((k, v) for k, v in node.value if k.value == "depends_on"), None)
    if found is None:
        end = _last_line(node)
        return _checked(source, _splice(source, end, end, [" " * node.start_mark.column + text]), tasks)
    line, end = found[0].start_mark.line, _last_line(found[1])
    if line == dash_line:  # "- depends_on: ...": the '- ' stays
        if not depends_on:
            tasks[index]["depends_on"] = []
        return _checked(source, _splice(source, line, end, [lines[line][: found[0].start_mark.column] + text]), tasks)
    new = [" " * found[0].start_mark.column + text] if depends_on else []
    return _checked(source, _splice(source, line, end, new), tasks)
