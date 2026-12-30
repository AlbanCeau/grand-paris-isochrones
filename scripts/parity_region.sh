#!/bin/bash
# parity_region.py on the Mac mini, with its environment (ticket #94). Everything it uses is in this folder, apart from the other tests' Java,
# Python packages and compiled engine, which it only reads.   region.sh start UNTIL | stop | show | again NETWORK CHUNK [CASE] | work ...
set -u
W=$HOME/Dev/idf_tests/r5-region
cd "$W/code" || exit 1
export JAVA_HOME=$HOME/Dev/idf_tests/tools/jdk/Contents/Home PYTHONPATH=${ENGINE:-$W/code/engine}:$W/code/src PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
export PATH=$HOME/Dev/idf_transit/.venv/bin:/usr/bin:/bin:/usr/sbin:/sbin XDG_CACHE_HOME=$W/cache
P=scripts/parity_region.py; running() { pgrep -f "^[^ ]*python[^ ]* $P run"; }
case ${1:-} in
  start) running > /dev/null && { echo "already running"; exit 1; }
    nohup nice -n 19 python $P run "$W/keep" --until "$2" --threads "${3:-6}" > "$W/start.log" 2>&1 < /dev/null & sleep 1; running > /dev/null && echo started || cat "$W/start.log" ;;
  stop) running | xargs kill && echo "stopping" ;;
  show) python $P show "$W/keep"; tail -n 6 "$W/run.log" 2> /dev/null; running > /dev/null && echo running || echo "not running" ;;
  work) shift; nice python $P work "$W/keep" "$@" ;;
  trial) shift; nice /usr/bin/time -l python $P work "$W/trial" "$@" ;;
  again) shift; nice python $P again "$W/keep" "$@" ;;
  *) sed -n 2,3p "$0"; exit 1 ;;
esac
