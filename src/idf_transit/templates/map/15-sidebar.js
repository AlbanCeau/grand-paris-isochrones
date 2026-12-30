// ---------- the panel as a sidebar (computers; ticket #59) ----------
// On a computer the panel is a column docked on the left (map.html), the map beside it. Its « button hides it: the
// map takes the whole window, a » handle on the map's edge brings the panel back, and the colour scale or keys of the
// map shown stay pinned over the map's top left corner (the panel's own elements, made visible by CSS: no copy). The
// choice is kept for the session. Phones keep their sheet (97-mobile.js): the class does nothing there.
const SIDEBAR_KEY = "idf-panel-off";
const sidebarPinned = () => ["live-legend", "live-lines", "city-keys", "legend"].map(id => document.getElementById(id))
  .concat([...document.querySelectorAll("#reach-section .legend")]);
const sidebar = { ro: null, home: null };
function sidebarStack() {  // the pinned scales one under the other, below the network buttons (their heights vary)
  let y = 64;
  for (const e of sidebarPinned()) {
    if (!e) continue;
    e.style.top = `${y}px`;
    const h = e.getBoundingClientRect().height;
    if (h > 0) y += h + 6;
  }
}
function sidebarSet(off, resize = true) {
  document.documentElement.classList.toggle("panel-off", off);
  try { if (off) sessionStorage.setItem(SIDEBAR_KEY, "1"); else sessionStorage.removeItem(SIDEBAR_KEY); } catch (err) { /* not kept */ }
  const density = document.getElementById("legend");
  if (off) {  // the density scale out of its drawer (closed, it hides it), back in on the way back
    if (!sidebar.home) { sidebar.home = density.parentElement; document.querySelector(".panel").after(density); }
    sidebar.ro = sidebar.ro || new ResizeObserver(sidebarStack);
    for (const e of sidebarPinned()) if (e) sidebar.ro.observe(e);
    sidebarStack();
  } else {
    if (sidebar.ro) { sidebar.ro.disconnect(); sidebar.ro = null; }
    for (const e of sidebarPinned()) if (e) e.style.top = "";
    if (sidebar.home) { sidebar.home.appendChild(density); sidebar.home = null; }
  }
  if (resize && typeof map !== "undefined") map.resize();
}
if (!matchMedia("(max-width: 700px)").matches) {
  let off = false;
  try { off = sessionStorage.getItem(SIDEBAR_KEY) === "1"; } catch (err) { /* shown */ }
  if (off) sidebarSet(true, false);  // before the map is made: it takes the whole window from the start
  document.getElementById("panel-hide").addEventListener("click", () => sidebarSet(true));
  document.getElementById("panel-show").addEventListener("click", () => sidebarSet(false));
}
