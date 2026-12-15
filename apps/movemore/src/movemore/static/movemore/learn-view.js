import { C, view, state, h, fmt, card, eyebrow } from "./core.js";
import { routeSeq } from "./router.js";

// --- Learn --------------------------------------------------------------------------------
function goalSentence(key) {
  const v = state.goals[key];
  return { steps: `${fmt(v)} steps a day`, active_min_week: `${fmt(v)} brisk minutes a week`, max_sitting_min: `no more than ${fmt(v)} minutes still`, bedtime_window_min: `asleep within ${fmt(v)} minutes of your usual time`, strength_per_week: `${fmt(v)} strength sessions a week` }[key];
}
function viewLearn(focus) {
  const my = routeSeq;
  const L = window.LEARN;
  const out = [h("div", { class: "learn-hero" }, h("div", { class: "eyebrow", html: `<i></i><i></i><i></i>${L.hero.eyebrow}` }), h("h1", {}, L.hero.title), h("p", {}, L.hero.text))];
  out.push(h("h2", { class: "section-title" }, "Stories"));
  L.stories.forEach((st) => {
    out.push(h("a", { class: "story", href: `#/read/${st.slug}` },
      h("div", { class: `story-cover ${st.cover.theme}` },
        h("span", { class: "story-big" }, st.cover.big), h("span", { class: "story-note" }, st.cover.note)),
      h("div", { class: "story-body" },
        h("div", { class: "story-meta", html: `${st.minutes} min read · <span class="pod">🎧 ${st.podcast}</span>` }),
        h("h3", {}, st.title), h("p", {}, st.summary),
        h("span", { class: "story-cta" }, "Read the story →"))));
  });
  out.push(h("h2", { class: "section-title" }, "Why these goals"));
  const list = card();
  L.goals.forEach((g) => {
    const row = h("div", { class: `why${g.id === focus ? " focus" : ""}`, id: `learn-${g.id}` },
      h("div", { class: "why-head" }, h("b", {}, g.title), g.goal ? h("a", { href: "#/settings/goals", class: "why-goal" }, goalSentence(g.goal)) : null),
      h("p", {}, g.why),
      h("div", { class: "why-links" },
        g.story ? h("a", { href: `#/read/${g.story}` }, "In the story") : null,
        ...g.refs.map(([t, u]) => h("a", { href: u, target: "_blank", rel: "noopener" }, t))));
    list.append(row);
  });
  out.push(list);
  out.push(h("p", { class: "disclaimer" }, "MoveMore is a research prototype by Sentigrate, not a medical device."));
  if (my !== routeSeq) return;
  view.replaceChildren(...out);
  if (focus) document.getElementById(`learn-${focus}`)?.scrollIntoView({ block: "center" });
  view.ontouchstart = view.ontouchend = null;
}

async function viewRead(slug) {
  const my = routeSeq;
  const st = window.LEARN.stories.find((s) => s.slug === slug);
  if (!st) { location.hash = "#/learn"; return; }
  const r = await fetch(`/mm-static/articles/${slug}.html`, { cache: "no-cache" });
  const post = h("article", { class: "post", html: await r.text() });
  if (my !== routeSeq) return;
  view.replaceChildren(h("a", { class: "back", href: "#/learn" }, "← Learn"), post);
  post.querySelectorAll("[data-goal]").forEach((n) => { n.textContent = goalSentence(n.dataset.goal); });
  const init = (window.ARTICLES || {})[slug];
  if (init) init(post, { goals: state.goals, charts: C });
  view.ontouchstart = view.ontouchend = null;
}


export { goalSentence, viewLearn, viewRead };
