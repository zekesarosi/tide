#!/bin/sh
# Reproduce everything from scratch (downloads take ~2 h because of the Open-Meteo rate limit;
# training ~3 h on an Apple-silicon GPU). Run from research/tide-models/.
set -e
PY=.venv/bin/python
[ -x "$PY" ] || { uv venv --python 3.13 .venv && uv pip install --python $PY -r requirements.txt; }
$PY scripts/fetch_coops.py
$PY scripts/fetch_met.py all
$PY scripts/fetch_stofs.py
$PY scripts/build_dataset.py --no-qc
$PY scripts/qc_sf.py
$PY scripts/build_dataset.py
$PY scripts/drivers.py
$PY scripts/baselines.py main early
$PY scripts/stofs_baseline.py
$PY scripts/tabular.py main
$PY scripts/tabular.py main --aug
$PY scripts/tabular.py early
$PY scripts/deep.py main --seeds 5
$PY scripts/deep.py main --v2 --seeds 5
$PY scripts/deep.py main --aug --v2 --seeds 5
$PY scripts/deep.py early --seeds 3
$PY scripts/deep.py main --no-future-met --seeds 2
$PY scripts/deep.py main --sf-only --seeds 2
$PY scripts/evaluate.py
$PY scripts/events.py
$PY scripts/report.py
