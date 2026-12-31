#!/bin/sh
# Compiles the log store: build.sh <Spark's jars folder> <Delta's jars folder> <output jar>
set -eu
here=$(cd "$(dirname "$0")" && pwd)
bin="${JAVA_HOME:+$JAVA_HOME/bin/}"
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
"${bin}javac" --release 17 -d "$out" -cp "$1/*:$2/*" "$here"/src/io/prooflix/delta/*.java
"${bin}jar" --create --file "$3" -C "$out" .
