/* "Did the rate cover it?": the picker, then the study's own tables. */
(function () {
  const A = window.ALF, { C, fmt, $ } = A, files = {};
  const short = (band) => (band.startsWith("under") ? "<4" : band.endsWith("up") ? `${parseInt(band, 10)}+` : band.replace(/%/g, "").replace(" to ", "-"));

  // ------------------------------------------------------------------ the picker
  function choose(menu) {
    const lender = $("#p-lender"), year = $("#p-year"), score = $("#p-score"), asked = new URLSearchParams(location.search);
    const fill = (el, options) => { el.innerHTML = options.map(([value, name]) => `<option value="${value}">${name}</option>`).join(""); };
    fill(lender, menu.lenders.map((d) => [d.slug, d.name]));
    const wanted = { lender: asked.get("lender") || "all", year: asked.get("year") || "all", score: asked.get("score") || "all" };
    if (menu.lenders.some((d) => d.slug === wanted.lender)) lender.value = wanted.lender;
    const get = (slug) => (files[slug] = files[slug] || A.json(`data/picker/${slug}.json`));

    function options(what) {                                                    // only the choices this lender has loans for
      const years = [["all", "All years"], ...what.years.map((y) => [y, y])], y = years.some(([v]) => String(v) === String(wanted.year)) ? wanted.year : "all";
      fill(year, years); year.value = y;
      const scores = [["all", "All scores"], ...menu.scores.map((name, i) => [i, name === "no score" ? "No score in the file" : name]).filter(([i]) => what.cells[`${y}|${i}`])];
      fill(score, scores); score.value = scores.some(([v]) => String(v) === String(wanted.score)) ? wanted.score : "all";
    }
    function show(what) {
      options(what);
      const cell = what.cells[`${year.value}|${score.value}`], total = cell.loans[cell.loans.length - 1], name = lender.selectedOptions[0].textContent;
      A.boxes("#p-boxes", cell);
      $("#p-note").textContent = `${name}, ${year.value === "all" ? "all years" : `deals sold in ${year.value}`}, ${score.value === "all" ? "all credit scores" : score.value === String(menu.scores.length - 1) ? "loans with no credit score in the file" : `credit scores ${score.selectedOptions[0].textContent}`}: `
        + `${fmt.int(total)} loans in ${fmt.int(cell.deals)} deal${cell.deals === 1 ? "" : "s"}, ${fmt.big(cell.balance[cell.balance.length - 1])}. After the servicing fee, ${fmt.pct(cell.after_fee[cell.after_fee.length - 1])} a year was left.`;
      A.responsive("#c-picked", () => A.wedge("#c-picked", cell, menu.bands, { label: "Interest charged and return after losses for the chosen loans" }));
      A.numbers("#t-picked", A.WEDGE_COLUMNS, menu.bands.map((band, i) => ({ band, loans: cell.loans[i], charged: cell.charged[i], kept: cell.return[i], loss: cell.loss[i] })).filter((d) => d.kept != null));
      const query = new URLSearchParams(Object.entries({ lender: lender.value, year: year.value, score: score.value }).filter(([, v]) => v !== "all"));
      history.replaceState(null, "", `${location.pathname}${query.size ? `?${query}` : ""}${location.hash}`);
    }
    const update = () => get(lender.value).then(show).catch((e) => A.failed("#c-picked", e));
    [[lender, "lender"], [year, "year"], [score, "score"]].forEach(([el, key]) => el.addEventListener("change", () => { wanted[key] = el.value; update(); }));
    update();
  }

  // ------------------------------------------------------------------ returns by rate, one line for each group
  /* series: [{name, returns, color, tip}]. A series with no color is drawn thin and gray, under the others. */
  function byRate(el, series, bands, opts) {
    const f = A.frame(el, { height: 330, margin: { top: 30, right: opts.right || 14, bottom: 46, left: 44 }, label: opts.label });
    const used = d3.range(bands.length).filter((j) => series.some((s) => s.returns[j] != null)), x = d3.scalePoint().domain(used).range([0, f.w]).padding(0.2);
    const values = series.flatMap((s) => s.returns.filter((v) => v != null)), y = d3.scaleLinear().domain([Math.min(0, d3.min(values)), d3.max(values)]).nice().range([f.h, 0]);
    A.axisLeft(f, y, { format: d3.format(".0%"), title: "Return after losses, percent a year" }); A.zero(f, y);
    const every = f.w / used.length < 34 ? 2 : 1;
    f.g.selectAll("text.x").data(used.filter((j, i) => i % every === 0)).join("text").attr("class", "x").attr("x", x).attr("y", f.h + 17).attr("text-anchor", "middle").text((j) => short(bands[j]));
    f.g.append("text").attr("x", f.w).attr("y", f.h + 35).attr("text-anchor", "end").text("Interest rate charged, percent");
    const line = d3.line().defined((p) => p[1] != null).x((p) => x(p[0])).y((p) => y(p[1])), points = (s) => used.map((j) => [j, s.returns[j]]);
    [...series].sort((a, b) => (a.color ? 1 : 0) - (b.color ? 1 : 0)).forEach((s) => {
      const g = f.g.append("g");
      g.append("path").attr("d", line(points(s))).attr("fill", "none").attr("stroke", s.color || C.gray).attr("stroke-width", s.color ? 3 : 1.5);
      g.append("path").attr("d", line(points(s))).attr("fill", "none").attr("stroke", "transparent").attr("stroke-width", 12);
      A.hover(g.datum(s), (q) => q.tip);
    });
    if (opts.right) A.endLabels(f, series.filter((s) => s.color).map((s) => ({ name: s.name, points: points(s).filter((p) => p[1] != null) })), x, y);
  }

  /* Does the drop at the highest rates depend on one lender? */
  function without(d) {
    const bands = d.rate_bands, big = d.without_top_lender, grid = d.lender_by_rate, whole = bands.map((b) => (d.cuts.rate.find((r) => r.group === b) || {}).return ?? null);
    const best = (returns) => d3.greatest(d3.range(bands.length).filter((j) => returns[j] != null), (j) => returns[j]);
    const last = (returns) => d3.max(d3.range(bands.length).filter((j) => returns[j] != null));
    const one = (name, returns, color, loans) => ({ name, returns, color, tip: `<b>${name}</b><br>Best band: ${bands[best(returns)]}, ${fmt.pct(returns[best(returns)])}<br>${fmt.pct(returns[last(returns)])} at ${bands[last(returns)]}, on ${fmt.int(loans[last(returns)])} loans` });
    const high = grid.rows.map((name, i) => ({ name, returns: grid.return[i], loans: grid.loans[i] })).filter((r) => r.returns.some((v, j) => j > d.flat[1] && v != null));
    const all = bands.map((b) => (d.cuts.rate.find((r) => r.group === b) || {}).loans || 0), its = grid.loans[grid.rows.indexOf(big.name)], others = high.filter((r) => r.name !== big.name).map((r) => r.name);
    const series = [one("All lenders", whole, C.ink, all), one(`Without ${big.name}`, big.return, C.blue, all.map((n, j) => n - its[j])), ...high.map((r) => one(r.name, r.returns, r.name === big.name ? C.red : null, r.loans))];
    $("#n-without").textContent = `: ${others.slice(0, -1).join(", ")} and ${others[others.length - 1]}`;
    A.legend("#l-without", [["All lenders", C.ink], [`Without ${big.name}`, C.blue], [`${big.name} alone`, C.red], ["Another lender", C.gray]].map(([name, color]) => ({ name, color, kind: "line" })));
    A.responsive("#c-without", () => byRate("#c-without", series, bands, { label: `Return after losses by interest rate band, with and without ${big.name}` }));
    A.numbers("#t-without", [{ name: "Interest rate", text: true, value: (j) => bands[j] }, ...series.map((s) => ({ name: s.name, value: (j) => fmt.pct(s.returns[j]) }))], d3.range(bands.length));
  }

  function years(d) {
    const all = Object.entries(d.by_year.main).map(([year, v]) => ({ year: +year, ...v })), bright = { 2018: C.ink, 2020: C.blue, 2022: C.red, 2023: C.ink2 }, bands = d.rate_bands;
    A.responsive("#c-years", () => byRate("#c-years", all.map((v) => ({ name: v.year, returns: v.returns, color: bright[v.year],
      tip: `<b>Deals sold in ${v.year}</b><br>${fmt.int(v.loans)} loans in ${v.deals} deals<br>Best band: ${bands[v.peak]}<br>2-year Treasury ${fmt.pct(v.treasury)}` })), bands, { right: 52, label: "Return after losses by interest rate band, one line for each year of sale" }));
    A.numbers("#t-years", [{ name: "Interest rate", text: true, value: (j) => bands[j] }, ...all.map((v) => ({ name: v.year, value: (j) => fmt.pct(v.returns[j]) }))], d3.range(bands.length).filter((j) => all.some((v) => v.returns[j] != null)));

    A.responsive("#c-peaks", () => {
      const f = A.frame("#c-peaks", { height: 330, margin: { top: 30, right: 14, bottom: 46, left: 44 }, label: "The rate band with the highest return in each year of sale" });
      const x = d3.scaleBand().domain(all.map((v) => v.year)).range([0, f.w]), y = d3.scaleLinear().domain([0, 0.32]).range([f.h, 0]), edge = (j) => (j < 0 ? null : d.rate_edges[j]);
      A.axisLeft(f, y, { format: d3.format(".0%"), title: "Interest rate, lower edge of the band", values: [0, 0.1, 0.2, 0.3] });
      f.g.selectAll("text.x").data(all).join("text").attr("class", "x").attr("x", (v) => x(v.year) + x.bandwidth() / 2).attr("y", f.h + 17).attr("text-anchor", "middle").text((v) => v.year);
      f.g.append("text").attr("x", f.w).attr("y", f.h + 35).attr("text-anchor", "end").text("Year the deals were sold");
      const g = f.g.selectAll("g.y").data(all).join("g").attr("class", "y").attr("transform", (v) => `translate(${x(v.year) + x.bandwidth() / 2},0)`);
      g.append("line").attr("y1", (v) => y(v.peak_low)).attr("y2", (v) => y(v.peak_high)).attr("stroke", C.blue).attr("stroke-width", 2).attr("opacity", 0.5);
      g.append("circle").attr("cy", (v) => y(edge(v.peak))).attr("r", 6).attr("fill", C.blue).attr("stroke", C.paper).attr("stroke-width", 2);
      g.filter((v) => v.break_even >= 0).append("line").attr("x1", -13).attr("x2", 13).attr("y1", (v) => y(edge(v.break_even))).attr("y2", (v) => y(edge(v.break_even))).attr("stroke", C.red).attr("stroke-width", 4);
      g.append("rect").attr("x", -x.bandwidth() / 2).attr("width", x.bandwidth()).attr("height", f.h).attr("fill", "transparent");
      A.hover(g, (v) => `<b>Deals sold in ${v.year}</b><br>Best band: ${bands[v.peak]}<br>${v.break_even < 0 ? "No rate from which returns stayed below a Treasury note" : `From ${fmt.pct(edge(v.break_even), 0)} up, returns were below a Treasury note`}<br>${v.deals} deals`);
    });
    A.numbers("#t-peaks", [{ name: "Year sold", text: true, value: (v) => v.year }, { name: "Deals", value: (v) => v.deals }, { name: "Best rate band", value: (v) => bands[v.peak] },
      { name: "Below a Treasury note from", value: (v) => (v.break_even < 0 ? "never" : fmt.pct(d.rate_edges[v.break_even], 0)) }, { name: "2-year Treasury", value: (v) => fmt.pct(v.treasury) }], all);
  }

  const spread = (r) => ({ name: r.group, loans: r.loans, deals: r.deals, charged: r.charged, kept: r.return, low: r.return_low, high: r.return_high, treasury: r.treasury });
  const COLUMNS = [{ name: "Group", text: true, value: (d) => d.name }, { name: "Deals", value: (d) => fmt.int(d.deals) }, { name: "Loans", value: (d) => fmt.int(d.loans) }, { name: "Charged, a year", value: (d) => fmt.pct(d.charged) },
    { name: "Kept after losses, a year", value: (d) => fmt.pct(d.kept) }, { name: "95% interval", value: (d) => (d.low == null ? "" : `${fmt.pct(d.low)} to ${fmt.pct(d.high)}`) }, { name: "2-year Treasury", value: (d) => fmt.pct(d.treasury) }];

  A.json("data/picker.json").then((menu) => {
    choose(menu);
    const slugs = Object.fromEntries(menu.lenders.map((d) => [d.name, d.slug]));
    return A.json("data/rates.json").then((d) => {
      without(d), years(d);
      A.responsive("#c-heat", () => A.heat("#c-heat", d.score_by_rate, { short, colTitle: "Interest rate charged, percent", rowTitle: "Credit score", label: "Yearly return after losses by credit score and interest rate" }));
      const lenders = d.cuts.lender.filter((r) => r.loans >= menu.least && r.return != null).map(spread).sort((a, b) => b.charged - a.charged);
      A.legend("#l-lenders", [{ name: "Charged", color: C.red, kind: "dot" }, { name: "Kept after losses", color: C.blue, kind: "dot" }, { name: "2-year Treasury", color: C.ink2, kind: "dash" }]);
      A.responsive("#c-lenders", () => A.dumbbell("#c-lenders", lenders, { label: "Rate charged and return after losses for each lender", click: (r) => { location.href = `lender-${slugs[r.name]}.html`; } }));
      A.numbers("#t-lenders", COLUMNS, lenders);
      const some = (rows) => rows.filter((r) => r.return != null).map(spread);
      A.responsive("#c-used", () => A.dumbbell("#c-used", some(d.cuts.used).map((r) => ({ ...r, name: r.name === "new" ? "New" : "Used" })), { left: 60, label: "New and used cars" }));
      A.responsive("#c-ltv", () => A.dumbbell("#c-ltv", some(d.cuts.ltv).filter((r) => !r.name.startsWith("no")), { left: 112, label: "Loan amount against the car's value" }));
    });
  }).catch((e) => A.failed("#c-picked", e));
})();
