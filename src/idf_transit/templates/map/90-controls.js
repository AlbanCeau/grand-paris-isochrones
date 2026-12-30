// ---------- controls ----------
function setVisible(group, on) {
  if (group === "roads" && on) roadsEnsure();  // 20-map.js
  for (const id of GROUPS[group]) {
    if (!map.getLayer(id) || (typeof phoneDetail !== "undefined" && phoneDetail.has(id))) continue;  // 30-basemap.js
    map.setLayoutProperty(id, "visibility", on ? "visible" : "none");
  }
  if (group === "basemap" && typeof phoneDetail !== "undefined" && phoneDetail.size) applyPhoneDetail(true);
}
function setLegend(k) {
  const legend = document.getElementById("legend");
  if (k === "none") { legend.style.display = "none"; return; }
  legend.style.display = "";
  const r = RAMPS[k];
  scaleInto("", r.colors, ["0", ...r.breaks.map(short)]);
  document.getElementById("unit").textContent = r.unit;
}
document.querySelectorAll('input[name="density"]').forEach(el => el.addEventListener("change", e => {
  const v = e.target.value;
  if (v !== "none" && DATA.live && typeof smoothOn === "function" && !smoothOn()) gridEnsure();  // squares: the cells
  setVisible("pop", v === "pop"); setVisible("jobs", v === "jobs"); setLegend(v); clearHover();
  if (DATA.live && typeof smoothDensity === "function") smoothDensity(v);
}));
document.querySelectorAll("input[data-group]").forEach(el => el.addEventListener("change", e => {
  setVisible(e.target.dataset.group, e.target.checked);
  if (QUERY_MODES.includes(e.target.dataset.group) && document.getElementById("modes-off")?.checked && DATA.live
      && stat.tab === "iso") liveRequery();
}));
// "Disable the lines": whether the modes unchecked leave the isochrone or are only hidden (the user)
// On the City, Residents and Jobs tabs (computed beforehand on every mode) the toggle can't apply: it hides, and the
// note says the unchecked modes stay in the computations
function modesNoteSync() {
  const iso = stat.tab === "iso", on = document.getElementById("modes-off")?.checked;
  const label = document.getElementById("modes-off")?.closest("label");
  if (label) label.style.display = iso ? "" : "none";
  document.getElementById("modes-note").textContent = !iso ? tr("Unchecked modes are not left out of the computations.")
    : on ? tr("Unchecked modes are left out of the isochrone.") : tr("Unchecked modes are not left out of the isochrone.");
}
document.getElementById("modes-off")?.addEventListener("change", () => {
  modesNoteSync();
  const hidden = QUERY_MODES.some(m => !document.querySelector(`input[data-group="${m}"]`).checked);
  if (hidden && DATA.live && stat.tab === "iso") liveRequery();
});

