// ---------- phones (MOBILE, 20-map.js) ----------
// The panel is a drawer over the bottom of the map, fully open or fully closed (the user): closed, its handle alone. Open, as tall as
// what it holds. The Parameters are its second page, beside it and as tall: a swipe to the left, or their button (99-params.js). A phone
// has no hover: a tap on the map opens the place's card (the hover box, 95-hover.js) above the drawer, with a button to draw the
// isochrone from there; the first tap, before any isochrone, draws it at once. Dragging the origin works as on a computer.
const sheet = { h: SHEET_CLOSED, open: false, drag: false };
function sheetFull() {  // what the drawer holds, the map's top left in sight. The scale and keys it holds are pinned on the map, not in it
  const kids = [...document.querySelector(".panel").children].filter(e => getComputedStyle(e).position !== "fixed");
  return Math.min(Math.max(...kids.map(e => e.offsetTop + e.offsetHeight)) + 20, Math.round(innerHeight * 0.88));
}
function sheetHeight(h) {
  sheet.h = Math.max(SHEET_CLOSED, h);
  const top = document.documentElement;
  top.style.setProperty("--sheet-h", `${sheet.h}px`);
  top.classList.toggle("sheet-high", innerHeight - sheet.h < 150);  // no room for the keys and the buttons pinned on the map
  top.classList.toggle("no-share", innerHeight - sheet.h < 215);  // nor for Share, under the zoom's
}
function sheetOpen(open) {
  sheet.open = open;
  if (open) clearHover();  // the place's card: no room above the drawer
  sheetHeight(open ? sheetFull() : SHEET_CLOSED);
  document.getElementById("sheet-handle").setAttribute("aria-expanded", String(open));
}
function cardActions(lngLat) {  // the card's buttons: the isochrone from the tapped place (the isochrone tab), close
  if (info.style.display === "none") return;
  const go = stat.tab === "iso" && DATA.live && live.idx;
  info.insertAdjacentHTML("beforeend", `<div class="card-act">` +
    (go ? `<button id="card-go">${tr("Isochrone from here")}</button>` : "") +
    (go && live.origin && DETAIL_OFFERED ? `<button id="card-detail">${tr("Detail")}</button>` : "") +
    `<button id="card-close" aria-label="${tr("Close")}">✕</button></div>`);
  document.getElementById("card-go")?.addEventListener("click", () => { clearHover(); liveQuery(lngLat, previewStep()); });
  document.getElementById("card-close").addEventListener("click", clearHover);
  document.getElementById("card-detail")?.addEventListener("click", () => { clearHover(); detailOpen(lngLat); });  // 41-detail.js
}
function mobileCard(e) {  // a tap on the map: the place's card
  map.fire("mousemove", { point: e.point, lngLat: e.lngLat });  // the hover box there (95-hover.js), with its buttons
  if (info.style.display === "none" && stat.tab === "iso" && live.idx) {  // nothing to say about the place: the button only
    info.innerHTML = `<div class="title">${tr("No residents or jobs")}</div>`;
    info.style.display = "block";
    cardActions(e.lngLat);
  }
}
if (MOBILE) {
  const panel = document.querySelector(".panel"), handle = document.getElementById("sheet-handle");
  const density = document.getElementById("legend");
  panel.after(density);  // the density scale pinned over the map: out of its drawer (closed, it hides it)
  // ... under the other pinned scale or keys shown (their heights vary: the comparison's keys, the lines')
  const pinned = ["live-legend", "live-lines", "city-keys"].map(id => document.getElementById(id))
    .concat([...document.querySelectorAll("#reach-section .legend")]);
  const stack = () => {
    const below = Math.max(0, ...pinned.map(e => e.getBoundingClientRect()).filter(r => r.height > 0).map(r => r.bottom));
    density.style.top = `${(below || 0) + 6}px`;
  };
  const ro = new ResizeObserver(stack);
  for (const e of pinned) ro.observe(e);
  handle.setAttribute("aria-label", tr("Panel"));
  sheetOpen(false);
  let y0 = null, h0 = 0, moved = false;
  handle.addEventListener("pointerdown", e => {
    y0 = e.clientY; h0 = sheet.h; moved = false;
    document.documentElement.classList.add("dragging"); handle.setPointerCapture(e.pointerId);
  });
  handle.addEventListener("pointermove", e => {
    if (y0 === null) return;
    const dy = y0 - e.clientY;
    if (Math.abs(dy) > 5) moved = sheet.drag = true;
    if (moved) sheetHeight(Math.min(h0 + dy, sheetFull()));
  });
  const end = () => {  // a tap: the other state. A drag: the way it went, from 30 px on
    if (y0 === null) return;
    y0 = null; sheet.drag = false; document.documentElement.classList.remove("dragging");
    sheetOpen(!moved ? !sheet.open : Math.abs(sheet.h - h0) > 30 ? sheet.h > h0 : sheet.open);
  };
  handle.addEventListener("pointerup", end); handle.addEventListener("pointercancel", end);
  handle.addEventListener("click", e => { if (!e.detail) sheetOpen(!sheet.open); });  // the keyboard's
  const fit = () => { if (sheet.open && !sheet.drag) sheetHeight(sheetFull()); };  // another tab, figures that came: as tall as they are
  const grown = new ResizeObserver(fit);
  for (const e of panel.children) grown.observe(e);
  addEventListener("resize", fit);
  // the map touched: the drawer out of the way
  const away = () => { if (sheet.open) sheetOpen(false); };
  map.on("dragstart", away); map.on("click", away);
}
