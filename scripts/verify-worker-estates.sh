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
exec uv run --no-project --managed-python --python '>=3.13' python -B - <<'PY'
import importlib, json, sys, unittest
from vignette.execution import verify
from vignette.language import compile_entity

SPECS = [
    ("models.automata.worker", "WorkerEstate", {"accounted": 3}),
    ("models.automata.lineage", "ThreadView", None),
    ("models.automata.handoff", "CohortHandoff", None),
    ("models.automata.task", "TaskAcceptance", None),
    ("models.automata.process_gate", "ProcessGate", None),
]
for mod_name, cls_name, within in SPECS:
    entity = getattr(importlib.import_module(mod_name), cls_name)
    res = verify(compile_entity(entity), termination=True, within=within)
    print(json.dumps(res, sort_keys=True))
    if not res.get("all_paths_terminate"):
        raise SystemExit(f"{cls_name}: non-terminating path")
suite = unittest.defaultTestLoader.discover("model_tests")
outcome = unittest.TextTestRunner(verbosity=2).run(suite)
sys.exit(0 if outcome.wasSuccessful() else 1)
PY
