/* The four loss forecasts compared. */
(function () {
  const A = window.ALF, { C, fmt } = A, KEYS = ["a", "b", "c", "d"], NAMES = { a: "Published number", b: "Published, corrected", c: "Lender's recent deals", d: "Loan model" }, COLORS = { a: C.gold, b: "#8a94a8", c: "#4f5b74", d: C.blue };
  const pts = (v) => `${A.round(v * 100, 1).toFixed(1)}`;
  A.json("data/foresight.json").then((d) => {
    ["24", "36", "end"].forEach((t) => {
      const got = d.targets[t], el = `#c-miss-${t}`;
      if (!got) { A.$(el).innerHTML = '<p class="note">Too few deals to score.</p>'; return; }
      const rows = KEYS.map((k) => ({ name: NAMES[k], value: got.forecasts[k].error, low: got.forecasts[k].error_low, high: got.forecasts[k].error_high, color: COLORS[k], strong: k === "d" }));
      const top = d3.max(["24", "36", "end"].filter((q) => d.targets[q]), (q) => d3.max(KEYS, (k) => d.targets[q].forecasts[k].error_high));
      A.responsive(el, () => A.intervals(el, rows, { left: 138, right: 34, domain: [0, top], format: (v) => A.round(v * 100, 1), show: pts, title: "Points missed", label: `Average miss of four forecasts, ${t}` }));
    });

    const years = d.targets["24"].by_year;
    A.legend("#l-years", KEYS.map((k) => ({ name: NAMES[k], color: COLORS[k], kind: "dot" })));
    A.responsive("#c-years", () => {
      const f = A.frame("#c-years", { height: 320, margin: { top: 28, right: 12, bottom: 46, left: 44 }, label: "Forecast less actual loss after 24 months, by year of sale" });
      const x = d3.scaleBand().domain(years.map((y) => y.year)).range([0, f.w]).padding(0.15), all = years.flatMap((y) => KEYS.map((k) => y[`${k}_bias`])), y = d3.scaleLinear().domain([Math.min(0, d3.min(all)), Math.max(0, d3.max(all))]).nice().range([f.h, 0]);
      A.axisLeft(f, y, { format: (v) => A.round(v * 100, 1), title: "Points of the money lent" });
      f.g.append("line").attr("x2", f.w).attr("y1", y(0)).attr("y2", y(0)).attr("stroke", C.ink2);
      const g = f.g.selectAll("g.y").data(years).join("g").attr("transform", (q) => `translate(${x(q.year)},0)`), step = Math.min(26, x.bandwidth() / 4), left = (x.bandwidth() - step * 4) / 2;
      KEYS.forEach((k, i) => {
        g.append("line").attr("x1", left + step * (i + 0.5)).attr("x2", left + step * (i + 0.5)).attr("y1", y(0)).attr("y2", (q) => y(q[`${k}_bias`])).attr("stroke", COLORS[k]).attr("stroke-width", 2);
        g.append("circle").attr("cx", left + step * (i + 0.5)).attr("cy", (q) => y(q[`${k}_bias`])).attr("r", 5).attr("fill", COLORS[k]).attr("stroke", C.paper).attr("stroke-width", 1.5);
      });
      f.g.selectAll("text.x").data(years).join("text").attr("class", "x").attr("x", (q) => x(q.year) + x.bandwidth() / 2).attr("y", f.h + 17).attr("text-anchor", "middle").text((q) => q.year);
      f.g.append("text").attr("x", f.w).attr("y", f.h + 35).attr("text-anchor", "end").text("Year the deal was sold");
      g.append("rect").attr("width", x.bandwidth()).attr("height", f.h).attr("fill", "transparent");
      A.hover(g, (q) => `<b>${q.year}, ${q.deals} deals</b><br>Average loss after 24 months: ${fmt.pct(q.actual, 2)}<br>${KEYS.map((k) => `${NAMES[k]}: ${q[`${k}_bias`] >= 0 ? "+" : ""}${A.round(q[`${k}_bias`] * 100, 2).toFixed(2)} points`).join("<br>")}`);
    });
    A.numbers("#t-years", [{ name: "Year sold", text: true, value: (q) => q.year }, { name: "Deals", value: (q) => q.deals }, { name: "Average loss after 24 months", value: (q) => fmt.pct(q.actual, 2) }, ...KEYS.map((k) => ({ name: `${NAMES[k]}, forecast less actual`, value: (q) => `${A.round(q[`${k}_bias`] * 100, 2).toFixed(2)} points` }))], years);

    const yearly = Object.entries(d.against_published["24"].years).map(([year, v]) => ({ year, ...v })).filter((q) => q.deals >= 5);
    A.responsive("#c-ratio", () => {
      const f = A.frame("#c-ratio", { height: 300, margin: { top: 30, right: 12, bottom: 46, left: 46 }, label: "Loss after 24 months as a share of the published number, middle deal of each year of sale" });
      const x = d3.scaleBand().domain(yearly.map((q) => q.year)).range([0, f.w]).padding(0.3), y = d3.scaleLinear().domain([0, Math.max(1.1, d3.max(yearly, (q) => q.median) * 1.05)]).range([f.h, 0]), wide = Math.min(56, x.bandwidth());
      A.axisLeft(f, y, { format: d3.format(".0%"), title: "Share of the published number", values: [0, 0.25, 0.5, 0.75, 1] });
      const g = f.g.selectAll("g.y").data(yearly).join("g").attr("transform", (q) => `translate(${x(q.year) + x.bandwidth() / 2},0)`);
      g.append("rect").attr("x", -wide / 2).attr("width", wide).attr("y", (q) => y(q.median)).attr("height", (q) => f.h - y(q.median)).attr("rx", 2).attr("fill", C.red);
      g.append("text").attr("class", "label").attr("y", (q) => y(q.median) - 7).attr("text-anchor", "middle").text((q) => fmt.pct(q.median, 0));
      A.reference(f, y(1), "Published number", "start");
      f.g.append("line").attr("x2", f.w).attr("y1", f.h).attr("y2", f.h).attr("stroke", C.axis);
      f.g.selectAll("text.x").data(yearly).join("text").attr("class", "x").attr("x", (q) => x(q.year) + x.bandwidth() / 2).attr("y", f.h + 17).attr("text-anchor", "middle").text((q) => q.year);
      f.g.append("text").attr("x", f.w).attr("y", f.h + 35).attr("text-anchor", "end").text("Year the deal was sold");
      g.append("rect").attr("x", -x.step() / 2).attr("width", x.step()).attr("height", f.h).attr("fill", "transparent");
      A.hover(g, (q) => `<b>Deals sold in ${q.year}</b><br>Middle deal had lost ${fmt.pct(q.median, 0)} of the published number<br>${q.above} of ${q.deals} deals were above it`);
    });
    A.numbers("#t-ratio", [{ name: "Year sold", text: true, value: (q) => q.year }, { name: "Deals", value: (q) => q.deals }, { name: "Middle deal, share of the published number", value: (q) => fmt.pct(q.median, 0) }, { name: "Deals above the published number", value: (q) => q.above }], yearly);

    const book = d.against_published.end, lenders = Object.entries(book.lenders).map(([name, v]) => ({ name, value: v.median, ...v, color: C.red })).sort((a, b) => b.value - a.value);
    A.responsive("#c-lenders", () => A.bars("#c-lenders", lenders, { left: 134, right: 72, max: Math.max(1.05, d3.max(lenders, (r) => r.value)), format: d3.format(".0%"), show: (v, r) => `${fmt.pct(v, 0)}, ${r.deals} deal${r.deals === 1 ? "" : "s"}`, title: "Actual loss as a share of the published assumption", label: "Actual loss over the published assumption for each lender",
      tip: (r) => `<b>${r.name}</b><br>Middle deal lost ${fmt.pct(r.median, 0)} of the published number<br>${r.above} of ${r.deals} deals ran above it` }));
    A.numbers("#t-lenders", [{ name: "Lender", text: true, value: (r) => r.name }, { name: "Finished deals", value: (r) => r.deals }, { name: "Middle deal, share of the published number", value: (r) => fmt.pct(r.median, 0) }, { name: "Deals above the published number", value: (r) => r.above }], lenders);

    const up = d.updates["36"];
    A.legend("#l-updates", KEYS.map((k) => ({ name: NAMES[k], color: COLORS[k], kind: "line" })));
    A.responsive("#c-updates", () => {
      const f = A.frame("#c-updates", { height: 300, margin: { top: 28, right: 20, bottom: 46, left: 44 }, label: "Average miss at month 36 with no months, six months and twelve months of the deal's own results" });
      const x = d3.scalePoint().domain([0, 6, 12]).range([0, f.w]).padding(0.25), y = d3.scaleLinear().domain([0, d3.max(KEYS, (k) => d3.max([0, 6, 12], (m) => up.lines[k][m]))]).nice().range([f.h, 0]);
      A.axisLeft(f, y, { format: (v) => A.round(v * 100, 1), title: "Points of the money lent" });
      f.g.append("line").attr("x2", f.w).attr("y1", f.h).attr("y2", f.h).attr("stroke", C.axis);
      f.g.selectAll("text.x").data([[0, "On the day of sale"], [6, "After six months"], [12, "After twelve"]]).join("text").attr("class", "x").attr("x", (q) => x(q[0])).attr("y", f.h + 18).attr("text-anchor", "middle").text((q) => q[1]);
      KEYS.forEach((k) => {
        const p = [0, 6, 12].map((m) => [m, up.lines[k][m]]);
        f.g.append("path").attr("d", d3.line().x((q) => x(q[0])).y((q) => y(q[1]))(p)).attr("fill", "none").attr("stroke", COLORS[k]).attr("stroke-width", k === "d" ? 3 : 2);
        A.hover(f.g.selectAll(`circle.${k}`).data(p).join("circle").attr("class", k).attr("cx", (q) => x(q[0])).attr("cy", (q) => y(q[1])).attr("r", 5.5).attr("fill", COLORS[k]).attr("stroke", C.paper).attr("stroke-width", 1.5), (q) => `<b>${NAMES[k]}</b><br>${q[0] ? `With ${q[0]} months of reports` : "On the day of sale"}: missed by ${fmt.points(q[1], 2)}`);
      });
    });
    A.numbers("#t-updates", [{ name: "Forecast", text: true, value: (k) => NAMES[k] }, ...[0, 6, 12].map((m) => ({ name: m ? `With ${m} months of reports` : "On the day of sale", value: (k) => fmt.points(up.lines[k][m], 2) }))], KEYS);
  }).catch((e) => A.failed("#c-miss-24", e));
})();
