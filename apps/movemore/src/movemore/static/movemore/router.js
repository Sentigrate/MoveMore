import { view, state, h, api, card } from "./core.js";
import { viewDay, viewWeek, viewMonth } from "./activity.js";
import { viewDiary } from "./diary.js";
import { viewLearn, viewRead } from "./learn-view.js";
import { careNotesCard, carePlanCard, viewCare } from "./care.js";
import { viewSensor } from "./sensor.js";
import { viewSettings } from "./settings.js";

// --- router -------------------------------------------------------------------------------
function locked() {
  view.replaceChildren(card(h("div", { class: "empty-state" }, h("h2", {}, "Open MoveMore from your link"),
    h("p", {}, "This device needs the access key. Start MoveMore on your computer and scan the QR code it shows."))));
}
function empty() {
  view.replaceChildren(card(h("div", { class: "empty-state" }, h("h2", {}, "Welcome to MoveMore"),
    h("p", {}, "No data yet. Import a Movesense recording in Settings to get started."),
    h("a", { class: "btn primary", href: "#/settings", style: "display:inline-block;text-decoration:none" }, "Go to settings"))));
}
async function boot() {
  state.me = await api("/api/me");
  if (state.me.person) {
    const g = await api("/api/me/goals");
    state.goals = g.goals; state.limits = g.limits;
  }
}
let routeSeq = 0;
async function route() {
  const seq = ++routeSeq;
  let [, page, arg] = location.hash.split("/");
  try {
    if (!state.me) await boot();
    if (seq !== routeSeq) return; // a newer navigation took over
    const care = state.me.mode === "care";
    document.body.classList.toggle("care-mode", care);
    page = page || (care ? "care" : "day");
    document.querySelectorAll(".tabs a").forEach((a) => a.classList.toggle("on", a.dataset.tab === (page === "read" ? "learn" : page === "weekly-diary" ? "diary" : page)));
    window.scrollTo({ top: 0 });
    if (page === "care") return await viewCare(arg);
    if (page === "sensor") return await viewSensor();
    if (page === "diary") return await viewDiary(arg);
    if (page === "weekly-diary") return await viewDiary(arg, true);
    if (page === "settings") return await viewSettings(arg);
    if (page === "learn" || page === "read") {
      if (!state.goals) state.goals = { steps: 6000, active_min_week: 150, max_sitting_min: 60, bedtime_window_min: 60 };
      return page === "read" ? await viewRead(arg) : viewLearn(arg);
    }
    if (!state.me.person) return empty();
    if (page === "week") await viewWeek(arg);
    else if (page === "month") await viewMonth(arg);
    else await viewDay(arg);
    if (care && seq === routeSeq) {
      const rid = state.me.person.id;
      const extras = await Promise.all([careNotesCard(rid), page === "week" ? carePlanCard(rid) : null]);
      if (seq !== routeSeq) return;
      view.prepend(extras[0]);
      if (extras[1]) view.append(extras[1]);
      view.prepend(h("div", { class: "resident-bar" },
        h("a", { href: "#/care" }, "← Ward"), h("b", {}, state.me.person.name)));
    }
  } catch (err) {
    if (err.locked) return locked();
    console.error(err);
    view.replaceChildren(card(h("p", {}, `Something went wrong: ${err.message}`)));
  }
}
export function start() {
  window.addEventListener("hashchange", route);
  route();
}

export { locked, empty, boot, routeSeq, route };
