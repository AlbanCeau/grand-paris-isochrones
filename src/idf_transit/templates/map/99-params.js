// ---------- the parameters, behind the gear (the user, 2026-12-23) ----------
// The panel keeps the map's main choices (network, tab, address, departure, cut-off, the scale); the rest (step-free,
// how to leave, colouring, layers, density, sources, and the other views' settings) is in #params: a column beside the panel on a computer, the
// drawer's second page on a phone (a swipe to the left, or the button). Its isochrone settings show only on the Isochrone tab, as they did in the live section.
(() => {
  const box = document.getElementById("params"), btn = document.getElementById("params-btn");
  if (!box || !btn) return;
  const root = document.documentElement, panel = document.querySelector(".panel");
  // a phone's two pages, side by side: `page` 0 the drawer, 1 the parameters, between them under the finger. The page out of sight is
  // out of reach too (hidden, or .on-params for the drawer, whose colour scale stays on the map).
  let page = 0, turning = null;
  const slide = p => {
    clearTimeout(turning);
    box.hidden = false; root.classList.remove("on-params");
    void box.offsetWidth;  // placed beside the drawer before it slides
    root.style.setProperty("--page", page = p);
  };
  const turnTo = open => {
    slide(open ? 1 : 0);
    turning = setTimeout(() => { box.hidden = !open; root.classList.toggle("on-params", open); }, 240);  // the slide's time (map.html)
  };
  const set = open => {
    if (PHONE_MQ.matches) { if (open || !box.hidden) turnTo(open); }
    else { clearTimeout(turning); box.hidden = !open; root.style.removeProperty("--page"); root.classList.remove("on-params"); page = 0; }
    btn.setAttribute("aria-expanded", String(open));
    // a computer: the map makes room for it, so its corner controls (the view, this button) stay in sight (the user)
    const room = () => root.classList.toggle("params-open", open);
    if (typeof map !== "undefined") mapRoom(room); else room();
  };
  // the swipe between them. Up and down stays the page's scroll (touch-action), a slider's and the pinned scale's gestures theirs
  for (const el of [panel, box]) {
    let x0 = null, y0 = 0, t0 = 0, from = 0, on = false, swiped = false;
    el.addEventListener("pointerdown", e => {
      on = false;
      x0 = PHONE_MQ.matches && e.isPrimary && !e.target.closest("input[type=range], input[type=search], select, .legend, #live-lines, #city-keys") ? e.clientX : null;
      y0 = e.clientY; t0 = e.timeStamp; from = page;
    });
    el.addEventListener("pointermove", e => {
      if (x0 === null) return;
      const dx = e.clientX - x0, dy = e.clientY - y0;
      if (!on) {
        if (Math.abs(dy) > 10 && Math.abs(dy) >= Math.abs(dx)) { x0 = null; return; }
        if (Math.abs(dx) < 10 || Math.abs(dx) < 1.5 * Math.abs(dy)) return;
        on = true; el.setPointerCapture(e.pointerId); root.classList.add("dragging");
      }
      slide(Math.max(0, Math.min(1, from - dx / innerWidth)));
    });
    const end = e => {  // turned past a quarter of the screen, or flicked
      if (x0 === null) return;
      const dx = e.clientX - x0, went = Math.abs(page - from) > 0.25 || Math.abs(dx) > 30 && Math.abs(dx) / (e.timeStamp - t0) > 0.4;
      x0 = null;
      if (!on) return;
      root.classList.remove("dragging");
      swiped = true; setTimeout(() => { swiped = false; }, 50);
      set(e.type === "pointercancel" || !went ? from === 1 : dx < 0);
    };
    el.addEventListener("pointerup", end); el.addEventListener("pointercancel", end);
    el.addEventListener("click", e => { if (swiped) { e.preventDefault(); e.stopPropagation(); } }, true);  // a swipe over a button isn't a press
  }
  if (typeof map !== "undefined") {  // a computer: on the map's top right corner, above the zoom (the user)
    const holder = document.createElement("div");
    holder.className = "maplibregl-ctrl map-tools";
    // the view: a menu beside the Parameters (the user), for the panel's tabs (hidden): choosing clicks the tab, and a
    // tab chosen another way (a link, a restored session) sets the menu
    const view = document.createElement("select"), tabs = document.getElementById("tabs");
    view.id = "view-select"; view.autocomplete = "off"; view.setAttribute("aria-label", tr("View"));
    for (const [tab, label] of [["iso", "Isochrones"], ["pop", "Access: residents"], ["jobs", "Access: jobs"],
                                ["city", "The one-hour city"]]) view.add(new Option(tr(label), tab));
    const syncView = () => { const on = tabs.querySelector("button.on"); if (on) view.value = on.dataset.tab; };
    view.addEventListener("change", () => tabs.querySelector(`button[data-tab="${view.value}"]`)?.click());
    new MutationObserver(syncView).observe(tabs, { subtree: true, attributes: true, attributeFilter: ["class"] });
    syncView();
    holder.append(view);
    map.addControl({ onAdd() { return holder; }, onRemove() {} }, "top-right");
    holder.parentElement.prepend(holder);
    // a phone (or a window narrowed to one): the button back in the sheet, the tabs back, the menu hidden
    const home = btn.parentElement, next = btn.nextSibling;
    const place = () => {
      const phone = PHONE_MQ.matches;
      if (phone) { home.insertBefore(btn, next); holder.style.display = "none"; tabs.classList.remove("in-menu"); }
      else { holder.append(btn); holder.style.display = ""; tabs.classList.add("in-menu"); }
      set(!box.hidden);
    };
    PHONE_MQ.addEventListener("change", place);
    place();
    // the panel: a card in the top left corner, under the networks (the user): the colour scale, then a
    // roll-down with the time budget, the departure and the details; its title and links at its foot. A phone: the sheet.
    const h1 = panel.querySelector("h1");
    const pHome = panel.parentElement, pNext = panel.nextSibling, h1Next = h1.nextSibling;
    const card = document.createElement("div");
    card.className = "maplibregl-ctrl card-holder";
    map.addControl({ onAdd() { return card; }, onRemove() {} }, "top-left");  // under the networks (the user)
    const placeCard = () => {
      if (PHONE_MQ.matches) {
        pHome.insertBefore(panel, pNext); panel.insertBefore(h1, h1Next); card.style.display = "none";
        panel.querySelectorAll("details.more").forEach(d => { d.open = true; });  // the sheet shows it all
      } else {
        card.appendChild(panel); panel.appendChild(h1); card.style.display = "";
        if (!card.dataset.placed) panel.querySelectorAll("details.more").forEach(d => { d.open = false; });  // a roll-down: closed at first
        card.dataset.placed = "1";
        if (document.documentElement.classList.contains("panel-off") && typeof sidebarSet === "function") sidebarSet(false, false);
      }
      map.resize();
    };
    PHONE_MQ.addEventListener("change", placeCard);
    placeCard();
  }
  // each roll-down's summary: the values it holds (time budget, departure), kept in step with them
  const mirrors = [...document.querySelectorAll("[data-mirror]")];
  const mirror = () => mirrors.forEach(m => {
    const src = document.getElementById(m.dataset.mirror);
    m.textContent = !src ? "" : src.tagName === "SELECT" ? (src.selectedOptions[0]?.text || "") : src.textContent;
  });
  for (const id of new Set(mirrors.map(m => m.dataset.mirror))) {
    const src = document.getElementById(id);
    if (!src) continue;
    src.addEventListener("change", mirror);
    new MutationObserver(mirror).observe(src, { childList: true, characterData: true, subtree: true });
  }
  mirror();
  // the timetables' link opens them at the map's departure hour (horaires.py ?h=)
  const tl = document.getElementById("timetables"), dep = document.getElementById("live-dep");
  if (tl && dep) {
    const upd = () => { tl.href = `horaires/?h=${encodeURIComponent((dep.value || "08:00").slice(0, 5))}`; };
    dep.addEventListener("change", upd);
    new MutationObserver(upd).observe(dep, { childList: true });
    upd();
  }
  btn.addEventListener("click", () => set(box.hidden));
  document.getElementById("params-close").addEventListener("click", () => set(false));
  addEventListener("keydown", e => { if (e.key === "Escape" && !box.hidden) set(false); });
  // each view's settings show with its section (the panel shows one at a time)
  for (const [sec, par] of [["live-section", "params-live"], ["city-section", "params-city"], ["reach-section", "params-reach"]]) {
    const a = document.getElementById(sec), b = document.getElementById(par);
    const sync = () => { b.style.display = a.style.display; };
    new MutationObserver(sync).observe(a, { attributes: true, attributeFilter: ["style"] });
    sync();
  }
})();
