// Actions for scripts/tablet_probe.mjs: the torture test with the timed rider (tickets #41, #60), beside tablet_stress.mjs cruel.
//   ACTIONS="$(node scripts/tablet_timed_stress.mjs)" node scripts/tablet_probe.mjs http://127.0.0.1:8778/ out '[[48.862041, 2.346202]]'
// tablet_stress.mjs's helpers, cruel prefix and standard run, with:
//   - 4 clicks and 12 hover routes as they show up, then timed on and the same ones timed (the first click fetches the
//     planner's files)
//   - the cruel prefix (rapid clicks, drag, networks thrashed, tabs flipped, motions, pinch, departures, modes) timed
//   - timed switched 8 times with an origin set (each asks the map again), then once while a network builds
//   - the standard run timed up to the comparisons, as they show up for step-free and the end
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
const cruel = JSON.parse(execFileSync(process.execPath, [fileURLToPath(new URL("tablet_stress.mjs", import.meta.url)), "cruel"], { encoding: "utf8" }));
const at = label => { const i = cruel.findIndex(a => a[0] === label); if (i < 0) throw new Error("tablet_stress.mjs has no action " + label); return i; };
const TIMED = "T.box('#live-timed', true)", SHOW_UP = "T.box('#live-untimed', true)";
const wait = ms => `await new Promise(r => setTimeout(r, ${ms}))`;
const idle = `(async () => { for (let i = 0; i < 600 && (live.busy || live.pending); i++) ${wait(100)}; return 'idle'; })()`;
const clicks = label => [[48.862041, 2.346202], [48.8443, 2.3744], [48.8167, 2.5146], [48.75, 2.30]]
  .map(([lat, lon], i) => [label + i, `T.click(${lat}, ${lon})`, 300]);
// the hover box's routes to 12 cells spread over the grid, asked as the page asks them (95-hover.js)
const routes = (label, more) => [label, `(async () => { const n = live.tt.length, out = [];
  for (let j = 1; j <= 12; j++) { const t = performance.now(); try {
    const x = await (await apiFetch('/api/route?lat=' + live.origin.lat.toFixed(6) + '&lon=' + live.origin.lng.toFixed(6) + '&dep=' + document.getElementById('live-dep').value +
      '&scenario=' + live.meta.scenario + '&cell=' + Math.floor(j * n / 13) + '&off=' + ${more})).json();
    out.push(Math.round(performance.now() - t) + 'ms:' + (x.minutes ?? 'x') + '/' + (x.legs ? x.legs.length : '?')); } catch (e) { out.push('err ' + e.message); } }
  return '${label} ' + out.join(' '); })()`, 300];
console.log(JSON.stringify([
  cruel[0],  // the helpers
  ...clicks("su-click"), routes("su-routes", "''"),
  ["timed-on", TIMED, 1500], ...clicks("timed-click"), routes("timed-routes", "'&timed=1'"),
  ...cruel.slice(at("rapid-clicks"), at("color-time") + 1),
  ["toggles", `(async () => { for (let i = 0; i < 8; i++) { i % 2 ? ${TIMED} : ${SHOW_UP}; ${wait(700)}; } return 'toggled ' + document.getElementById('live-timed').checked; })()`, 500], ["idle-t", idle, 500],
  ["net-toggle", `(async () => { T.set('scenario', 'gpe2031'); ${wait(300)}; ${SHOW_UP}; ${wait(300)}; ${TIMED}; return 'net+toggle'; })()`, 500], ["idle-t2", idle, 500],
  ["timed-cmp-click", "T.click(48.8443, 2.3744)", 300],
  cruel[at("back-current")], cruel[at("idle8")],
  ["timed-click-again", "T.click(48.862041, 2.346202)", 300],
  ...cruel.slice(at("motion-current"), at("click-cmp3") + 1),
  routes("timed-cmp-routes", "'&timed=1&ref=' + encodeURIComponent(live.meta.ref || '')"),
  ["timed-off", SHOW_UP, 1500], ["showup-cmp-click", "T.click(48.8443, 2.3744)", 300],
  ...cruel.slice(at("stepfree-on")),
]));
