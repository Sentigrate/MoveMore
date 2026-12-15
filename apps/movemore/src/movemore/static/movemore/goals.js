import { h, fmt, icon } from "./core.js";

// --- goals --------------------------------------------------------------------------------
const GOAL_META = {
  steps: { title: "Steps", learn: "steps", step: 500, unit: "steps a day" },
  active_min_week: { title: "Brisk minutes", learn: "brisk", step: 10, unit: "minutes a week" },
  max_sitting_min: { title: "Sitting breaks", learn: "sitting", step: 5, unit: "minutes at most without moving" },
  bedtime_window_min: { title: "Regular bedtime", learn: "sleep", step: 15, unit: "minutes from your usual bedtime" },
  strength_per_week: { title: "Strength sessions", learn: "strength", step: 1, unit: "sessions a week" },
};
/** Daily goal check for one period row. Brisk minutes use a daily share of the weekly goal. */
function dayGoals(row, g) {
  const has = row && row.has_data;
  const briskDaily = Math.round(g.active_min_week / 7);
  return [
    {
      key: "steps", value: has ? row.steps : null, met: has && row.steps >= g.steps,
      show: has ? `${fmt(row.steps)}` : "–", of: `/ ${fmt(g.steps)}`,
      frac: has ? row.steps / g.steps : 0,
    },
    {
      key: "active_min_week", value: row ? row.brisk_min : null,
      met: !!row && row.brisk_min !== null && row.brisk_min >= briskDaily,
      show: row && row.brisk_min !== null ? `${row.brisk_min}` : "–", of: `/ ${briskDaily} min`,
      frac: row && row.brisk_min !== null ? row.brisk_min / briskDaily : 0,
      note: `${briskDaily} min a day adds up to ${g.active_min_week} a week`,
    },
    {
      key: "max_sitting_min", value: has ? row.longest_sitting_min : null,
      met: has && row.longest_sitting_min !== null && row.longest_sitting_min <= g.max_sitting_min,
      show: has && row.longest_sitting_min !== null ? `${row.longest_sitting_min}` : "–", of: `min longest`,
      frac: has && row.longest_sitting_min !== null ? row.longest_sitting_min / g.max_sitting_min : 0, inverse: true,
      note: `goal: never more than ${g.max_sitting_min} min still`,
    },
    {
      key: "bedtime_window_min", value: has ? row.onset_dev_min : null,
      met: has && row.onset_dev_min !== null && row.onset_dev_min <= g.bedtime_window_min,
      show: has && row.onset_dev_min !== null ? `${row.onset_dev_min}` : "–", of: "min off",
      frac: has && row.onset_dev_min !== null ? row.onset_dev_min / g.bedtime_window_min : 0, inverse: true,
      note: has && row.onset_dev_min === null ? "needs 3 nights to learn your usual" : `asleep within ${g.bedtime_window_min} min of your usual`,
    },
  ];
}
function goalTile(goal) {
  const meta = GOAL_META[goal.key];
  const unknown = goal.value === null || goal.value === undefined;
  return h("a", { class: `goal${goal.met ? " met" : ""}${unknown ? " unknown" : ""}`, href: `#/learn/${meta.learn}`, style: "text-decoration:none;color:inherit" },
    h("div", { class: "g-title" }, meta.title, h("span", { class: "check", html: goal.met ? icon.check : "" })),
    h("div", { class: "g-value", html: `${goal.show} <small>${goal.of}</small>` }),
    h("div", { class: `bar${goal.inverse ? " inverse" : ""}` }, h("span", { style: `width:${Math.min(100, Math.round((goal.frac || 0) * 100))}%` })),
    goal.note ? h("div", { class: "g-note" }, goal.note) : null);
}


export { GOAL_META, dayGoals, goalTile };
