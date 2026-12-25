/* Charts of one deal, shared by the deal lookup and the case studies. */
(function () {
  const A = window.ALF, { C, fmt } = A;
  const LINES = [["a", "Lender's published assumption", C.gold, null], ["b", "That number, corrected by its record", "#8a94a8", "2 3"], ["c", "Lender's recent deals", C.ink2, "7 4"], ["d", "Loan model", C.blue, null]];
  const WENT = [["charged_off", "Charged off", C.red], ["late_60", "60 or more days late", "#ec9f3b"], ["late_30", "30 to 59 days late", "#f6d38f"], ["paying", "Paying", "#8fb0ea"], ["gone", "Paid off or bought back", "#d7dfec"]];
  const points = (ages, values) => ages.map((a, i) => [a, values[i]]).filter((p) => p[1] != null);
  const actual = (d) => [[0, 0], ...points(d.months.age, d.months.net)];
  const forecasts = (d) => (d.curves ? LINES.filter(([k]) => d.curves[k]).map(([key, name, color, dash]) => ({ key, name, color, dash, width: 2, points: d.curves[key].map((v, m) => [m, v]) })) : []);

  function legend(el, d) {
    const items = [{ name: d.ended ? "What happened" : "What has happened so far", color: C.red, kind: "line", width: 3.2 }, ...forecasts(d).map((s) => ({ name: s.name, color: s.color, kind: "line", dash: s.dash, width: 2 }))];
    if (d.ahead) items.push({ name: "My forecast from here", color: C.blue, kind: "line", dash: "7 4", width: 2 });
    A.legend(el, items);
  }
  /* The forecast of an open deal, from the month it was made on: middle, low and high at the months it was made for. */
  function ahead(d) {
    if (!d.ahead) return null;
    const a = d.ahead, last = a.age, far = Math.max(12, 60 - last), stops = [0, 3, 6, 12, 18, 24, 36].filter((m) => m === 0 || (m <= far && a[`at_${m}`] != null)), scale = (m, side) => {
      const at = m === 0 ? a.net : a[`at_${m}`], edge = m <= 12 ? 12 : m <= 24 ? 24 : 60, whole = a[`at_${edge}`] - a.net;
      return whole > 0 ? a.net + (at - a.net) * ((a[`${side}_${edge}`] - a.net) / whole) : at;
    };
    let top = 0;                                                                  // the top never falls further out
    return stops.map((m) => [last + m, m === 0 ? a.net : a[`at_${m}`], scale(m, "low"), (top = Math.max(top, scale(m, "high")))]);
  }
  function lossChart(el, d, opts = {}) {
    const real = actual(d), next = ahead(d), series = [...forecasts(d), { key: "actual", name: "What happened", color: C.red, width: 3.2, points: opts.upto ? real.filter((p) => p[0] <= opts.upto) : real }];
    if (next) series.push({ key: "ahead", name: "My forecast", color: C.blue, width: 2, dash: "7 4", points: next.map((p) => [p[0], p[1]]) });
    const months = Math.max(real[real.length - 1][0], next ? next[next.length - 1][0] : 0, d.curves ? 48 : 0);
    series.forEach((s) => { s.points = s.points.filter((p) => p[0] <= months); });
    const at = new Map(real), report = new Map(d.months.age.map((a, i) => [a, i]));
    return A.losses(el, series, { label: `Net loss by month for ${d.name}`, months, height: opts.height, band: next ? next.map((p) => [p[0], p[2], p[3]]) : null, tip: (m) => {
      const i = report.get(m), rows = forecasts(d).filter((s) => s.points[m]).map((s) => `${s.name}: ${fmt.pct(s.points[m][1], 2)}`), f = next && next.find((p) => p[0] === m);
      if (opts.upto && m > opts.upto) return `<b>Month ${m}</b><br>${rows.join("<br>")}`;
      return `<b>Month ${m}${i != null ? `, ${fmt.month(d.months.month[i])}` : ""}</b>${at.has(m) ? `<br>Lost so far: ${fmt.pct(at.get(m), 2)}` : ""}${f && m > next[0][0] ? `<br>My forecast: ${fmt.pct(f[1], 2)} (${fmt.pct(f[2], 2)} to ${fmt.pct(f[3], 2)})` : ""}${rows.length ? `<br>${rows.join("<br>")}` : ""}`;
    } });
  }
  function wentChart(el, d) {
    const ages = [0, ...d.months.age], rows = ages.map((age, i) => ({ age, ...Object.fromEntries(WENT.map(([k]) => [k, d.hundred[k][i]])) })).filter((r) => r.paying != null);
    const f = A.frame(el, { height: 290, margin: { top: 12, right: 12, bottom: 46, left: 46 }, label: `Share of loans paying, late, charged off and paid off, by month, for ${d.name}` });
    const end = d3.max(rows, (r) => r.age), x = d3.scaleLinear().domain([0, end]).range([0, f.w]), y = d3.scaleLinear().domain([0, 1]).range([f.h, 0]);
    A.axisLeft(f, y, { format: d3.format(".0%"), values: [0, 0.25, 0.5, 0.75, 1] });
    A.axisBottom(f, x, { title: "Months since cutoff", values: A.monthTicks(end), format: d3.format("d") });
    const stack = d3.stack().keys(WENT.map(([k]) => k))(rows), area = d3.area().x((p) => x(p.data.age)).y0((p) => y(p[0])).y1((p) => y(p[1]));
    f.g.selectAll("path.layer").data(stack).join("path").attr("class", "layer").attr("d", area).attr("fill", (s) => WENT.find(([k]) => k === s.key)[2]).attr("stroke", C.paper).attr("stroke-width", 1.5);
    const rule = f.g.append("line").attr("y1", 0).attr("y2", f.h).attr("stroke", C.ink).style("display", "none");
    f.g.append("rect").attr("width", f.w).attr("height", f.h).attr("fill", "transparent").on("pointermove", (event) => {
      const r = rows[d3.bisector((q) => q.age).center(rows, x.invert(d3.pointer(event)[0]))];
      rule.style("display", null).attr("x1", x(r.age)).attr("x2", x(r.age));
      A.showTip(event, `<b>Month ${r.age}</b><br>${WENT.map(([k, name]) => `${name}: ${fmt.pct(r[k])}`).join("<br>")}`);
    }).on("pointerleave", () => { rule.style("display", "none"); A.hideTip(); });
  }
  function lateChart(el, d) {
    const pts = points(d.months.age, d.months.late_60);
    A.losses(el, [{ name: "Late", color: "#c97b12", width: 2.5, points: pts }], { height: 290, yTitle: "", margin: { top: 12, right: 12, bottom: 46, left: 46 }, label: `Balance 60 or more days late by month for ${d.name}`, tip: (m) => { const p = pts.find((q) => q[0] === m); return p && `<b>Month ${m}</b><br>${fmt.pct(p[1])} of the balance was 60 or more days late`; } });
  }
  const COLUMNS = (d) => [{ name: "Month", value: (i) => d.months.age[i] }, { name: "Ends", text: true, value: (i) => fmt.month(d.months.month[i]) }, { name: "Net loss so far", value: (i) => fmt.pct(d.months.net[i], 2) },
    ...(d.curves && d.curves.a ? [{ name: "Published", value: (i) => (d.curves.a[d.months.age[i]] == null ? "" : fmt.pct(d.curves.a[d.months.age[i]], 2)) }] : []), { name: "Charged off", value: (i) => (d.months.charged_off[i] == null ? "" : `$${fmt.int(d.months.charged_off[i])}`) },
    { name: "Recovered", value: (i) => (d.months.recovered[i] == null ? "" : `$${fmt.int(d.months.recovered[i])}`) }, { name: "Pool left", value: (i) => fmt.pct(d.months.left[i]) }, { name: "Report", text: true, value: (i) => `<a href="${A.EDGAR(d.cik, d.months.accession[i])}">filed ${d.months.filed[i]}</a>` }];
  const monthly = (el, d) => A.numbers(el, COLUMNS(d), d3.range(d.months.age.length));

  window.ALF_DEAL = { LINES, WENT, actual, forecasts, legend, lossChart, wentChart, lateChart, monthly };
})();
