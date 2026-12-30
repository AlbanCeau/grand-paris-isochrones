#!/bin/bash
# Rerun the matrix-based results on the networks in place (2026-12-17: the depth networks), one job at a time.
# Commands from each result's stamp (results/*.json). Needs the live server on 8777 (L15 South). A failed step
# is logged and the next one runs.
cd "$(dirname "$0")/.." || exit 1
step(){ echo "=== $* $(date +%H:%M:%S)"; "$@" > outputs/logs/rerun_step.log 2>&1; rc=$?; tail -3 outputs/logs/rerun_step.log; [ $rc -ne 0 ] && echo "!!! FAILED ($rc): $*" && tail -15 outputs/logs/rerun_step.log; }
py(){ step uv run python "$@"; }
for T in 45 75 90; do
  py scripts/one_hour_city.py --scenario current --minutes $T
  for s in l15s gpe2027 gpe2029 gpe2031; do py scripts/one_hour_city.py --scenario $s --minutes $T --warm-start current; done
  py scripts/one_hour_city.py --scenario current-stepfree --minutes $T
  py scripts/one_hour_city.py --scenario gpe2031-stepfree --minutes $T --warm-start current-stepfree
done
py scripts/onehour_seeds.py --scenario gpe2031 --line 15
py scripts/onehour_seeds.py --scenario gpe2031-stepfree --line 15
for s in current gpe2031 current-stepfree gpe2031-stepfree; do py scripts/access_summary.py --scenario $s; done
py scripts/access_curves.py
IDF_SCENARIO=gpe2031 py scripts/journey_anatomy.py --station "Val de Fontenay"
IDF_SCENARIO=gpe2031 py scripts/journey_anatomy.py --station "Villejuif Louis Aragon"
py scripts/line_territories.py
py scripts/modes_by_time.py
py scripts/modes_by_time.py --area petite_couronne
py scripts/paris_short_trips.py
py scripts/l15_ring_pairs.py
py scripts/pair_speeds.py
py scripts/pair_speeds.py --bands current gpe2031
py scripts/pair_speeds.py --near-stations gpe2031
py scripts/pair_speeds.py --near-stations gpe2031 --min-activity 1000 --access
py scripts/pc_worst_trips.py
py scripts/station_reach.py
py scripts/station_vs_paris.py
py scripts/workplace_moves.py
py scripts/l15_south_crowfly.py
py scripts/l15_south_crowfly.py --set l3
py scripts/l15_south_sideways.py --maps
py scripts/l15_south_sideways.py --samples all
(cd scripts && uv run python l15_south_gaps.py > ../outputs/logs/rerun_step.log 2>&1; echo "=== l15_south_gaps rc=$?"; tail -3 ../outputs/logs/rerun_step.log)
py scripts/l15_south_page.py
py scripts/check_stepfree_dominance.py
py scripts/check_stepfree_dominance.py --base gpe2031
echo "=== done $(date +%H:%M:%S)"
