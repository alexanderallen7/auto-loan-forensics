/* One lender: every deal's losses by month, the published assumptions beside them, and what its rates brought in. */
(function () {
  const A = window.ALF, { C, fmt, $ } = A, slug = document.querySelector("[data-lender]").dataset.lender;
  A.json(`data/lenders/${slug}.json`).then((d) => {
    const lines = d.lines.filter((l) => l.age.length > 1), years = d3.extent(lines, (l) => l.year), shade = d3.scaleLinear().domain(years[0] === years[1] ? [years[0] - 1, years[1]] : years).range(["#a9bfe8", "#17418f"]).interpolate(d3.interpolateLab);
    const top = d3.max(lines, (l) => d3.max(l.net));
    A.responsive("#c-lines", () => {
      const got = A.losses("#c-lines", lines.map((l) => ({ name: null, color: shade(l.year), width: 1.8, points: [[0, 0], ...l.age.map((a, i) => [a, l.net[i]])] })), { label: `Net loss by month for ${lines.length} deal${lines.length === 1 ? "" : "s"}`, top: top * 1.06, right: 60 });
      const { f, x, y, line } = got, points = (l) => [[0, 0], ...l.age.map((a, i) => [a, l.net[i]])];
      const bold = f.g.append("path").attr("fill", "none").attr("stroke", C.red).attr("stroke-width", 3).style("display", "none").attr("pointer-events", "none"), name = f.g.append("text").attr("class", "strong halo").style("display", "none").attr("pointer-events", "none");
      f.g.selectAll("path.hit").data(lines).join("path").attr("class", "hit").attr("d", (l) => line(points(l))).attr("fill", "none").attr("stroke", "transparent").attr("stroke-width", 11).style("cursor", "pointer")
        .on("pointermove", (event, l) => {
          const i = d3.bisector((a) => a).center(l.age, x.invert(d3.pointer(event)[0])), end = points(l).pop();
          bold.style("display", null).attr("d", line(points(l)));
          name.style("display", null).attr("x", Math.min(x(end[0]) + 6, f.w - 40)).attr("y", y(end[1]) - 6).text(l.name.split(" ").pop());
          A.showTip(event, `<b>${l.name}</b>, sold ${l.year}<br>Month ${l.age[i]}: ${fmt.pct(l.net[i], 2)} lost${l.published != null ? `<br>Published assumption for life: ${fmt.pct(l.published, 2)}` : ""}`);
        }).on("pointerleave", () => { bold.style("display", "none"); name.style("display", "none"); A.hideTip(); }).on("click", (event, l) => { location.href = `deals.html?deal=${l.deal}`; });
    });

    const rows = A.table({ columns: d.columns, rows: d.rows }).filter((r) => r.published_life != null && r.net_loss_share != null);
    if ($("#c-published") && rows.length) {
      A.legend("#l-published", [{ name: "Published before the sale", color: C.gold, kind: "dot" }, { name: "Lost so far, deal ended", color: C.red, kind: "dot", on: rows.some((r) => r.ended) }, { name: "Lost so far, still running", color: "#eda293", kind: "dot", on: rows.some((r) => !r.ended) }].filter((k) => k.on !== false));
      A.responsive("#c-published", () => {
        const step = 26, f = A.frame("#c-published", { height: rows.length * step + 66, margin: { top: 24, right: 18, bottom: 42, left: 100 }, label: "Published loss assumption and net loss so far for each deal" });
        const x = d3.scaleLinear().domain([0, d3.max(rows, (r) => Math.max(r.published_life, r.net_loss_share)) * 1.04]).nice().range([0, f.w]);
        A.gridBottom(f, x, { format: (v) => `${A.round(v * 100, 2)}%`, title: "Share of the money lent" });
        const g = f.g.selectAll("g.row").data(rows).join("g").attr("transform", (r, i) => `translate(0,${i * step + step / 2})`).style("cursor", "pointer").on("click", (event, r) => { location.href = `deals.html?deal=${r.deal}`; });
        g.append("line").attr("x1", (r) => x(r.net_loss_share)).attr("x2", (r) => x(r.published_life)).attr("stroke", C.axis).attr("stroke-width", 2);
        g.append("circle").attr("cx", (r) => x(r.published_life)).attr("r", 5.5).attr("fill", C.gold).attr("stroke", C.paper).attr("stroke-width", 1.5);
        g.append("circle").attr("cx", (r) => x(r.net_loss_share)).attr("r", 5.5).attr("fill", (r) => (r.ended ? C.red : "#eda293")).attr("stroke", C.paper).attr("stroke-width", 1.5);
        g.append("text").attr("class", "label").attr("x", -10).attr("dy", "0.35em").attr("text-anchor", "end").text((r) => r.name.split(" ").pop());
        g.append("rect").attr("x", -f.m.left).attr("y", -step / 2).attr("width", f.width).attr("height", step).attr("fill", "transparent");
        A.hover(g, (r) => `<b>${r.name}</b><br>Published: ${fmt.pct(r.published_life, 2)}<br>Lost ${r.ended ? "in all" : `by month ${r.age}`}: ${fmt.pct(r.net_loss_share, 2)}`);
      });
    }
    if (d.rates && $("#c-rates")) {
      A.responsive("#c-rates", () => A.wedge("#c-rates", d.rates, d.bands, { label: "Interest charged and return after losses, by interest rate" }));
      A.numbers("#t-rates", A.WEDGE_COLUMNS, d.bands.map((band, i) => ({ band, loans: d.rates.loans[i], charged: d.rates.charged[i], kept: d.rates.return[i], loss: d.rates.loss[i] })).filter((r) => r.kept != null));
    }
  }).catch((e) => A.failed("#c-lines", e));
})();
