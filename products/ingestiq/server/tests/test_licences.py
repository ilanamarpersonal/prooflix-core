"""The third-party licences file of the image (products/ingestiq/licences/collect.py)."""

from __future__ import annotations

import importlib.util
import json
import sys
import zipfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "licences" / "collect.py"


@pytest.fixture
def collect(monkeypatch):
    spec = importlib.util.spec_from_file_location("collect_licences", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "python_packages", lambda: [])
    return module


def build(tmp_path: Path, name: str, licence: str, files: dict[str, str]) -> tuple[Path, Path, Path]:
    """An Ivy folder with one jar, and an empty list of npm packages."""
    ivy = tmp_path / "ivy"
    (ivy / "cache" / "org.x" / name).mkdir(parents=True)
    (ivy / "jars").mkdir()
    (ivy / "cache" / "org.x" / name / "ivy-1.0.xml").write_text(f'<license name="{licence}" url="u"/>')
    with zipfile.ZipFile(ivy / "jars" / f"org.x_{name}-1.0.jar", "w") as z:
        for path, text in files.items():
            z.writestr(path, text)
    npm = tmp_path / "npm.json"
    npm.write_text(json.dumps([]))
    return npm, ivy, tmp_path / "out.txt"


def test_the_file_has_each_package_and_its_text(collect, tmp_path):
    paths = build(tmp_path, "lib", "MIT License", {"META-INF/LICENSE": "Copyright Ann", "a/License.class": "x"})
    collect.main(*paths)
    text = paths[2].read_text()
    assert "lib 1.0" in text and "Copyright Ann" in text and "Applies to: lib 1.0" in text


def test_a_notice_is_not_a_licence(collect, tmp_path):
    paths = build(tmp_path, "lib", "Apache-2.0", {"META-INF/NOTICE": "Made by Ann"})
    collect.main(*paths)
    text = paths[2].read_text()
    assert "Made by Ann" in text and "TERMS AND CONDITIONS FOR USE" in text  # the standard text is added


@pytest.mark.parametrize("licence, files, message", [
    ("The GNU General Public License, v2 with Universal FOSS Exception, v1.0", {"LICENSE": "GPL"}, "not one of those"),
    ("", {"LICENSE": "?"}, "not stated"),
    ("BSD-3-Clause", {"NOTICE": "Made by Ann"}, "no licence text"),
])
def test_the_build_stops(collect, tmp_path, licence, files, message):
    paths = build(tmp_path, "lib", licence, files)
    with pytest.raises(SystemExit, match=message):
        collect.main(*paths)
    assert not paths[2].exists()
