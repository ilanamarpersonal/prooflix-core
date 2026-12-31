"""Puts the Spark packages on Spark's own class path: link_jars.py <the packages' jars> <Spark's jars folder>.

A package brings libraries that Spark has too (Jackson, Hadoop, Parquet), often in another version. Only one may be on the
class path, or chance decides which is used: Spark's own wins, as it does with spark.jars.packages.
"""

import re
import sys
from pathlib import Path


def library(name: str) -> str:
    return re.sub(r"-\d[\w.\-]*\.jar$", "", name)


def main(packages: Path, spark: Path) -> None:
    own = {library(j.name) for j in spark.glob("*.jar")}
    for jar in sorted(packages.glob("*.jar")):
        name = jar.name.split("_", 1)[1]  # Ivy's names start with the organisation: io.delta_delta-storage-4.3.1.jar
        if library(name) not in own:
            (spark / name).symlink_to(jar)
            print("added", name)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
