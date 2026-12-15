import { view, state, h, iso, addDays, icon } from "./core.js";

// --- navigation chrome --------------------------------------------------------------------
function dateNav(title, sub, prevHash, nextHash) {
  return h("div", { class: "datenav" },
    h("button", { class: "nav-btn", "aria-label": "Previous", disabled: !prevHash, html: icon.left, onclick: () => (location.hash = prevHash) }),
    h("h1", {}, title, sub ? h("small", {}, sub) : null),
    h("button", { class: "nav-btn", "aria-label": "Next", disabled: !nextHash, html: icon.right, onclick: () => (location.hash = nextHash) }));
}
function enableSwipe(prevHash, nextHash) {
  let x0 = null, y0 = null;
  view.ontouchstart = (e) => { x0 = e.touches[0].clientX; y0 = e.touches[0].clientY; };
  view.ontouchend = (e) => {
    if (x0 === null) return;
    const dx = e.changedTouches[0].clientX - x0, dy = e.changedTouches[0].clientY - y0;
    x0 = null;
    if (Math.abs(dx) < 70 || Math.abs(dy) > Math.abs(dx) * 0.6) return;
    if (dx > 0 && prevHash) location.hash = prevHash;
    if (dx < 0 && nextHash) location.hash = nextHash;
  };
}
const todayIso = () => iso(new Date(Date.now() - new Date().getTimezoneOffset() * 60000));
// up to today, so a workout can be logged on a day the sensor hasn't been synced for yet
const range = () => [state.me.person.first_day, [state.me.person.last_day, todayIso()].sort()[1]];
// today if the person has data from the last week (so today's workout can be logged right
// away), otherwise their last day with data
const defaultDay = () => {
  const last = state.me.person.last_day;
  return addDays(last, 7) >= todayIso() ? todayIso() : last;
};


export { dateNav, enableSwipe, todayIso, range, defaultDay };
