#!/usr/bin/env bash
# Verify the workspace hydration model using a locally supplied, pinned TLC jar.
set -euo pipefail

repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
version=1.8.0
expected=fdffef247f563ef6edbfd44958d2a82db79e7564e07cb673262d896353fa6713
jar="${TLA2TOOLS_JAR:-$HOME/.cache/tla2tools/tla2tools-v${version}.jar}"
optional=0
if [[ $# == 1 && $1 == --if-available ]]; then
  optional=1
elif [[ $# != 0 ]]; then
  echo 'usage: scripts/run-tlc.sh [--if-available]' >&2
  exit 2
fi

if ! command -v java >/dev/null || [[ ! -f $jar ]]; then
  if [[ $optional == 1 ]]; then
    echo "[SKIP] Java or pinned TLC v${version} is unavailable"
    exit 0
  fi
  echo "[FAIL] Java and pinned TLC v${version} are required (set TLA2TOOLS_JAR)" >&2
  exit 1
fi

jar="$(cd -- "$(dirname -- "$jar")" && pwd -P)/$(basename -- "$jar")"
if command -v shasum >/dev/null; then
  actual="$(shasum -a 256 "$jar" | awk '{print $1}')"
else
  actual="$(sha256sum "$jar" | awk '{print $1}')"
fi
if [[ $actual != "$expected" ]]; then
  echo '[FAIL] TLC jar SHA-256 mismatch' >&2
  exit 1
fi

scratch="$(mktemp -d "${TMPDIR:-/tmp}/workspace-tlc.XXXXXX")"
trap 'rm -rf -- "$scratch"' EXIT
spec="$repo/formal/tla/WorkspaceHydration"
if ! (cd -- "$scratch" && java -XX:+UseParallelGC -Xmx512m -cp "$jar" tlc2.TLC \
    -workers 1 -noGenerateSpecTE -metadir meta -config "$spec.cfg" "$spec.tla") \
    >"$scratch/tlc.log" 2>&1 ||
   ! grep -Fq 'Model checking completed. No error has been found.' "$scratch/tlc.log"; then
  cat "$scratch/tlc.log" >&2
  exit 1
fi
grep -E '^[0-9]+ states generated' "$scratch/tlc.log"
