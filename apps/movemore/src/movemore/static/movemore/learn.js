/* MoveMore "Learn": two stories (full text in articles/<slug>.html) and the evidence behind each
 * goal. Every number was checked against its source (October 2026). Keep associations as
 * "linked to", never "causes". `goal` keys match GOALS in app/movemore.py. */
window.LEARN = {
  hero: {
    eyebrow: "Learn",
    title: "Why moving more pays off",
    text: "Three short stories on the science behind MoveMore, each with a podcast if you'd rather listen.",
  },
  stories: [
    {
      slug: "built-to-move",
      title: "Built to move, at every age",
      summary:
        "Why your body expects activity even as you get older, what moving does for its upkeep, and which exercise myths you can forget.",
      minutes: 7,
      podcast: "ZOE Science & Nutrition",
      cover: { theme: "grandparent", big: "6 hours a day", note: "how long Hadza grandmothers still forage for food" },
    },
    {
      slug: "steps-for-your-brain",
      title: "Every step counts for your brain",
      summary:
        "A 14-year Harvard study linked a few thousand extra steps a day to years of delay in Alzheimer's-related decline. What it does and doesn't show.",
      minutes: 7,
      podcast: "Dementia Matters",
      cover: { theme: "brain", big: "+7 years", note: "later decline at 5,000 to 7,500 steps a day, in people with early Alzheimer's changes" },
    },
    {
      slug: "sleep-on-schedule",
      title: "Sleep on schedule",
      summary:
        "Why the timing of your sleep may matter even more than its length, what happens in the brain at night, and how daytime movement helps you sleep.",
      minutes: 6,
      podcast: "Dementia Matters",
      cover: { theme: "sleep", big: "1.5×", note: "the dementia risk of the most irregular sleepers, compared with average" },
    },
  ],
  goals: [
    {
      id: "steps",
      goal: "steps",
      title: "Daily steps",
      why: "In 15 studies of 47,471 adults, people who took more steps tended to live longer. Over 60, the benefit levelled off around 6,000 to 8,000 a day. For the brain, 5,000 to 7,500 already made a difference.",
      story: "steps-for-your-brain",
      refs: [
        ["Paluch 2022, Lancet Public Health", "https://doi.org/10.1016/S2468-2667(21)00302-9"],
        ["Yau 2025, Nature Medicine", "https://doi.org/10.1038/s41591-025-03955-6"],
      ],
    },
    {
      id: "brisk",
      goal: "active_min_week",
      title: "Brisk minutes",
      why: "The WHO advises older adults to do 150 to 300 minutes of moderate activity a week, or 75 to 150 vigorous. MoveMore counts brisk movement that lasts five minutes or more, plus the workouts you log; a vigorous minute counts double.",
      story: "built-to-move",
      refs: [
        ["WHO 2020 guidelines", "https://www.who.int/publications/i/item/9789240015128"],
        ["Lieberman 2021, PNAS", "https://doi.org/10.1073/pnas.2107621118"],
      ],
    },
    {
      id: "strength",
      goal: "strength_per_week",
      title: "Strength sessions",
      why: "Muscle mass and strength fade with age unless you use them. The WHO advises muscle-strengthening activity on two or more days a week, and for people over 65 balance and strength exercises on three or more days to prevent falls. Log these sessions as workouts: a wrist sensor can't see them.",
      story: "built-to-move",
      refs: [["WHO 2020 guidelines", "https://www.who.int/publications/i/item/9789240015128"]],
    },
    {
      id: "sitting",
      goal: "max_sitting_min",
      title: "Sitting breaks",
      why: "Long stretches of sitting are the problem, not sitting itself. In lab studies, a few minutes of light walking every 20 to 30 minutes lowered the rise in blood sugar after meals.",
      story: "built-to-move",
      refs: [
        ["Dunstan 2012, Diabetes Care", "https://doi.org/10.2337/dc11-1931"],
        ["Duran 2023, Med Sci Sports Exerc", "https://doi.org/10.1249/MSS.0000000000003109"],
      ],
    },
    {
      id: "sleep",
      goal: "bedtime_window_min",
      title: "Regular bedtime",
      why: "In 60,977 UK Biobank participants, regular sleepers tended to live longer: compared with the least regular fifth, the others had 20% to 48% lower mortality risk. Regularity mattered more than sleep length.",
      story: "sleep-on-schedule",
      refs: [
        ["Windred 2024, Sleep", "https://doi.org/10.1093/sleep/zsad253"],
        ["NSF sleep durations 2015", "https://doi.org/10.1016/j.sleh.2014.12.010"],
      ],
    },
    {
      id: "index",
      title: "Your mobility index",
      why: "The index compares each day with your own last four weeks: 50 is your usual. It combines how much you move, your walking pace, how continuous your activity is, your daily rhythm and your sleep. It starts after seven well-worn days.",
      refs: [],
    },
  ],
};

/* Interactive parts of the stories, run after the article HTML is inserted. */
window.ARTICLES = {
  "built-to-move": async (post, { charts }) => {
    const box = post.querySelector("#compare-fig");
    if (!box) return;
    const groups = [
      { name: "Hadza adult", steps: 15800, mvpa: 135, color: charts.css("--grad-b") },
      { name: "Average US adult", steps: 4774, mvpa: 30, color: charts.css("--muted") },
    ];
    try {
      const me = await fetch("/api/me").then((r) => r.json());
      const end = me.person && me.person.last_day;
      if (end) {
        const start = new Date(Date.parse(end + "T00:00:00Z") - 6 * 86400000).toISOString().slice(0, 10);
        const p = await fetch(`/api/me/period?start=${start}&end=${end}`).then((r) => r.json());
        const days = p.days.filter((d) => d.has_data && d.wear_h >= 10);
        if (days.length) {
          const avg = (k) => days.reduce((s, d) => s + (d[k] || 0), 0) / days.length;
          groups.push({ name: "You (recent days)", steps: avg("steps"), mvpa: avg("brisk_min"), color: charts.css("--grad-a"), you: true });
        }
      }
    } catch (e) { /* no personal data: show the two reference groups only */ }
    const draw = (key, max, unit) => {
      const W = 340, rowH = 34, L = 120, R = 46;
      const s = charts.svg(W, groups.length * rowH + 6, key);
      groups.forEach((g, i) => {
        const y = 4 + i * rowH;
        charts.text(s, 0, y + 19, g.name, { "font-size": 12, "font-weight": g.you ? 700 : 500, fill: charts.css("--ink") });
        const w = ((W - L - R) * Math.min(g[key], max)) / max;
        charts.el("rect", { x: L, y: y + 6, width: Math.max(2, w), height: 18, rx: 6, fill: g.color }, s);
        charts.text(s, L + w + 6, y + 19, `${Math.round(g[key]).toLocaleString("en-GB")}${unit}`, { "font-size": 12, "font-weight": 600, fill: charts.css("--ink-2") });
      });
      return s;
    };
    box.querySelector(".fig-steps").append(draw("steps", 16000, ""));
    box.querySelector(".fig-mvpa").append(draw("mvpa", 140, " min"));
    if (groups.length < 3) box.querySelector(".fig-you").textContent = "Wear your sensor for at least 10 hours on a day to see yourself here.";
  },

  "sleep-on-schedule": async (post, { charts }) => {
    const box = post.querySelector("#nights-fig");
    if (!box) return;
    const msg = box.querySelector(".fig-out");
    try {
      const me = await fetch("/api/me").then((r) => r.json());
      const end = me.person && me.person.last_day;
      if (!end) throw new Error("no data");
      const start = new Date(Date.parse(end + "T00:00:00Z") - 13 * 86400000).toISOString().slice(0, 10);
      const p = await fetch(`/api/me/period?start=${start}&end=${end}`).then((r) => r.json());
      const nights = p.days.filter((d) => d.sleep_onset);
      if (nights.length < 2) throw new Error("few nights");
      // hours after 18:00 the evening before, so 23:30 → 5.5 and 00:30 → 6.5
      const hrs = (isoStr, date) => (Date.parse(isoStr + "Z") - Date.parse(date + "T00:00:00Z")) / 3600000 + 6;
      const on = nights.map((d) => hrs(d.sleep_onset, d.date));
      const sorted = [...on].sort((a, b) => a - b);
      const usual = sorted[Math.floor(sorted.length / 2)];
      const W = 340, rowH = 18, L = 46, R = 8, T = 18, B = 22;
      const H = T + rowH * nights.length + B;
      const s = charts.svg(W, H, "Your bedtimes");
      const x = (v) => L + ((W - L - R) * (v - 2)) / 8; // 20:00 → 04:00
      charts.el("rect", { x: x(usual - 1), y: T - 4, width: x(usual + 1) - x(usual - 1), height: rowH * nights.length + 8, rx: 8, fill: charts.css("--you"), opacity: 0.12 }, s);
      charts.el("line", { x1: x(usual), x2: x(usual), y1: T - 6, y2: T + rowH * nights.length + 4, stroke: charts.css("--you"), "stroke-dasharray": "4 3" }, s);
      charts.text(s, x(usual), T - 8, "your usual ± 1 h", { "text-anchor": "middle", "font-size": 10, fill: charts.css("--ink-2") });
      nights.forEach((d, i) => {
        const yy = T + i * rowH + rowH / 2;
        const label = new Date(Date.parse(d.date + "T00:00:00Z")).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", timeZone: "UTC" });
        charts.text(s, L - 6, yy + 4, label, { "text-anchor": "end", "font-size": 10 });
        const v = Math.max(2, Math.min(10, on[i]));
        const inside = Math.abs(on[i] - usual) <= 1;
        charts.el("circle", { cx: x(v), cy: yy, r: 5, fill: inside ? charts.css("--purple") : charts.css("--amber") }, s);
      });
      [2, 4, 6, 8, 10].forEach((v) => charts.text(s, x(v), H - 6, `${String((v + 18) % 24).padStart(2, "0")}:00`, { "text-anchor": "middle", "font-size": 10 }));
      box.querySelector(".fig-chart").replaceChildren(s);
      const ok = on.filter((v) => Math.abs(v - usual) <= 1).length;
      msg.innerHTML = `<b>${ok} of ${nights.length}</b> nights you fell asleep within an hour of your usual time.`;
    } catch (e) {
      msg.textContent = "Wear your sensor at night for a few days to see your own bedtimes here.";
    }
  },

  "steps-for-your-brain": (post, { charts }) => {
    const box = post.querySelector("#years-fig");
    if (!box) return;
    // Yau 2025, people with raised amyloid: modelled years until cognitive impairment (PACC5 < −1.5)
    const bands = [
      { label: "up to 3,000", years: 6.5, max: 3000 },
      { label: "3,001 to 5,000", years: 9.6, max: 5000 },
      { label: "5,001 to 7,500", years: 13.6, max: 7500 },
      { label: "over 7,500", years: 12.7, max: Infinity },
    ];
    const slider = box.querySelector("input");
    const out = box.querySelector(".fig-out");
    const chart = box.querySelector(".fig-chart");
    const render = () => {
      const steps = Number(slider.value);
      const bi = bands.findIndex((b) => steps <= b.max);
      const W = 340, H = 150, L = 8, B = 34, T = 18;
      const s = charts.svg(W, H, "Years until cognitive impairment by daily steps");
      const bw = (W - L) / bands.length;
      const y = (v) => H - B - ((H - B - T) * v) / 15;
      bands.forEach((b, i) => {
        const on = i === bi;
        charts.el("rect", { x: L + i * bw + 8, y: y(b.years), width: bw - 16, height: H - B - y(b.years), rx: 8,
          fill: on ? charts.css("--purple") : charts.css("--track") }, s);
        charts.text(s, L + i * bw + bw / 2, y(b.years) - 5, `${b.years} y`, { "text-anchor": "middle", "font-size": 12, "font-weight": 700, fill: on ? charts.css("--ink") : charts.css("--muted") });
        charts.text(s, L + i * bw + bw / 2, H - B + 16, b.label, { "text-anchor": "middle", "font-size": 10.5, fill: charts.css("--ink-2") });
      });
      charts.text(s, L + 2, H - 4, "steps a day (measured once, at the start)", { "font-size": 10 });
      chart.replaceChildren(s);
      const gain = (bands[bi].years - bands[0].years).toFixed(1);
      out.innerHTML = `<b>${steps.toLocaleString("en-GB")} steps a day</b>: about <b>${bands[bi].years} years</b> before cognitive impairment` +
        (bi ? `, ${gain} years later than the least active group.` : ", the shortest of the four groups.");
    };
    slider.addEventListener("input", render);
    render();
  },
};
