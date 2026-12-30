// Actions for scripts/tablet_probe.mjs: the trip detail's panel on the tablet (ticket #75, stage 5).
//   ACTIONS="$(node scripts/tablet_detail.mjs)" node scripts/tablet_probe.mjs http://127.0.0.1:8778/ out '[[48.83874, 2.31389]]'
// The panel opened from rue du Cotentin to rue Botzaris, a departure's walks drawn, then on other places, hours and
// networks, against today's network, and eight times in a row (does the memory keep climbing?). Each gives its times.
const H = `(() => { const wait = ms => new Promise(r => setTimeout(r, ms));
  const until = async (f, ms = 90000) => { const t = performance.now(); while (!f()) { if (performance.now() - t > ms) throw new Error("not in " + ms + " ms"); await wait(20); } return Math.round(performance.now() - t); };
  const idle = () => until(() => !live.busy && !live.pending);
  const rows = () => document.querySelectorAll("#detail .dep-row").length;
  window.D = {
    async click(lat, lng) { liveQuery({ lat, lng }, 60); await wait(50); return "map " + await idle() + " ms"; },
    // the panel's list, then the walks of the departure the map shows
    async open(lat, lng) {
      await idle(); document.querySelectorAll("#detail .dep-row").forEach(e => e.remove());
      const t = performance.now(); await detailOpen({ lat, lng }); await until(() => rows() > 0); const list = Math.round(performance.now() - t);
      const u = performance.now(); document.querySelector("#detail .dep-row.map").click();
      await until(() => document.querySelector("#detail .db .osm-link")); return "list " + list + " ms, " + rows() + " departures, walks " + Math.round(performance.now() - u) + " ms"; },
    close() { document.querySelector("#detail .detail-x").click(); return "closed"; },
    async set(id, v) { const e = document.getElementById(id); if (![...e.options].some(o => o.value === v)) throw new Error(id + " has no " + v); e.value = v; e.dispatchEvent(new Event("change", { bubbles: true })); await wait(300); return id + " " + v + " " + await idle() + " ms"; },
    async many(places) { const out = []; for (const [lat, lng] of places) { out.push((await this.open(lat, lng)).replace(/[^0-9,]/g, "")); this.close(); await wait(300); } return out.join(" | "); },
  }; return "helpers"; })()`;
const B = "48.87945, 2.38190", FAR = [[48.8918, 2.2380], [48.6260, 2.4290], [48.9466, 2.2575], [48.7256, 2.2590], [48.8443, 2.3744], [48.9330, 2.0410], [48.8167, 2.5146], [48.9362, 2.3574]];
console.log(JSON.stringify([
  ["helpers", H, 100],
  ["open", `D.open(${B})`, 1500], ["again", `D.open(${B})`, 1500], ["close", "D.close()", 3000],
  ["eight-places", `D.many(${JSON.stringify(FAR)})`, 3000], ["eight-again", `D.many(${JSON.stringify(FAR)})`, 3000],
  ["night", `D.set("live-dep", "01:00")`, 1000], ["open-night", `D.open(${B})`, 1500], ["close-night", "D.close()", 1000], ["day", `D.set("live-dep", "08:00")`, 1000],
  ["2031", `D.set("scenario", "gpe2031")`, 2000], ["open-2031", `D.open(${B})`, 1500], ["close-2031", "D.close()", 1000],
  ["compare", `D.set("live-mode", "gain")`, 2000], ["open-compared", `D.open(${B})`, 1500], ["close-compared", "D.close()", 3000],
  ["map-after", "D.click(48.862041, 2.346202)", 2000],
]));
