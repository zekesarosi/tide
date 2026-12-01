#!/bin/sh
# Reproduce everything from scratch (downloads take ~2 h because of the Open-Meteo rate limit;
# training ~1 h on a CUDA GPU box, ~3 h on Apple silicon). Run from research/tide-models/.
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
$PY scripts/stofs_baseline.py
# Training and scoring (deep models, baselines, LightGBM/ridge, blend, online bias correction,
# calibration, evaluation, events, report): the same steps as on the GPU box.
BASELINES=1 sh scripts/server_run.sh
