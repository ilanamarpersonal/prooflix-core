"""The code a distributed run's worker gets."""

from __future__ import annotations

import tarfile

import pytest

from prooflix import code_package


def test_only_code_is_packed_and_data_is_linked(tmp_path):
    ws, lake = tmp_path / "ws", tmp_path / "lake"
    lake.mkdir()
    for f in ("src/a.py", "src/__pycache__/a.pyc", "src/.hidden", "conf/spark.yaml", "seeds/dim.csv", ".prooflix/runs/r.json",
              "sub/pipelines/p.yaml", "sub/src/b.py"):
        (ws / f).parent.mkdir(parents=True, exist_ok=True)
        (ws / f).write_text(f)
    (tmp_path / "secret").write_text("x")
    (ws / "src" / "link.py").symlink_to(tmp_path / "secret")
    (ws / "data").symlink_to(lake)
    package = code_package.build(ws, [ws, ws / "sub"])
    assert package.links == {"data": str(lake.resolve())} and package.projects == (".", "sub")
    out = tmp_path / "out"
    code_package.unpack(package.data, package.sha256, out)
    files = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())
    assert files == ["conf/spark.yaml", "seeds/dim.csv", "src/a.py", "sub/src/b.py"]
    with pytest.raises(code_package.PackageError, match="damaged"):
        code_package.unpack(package.data + b"x", package.sha256, out)


def test_a_huge_workspace_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(code_package, "MAX_BYTES", 10)
    (tmp_path / "seeds").mkdir()
    (tmp_path / "seeds" / "big.csv").write_text("x" * 11)
    with pytest.raises(code_package.PackageError, match="keep data in source/ or data/"):
        code_package.build(tmp_path, [tmp_path])


def test_executors_get_the_links_not_the_data_behind_them(tmp_path):
    lake = tmp_path / "lake"
    (code := tmp_path / "code").mkdir()
    lake.mkdir()
    (lake / "big.parquet").write_text("x")
    (code / "seeds").mkdir()
    (code / "seeds" / "types.csv").write_text("a")
    (code / "data").symlink_to(lake)
    code_package.pack_unpacked(code, tmp_path / "code.tar.gz")
    with tarfile.open(tmp_path / "code.tar.gz") as tar:
        names = {m.name.removeprefix("./"): m for m in tar.getmembers()}
    assert names["seeds/types.csv"].isfile()
    assert names["data"].issym() and names["data"].linkname == str(lake)
    assert not [n for n in names if "big.parquet" in n]
