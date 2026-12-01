#!/bin/sh
# Remaining post-QC training and scoring, run on a CUDA box (deep models first, then LightGBM).
#   tmux new -d -s tide 'sh scripts/server_run.sh'
set -e
cd "$(dirname "$0")/.."
PY=.venv/bin/python
L=data/server_run.log
log() { echo "$(date '+%F %T') $*" >> $L; }
step() { log "start $1"; shift; "$@"; }
step deep_main     sh -c "$PY scripts/deep.py main --seeds 5 --resume > data/deep_main.log 2>&1"
step deep_v2       sh -c "$PY scripts/deep.py main --v2 --seeds 5 --resume > data/deep_v2.log 2>&1"
step deep_aug_v2   sh -c "$PY scripts/deep.py main --aug --v2 --seeds 5 --resume > data/deep_aug_v2.log 2>&1"
step deep_early    sh -c "$PY scripts/deep.py early --seeds 3 --resume > data/deep_early.log 2>&1"
step deep_nowx     sh -c "$PY scripts/deep.py main --no-future-met --seeds 2 --resume > data/deep_nowx.log 2>&1"
step deep_sfonly   sh -c "$PY scripts/deep.py main --sf-only --seeds 2 --resume > data/deep_sfonly.log 2>&1"
export TIDE_THREADS=${TIDE_THREADS:-8}
step tab_main      sh -c "$PY scripts/tabular.py main > data/tab_main.log 2>&1"
step tab_aug       sh -c "$PY scripts/tabular.py main --aug > data/tab_aug.log 2>&1"
step tab_early     sh -c "$PY scripts/tabular.py early > data/tab_early.log 2>&1"
step blend         sh -c "$PY scripts/blend.py blend deep gbm ridge --gfs-members deep_aug_v2 gbm_aug ridge_aug > data/blend.log 2>&1"
step calibrate     sh -c "$PY scripts/calibrate.py app ridge gbm deep deep_v2 deep_aug_v2 blend > data/calibrate.log 2>&1"
step evaluate      sh -c "$PY scripts/evaluate.py > data/evaluate.log 2>&1"
step forcing_error sh -c "$PY scripts/forcing_error.py > data/forcing_error.log 2>&1"
step events        sh -c "$PY scripts/events.py > data/events.log 2>&1"
step report        sh -c "$PY scripts/report.py > data/report.log 2>&1"
log "all done"
