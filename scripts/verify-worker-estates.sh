#!/usr/bin/env bash
set -euo pipefail
if [[ $# != 1 || ! -f "$1/vignette/language.py" ]]; then
    echo "usage: $0 TRUSTED_VIGNETTE_CHECKOUT" >&2
    exit 2
fi
vignette=$(cd -- "$1" && pwd -P)
cd -- "$(dirname -- "$0")/.."
export PYTHONPATH="$vignette" PYTHONDONTWRITEBYTECODE=1 UV_OFFLINE=1
uv run --locked ruff format --check models model_tests
uv run --locked ruff check models model_tests
uv run --locked ty check --extra-search-path "$vignette" models model_tests
python=(uv run --no-project --managed-python --python '>=3.13' python -B)
"${python[@]}" -m vignette --spec models.automata.worker:WorkerEstate verify --termination --within accounted=3
"${python[@]}" -m vignette --spec models.automata.lineage:ThreadView verify --termination
"${python[@]}" -m vignette --spec models.automata.handoff:CohortHandoff verify --termination
"${python[@]}" -m vignette --spec models.automata.task:TaskAcceptance verify --termination
exec "${python[@]}" -m unittest discover -s model_tests -v
