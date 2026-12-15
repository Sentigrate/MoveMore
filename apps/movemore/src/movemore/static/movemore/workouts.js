import { C, h, api, fmt, icon, card } from "./core.js";
import { todayIso } from "./navigation.js";
import { route } from "./router.js";

// --- Workouts -----------------------------------------------------------------------------
const WORKOUT_ICON = { cycling: "🚲", walking: "🚶", running: "🏃", swimming: "🏊", strength: "🏋️", fitness: "🤸", dancing: "💃", gardening: "🌱", "racket sport": "🎾", yoga: "🧘", stairs: "🪜", cooking: "🍳", "brushing teeth": "🪥", commute: "🚆", other: "⭐", drinks: "🍻" };
const CONTEXT = new Set(["drinks", "commute"]); // context, not exercise (keep in step with CONTEXT_TYPES in store.py)
const workoutName = (w) => (w.type === "other" && w.label ? w.label : w.type[0].toUpperCase() + w.type.slice(1));
const durText = (min) => (min >= 60 ? `${Math.floor(min / 60)} h${min % 60 ? ` ${Math.round(min % 60)} min` : ""}` : `${Math.round(min)} min`);
function strengthTile(days, g) {
  const done = days.reduce((s, d) => s + (d.strength_sessions || 0), 0);
  const goal = g.strength_per_week;
  const met = goal > 0 && done >= goal;
  return h("a", { class: `goal wide${met ? " met" : ""}`, href: "#/learn/strength", style: "text-decoration:none;color:inherit" },
    h("div", { class: "g-title" }, "Strength", h("span", { class: "check", html: met ? icon.check : "" })),
    h("div", { class: "g-value", html: `${done} <small>/ ${fmt(goal)} sessions</small>` }),
    h("div", { class: "g-note" }, "logged by you: the wrist can't see it"));
}
function workoutsCard(date, workouts, per) {
  const c = card(h("div", { style: "display:flex;justify-content:space-between;align-items:center;gap:10px" },
    h("h2", {}, "Activities"),
    h("button", { class: "btn primary", onclick: () => openWorkoutForm(c, date) }, "+ Add activity")));
  if (!workouts.length) {
    c.append(h("p", { class: "sub", style: "margin:6px 0 0" }, "Cycling, strength training or swimming barely move the wrist, so log them here to count toward your goals. An evening with drinks is worth logging too: it explains a short or broken night."));
  }
  workouts.forEach((w) => {
    const end = new Date(Date.parse(`${w.date}T${w.start}:00Z`) + w.duration_min * 60000);
    c.append(h("div", { class: "workout" },
      h("span", { class: "w-icon" }, WORKOUT_ICON[w.type] || "⭐"),
      h("div", { style: "flex:1" },
        h("b", {}, workoutName(w)),
        h("div", { class: "small muted" }, `${w.start}–${C.hhmm(end.getTime())} · ${durText(w.duration_min)}${CONTEXT.has(w.type) ? "" : ` · ${w.intensity}`}${w.note ? ` · ${w.note}` : ""}`)),
      h("button", { class: "w-del", "aria-label": "Delete workout", onclick: async () => {
        if (!confirm(`Delete this ${workoutName(w).toLowerCase()} entry?`)) return;
        await api(`/api/me/workouts/${w.id}`, { method: "DELETE" });
        route();
      } }, "✕")));
  });
  void per;
  return c;
}
async function openWorkoutForm(container, date) {
  if (container.querySelector(".wform")) return;
  const { types, context = [], default_min: defMin = {}, recent_labels: recentLabels = [] } = await api("/api/me/workout-types");
  const ctx = new Set(context);
  const f = { type: "cycling", intensity: types.cycling, date, start: "10:00", duration: defMin.cycling || 45, note: "", label: "" };
  // logging today: the activity "just finished", so one tap on a chip and Save is enough
  const justNow = () => {
    if (f.date !== todayIso()) return;
    const t = new Date(Date.now() - f.duration * 60000);
    const sameDay = t.getDate() === new Date().getDate();
    f.start = sameDay ? `${String(t.getHours()).padStart(2, "0")}:${String(t.getMinutes()).padStart(2, "0")}` : "00:00";
    if (startInput) startInput.value = f.start;
  };
  let startInput = null;
  const stepFor = (d) => (d < 10 ? 1 : d < 60 ? 5 : 15); // fine steps for short activities
  const typeRow = h("div", { class: "chips" });
  const intRow = h("div", { class: "seg" });
  const durOut = h("output", {}, durText(f.duration));
  const paint = () => {
    typeRow.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.v === f.type));
    intRow.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.v === f.intensity));
    durOut.textContent = durText(f.duration);
    intWrap.style.display = ctx.has(f.type) ? "none" : "";
    labelWrap.style.display = f.type === "other" ? "" : "none";
    labelRow.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.v === f.label));
  };
  Object.keys(types).forEach((t) => typeRow.append(h("button", { type: "button", "data-v": t, onclick: () => { f.type = t; f.intensity = types[t]; f.duration = defMin[t] || 30; justNow(); paint(); } }, `${WORKOUT_ICON[t] || ""} ${t}`)));
  ["light", "moderate", "vigorous"].forEach((i) => intRow.append(h("button", { type: "button", "data-v": i, onclick: () => { f.intensity = i; paint(); } }, i)));
  const intWrap = h("div", { style: "display:grid;gap:8px" },
    h("label", {}, "How hard?", h("small", {}, " moderate: breathing faster, can still talk · vigorous: hard to say more than a few words")), intRow);
  // "other": say what it was; names you used before are one tap away
  const labelInput = h("input", { type: "text", maxlength: 40, placeholder: "e.g. rowing machine, tai chi, padel", oninput: (e) => { f.label = e.target.value; paint(); } });
  const labelRow = h("div", { class: "chips" }, recentLabels.map((l) => h("button", { type: "button", "data-v": l, onclick: () => { f.label = l; labelInput.value = l; paint(); } }, l)));
  const labelWrap = h("div", { style: "display:grid;gap:8px" }, h("label", {}, "What was it?", labelInput), recentLabels.length ? labelRow : null);
  const err = h("div", { class: "small", style: "color:var(--purple)" });
  const form = h("div", { class: "wform" },
    h("label", {}, "What did you do?"), typeRow, labelWrap,
    h("div", { class: "wrow" },
      h("label", {}, "Start", (startInput = h("input", { type: "time", value: f.start, oninput: (e) => (f.start = e.target.value) }))),
      h("label", {}, "Date", h("input", { type: "date", value: f.date, max: todayIso(), oninput: (e) => (f.date = e.target.value) }))),
    h("label", {}, "How long?"),
    h("div", { class: "stepper", style: "justify-content:flex-start" },
      h("button", { type: "button", onclick: () => { f.duration = Math.max(1, f.duration - stepFor(f.duration - 1)); justNow(); paint(); } }, "−"), durOut,
      h("button", { type: "button", onclick: () => { f.duration = Math.min(600, f.duration + stepFor(f.duration)); justNow(); paint(); } }, "+")),
    intWrap,
    h("label", {}, "Note (optional)", h("input", { type: "text", maxlength: 200, placeholder: "e.g. Leuven to Mechelen", oninput: (e) => (f.note = e.target.value) })),
    err,
    h("div", { style: "display:flex;gap:8px;justify-content:flex-end" },
      h("button", { type: "button", class: "btn", onclick: () => form.remove() }, "Cancel"),
      h("button", { type: "button", class: "btn primary", onclick: async () => {
        if (f.type === "other" && !f.label.trim()) { err.textContent = "Say what the activity was."; labelInput.focus(); return; }
        try {
          await api("/api/me/workouts", { method: "POST", body: JSON.stringify({ date: f.date, start: f.start, duration_min: f.duration, type: f.type, intensity: f.intensity, note: f.note, label: f.type === "other" ? f.label : "" }) });
          if (f.date !== date) location.hash = `#/day/${f.date}`; else route();
        } catch (e) { err.textContent = e.message; }
      } }, "Save")));
  container.append(form);
  justNow();
  paint();
  form.scrollIntoView({ block: "nearest", behavior: "smooth" });
}


export { WORKOUT_ICON, CONTEXT, workoutName, durText, strengthTile, workoutsCard, openWorkoutForm };
