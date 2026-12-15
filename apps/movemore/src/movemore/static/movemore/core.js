import { locked } from "./router.js";

const C = window.MMCharts;
const view = document.getElementById("view");
const state = { me: null, goals: null, limits: null };

// --- helpers ------------------------------------------------------------------------------
function h(tag, attrs = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "html") node.innerHTML = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false) node.append(kid);
  return node;
}
async function api(path, opts = {}) {
  const init = { credentials: "same-origin", ...opts };
  if (opts.body) init.headers = { "Content-Type": "application/json" };
  const r = await fetch(path, init);
  if (r.status === 401) throw Object.assign(new Error("locked"), { locked: true });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
}
const nf = new Intl.NumberFormat("en-GB");
const fmt = (v, d = 0) => (v === null || v === undefined ? "–" : nf.format(Number(v.toFixed(d))));
const DOW = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const toDate = (s) => new Date(s + "T00:00:00Z");
const iso = (d) => d.toISOString().slice(0, 10);
const addDays = (s, n) => iso(new Date(toDate(s).getTime() + n * 86400000));
const dow = (s) => (toDate(s).getUTCDay() + 6) % 7; // Monday = 0
const monday = (s) => addDays(s, -dow(s));
const longDate = (s) => {
  const d = toDate(s);
  return `${["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][dow(s)]} ${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`;
};
const shortDate = (s) => `${toDate(s).getUTCDate()} ${MONTHS[toDate(s).getUTCMonth()].slice(0, 3)}`;
const clock = (isoStr) => (isoStr ? isoStr.slice(11, 16) : "–");
const icon = {
  left: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 18l-6-6 6-6"/></svg>',
  right: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18l6-6-6-6"/></svg>',
  check: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
};
const card = (...kids) => h("div", { class: "card" }, ...kids);
const eyebrow = (t) => h("div", { class: "eyebrow", html: `<i></i><i></i><i></i>${t}` });


export { C, view, state, h, api, nf, fmt, DOW, MONTHS, toDate, iso, addDays, dow, monday, longDate, shortDate, clock, icon, card, eyebrow };
