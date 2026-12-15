import { h, api } from "./core.js";
import { routeSeq } from "./router.js";

// --- Coach (Claude writes from the fact sheet; the rule-based lines are the fallback) ----------
const tagLabel = (t) => t.replace(/_/g, " ");
/** Swap the week's short lines for the coach's when it is on; the layout doesn't move. */
function coachWeek(start, slots) {
  const my = routeSeq;
  const apply = (rev) => {
    const sec = Object.fromEntries(rev.sections.map((x) => [x.title, x.text]));
    const set = (node, text) => { if (node && text) { node.textContent = text; node.classList.add("ai"); } };
    set(slots.headline, rev.headline); slots.headline.hidden = false;
    set(slots.movement, sec.Movement);
    set(slots.sleep, sec.Sleep);
    const notes = [sec["Your notes"], sec.Context].filter(Boolean).join(" ");
    if (notes && slots.notes) { set(slots.notes, notes); slots.notes.hidden = false; slots.notesCard.hidden = false; }
    set(slots.index, sec["Mobility index"]);
    set(slots.next, rev.next_step);
    const flagged = (rev.safety_flags || []).length > 0;
    slots.nextBox.classList.toggle("safety", flagged);
    slots.nextTitle.textContent = flagged ? "Please check in" : "A next step";
    const b = rev.based_on || {};
    slots.foot.replaceChildren(rev.caveat ? `${rev.caveat} ` : "", `✦ Lines marked in teal are written by AI from ${b.fully_worn_days || 0} fully worn days, ${b.nights || 0} nights and your notes. They describe patterns, not causes. `,
      h("a", { href: "#/settings/coach" }, "What is shared"));
  };
  (async () => {
    const got = await api(`/api/me/coach/review?week=${start}`).catch(() => null);
    if (!got || !got.enabled || my !== routeSeq) return;
    if (got.review) apply(got.review);
    if (got.review && got.fresh) return;
    slots.foot.textContent = "The coach is reading your week…";
    try {
      const made = await api(`/api/me/coach/review?week=${start}`, { method: "POST" });
      if (my === routeSeq) apply(made.review);
    } catch (err) {
      if (my === routeSeq) slots.foot.textContent = `The coach couldn't write about this week (${err.message}).`;
    }
  })();
}


export { tagLabel, coachWeek };
