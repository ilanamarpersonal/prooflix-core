"""Change a pipeline's ``name`` and ``description`` in its YAML text.

Only those two values change: every other line, comments included, stays as it is. The result is read
back and checked, as ``task_yaml.py`` does.
"""

from __future__ import annotations

import yaml

from .task_yaml import TaskEditError, _last_line


def _scalar(value: str) -> str:
    """The value as YAML writes it after a top-level key, quoted when it has to be."""
    return yaml.safe_dump({"k": value}, width=100_000, allow_unicode=True)[len("k: "):].rstrip("\n")


def _set(source: str, key: str, value: str | None, after: str | None = None) -> str:
    """``key`` set to ``value``, or left out when None. A new one goes under the key ``after``, else first."""
    root = yaml.compose(source, Loader=yaml.SafeLoader)
    if not isinstance(root, yaml.MappingNode) or root.flow_style or not root.value:
        raise TaskEditError("the file isn't written as one 'key: value' per line: edit it in the YAML tab")
    nodes = {k.value: (k, v) for k, v in root.value}
    lines = source.split("\n")
    if key in nodes:
        name, old = nodes[key]
        if value is None:
            del lines[name.start_mark.line:_last_line(old)]
            return "\n".join(lines)
        start, end = old.start_mark.index, old.end_mark.index
        text = source[start:end]  # a block text (| or >) ends past its last line: those line ends stay
        ends = text[len(text.rstrip("\n")):]
        space = " " if source[start - 1] == ":" else ""  # "description:" without a value
        return source[:start] + space + _scalar(value) + ends + source[end:]
    if value is None:
        return source
    at = _last_line(nodes[after][1]) if after in nodes else root.value[0][0].start_mark.line
    lines[at:at] = [f"{key}: {_scalar(value)}"]
    return "\n".join(lines)


def set_details(source: str, name: str, description: str | None) -> str:
    """The YAML with this name and description (None: without one)."""
    try:
        before = yaml.safe_load(source)
        after = _set(_set(source, "name", name), "description", description, after="name")
        wanted = {k: v for k, v in before.items() if k != "description"} | {"name": name}
        if description is not None:
            wanted["description"] = description
        same = yaml.safe_load(after) == wanted
    except (yaml.YAMLError, AttributeError):
        same = False
    if not same:
        raise TaskEditError("the file's layout can't be edited here: edit it in the YAML tab")
    return after
