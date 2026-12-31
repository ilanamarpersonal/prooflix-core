"""The log store for shared folders: a commit file has exactly one winner (needs a JDK, pyspark and the Delta jars)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from prooflix import storage_check

BUILD = Path(__file__).resolve().parents[2] / "spark" / "delta-storage" / "build.sh"
JDKS = [os.environ.get("JAVA_HOME"), "/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home"]


@pytest.fixture(scope="module")
def jar(tmp_path_factory):
    pyspark = pytest.importorskip("pyspark")
    jdk = next((j for j in JDKS if j and (Path(j) / "bin" / "javac").is_file()), None)
    delta = next((p.parent for d in (".ivy2.5.2", ".ivy2") for p in
                  (Path.home() / d / "jars").glob("io.delta_delta-storage-*.jar")), None)
    if jdk is None or delta is None:
        pytest.skip("needs a JDK 17 and the Delta jars (run a pipeline once)")
    spark = Path(pyspark.__file__).parent / "jars"
    out = tmp_path_factory.mktemp("jar") / "prooflix-delta-storage.jar"
    env = {**os.environ, "JAVA_HOME": jdk}
    subprocess.run([str(BUILD), str(spark), str(delta), str(out)], check=True, env=env)
    return jdk, f"{out}:{spark}/*:{delta}/*"


def test_a_commit_file_has_exactly_one_winner(jar, tmp_path, monkeypatch):
    monkeypatch.setenv("JAVA_HOME", jar[0])
    monkeypatch.setenv("PROOFLIX_STORAGE_CHECK_CLASSPATH", jar[1])
    folder = tmp_path / "race"
    assert storage_check.race(folder, writers=4, files=500) == (0, 0)
    assert not folder.exists()  # it cleans up


def test_a_failed_writer_is_reported(jar, tmp_path, monkeypatch):
    monkeypatch.setenv("JAVA_HOME", jar[0])
    monkeypatch.setenv("PROOFLIX_STORAGE_CHECK_CLASSPATH", jar[1])
    with pytest.raises(RuntimeError, match="A writer failed"):
        storage_check.race(tmp_path / "race", writers=1, files=1, log_store="no.such.Store")


def test_a_folder_that_shows_files_late_is_reported(jar, tmp_path, monkeypatch):
    monkeypatch.setenv("JAVA_HOME", jar[0])
    monkeypatch.setenv("PROOFLIX_STORAGE_CHECK_CLASSPATH", jar[1])
    (tmp_path / "race" / "meet").mkdir(parents=True)
    (tmp_path / "race" / "meet" / "0.1").touch()  # the other writer came to the first file, and never to the second
    with pytest.raises(RuntimeError, match="lookupcache=pos"):
        storage_check.write(tmp_path / "race", writer=0, writers=2, files=2)
