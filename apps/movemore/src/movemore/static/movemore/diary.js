import { view, h, api, addDays, monday, longDate, card, eyebrow } from "./core.js";
import { dateNav, todayIso } from "./navigation.js";
import { tagLabel } from "./coach.js";

async function viewDiary(date, weekly = false) {
  const selected = weekly ? monday(date || todayIso()) : (date || todayIso());
  const scope = weekly ? "week" : "day";
  const page = weekly ? "weekly-diary" : "diary";
  const [data, all, coach] = await Promise.all([
    api(`/api/me/diary?date=${selected}&scope=${scope}`),
    api(`/api/me/diary?scope=${scope}`),
    api("/api/me/coach").catch(() => ({ enabled: false, diary_tags: {} })),
  ]);
  const tagBox = h("div", { class: "tagbox" });
  // Tags: suggested by the coach when a note is saved, always editable here (they feed the review)
  const paintTags = (tags) => {
    if (weekly || (!coach.enabled && !tags)) return tagBox.replaceChildren();
    const cur = { tags: [], mood: null, energy: null, ...(tags || {}) };
    const save = async (change) => {
      const next = { ...cur, ...change };
      try { const r = await api("/api/me/diary/tags", { method: "PUT", body: JSON.stringify({ date: selected, tags: next.tags, mood: next.mood, energy: next.energy }) }); paintTags(r.tags); }
      catch (err) { status.textContent = `Could not save tags: ${err.message}`; }
    };
    const scale = (key, label) => h("div", { class: "tag-scale" }, h("span", { class: "small muted" }, label),
      ...[1, 2, 3, 4, 5].map((n) => h("button", { class: `chip${cur[key] === n ? " on" : ""}`, "aria-pressed": cur[key] === n ? "true" : "false",
        onclick: () => save({ [key]: cur[key] === n ? null : n }) }, String(n))));
    tagBox.replaceChildren(
      h("div", { class: "small muted", style: "margin:4px 0 6px" }, tags ? (tags.source === "ai" ? "Tags suggested by the coach; tap to correct them." : "Your tags.") : "Tags: saved notes get suggestions; you can also tap them yourself."),
      h("div", { class: "chips" }, Object.keys(coach.diary_tags || {}).map((t) => h("button", {
        class: `chip${cur.tags.includes(t) ? " on" : ""}`, title: coach.diary_tags[t], "aria-pressed": cur.tags.includes(t) ? "true" : "false",
        onclick: () => save({ tags: cur.tags.includes(t) ? cur.tags.filter((x) => x !== t) : [...cur.tags, t] }),
      }, tagLabel(t)))),
      scale("mood", "Mood"), scale("energy", "Energy"));
  };
  const entries = Object.entries(all.entries || {}).sort(([a], [b]) => b.localeCompare(a));
  const editor = h("textarea", { id: "diary-note", class: "diary-input", rows: "8", maxlength: "4000", placeholder: "How did you feel? Note anything that may help explain your movement, sleep, or recovery." }, data.text);
  const status = h("span", { class: "muted" }, coach.enabled ? "Saved on your computer; the coach also reads it." : "Saved on your computer.");
  const out = [dateNav("Diary", weekly ? `Week of ${longDate(selected)}` : longDate(selected), `#/${page}/${addDays(selected, weekly ? -7 : -1)}`, addDays(selected, weekly ? 7 : 1) <= todayIso() ? `#/${page}/${addDays(selected, weekly ? 7 : 1)}` : null),
    h("div", { class: "form-actions", style: "margin-bottom:14px" },
      h("a", { class: `btn${!weekly ? " primary" : ""}`, href: `#/diary/${selected}` }, "Day"),
      h("a", { class: `btn${weekly ? " primary" : ""}`, href: `#/weekly-diary/${monday(selected)}` }, "Week")),
    card(eyebrow(weekly ? "WEEKLY NOTES" : "DAILY NOTES"), h("label", { class: "field-label", for: "diary-note" }, weekly ? "What gives context to this week?" : "What was the day like?"), editor,
      h("div", { class: "form-actions" }, h("button", { class: "btn primary", onclick: async () => {
        try {
          if (coach.enabled && !weekly) status.textContent = "Saving and tagging…";
          const r = await api("/api/me/diary", { method: "PUT", body: JSON.stringify({ date: selected, scope, text: editor.value }) });
          status.textContent = "Saved"; if (!weekly) paintTags(r.tags);
        }
        catch (err) { status.textContent = `Could not save: ${err.message}`; }
      } }, "Save note"), status), tagBox),
    entries.length ? card(eyebrow("RECENT ENTRIES"), ...entries.map(([day, text]) => h("a", { class: "diary-entry", href: `#/${page}/${day}` }, h("b", {}, weekly ? `Week of ${longDate(day)}` : longDate(day)), h("p", {}, text)))) : null];
  paintTags(data.tags);
  view.replaceChildren(...out.filter(Boolean));
}


export { viewDiary };
