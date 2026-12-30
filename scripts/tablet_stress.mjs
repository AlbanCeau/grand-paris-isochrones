// Actions for scripts/tablet_probe.mjs: the full stress run (motions, colours, layers, tabs, every network compared, Step-free).
//   ACTIONS="$(node scripts/tablet_stress.mjs)" node scripts/tablet_probe.mjs http://127.0.0.1:8778/ out '[[48.862041, 2.346202]]'
//   node scripts/tablet_stress.mjs cruel: first what a hurried person does, nothing waited for (rapid clicks, dragging the
//   origin, networks and tabs switched while a network builds, motions back to back, a slow pinch to zoom 16,
//   departures changed in a row, modes toggled in a comparison), then the whole run above (a ~15 min session)
const H = `(() => { window.T = {
  // a value the page doesn't offer is an error: a network gone from the export was once set as none, and tested nothing
  set(id, v) { const e = document.getElementById(id); if (e.options && ![...e.options].some(o => o.value === String(v))) throw new Error(id + ' has no ' + v); e.value = v; e.dispatchEvent(new Event(e.type === 'range' ? 'input' : 'change', { bubbles: true })); if (e.type === 'range') e.dispatchEvent(new Event('change', { bubbles: true })); return id + '=' + e.value; },
  opts(id) { return [...document.getElementById(id).options].map(o => o.value); },
  box(sel, on) { const e = document.querySelector(sel); if (e.checked !== on) e.click(); return sel + ' ' + e.checked; },
  tab(t) { document.querySelector('#tabs [data-tab="' + t + '"]').click(); return 'tab ' + t; },
  async click(lat, lng) { const t = performance.now(); await liveQuery({ lat, lng }, 60); while (live.busy || live.pending) await new Promise(r => setTimeout(r, 100));
    return Math.round(performance.now() - t) + 'ms ' + live.meta?.scenario + (live.meta?.baseline ? ' vs ' + live.meta.ref : '') + ' mode ' + document.getElementById('live-mode').value; },
  async motion() { const f = []; let last = performance.now(), on = true; const loop = t => { f.push(t - last); last = t; if (on) requestAnimationFrame(loop); }; requestAnimationFrame(loop);
    const steps = [[2.35, 48.86, 11], [2.30, 48.84, 13], [2.40, 48.87, 14.5], [2.36, 48.85, 12], [2.5, 48.8, 10], [2.2, 48.9, 12.5], [2.33, 48.86, 15], [2.4, 48.75, 9]];
    for (const [x, y, z] of steps) { map.easeTo({ center: [x, y], zoom: z, duration: 1500 }); await new Promise(r => setTimeout(r, 1600)); }
    on = false; f.sort((a, b) => a - b); const q = p => Math.round(f[Math.floor(p * (f.length - 1))]);
    return 'frames ' + f.length + ' p50 ' + q(.5) + ' p90 ' + q(.9) + ' max ' + q(1); } }; return 'helpers'; })()`;
const A = [["helpers", H, 100], ["motion-current", "T.motion()", 500]];
for (const c of ["line", "speed", "time"]) A.push(["color-" + c, `T.set('live-color', '${c}')`, 2500]);
A.push(["cut30", "T.set('live-cut', 30)", 1500], ["cut120", "T.set('live-cut', 120)", 1500], ["cut60", "T.set('live-cut', 60)", 1000]);
A.push(["dep-last", "T.set('live-dep', T.opts('live-dep').slice(-1)[0])", 3000], ["dep-08", "T.set('live-dep', '08:00')", 3000]);
A.push(["dens-pop", "T.box('input[name=density][value=pop]', true)", 2500], ["dens-jobs", "T.box('input[name=density][value=jobs]', true)", 2500], ["dens-none", "T.box('input[name=density][value=none]', true)", 1500]);
A.push(["squares", "T.box('#smooth', false)", 2500], ["motion-squares", "T.motion()", 500], ["smooth", "T.box('#smooth', true)", 2500]);
// smooth drawing and squares only differ zoomed in (a 200 m cell is 1-2 px at the overview): screenshots at zoom 14
A.push(["z14-smooth", "map.jumpTo({ center: [2.37, 48.85], zoom: 14 }); 'zoom 14'", 4000], ["z14-squares", "T.box('#smooth', false)", 3000],
       ["z14-smooth-again", "T.box('#smooth', true)", 3000], ["z10", "map.jumpTo({ center: [2.35, 48.86], zoom: 10 }); 'zoom 10'", 2500]);
for (const g of ["bus", "metro", "rer", "transilien", "tram", "stations", "departements", "communes", "roads", "basemap"]) A.push(["off-" + g, `T.box('input[data-group=${g}]', false)`, 800]);
for (const g of ["bus", "metro", "rer", "transilien", "tram", "stations", "departements", "communes", "basemap"]) A.push(["on-" + g, `T.box('input[data-group=${g}]', true)`, 800]);
A.push(["tab-city", "T.tab('city')", 6000]);
A.push(["city-opts", "T.opts('city-minutes').join(',') + ' / ' + T.opts('city-mode').join(',')", 100]);
for (const m of ["45", "75", "90", "60"]) A.push(["city-" + m, `T.set('city-minutes', '${m}')`, 5000]);
A.push(["tab-pop", "T.tab('pop')", 6000], ["reach-opts", "T.opts('reach-kind').join(',') + ' / ' + T.opts('reach-mode').join(',')", 100],
  ["reach-needed", "T.set('reach-kind', 'needed')", 5000], ["reach-within", "T.set('reach-kind', 'within')", 5000], ["reach-cut90", "T.set('reach-cut', 90)", 4000],
  ["tab-jobs", "T.tab('jobs')", 6000], ["motion-jobs", "T.motion()", 500], ["tab-iso", "T.tab('iso')", 3000]);
for (const sc of ["gpe2027", "gpe2029", "gpe2031"]) {
  A.push(["net-" + sc, `T.set('scenario', '${sc}')`, 4000], ["click-" + sc, "T.click(48.8167, 2.5146)", 500], ["modes-" + sc, "T.opts('live-mode').join(',')", 100]);
}
A.push(["mode-time", "T.set('live-mode', 'time')", 3000], ["click-cmp2", "T.click(48.75, 2.30)", 500]);
A.push(["all-modes", `(async () => { const out = []; for (const m of T.opts('live-mode')) { T.set('live-mode', m); await new Promise(r => setTimeout(r, 400)); while (live.busy || live.pending) await new Promise(r => setTimeout(r, 100)); out.push(m); } return out.join(','); })()`, 2000]);
A.push(["motion-cmp", "T.motion()", 500], ["click-cmp3", "T.click(48.8443, 2.3744)", 500]);
A.push(["stepfree-on", "T.box('#stepfree', true)", 4000], ["click-sf", "T.click(48.862041, 2.346202)", 500], ["net-current", "T.set('scenario', 'current')", 4000], ["click-sf2", "T.click(48.8443, 2.3744)", 500], ["stepfree-off", "T.box('#stepfree', false)", 4000], ["click-final", "T.click(48.862041, 2.346202)", 500], ["motion-final", "T.motion()", 500]);
if (process.argv[2] === "cruel") {
  const C = [A[0]];
  const idle = "(async () => { for (let i = 0; i < 600 && (live.busy || live.pending); i++) await new Promise(r => setTimeout(r, 100)); return 'idle'; })()";
  const fire = pts => `(() => { ${JSON.stringify(pts)}.forEach(([la, lo], i) => setTimeout(() => liveQuery({ lat: la, lng: lo }), 150 * i)); return 'fired ${pts.length}'; })()`;
  C.push(["rapid-clicks", fire([[48.86, 2.35], [48.80, 2.45], [48.90, 2.25], [48.75, 2.30], [48.95, 2.55], [48.83, 2.38], [48.70, 2.20], [48.88, 2.30]]), 2000], ["idle1", idle, 500]);
  // dragging the origin: previews every 200 ms along a line, then the exact map
  C.push(["drag", `(async () => { live.moving = true; for (let i = 0; i < 15; i++) { liveQuery({ lat: 48.84 + i * 0.003, lng: 2.30 + i * 0.006 }, 300); await new Promise(r => setTimeout(r, 200)); } live.moving = false; liveQuery({ lat: 48.885, lng: 2.39 }, 60); return 'dragged'; })()`, 500], ["idle2", idle, 500]);
  // networks switched faster than they build, with an origin set (each switch routes a comparison)
  C.push(["net-thrash", `(async () => { for (const sc of ['gpe2029', 'gpe2031', 'gpe2027', 'current', 'gpe2029', 'gpe2031']) { T.set('scenario', sc); await new Promise(r => setTimeout(r, 300)); } return 'thrashed'; })()`, 500], ["idle3", idle, 500]);
  // tabs flipped while the next network builds
  C.push(["net-tabs", `(async () => { T.set('scenario', 'gpe2027'); for (const t of ['city', 'pop', 'iso', 'jobs', 'iso', 'city', 'iso']) { T.tab(t); await new Promise(r => setTimeout(r, 500)); } return 'flipped'; })()`, 500], ["idle4", idle, 500]);
  // motions back to back, the first right after a network switch (its build under way)
  C.push(["net-motion", "T.set('scenario', 'gpe2031')", 300], ["motion-a", "T.motion()", 0], ["motion-b", "T.motion()", 0], ["motion-c", "T.motion()", 300], ["idle5", idle, 500]);
  // a slow pinch: zoom 10 -> 16 in quarter steps while panning, then back out
  C.push(["pinch", `(async () => { for (let z = 10; z <= 16; z += 0.25) { map.easeTo({ center: [2.30 + (z - 10) * 0.012, 48.84 + (z - 10) * 0.004], zoom: z, duration: 120 }); await new Promise(r => setTimeout(r, 140)); }
    for (let z = 16; z >= 9; z -= 0.5) { map.easeTo({ zoom: z, duration: 120 }); await new Promise(r => setTimeout(r, 140)); } return 'pinched'; })()`, 500]);
  // departures changed in a row (night ones use the next day's timetable: a rebuild each way), colour by line
  C.push(["deps", `(async () => { const o = T.opts('live-dep'); for (const d of [o[o.length - 1], '08:00', o[1], '17:30', o[o.length - 2], '08:00']) { if (o.includes(d)) T.set('live-dep', d); await new Promise(r => setTimeout(r, 400)); } return 'deps'; })()`, 500],
         ["color-line", "T.set('live-color', 'line')", 300], ["idle6", idle, 500]);
  // modes left out and put back in a comparison
  C.push(["modes", `(async () => { for (const g of ['bus', 'tram', 'metro', 'bus', 'tram', 'metro']) { T.box('input[data-group=' + g + ']', !document.querySelector('input[data-group=' + g + ']').checked); await new Promise(r => setTimeout(r, 600)); } return 'modes'; })()`, 500],
         ["idle7", idle, 500], ["color-time", "T.set('live-color', 'time')", 300], ["back-current", "T.set('scenario', 'current')", 3000], ["idle8", idle, 500]);
  console.log(JSON.stringify(C.concat(A.slice(1))));
} else console.log(JSON.stringify(A));
