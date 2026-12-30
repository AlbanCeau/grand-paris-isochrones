// ---------- a long press is a right click ----------
// On a touch screen, everywhere on the page (the user): whatever listens for "contextmenu", on an element or on the map,
// hears a long press as it hears the right button, once, and needs nothing of its own for touch. Two gaps are filled:
// iOS sends no contextmenu for a long press (sent here after PRESS_MS), and MapLibre drops those a touch makes, or passes
// them on after a tap, by its state (given to the map's listeners here instead). Once a press is taken, the finger does
// nothing more until it lifts, as the right button: no pan, no origin dragged, no tap.
const PRESS_MS = 600, PRESS_SLOP = 10;  // after the browser's own (Android: 500 ms); px a finger held still may move
{
  let press = null;  // the finger down, or just lifted: where, its timer, contextmenu heard (heard), used (taken)
  const swallow = e => { e.preventDefault(); e.stopImmediatePropagation(); };
  document.addEventListener("pointerdown", e => {
    clearTimeout(press?.timer);
    press = null;
    if (e.pointerType !== "touch" || !e.isPrimary) return;  // the mouse has its right button, two fingers zoom
    const p = press = { x: e.clientX, y: e.clientY, heard: false, taken: false };
    p.timer = setTimeout(() => {
      if (!e.target.dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, cancelable: true, view: window, button: 2,
                                                                  clientX: p.x, clientY: p.y }))) p.taken = true;
    }, PRESS_MS);
  }, true);
  document.addEventListener("pointermove", e => {
    if (press && Math.hypot(e.clientX - press.x, e.clientY - press.y) > PRESS_SLOP) clearTimeout(press.timer);
  }, true);
  for (const name of ["pointerup", "pointercancel"]) document.addEventListener(name, () => {
    const p = press;
    clearTimeout(p?.timer);
    setTimeout(() => { if (press === p) press = null; }, 400);  // the click or the contextmenu a lifted finger may still send
  }, true);
  document.addEventListener("contextmenu", e => {
    if (!press) return;  // the right button: as it is
    clearTimeout(press.timer);
    if (press.heard) return swallow(e);  // the browser's own after ours (a longer delay set, Windows as the finger lifts)
    press.heard = true;
    if (!map.getCanvasContainer().contains(e.target)) return;  // elsewhere on the page: heard as any other
    e.stopPropagation();
    if (!map.listens("contextmenu")) return;
    e.preventDefault();
    press.taken = true;
    const r = map.getCanvasContainer().getBoundingClientRect(), point = new maplibregl.Point(e.clientX - r.left, e.clientY - r.top);
    map.fire("contextmenu", { point, lngLat: map.unproject(point), originalEvent: e });
  }, true);
  document.addEventListener("touchmove", e => { if (press?.taken) e.stopPropagation(); }, true);
  document.addEventListener("click", e => { if (press?.taken) swallow(e); }, true);
}
