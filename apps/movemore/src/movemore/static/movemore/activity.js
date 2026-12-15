import { C, view, state, h, api, fmt, DOW, MONTHS, toDate, iso, addDays, dow, monday, longDate, shortDate, clock, icon, card, eyebrow } from "./core.js";
import { GOAL_META, dayGoals, goalTile } from "./goals.js";
import { dateNav, enableSwipe, todayIso, range, defaultDay } from "./navigation.js";
import { strengthTile, workoutsCard } from "./workouts.js";
import { coachWeek } from "./coach.js";
import { empty, routeSeq } from "./router.js";

// --- index explanation --------------------------------------------------------------------
const DOMAIN = { volume: "how much you moved", capacity: "walking pace", continuity: "longer walks, fewer stops", rhythm: "daily rhythm", sleep: "sleep" };
function indexCard(day, validSoFar) {
  const idx = day.index || {};
  const need = state.me.baseline_days;
  let value = idx.mobility_index, provisional = false, msg;
  const drivers = (prefix) => Object.entries(idx)
    .filter(([k, v]) => k.startsWith(prefix) && v !== null)
    .map(([k, v]) => [k.slice(prefix.length), v])
    .sort((a, b) => Math.abs(b[1]) - Math.abs(a[1])).slice(0, 2)
    .map(([d, v]) => `${DOMAIN[d] || d} <b>${v > 0 ? "up" : "down"}</b>`).join(", ");
  if (value !== null && value !== undefined) {
    const word = value >= 58 ? "better than" : value <= 42 ? "below" : "close to";
    msg = `Today was <b>${word} your usual</b>. ${drivers("contrib_") ? "Main changes: " + drivers("contrib_") + "." : ""}`;
  } else if (idx.prov_mobility_index !== null && idx.prov_mobility_index !== undefined) {
    value = idx.prov_mobility_index; provisional = true;
    msg = `<b>First estimate.</b> We compare this day with your other days so far. The index settles after ${need} valid days; you have ${validSoFar}.`;
  } else {
    msg = idx.status === "invalid_wear" || (day.metrics && day.metrics.valid_day === false)
      ? `<b>Not enough wear today</b> (${fmt(day.metrics && day.metrics.wear_h, 1)} h). A day counts once you wear the sensor 16 hours or more.`
      : `<b>Learning your usual.</b> ${validSoFar} of ${need} valid days so far. Keep wearing the sensor day and night.`;
  }
  return card(eyebrow("Mobility index"),
    h("div", { class: "index-row" }, C.ring(value, { provisional, label: provisional ? "estimate" : "of 100" }),
      h("p", { html: msg + ` <a href="#/learn/index">What is this?</a>` })));
}

// --- Day ----------------------------------------------------------------------------------
async function viewDay(date) {
  const my = routeSeq;
  const [first, last] = range();
  date = date || defaultDay();
  if (date < first) date = first;
  if (date > last) date = last;
  const [day, per, diary] = await Promise.all([api(`/api/me/day/${date}`), api(`/api/me/period?start=${date}&end=${date}`), api(`/api/me/diary?date=${date}`)]);
  const row = per.days[0];
  const prev = date > first ? `#/day/${addDays(date, -1)}` : null;
  const next = date < last ? `#/day/${addDays(date, 1)}` : null;
  const goals = dayGoals(row, state.goals);
  const met = goals.filter((g) => g.met).length;
  const validSoFar = day.valid_dates.filter((d) => d <= date).length;
  const out = [dateNav(longDate(date), toDate(date).getUTCFullYear(), prev, next)];
  out.push(h("div", { class: "goal-banner" }, h("b", {}, `${met}/4`), h("span", {}, met === 4 ? "All goals met. Great day!" : met >= 2 ? "goals met today. Nice work." : "goals met today. Tap a goal to see why it matters.")));
  out.push(h("div", { class: "goals", style: "margin-bottom:14px" }, goals.map(goalTile)));
  out.push(indexCard(day, validSoFar));
  if (day.minutes) {
    out.push(card(h("h2", {}, "Your day in movement"),
      h("p", { class: "sub" }, "Wrist activity per minute (ENMO, in milli-g). Higher means more vigorous movement."),
      C.dayActivity(day),
      h("div", { class: "legend", html: `<span><i style="background:linear-gradient(90deg,var(--grad-a),var(--grad-b))"></i>activity</span><span><i style="background:var(--aqua-dark);height:4px"></i>walks</span><span><i style="background:var(--purple);opacity:.3"></i>sleep</span><span><i style="background:repeating-linear-gradient(45deg,var(--line) 0 2px,transparent 2px 4px)"></i>not worn</span>${(day.workouts || []).length ? '<span><i style="background:var(--amber);opacity:.35"></i>workout</span>' : ""}` })));
    if (day.hourly_steps) out.push(card(h("h2", {}, "Steps per hour"), C.hourlySteps(day.hourly_steps)));
  } else {
    out.push(card(h("p", { class: "muted" }, row.has_data ? "No minute-by-minute data for this day (daily summaries only)." : "No sensor data for this day yet. Sync your sensor, or log a workout below.")));
  }
  out.push(workoutsCard(date, day.workouts || [], per));
  if (diary.text) out.push(card(h("h2", {}, "Diary"), h("p", { class: "diary-day-note" }, diary.text)));
  const m = day.metrics || {};
  const u = day.usual || {};
  const vsUsual = (v, ref) => {
    if (v === null || v === undefined || !ref) return h("div", { class: "stat-note" }, u.n_days ? "" : "your usual appears after a few days");
    const pct = Math.round(((v - ref) / ref) * 100);
    return h("div", { class: "stat-note", html: `<span class="${pct >= 0 ? "delta-up" : "delta-down"}">${pct >= 0 ? "+" : ""}${pct}%</span> vs your usual (${fmt(ref)})` });
  };
  const sit = day.sitting || {};
  out.push(h("div", { class: "grid2" },
    card(h("div", { class: "stat-label" }, "Steps"), h("div", { class: "stat-value" }, fmt(m.steps)), vsUsual(m.steps, u.steps),
      day.steps_removed ? h("div", { class: "stat-note", html: `${fmt(day.steps_removed)} steps during workouts left out: the wrist can't tell pedalling or strokes from steps` }) : null),
    card(h("div", { class: "stat-label" }, "Brisk minutes"), h("div", { class: "stat-value", html: `${fmt(sit.brisk_min)} <small>min</small>` }),
      h("div", { class: "stat-note" }, sit.workout_min ? `incl. ${fmt(sit.workout_min)} min from workouts` : `${fmt(m.mvpa_min)} min with any brisk movement`)),
    card(h("div", { class: "stat-label" }, "Sitting or lying still"), h("div", { class: "stat-value", html: `${fmt(sit.sitting_min !== null && sit.sitting_min !== undefined ? sit.sitting_min / 60 : null, 1)} <small>h awake</small>` }),
      h("div", { class: "stat-note" }, `longest stretch ${fmt(sit.longest_sitting_min)} min`)),
    card(h("div", { class: "stat-label" }, "Last night"), h("div", { class: "stat-value", html: `${fmt(row.tst_h, 1)} <small>h asleep</small>` }),
      h("div", { class: "stat-note" }, row.sleep_onset ? `${clock(row.sleep_onset)} → ${clock(row.wake_time)}, ${fmt(row.sleep_efficiency !== null ? row.sleep_efficiency * 100 : null)}% efficient${row.waso_min ? `, ${fmt(row.waso_min)} min awake` : ""}` : "no night recorded"),
      day.after_drinks ? h("div", { class: "stat-note" }, "🍻 after an evening with drinks: later and more broken sleep is typical") : null)));
  if (m.valid_day === false) out.push(h("p", { class: "disclaimer" }, `Worn ${fmt(m.wear_h, 1)} h this day: totals cover only the time you wore the sensor.`));
  if (my === routeSeq) view.replaceChildren(...out);
  enableSwipe(prev, next);
}

// --- Week ---------------------------------------------------------------------------------
/** One short line per week card, from rules; the coach replaces them when it is on. */
function weekSummary(start, days, diaryEntries, weeklyNote, g) {
  const current = start <= todayIso() && todayIso() <= addDays(start, 6);
  const so = current ? " so far" : "";
  const valid = days.filter((d) => d.has_data && d.valid_day);
  const brisk = days.reduce((s, d) => s + (d.brisk_min || 0), 0);
  const stepDays = valid.filter((d) => d.steps >= g.steps).length;
  const movement = valid.length
    ? `${stepDays} of ${valid.length} fully worn ${valid.length === 1 ? "day" : "days"} reached ${fmt(g.steps)} steps${so}.`
    : days.some((d) => d.has_data) ? "Too few fully worn days to judge this week yet." : "No sensor data for this week yet.";
  const nights = days.filter((d) => d.has_data && d.tst_h !== null && d.tst_h !== undefined);
  const judged = nights.filter((d) => d.onset_dev_min !== null && d.onset_dev_min !== undefined);
  const regular = judged.filter((d) => d.onset_dev_min <= g.bedtime_window_min).length;
  const sleep = !nights.length ? "No nights recorded this week."
    : judged.length ? `Bedtime close to your usual on ${regular} of ${judged.length} nights${so}.`
      : "A few more nights are needed to learn your usual bedtime.";
  const notes = [
    ...(weeklyNote ? [{ date: start, week: true, text: weeklyNote }] : []),
    ...days.filter((d) => diaryEntries[d.date]).map((d) => ({ date: d.date, text: diaryEntries[d.date] })),
  ];
  const ill = notes.some((n) => /\b(sick|ill|cold|flu|fever|infection|unwell|ziek|verkouden)\b/i.test(n.text));
  const next = ill ? "Rest while you're unwell, and restart with an easy short walk once you feel better."
    : brisk >= g.active_min_week ? "You reached your brisk-minute goal: keep the rhythm going."
      : "Fit in one brisk walk of at least 10 minutes on a day that's still open.";
  return { movement, sleep, notes, next };
}

async function viewWeek(date) {
  const my = routeSeq;
  const [first, last] = range();
  const start = monday(date || defaultDay());
  const end = addDays(start, 6);
  const [per, prevPer, diary, weeklyDiary] = await Promise.all([
    api(`/api/me/period?start=${start}&end=${end}`),
    api(`/api/me/period?start=${addDays(start, -7)}&end=${addDays(start, -1)}`),
    api("/api/me/diary"),
    api(`/api/me/diary?scope=week&date=${start}`),
  ]);
  const g = state.goals;
  const prev = addDays(start, -1) >= first ? `#/week/${addDays(start, -7)}` : null;
  const next = addDays(end, 1) <= last ? `#/week/${addDays(start, 7)}` : null;
  const days = per.days;
  const withData = days.filter((d) => d.has_data);
  const goalDays = days.map((d) => dayGoals(d, g));
  const anyWorkout = days.some((d) => d.workouts && d.workouts.length);
  const count = (k) => goalDays.filter((gs, i) => days[i].has_data && gs.find((x) => x.key === k).met).length;
  const briskWeek = days.reduce((s, d) => s + (d.brisk_min || 0), 0);
  const briskPrev = prevPer.days.reduce((s, d) => s + (d.brisk_min || 0), 0);
  const dots = (k) => h("div", { style: "display:flex;gap:4px;margin-top:6px" }, days.map((d, i) => h("i", {
    title: DOW[i], style: `width:10px;height:10px;border-radius:50%;display:inline-block;background:${!d.has_data ? "transparent" : goalDays[i].find((x) => x.key === k).met ? "var(--you)" : "var(--track)"};border:1px solid var(--line)`,
  })));
  const tile = (key, value, of, met, extra) => h("a", { class: `goal${met ? " met" : ""}`, href: `#/learn/${GOAL_META[key].learn}`, style: "text-decoration:none;color:inherit" },
    h("div", { class: "g-title" }, GOAL_META[key].title, h("span", { class: "check", html: met ? icon.check : "" })),
    h("div", { class: "g-value", html: `${value} <small>${of}</small>` }), extra);
  const n = withData.length;
  const personal = state.me.mode === "personal";
  const sum = weekSummary(start, days, diary.entries || {}, weeklyDiary.text || "", g);
  const headline = h("p", { class: "week-headline", hidden: true });
  const out = [dateNav(`Week of ${shortDate(start)}`, `${shortDate(start)} – ${shortDate(end)} ${toDate(end).getUTCFullYear()}`, prev, next), headline];
  out.push(h("div", { class: "goals", style: "margin-bottom:14px" },
    tile("steps", `${count("steps")}`, `/ ${n} days ≥ ${fmt(g.steps)}`, n && count("steps") === n, dots("steps")),
    tile("active_min_week", fmt(briskWeek), `/ ${g.active_min_week} min`, briskWeek >= g.active_min_week,
      h("div", { class: "bar", style: "margin-top:8px" }, h("span", { style: `width:${Math.min(100, (briskWeek / g.active_min_week) * 100)}%` }))),
    tile("max_sitting_min", `${count("max_sitting_min")}`, `/ ${n} days`, n && count("max_sitting_min") === n, dots("max_sitting_min")),
    tile("bedtime_window_min", `${count("bedtime_window_min")}`, `/ ${n} nights`, n && count("bedtime_window_min") === n, dots("bedtime_window_min")),
    strengthTile(days, g)));
  if (!n && !anyWorkout) {
    out.push(card(h("div", { class: "empty-state" }, h("h2", {}, "No data this week"), h("p", {}, "Wear the sensor and sync it to fill this week, or log a workout on the Day view."))));
    if (my === routeSeq) view.replaceChildren(...out);
    enableSwipe(prev, next);
    return;
  }
  const avg = (rows, k) => { const v = rows.filter((d) => d.valid_day && d[k] !== null && d[k] !== undefined).map((d) => d[k]); return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null; };
  const change = (a, b, unit = "", dg = 0) => {
    if (a === null || b === null || !b) return h("span", { class: "muted" }, "no earlier week to compare");
    const diff = a - b;
    return h("span", { class: diff >= 0 ? "delta-up" : "delta-down" }, `${diff >= 0 ? "▲" : "▼"} ${fmt(Math.abs(diff), dg)}${unit} vs last week`);
  };
  const stat = (label, value, unit, sub) => h("div", { class: "wk-stat" },
    h("span", { class: "wk-label" }, label), h("b", {}, value, unit ? h("small", {}, ` ${unit}`) : null), h("span", { class: "wk-sub" }, sub));
  const line = (text) => h("p", { class: "wk-line" }, text);
  const slots = {};

  // movement: the numbers first, then one line about the week
  const stepsAvg = avg(days, "steps"), stepsPrev = avg(prevPer.days, "steps");
  const hadPrev = prevPer.days.some((d) => d.has_data);
  out.push(card(h("h2", {}, "Movement"),
    h("div", { class: "wk-stats" },
      stat("Steps a day", fmt(stepsAvg), "", change(stepsAvg, stepsPrev)),
      stat("Brisk minutes", fmt(briskWeek), `/ ${g.active_min_week}`, hadPrev ? change(briskWeek, briskPrev, " min") : change(null, null))),
    (slots.movement = line(sum.movement)),
    n ? C.goalBars(DOW, days.map((d) => (d.has_data ? d.steps : null)), g.steps, { id: "wk", height: 150, goalLabel: `goal ${fmt(g.steps)}`, label: "Steps per day" }) : null,
    h("div", { class: "wk-sublabel" }, "Brisk minutes per day"),
    C.goalBars(DOW, days.map((d) => (d.has_data || (d.workouts && d.workouts.length) ? d.brisk_min : null)), Math.round(g.active_min_week / 7), { id: "br", height: 110, goalLabel: `${Math.round(g.active_min_week / 7)} a day`, label: "Brisk minutes per day", showValues: true })));

  // sleep: the same pattern
  if (n) {
    const sleepAvg = avg(days, "tst_h"), sleepPrev = avg(prevPer.days, "tst_h");
    const judged = days.filter((d) => d.has_data && d.onset_dev_min !== null && d.onset_dev_min !== undefined);
    const regular = judged.filter((d) => d.onset_dev_min <= g.bedtime_window_min).length;
    out.push(card(h("h2", {}, "Sleep"),
      h("div", { class: "wk-stats" },
        stat("Asleep", fmt(sleepAvg, 1), "h a night", change(sleepAvg, sleepPrev, " h", 1)),
        stat("Regular bedtime", judged.length ? `${regular}` : "–", judged.length ? `/ ${judged.length} nights` : "", h("span", { class: "muted" }, `within ${g.bedtime_window_min} min of your usual`))),
      (slots.sleep = line(sum.sleep)),
      C.sleepRows(DOW.map((x, i) => x + (days[i].after_drinks ? " 🍻" : "")), days.map((d, i) => ({ ...d, met: goalDays[i][3].value === null ? null : goalDays[i][3].met })))));
  }

  // your notes: one line, then the notes as short dated snippets
  if (personal) {
    const snip = (t) => (t.length > 70 ? `${t.slice(0, 68).trimEnd()}…` : t);
    slots.notes = line("");
    slots.notes.hidden = true; // the coach's reading of your notes, when it is on
    const notesCard = card(h("h2", {}, "Your notes"), slots.notes,
      sum.notes.length ? h("div", { class: "note-snips" }, sum.notes.map((x) => h("a", { class: "note-snip", href: x.week ? `#/weekly-diary/${start}` : `#/diary/${x.date}` },
        h("b", {}, x.week ? "Week" : DOW[dow(x.date)]), snip(x.text)))) : null,
      weeklyDiary.text ? null : h("a", { class: "btn", href: `#/weekly-diary/${start}`, style: "margin-top:10px;display:inline-block;text-decoration:none" }, "Add a weekly note"));
    notesCard.hidden = !sum.notes.length && !!weeklyDiary.text;
    slots.notesCard = notesCard;
    out.push(notesCard);
    slots.nextTitle = h("b", {}, "A next step");
    slots.next = h("p", {}, sum.next);
    slots.nextBox = h("div", { class: "card reflection-advice next-card" }, slots.nextTitle, slots.next);
    out.push(slots.nextBox);
  }
  if (per.hourly.enmo.length) {
    out.push(card(h("h2", {}, "When you move"), h("p", { class: "sub" }, "Average activity per hour. Darker means more movement."), C.heat(DOW, per.hourly.enmo)));
  }
  const idxVals = days.map((d) => d.mobility_index ?? null);
  const provVals = days.map((d) => d.prov_mobility_index ?? null);
  if (idxVals.some((v) => v !== null) || provVals.some((v) => v !== null)) {
    slots.index = line(idxVals.some((v) => v !== null) ? "50 is your usual." : "First estimates (dashed) until your baseline is ready.");
    out.push(card(h("h2", {}, "Mobility index"), slots.index, C.indexLine(DOW, idxVals, provVals)));
  }
  if (personal) {
    slots.headline = headline;
    slots.foot = h("p", { class: "coach-foot" });
    out.push(slots.foot);
    coachWeek(start, slots);
  }
  if (my === routeSeq) view.replaceChildren(...out);
  enableSwipe(prev, next);
}

// --- Month --------------------------------------------------------------------------------
async function viewMonth(ym) {
  const my = routeSeq;
  const [first, last] = range();
  ym = ym || defaultDay().slice(0, 7);
  const start = `${ym}-01`;
  const d0 = toDate(start);
  const end = iso(new Date(Date.UTC(d0.getUTCFullYear(), d0.getUTCMonth() + 1, 0)));
  const per = await api(`/api/me/period?start=${start}&end=${end}`);
  const g = state.goals;
  const prevYm = iso(new Date(Date.UTC(d0.getUTCFullYear(), d0.getUTCMonth() - 1, 1))).slice(0, 7);
  const nextYm = iso(new Date(Date.UTC(d0.getUTCFullYear(), d0.getUTCMonth() + 1, 1))).slice(0, 7);
  const prev = addDays(start, -1) >= first ? `#/month/${prevYm}` : null;
  const next = addDays(end, 1) <= last ? `#/month/${nextYm}` : null;
  const out = [dateNav(`${MONTHS[d0.getUTCMonth()]}`, `${d0.getUTCFullYear()}`, prev, next)];
  const days = per.days;
  const withData = days.filter((d) => d.has_data);
  const goalDays = days.map((d) => dayGoals(d, g));

  // calendar
  const cal = h("div", { class: "cal" }, DOW.map((d) => h("div", { class: "dow" }, d.slice(0, 2))));
  for (let i = 0; i < dow(start); i++) cal.append(h("div", { class: "cell empty" }));
  const gradA = C.css("--grad-a"), gradB = C.css("--grad-b");
  days.forEach((d, i) => {
    const num = toDate(d.date).getUTCDate();
    if (!d.has_data) { cal.append(h("div", { class: "cell nodata" }, String(num), h("span"))); return; }
    const frac = Math.min(1, (d.steps || 0) / g.steps);
    const hot = frac >= 1;
    const style = hot ? `background:linear-gradient(135deg,${gradA},${gradB})` : `background:color-mix(in srgb, ${gradB} ${Math.round(frac * 45)}%, var(--track))`;
    cal.append(h("button", { class: `cell${hot ? " hot" : ""}`, style, title: `${fmt(d.steps)} steps`, onclick: () => (location.hash = `#/day/${d.date}`) },
      String(num), h("span", { class: "dots" }, goalDays[i].map((x) => h("i", { class: x.met ? "on" : "" })))));
  });
  const stepsMet = goalDays.filter((gs, i) => days[i].has_data && gs[0].met).length;
  const briskTotal = days.reduce((s, d) => s + (d.brisk_min || 0), 0);
  out.push(card(h("h2", {}, "Your month"),
    h("p", { class: "sub", html: withData.length ? `Step goal met on <b>${stepsMet}</b> of ${withData.length} days. Full colour = ${fmt(g.steps)}+ steps; dots = goals met (steps, brisk, sitting, bedtime).` : "No data this month yet." }),
    cal));
  if (withData.length) {
    const total = withData.reduce((s, d) => s + (d.steps || 0), 0);
    const valid = withData.filter((d) => d.valid_day);
    const avgSteps = valid.length ? valid.reduce((s, d) => s + (d.steps || 0), 0) / valid.length : null;
    const avgSleep = valid.filter((d) => d.tst_h).length ? valid.reduce((s, d) => s + (d.tst_h || 0), 0) / valid.filter((d) => d.tst_h).length : null;
    out.push(h("div", { class: "grid2" },
      card(h("div", { class: "stat-label" }, "Total steps"), h("div", { class: "stat-value" }, fmt(total)), h("div", { class: "stat-note" }, `about ${fmt(total * 0.00065, 0)} km walked`)),
      card(h("div", { class: "stat-label" }, "Average day"), h("div", { class: "stat-value" }, fmt(avgSteps)), h("div", { class: "stat-note" }, "steps on fully worn days")),
      card(h("div", { class: "stat-label" }, "Brisk minutes"), h("div", { class: "stat-value" }, fmt(briskTotal)), h("div", { class: "stat-note" }, `goal ${fmt((g.active_min_week * withData.length) / 7)} for ${withData.length} days`)),
      card(h("div", { class: "stat-label" }, "Average sleep"), h("div", { class: "stat-value", html: `${fmt(avgSleep, 1)} <small>h</small>` }), h("div", { class: "stat-note" }, "per night"))));
    // weekly brisk totals (weeks starting Monday that overlap this month)
    const weeks = [];
    for (let w = monday(start); w <= end; w = addDays(w, 7)) {
      const rows = days.filter((d) => d.date >= w && d.date <= addDays(w, 6));
      weeks.push({ label: shortDate(w < start ? start : w), v: rows.some((d) => d.has_data) ? rows.reduce((s, d) => s + (d.brisk_min || 0), 0) : null });
    }
    out.push(card(h("h2", {}, "Brisk minutes per week"), h("p", { class: "sub" }, "Weeks cut by the month edge show only their days in this month."),
      C.goalBars(weeks.map((w) => w.label), weeks.map((w) => w.v), g.active_min_week, { id: "mw", height: 150, goalLabel: `${g.active_min_week} min`, showValues: true })));
    const idxVals = days.map((d) => d.mobility_index ?? null);
    const provVals = days.map((d) => d.prov_mobility_index ?? null);
    if (idxVals.some((v) => v !== null) || provVals.some((v) => v !== null)) {
      out.push(card(h("h2", {}, "Mobility index"), h("p", { class: "sub" }, "50 is your usual; the shaded band is your normal day-to-day range. A dip that lasts several days is worth a look."),
        C.indexLine(days.map((d) => String(toDate(d.date).getUTCDate())), idxVals, provVals)));
    }
  }
  if (my === routeSeq) view.replaceChildren(...out);
  enableSwipe(prev, next);
}


export { DOMAIN, indexCard, viewDay, weekSummary, viewWeek, viewMonth };
