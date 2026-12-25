/* Forecasts for the deals still running. */
(function () {
  const A = window.ALF, { C, fmt, $ } = A;
  A.json("data/open.json").then(({ rows }) => {
    const lender = $("#o-lender"), group = $("#o-group"), nameOf = (r) => r.name.split(" ").slice(0, -1).join(" ");
    const lenders = d3.sort(Array.from(d3.group(rows, (r) => r.lender), ([slug, r]) => [slug, nameOf(r[0]), r.length]), (d) => d[1]);
    lender.innerHTML = `<option value="all">All lenders</option>${lenders.map(([slug, name, n]) => `<option value="${slug}">${name}, ${n} open</option>`).join("")}`;
    const link = new URLSearchParams(location.search), asked = link.get("lender"), wanted = link.get("group");
    lender.value = asked === "all" || lenders.some(([slug]) => slug === asked) ? asked : "santander-drive";
    if (lender.selectedIndex < 0) lender.value = lenders[0][0];
    if (Array.from(group.options).some((o) => o.value === wanted)) group.value = wanted;
    A.legend("#l-open", [{ name: "Lost so far", color: C.red, kind: "dot" }, { name: "My forecast for the end, with its range", color: C.blue, kind: "dot" }, { name: "The lender's published loss, for the loans' whole life", color: C.gold, kind: "dot" }]);

    function draw() {
      const some = rows.filter((r) => (lender.value === "all" || r.lender === lender.value) && (group.value === "all" || r.group === group.value)).sort((a, b) => d3.ascending(a.sold, b.sold)), shown = lender.value === "all" ? d3.sort(some, (r) => -r.end).slice(0, 40) : some;
      $("#o-title").textContent = lender.value === "all" && some.length > shown.length ? "Lost so far, and the forecast for the end, for the 40 open deals expected to lose most" : "Lost so far, and the forecast for the end of the deal";
      if (!some.length) { $("#c-open").innerHTML = '<p class="note">No open deals match. Pick another lender or group.</p>'; $("#t-open").innerHTML = ""; return; }
      A.responsive("#c-open", () => {
        const step = 24, all = lender.value === "all", f = A.frame("#c-open", { height: shown.length * step + 66, margin: { top: 24, right: 18, bottom: 42, left: all ? 168 : 82 }, label: "Loss so far and forecast loss at the end for each open deal" });
        const x = d3.scaleLinear().domain([0, d3.max(shown, (r) => Math.max(r.high, r.published || 0, r.net)) * 1.03]).nice().range([0, f.w]);
        A.gridBottom(f, x, { format: (v) => `${A.round(v * 100, 2)}%`, title: "Share of the money lent" });
        const g = f.g.selectAll("g.row").data(shown).join("g").attr("transform", (r, i) => `translate(0,${i * step + step / 2})`).style("cursor", "pointer").on("click", (event, r) => { location.href = `deals.html?deal=${r.deal}`; });
        g.append("line").attr("x1", (r) => x(r.low)).attr("x2", (r) => x(r.high)).attr("stroke", C.blue).attr("stroke-width", 2).attr("opacity", 0.55);
        g.filter((r) => r.published != null).append("circle").attr("cx", (r) => x(r.published)).attr("r", 5).attr("fill", C.gold).attr("stroke", C.paper).attr("stroke-width", 1.5);
        g.append("circle").attr("cx", (r) => x(r.net)).attr("r", 5).attr("fill", C.red).attr("stroke", C.paper).attr("stroke-width", 1.5);
        g.append("circle").attr("cx", (r) => x(r.end)).attr("r", 5.5).attr("fill", C.blue).attr("stroke", C.paper).attr("stroke-width", 1.5);
        g.append("text").attr("class", "label").attr("x", -10).attr("dy", "0.35em").attr("text-anchor", "end").text((r) => (all ? r.name : r.name.split(" ").pop()));
        g.append("rect").attr("x", -f.m.left).attr("y", -step / 2).attr("width", f.width).attr("height", step).attr("fill", "transparent");
        A.hover(g, (r) => `<b>${r.name}</b>, month ${r.age}<br>Lost so far: ${fmt.pct(r.net, 2)}, with ${fmt.pct(r.left, 0)} of the pool left<br>In 12 months: ${fmt.pct(r.in_12, 2)}<br>At the end: ${fmt.pct(r.end, 2)} (${fmt.pct(r.low, 2)} to ${fmt.pct(r.high, 2)})${r.published != null ? `<br>Published, whole life: ${fmt.pct(r.published, 2)}` : ""}`);
      });
      A.numbers("#t-open", [{ name: "Deal", text: true, value: (r) => `<a href="deals.html?deal=${r.deal}">${r.name}</a>` }, { name: "Months since cutoff", value: (r) => r.age }, { name: "Pool left", value: (r) => fmt.pct(r.left, 0) }, { name: "Lost so far", value: (r) => fmt.pct(r.net, 2) },
        { name: "In 12 months", value: (r) => fmt.pct(r.in_12, 2) }, { name: "At the end", value: (r) => fmt.pct(r.end, 2) }, { name: "Range", value: (r) => `${fmt.pct(r.low, 2)} to ${fmt.pct(r.high, 2)}` }, { name: "Published, whole life", value: (r) => (r.published == null ? "" : fmt.pct(r.published, 2)) }, { name: "Forecast made", text: true, value: (r) => fmt.date(r.made) }], some);
      history.replaceState(null, "", `${location.pathname}?${new URLSearchParams({ lender: lender.value, ...(group.value === "all" ? {} : { group: group.value }) })}`);
    }
    [lender, group].forEach((el) => el.addEventListener("change", draw));
    draw();
  }).catch((e) => A.failed("#c-open", e));
})();
