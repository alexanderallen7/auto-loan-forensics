/* How the loan models did. */
(function () {
  const A = window.ALF, { C, fmt } = A, ORDER = ["score", "rate", "scorecard", "boosted"], NAMES = { score: "Credit score alone", rate: "Interest rate alone", scorecard: "Scorecard", boosted: "Gradient boosting" };
  A.json("data/model.json").then((d) => {
    ["24", "36"].forEach((h) => {
      const found = Object.fromEntries(d.compare[h].models.map((m) => [m.model, m]));
      const rows = ORDER.map((k) => ({ name: NAMES[k], value: found[k].auc, low: found[k].auc_low, high: found[k].auc_high, color: k === "score" || k === "rate" ? "#7f8aa3" : C.blue }));
      A.responsive(`#c-auc${h}`, () => A.intervals(`#c-auc${h}`, rows, { left: 146, right: 46, domain: [0.5, d3.max(rows, (r) => r.high) + 0.01], format: d3.format(".0%"), show: (v) => fmt.pct(v, 0), title: "Picks the right one", label: `Ranking test at ${h} months` }));
    });

    const kinds = [["scorecard", "Scorecard", "#8a94a8"], ["boosted", "Gradient boosting", C.blue]], cal = d.compare["24"].calibration;
    A.legend("#l-calibration", [...kinds.map(([, name, color]) => ({ name, color, kind: "dot" })), { name: "Forecast equals outcome", color: C.ink2, kind: "dash" }]);
    A.responsive("#c-calibration", () => {
      const all = kinds.flatMap(([k]) => cal[k]), top = d3.max(all, (r) => Math.max(r.predicted, r.actual)) * 1.05;
      const f = A.frame("#c-calibration", { height: (w) => Math.min(430, Math.max(300, w * 0.55)), margin: { top: 30, right: 16, bottom: 46, left: 46 }, label: "Forecast chance of charge-off against the share that happened, ten groups of loans" });
      const x = d3.scaleLinear().domain([0, top]).nice().range([0, f.w]), y = d3.scaleLinear().domain(x.domain()).range([f.h, 0]);
      A.axisLeft(f, y, { format: d3.format(".0%"), title: "Share charged off within 24 months" }); A.axisBottom(f, x, { format: d3.format(".0%"), title: "Forecast chance" });
      f.g.append("line").attr("x1", 0).attr("y1", f.h).attr("x2", f.w).attr("y2", 0).attr("stroke", C.ink2).attr("stroke-width", 1.5).attr("stroke-dasharray", "6 4");
      kinds.forEach(([k, name, color]) => {
        const dots = f.g.selectAll(`circle.${k}`).data(cal[k]).join("circle").attr("class", k).attr("cx", (r) => x(r.predicted)).attr("cy", (r) => y(r.actual)).attr("r", 5.5).attr("fill", color).attr("stroke", C.paper).attr("stroke-width", 1.5);
        A.hover(dots, (r) => `<b>${name}, group ${r.group} of 10</b><br>${fmt.int(r.loans)} loans<br>Forecast ${fmt.pct(r.predicted)}, happened ${fmt.pct(r.actual)}`);
      });
    });
    A.numbers("#t-calibration", [{ name: "Group", value: (i) => i + 1 }, ...kinds.flatMap(([k, name]) => [{ name: `${name}: forecast`, value: (i) => fmt.pct(cal[k][i].predicted) }, { name: `${name}: happened`, value: (i) => fmt.pct(cal[k][i].actual) }])], d3.range(10));

    const bands = d.dollars.bands.filter((b) => b.band !== "all rates"), usd = (v) => `${v < 0 ? "-" : ""}$${fmt.int(Math.abs(v))}`;
    A.legend("#l-fifths", [{ name: "Safest fifth", color: C.blue, kind: "dot" }, { name: "Riskiest fifth", color: C.red, kind: "dot" }]);
    A.responsive("#c-fifths", () => {
      const step = 30, f = A.frame("#c-fifths", { height: bands.length * step + 66, margin: { top: 22, right: 26, bottom: 44, left: 100 }, label: "Net loss per $10,000 lent for the safest and riskiest fifth of loans in each rate band" });
      const x = d3.scaleLinear().domain([Math.min(0, d3.min(bands, (b) => b.fifths[0].loss)), d3.max(bands, (b) => b.fifths[4].loss)]).nice().range([0, f.w]);
      A.gridBottom(f, x, { format: usd, title: "Net loss per $10,000 lent", room: 72 });
      const g = f.g.selectAll("g.row").data(bands).join("g").attr("transform", (b, i) => `translate(0,${i * step + step / 2})`);
      g.append("line").attr("x1", (b) => x(b.fifths[0].loss)).attr("x2", (b) => x(b.fifths[4].loss)).attr("stroke", C.axis).attr("stroke-width", 2);
      [[0, C.blue], [4, C.red]].forEach(([i, color]) => g.append("circle").attr("cx", (b) => x(b.fifths[i].loss)).attr("r", 5.5).attr("fill", color).attr("stroke", C.paper).attr("stroke-width", 1.5));
      g.append("text").attr("class", "label").attr("x", -10).attr("dy", "0.35em").attr("text-anchor", "end").text((b) => b.band);
      g.append("rect").attr("x", -f.m.left).attr("y", -step / 2).attr("width", f.width).attr("height", step).attr("fill", "transparent");
      A.hover(g, (b) => `<b>Rates of ${b.band}</b><br>${fmt.int(b.loans)} loans<br>Safest fifth lost ${usd(b.fifths[0].loss)}, returned ${fmt.pct(b.fifths[0].return)} a year<br>Riskiest fifth lost ${usd(b.fifths[4].loss)}, returned ${fmt.pct(b.fifths[4].return)}`);
    });
    A.numbers("#t-fifths", [{ name: "Interest rate", text: true, value: (b) => b.band }, { name: "Loans", value: (b) => fmt.int(b.loans) }, { name: "Safest fifth lost", value: (b) => usd(b.fifths[0].loss) }, { name: "Riskiest fifth lost", value: (b) => usd(b.fifths[4].loss) },
      { name: "Safest fifth returned, a year", value: (b) => fmt.pct(b.fifths[0].return) }, { name: "Riskiest fifth returned, a year", value: (b) => fmt.pct(b.fifths[4].return) }], bands);

    const gap = d.rate_knows.fifths, parts = [["actual", "Charged off", C.red], ["expected", "Expected without knowing the rate", C.gray]];
    A.legend("#l-gap", parts.map(([, name, color]) => ({ name, color })));
    A.responsive("#c-gap", () => {
      const f = A.frame("#c-gap", { height: 300, margin: { top: 12, right: 8, bottom: 50, left: 44 }, label: "Charge-offs by how the rate compares with what the file shows" });
      const x = d3.scaleBand().domain(d3.range(5)).range([0, f.w]).padding(0.28), y = d3.scaleLinear().domain([0, d3.max(gap, (g) => Math.max(g.actual, g.expected)) * 1.05]).nice().range([f.h, 0]), w = Math.min(24, x.bandwidth() / 2 - 1);
      A.axisLeft(f, y, { format: d3.format(".0%") });
      const g = f.g.selectAll("g.c").data(gap).join("g").attr("transform", (q, i) => `translate(${x(i) + x.bandwidth() / 2},0)`);
      parts.forEach(([k, , color], i) => g.append("rect").attr("x", i ? 1 : -w - 1).attr("width", w).attr("y", (q) => y(q[k])).attr("height", (q) => f.h - y(q[k])).attr("fill", color));
      f.g.append("line").attr("x2", f.w).attr("y1", f.h).attr("y2", f.h).attr("stroke", C.axis);
      f.g.selectAll("text.x").data(["Lowest", "", "Middle", "", "Highest"]).join("text").attr("class", "x").attr("x", (t, i) => x(i) + x.bandwidth() / 2).attr("y", f.h + 17).attr("text-anchor", "middle").text((t) => t);
      f.g.append("text").attr("x", f.w).attr("y", f.h + 38).attr("text-anchor", "end").text("Rate, for what the file shows");
      g.append("rect").attr("x", -x.step() / 2).attr("width", x.step()).attr("height", f.h).attr("fill", "transparent");
      A.hover(g, (q) => `<b>Rate ${fmt.points(Math.abs(q.gap))} ${q.gap < 0 ? "below" : "above"} what the file explains</b><br>Charged off ${fmt.pct(q.actual)}<br>Expected ${fmt.pct(q.expected)}`);
    });
    const facts = d.explain.facts.slice(0, 10).map((q) => ({ name: q.label, value: q.share }));
    A.responsive("#c-facts", () => A.bars("#c-facts", facts, { left: 200, right: 46, format: d3.format(".0%"), show: (v) => fmt.pct(v, 0), title: "Share of the movement", label: "Facts that move the model's forecast most" }));
  }).catch((e) => A.failed("#c-auc24", e));
})();
