#!/bin/bash
# Rebuild the published site after the networks change, checked, then (only with --deploy) publish it.
#
#   scripts/rebuild_site.sh              # rebuild and check, no deploy
#   scripts/rebuild_site.sh --deploy     # the same, then deploy to Cloudflare Pages and check the live version
#
# Steps, one at a time (RAM, power), stopping at the first failure:
#   1. station page figures (idf-transit stations, ~5 min)
#   2. the export (idf-transit web)
#   3. identity against the local engine: an unrounded export (outputs/web-exact), web_identity.py plain and timed
#   4. station images: the old ones moved to data/processed/station_images-old-<stamp>/, all shot again from the
#      export served on 8778 (started here if nothing serves it, stopped at the end)
#   5. the identity results committed (version.json names the commit), the export again (the pages pick up the
#      images), idf-transit web --check
#   6. --deploy: the working tree must be committed (version.json names the commit; writeup/ may stay untracked),
#      wrangler pages deploy, then https://transports.albanceau.com/version.json must name the export's commit.
set -euo pipefail
cd "$(dirname "$0")/.."
DEPLOY=0; [ "${1:-}" = "--deploy" ] && DEPLOY=1
STAMP=$(date +%Y%m%d-%H%M)
step(){ echo; echo "=== $* ($(date +%H:%M:%S))"; }

if [ $DEPLOY = 1 ] && [ -n "$(git status --porcelain | grep -v '^?? writeup/')" ]; then
  echo "uncommitted changes: commit first (version.json records the commit)"; git status --short; exit 1
fi

step "1. station page figures"
uv run idf-transit stations

step "2. export"
uv run idf-transit web

step "3. identity with the local engine (unrounded export)"
uv run idf-transit web --exact --out outputs/web-exact
uv run python scripts/web_identity.py
uv run python scripts/web_identity.py --timed

step "4. station images"
SERVED=0
if ! curl -s -o /dev/null --max-time 3 http://127.0.0.1:8778/; then
  uv run idf-transit web --serve > outputs/logs/web-serve-$STAMP.log 2>&1 &
  SERVE_PID=$!; SERVED=1
  for _ in $(seq 1 60); do curl -s -o /dev/null --max-time 2 http://127.0.0.1:8778/ && break; sleep 1; done
fi
OLD=data/processed/station_images-old-$STAMP
mkdir -p "$OLD"
find data/processed/station_images -maxdepth 1 -name '*.jpg' -exec mv {} "$OLD"/ \;
echo "old images: $OLD ($(ls "$OLD" | wc -l | tr -d ' '))"
node scripts/station_images.mjs
echo "new images: $(ls data/processed/station_images/*.jpg | wc -l | tr -d ' ')"
[ $SERVED = 1 ] && kill $SERVE_PID

step "5. export with the images"
# the identity results are committed first: version.json would otherwise name a dirty tree
if [ -n "$(git status --porcelain results/web)" ]; then
  git add results/web && git commit -q -m "Web identity with the local engine after the site rebuild ($STAMP)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>" -- results/web
  git log --oneline -1
fi
uv run idf-transit web
uv run idf-transit web --check

if [ $DEPLOY = 1 ]; then
  step "6. deploy"
  npx wrangler pages deploy outputs/web --project-name idf-transports --branch main --commit-dirty=true
  # the commit the export records (an incremental export that changed nothing keeps the one that made it)
  WANT=$(python3 -c "import json; print(json.load(open('outputs/web/version.json'))['commit'])")
  for _ in $(seq 1 30); do
    LIVE=$(curl -s --max-time 5 "https://transports.albanceau.com/version.json?$(date +%s)" | python3 -c "import json,sys; print(json.load(sys.stdin)['commit'])" 2>/dev/null || true)
    [ "$LIVE" = "$WANT" ] && break; sleep 10
  done
  echo "live: ${LIVE:-?}, export: $WANT"; [ "$LIVE" = "$WANT" ] || { echo "the live site is not this export"; exit 1; }
fi
echo; echo "=== done ($(date +%H:%M:%S))"
