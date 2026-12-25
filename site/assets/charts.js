/* Shared chart helpers. Every chart is drawn with d3 from added-up JSON, has a tooltip, and can show its numbers as a table. */
(function () {
  const C = {
    ink: "#16233f", ink2: "#4f5b74", grid: "#e4e8ef", axis: "#a3aec1", paper: "#ffffff", slip: "#fff1a8", wash: "#f2f5f9",
    blue: "#1f5fd1", red: "#d2391f", gold: "#e39a00", gray: "#a9b3c4",
    below: ["#f6d0c8", "#eda293", "#e0705b", "#c23a21"], mid: "#eceff4", above: ["#cddcf6", "#9dbbee", "#6690dd", "#1f5fd1"],
  };
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const FULL = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  const round = (v, d) => { const k = 10 ** d, x = Math.abs(v) * k; return (v < 0 ? -1 : 1) * Math.floor(x + 0.5 + 1e-7) / k + 0; };      // halves away from zero, as in RESULTS.md
  const fmt = {
    int: (v) => d3.format(",.0f")(v),
    pct: (v, d = 1) => (v == null ? "" : `${round(v * 100, d).toFixed(d)}%`),
    points: (v, d = 1) => (v == null ? "" : `${round(v * 100, d).toFixed(d)} points`),
    big: (v) => {
      if (v == null) return "";
      const a = Math.abs(v), s = v < 0 ? "-$" : "$";
      for (const [size, name] of [[1e12, "trillion"], [1e9, "billion"], [1e6, "million"]]) if (a >= size * 0.9995) return `${s}${round(a / size, 1).toFixed(1)} ${name}`;
      return s + d3.format(",.0f")(a);
    },
    month: (p) => `${MONTHS[((p % 12) + 12) % 12]} ${Math.floor(p / 12)}`,          // a month is stored as year x 12 + month
    monthLong: (p) => `${FULL[((p % 12) + 12) % 12]} ${Math.floor(p / 12)}`,
    date: (s) => { const [y, m, d] = s.split("-").map(Number); return `${FULL[m - 1]} ${d}, ${y}`; },
  };

  // ------------------------------------------------------------------ one tooltip for every chart
  let tipEl;
  function showTip(event, html) {
    tipEl = tipEl || document.getElementById("tip");
    tipEl.innerHTML = html;
    tipEl.classList.add("on");
    const p = event.touches ? event.touches[0] : event, w = tipEl.offsetWidth, h = tipEl.offsetHeight;
    let x = p.clientX + 14, y = p.clientY - h - 12;
    if (x + w > window.innerWidth - 6) x = p.clientX - w - 14;
    tipEl.style.left = `${Math.max(6, x)}px`;
    tipEl.style.top = `${y < 6 ? p.clientY + 16 : y}px`;
  }
  function hideTip() { if (tipEl) tipEl.classList.remove("on"); }
  function hover(sel, html) {
    sel.on("pointermove", (event, d) => showTip(event, html(d))).on("pointerleave", hideTip)
      .on("touchstart", (event, d) => showTip(event, html(d)), { passive: true });
  }

  // ------------------------------------------------------------------ frames, drawn again when the width changes
  const $ = (el) => (typeof el === "string" ? document.querySelector(el) : el);
  function frame(el, opts) {
    const node = $(el), m = Object.assign({ top: 12, right: 14, bottom: 34, left: 46 }, opts.margin || {});
    const width = Math.max(opts.minWidth || 260, Math.floor(node.clientWidth || 600)), height = typeof opts.height === "function" ? opts.height(width) : opts.height;
    d3.select(node).selectAll("svg").remove();
    const svg = d3.select(node).append("svg").attr("viewBox", `0 0 ${width} ${height}`).attr("width", width).attr("height", height);
    if (opts.label) svg.attr("role", "img").attr("aria-label", opts.label);
    if (width > node.clientWidth && node.clientWidth) svg.style("width", `${width}px`);        // wider than the screen: scroll, never shrink the text
    return { svg, g: svg.append("g").attr("transform", `translate(${m.left},${m.top})`), w: width - m.left - m.right, h: height - m.top - m.bottom, m, width, height, node };
  }
  const drawn = new Map();
  function responsive(el, draw) { drawn.set($(el), draw); draw(); }
  let timer, lastWidth = window.innerWidth;
  const redraw = (wait) => { clearTimeout(timer); timer = setTimeout(() => drawn.forEach((d) => d()), wait); };
  window.addEventListener("resize", () => { if (window.innerWidth !== lastWidth) { lastWidth = window.innerWidth; redraw(140); } });
  document.addEventListener("toggle", (event) => { if (event.target.open && event.target.matches(".more")) redraw(0); }, true);

  function axisBottom(f, scale, opts = {}) {
    const a = f.g.append("g").attr("class", "axis").attr("transform", `translate(0,${f.h})`)
      .call(d3.axisBottom(scale).ticks(opts.ticks || Math.max(3, Math.min(8, Math.floor(f.w / 70)))).tickSize(4).tickPadding(4).tickFormat(opts.format || null).tickValues(opts.values || null));
    a.select(".domain").attr("stroke", C.axis);
    if (opts.title) {
      const title = f.g.append("text").attr("x", f.w).attr("y", f.h + 33).attr("text-anchor", "end").text(opts.title);
      const over = title.node().getComputedTextLength() - f.w - f.m.left;                    // a long title on a narrow screen uses the right margin too
      if (over > 0) title.attr("x", f.w + Math.min(f.m.right, over));
    }
  }
  /* Up-and-down gridlines with an axis below that uses the same ticks. */
  function gridBottom(f, x, opts = {}) {
    const ticks = Math.max(3, Math.min(opts.most || 7, Math.floor(f.w / (opts.room || 58))));
    f.g.append("g").attr("class", "grid").selectAll("line").data(x.ticks(ticks)).join("line").attr("x1", x).attr("x2", x).attr("y1", 0).attr("y2", f.h);
    if (x.domain()[0] < 0) f.g.append("line").attr("x1", x(0)).attr("x2", x(0)).attr("y1", 0).attr("y2", f.h).attr("stroke", C.ink2);
    axisBottom(f, x, { format: opts.format, title: opts.title, ticks });
  }
  function axisLeft(f, scale, opts = {}) {
    const ticks = opts.values || scale.ticks(opts.ticks || 5);
    f.g.append("g").attr("class", "grid").selectAll("line").data(ticks).join("line").attr("x1", 0).attr("x2", f.w).attr("y1", (d) => scale(d)).attr("y2", (d) => scale(d));
    f.g.append("g").attr("class", "axis").call(d3.axisLeft(scale).tickValues(ticks).tickSize(0).tickPadding(7).tickFormat(opts.format || null)).select(".domain").remove();
    if (opts.title) f.g.append("text").attr("x", -f.m.left).attr("y", -f.m.top + 11).text(opts.title);
  }
  function zero(f, y) { if (y.domain()[0] < 0) f.g.append("line").attr("x1", 0).attr("x2", f.w).attr("y1", y(0)).attr("y2", y(0)).attr("stroke", C.ink2); }
  function reference(f, y, words, side = "end", up = true) {
    f.g.append("line").attr("x1", 0).attr("x2", f.w).attr("y1", y).attr("y2", y).attr("stroke", C.ink2).attr("stroke-width", 1.5).attr("stroke-dasharray", "6 4");
    f.g.append("text").attr("x", side === "end" ? f.w : side === "middle" ? f.w / 2 : 4).attr("y", up ? y - 6 : y + 15).attr("text-anchor", side).attr("class", "label halo").text(words);
  }
  function legend(el, items) {
    const line = (i) => `<svg class="stroke" width="26" height="8" aria-hidden="true"><line x1="0" x2="26" y1="4" y2="4" stroke="${i.color}" stroke-width="${i.width || 2.5}"${i.dash || i.kind === "dash" ? ` stroke-dasharray="${i.dash || "6 4"}"` : ""}/></svg>`;
    $(el).innerHTML = items.map((i) => `<li>${i.kind === "line" || i.kind === "dash" ? line(i) : `<span class="swatch ${i.kind || ""}" style="background:${i.color}"></span>`}${i.name}</li>`).join("");
  }

  // ------------------------------------------------------------------ the numbers behind a chart
  function numbers(el, columns, rows) {
    const node = $(el);
    if (!node) return;
    const cell = (tag, c, v) => `<${tag}${c.text ? "" : ' class="num"'}>${v == null || v === "" ? "" : v}</${tag}>`;
    node.innerHTML = `<summary>Show the numbers</summary><div class="table-wrap"><table><thead><tr>${columns.map((c) => cell("th", c, c.name)).join("")}</tr></thead><tbody>${
      rows.map((r) => `<tr>${columns.map((c) => cell("td", c, c.value(r))).join("")}</tr>`).join("")}</tbody></table></div>`;
  }

  // ------------------------------------------------------------------ what was charged, what was kept
  /* `cell` holds one value per rate band for loans, charged, return and treasury, and one more for all rates together. */
  function wedge(el, cell, bands, opts = {}) {
    const pts = bands.map((band, i) => ({ band, loans: cell.loans[i], charged: cell.charged[i], kept: cell.return[i], loss: cell.loss[i] })).filter((d) => d.kept != null);
    const node = $(el);
    if (pts.length < 2) { node.innerHTML = '<p class="note">Too few loans at different rates to draw this one.</p>'; return; }
    node.innerHTML = "";
    const narrow = node.clientWidth < 480;
    const safe = cell.treasury[cell.treasury.length - 1];
    const f = frame(node, { height: (w) => (opts.height || Math.max(270, Math.min(400, w * 0.5))), margin: { top: 30, right: 16, bottom: 46, left: 46 }, label: opts.label });
    // A narrow chart has no room for names beside its lines, so they go above it. Added after frame(), which clears the box.
    if (narrow) {
      const key = document.createElement("ul");
      key.className = "legend", node.prepend(key);
      legend(key, [{ name: "What the loans charged", color: C.red, kind: "line" }, { name: "What was kept", color: C.blue, kind: "line" }, { name: "Lost to unpaid loans", color: "#f9e3e0" }]);
    }
    const x = d3.scaleLinear().domain([Math.min(pts[0].charged, 0.04), Math.max(0.12, pts[pts.length - 1].charged)]).range([0, f.w]);
    const low = Math.min(0, d3.min(pts, (d) => d.kept)), y = d3.scaleLinear().domain([low, Math.max(0.1, x.domain()[1])]).nice().range([f.h, 0]);
    axisLeft(f, y, { format: d3.format(".0%"), title: "Percent a year", ticks: 6 });
    zero(f, y);
    axisBottom(f, x, { format: d3.format(".0%"), title: "Interest rate charged" });
    const band = d3.area().x((d) => x(d.charged)).y0((d) => y(d.kept)).y1((d) => y(d.charged)), line = (k) => d3.line().x((d) => x(d.charged)).y((d) => y(d[k]));
    f.g.append("path").attr("d", band(pts)).attr("fill", C.red).attr("opacity", 0.13);
    // The Treasury label goes on the first spot that nothing else runs through: at either end, or in the middle on a narrow screen.
    const keptAt = (px) => { const at = pts.findIndex((d) => x(d.charged) >= px), i = at < 0 ? pts.length - 1 : Math.max(1, at), [p, q] = [pts[i - 1], pts[i]]; return y(p.kept) + (y(q.kept) - y(p.kept)) * Math.max(0, Math.min(1, (px - x(p.charged)) / Math.max(1, x(q.charged) - x(p.charged)))); };
    const across = (from, to) => d3.range(from, to + 1, 6).map(keptAt), span = { start: [0, 140], end: [f.w - 140, f.w], middle: [f.w / 2 - 70, f.w / 2 + 70] };
    const clear = ([side, up]) => across(...span[side]).every((line) => { const gap = (y(safe) - line) * (up ? 1 : -1); return gap < -3 || gap > 26; }) && (up || (f.h - y(safe) > 20 && Math.abs(y(0) - y(safe) - 10) > 12));
    const [side, up] = [["end", true], ["start", true], ["end", false], ["start", false], ["middle", true], ["middle", false]].find(clear) || ["start", true];
    reference(f, y(safe), `2-year Treasury, ${fmt.pct(safe)}`, side, up);
    f.g.append("path").attr("d", line("charged")(pts)).attr("fill", "none").attr("stroke", C.red).attr("stroke-width", 2);
    f.g.append("path").attr("d", line("kept")(pts)).attr("fill", "none").attr("stroke", C.blue).attr("stroke-width", 2.5).attr("stroke-linejoin", "round");
    f.g.selectAll("circle").data(pts).join("circle").attr("cx", (d) => x(d.charged)).attr("cy", (d) => y(d.kept)).attr("r", 4.5).attr("fill", C.blue).attr("stroke", C.paper).attr("stroke-width", 2);
    if (!narrow) names();

    // "What was kept" goes under its line, or over it in the red gap, wherever the Treasury line and its label are not in the way.
    function names() {
      const a = pts[Math.floor(pts.length * 0.3)], spot = (share) => pts[Math.min(pts.length - 1, Math.floor(pts.length * share))], base = (d, drop) => y(d.kept) + drop;
      const free = ([d, drop]) => {
        const under = drop > 0, middle = x(d.charged), top = base(d, drop) - 14, bottom = base(d, drop) + 4, [near, far] = span[side], [from, to] = up ? [y(safe) - 20, y(safe)] : [y(safe), y(safe) + 20], line = across(Math.max(0, middle - 48), Math.min(f.w, middle + 48));
        return middle > 46 && middle < f.w - 46 && !(middle + 46 > near && middle - 46 < far && bottom > from && top < to) && !(top < y(safe) && bottom > y(safe)) && bottom < f.h - 2 && line.every((v) => (under ? v < top - 1 : v > bottom + 1)) && (under || y(d.kept) - y(d.charged) > 36);
      };
      const [b, drop] = [22, 32, 42, -12, 54].flatMap((v) => [0.72, 0.6, 0.5, 0.4, 0.3, 0.8].map((share) => [spot(share), v])).find(free) || [spot(0.72), 22];
      const top = f.g.append("text").attr("class", "strong halo").attr("x", x(a.charged) - 8).attr("y", y(a.charged) - 8).attr("text-anchor", "end").text("What the loans charged"), wide = top.node().getComputedTextLength();
      if (x(a.charged) - 8 - wide < 4) { const at = pts.find((d) => x(d.charged) - 8 - wide >= 4) || pts[pts.length - 1]; top.attr("x", Math.max(wide + 4, x(at.charged) - 8)).attr("y", y(at.charged) - 8); }
      f.g.append("text").attr("class", "strong halo").attr("x", x(b.charged)).attr("y", base(b, drop)).attr("text-anchor", "middle").text("What was kept");
      if (y(b.kept) - y(b.charged) > 60) f.g.append("text").attr("class", "strong").attr("x", x(b.charged)).attr("y", (y(b.kept) + y(b.charged)) / 2 + 4).attr("text-anchor", "middle").style("fill", "#8f2413").text("Lost to unpaid loans");
    }

    const mids = pts.map((d) => x(d.charged)), cuts = [0, ...mids.slice(1).map((m, i) => (m + mids[i]) / 2), f.w];
    const hit = f.g.selectAll("rect.hit").data(pts).join("rect").attr("class", "hit").attr("x", (d, i) => cuts[i]).attr("width", (d, i) => Math.max(1, cuts[i + 1] - cuts[i])).attr("height", f.h).attr("fill", "transparent");
    hover(hit, (d) => `<b>Rates of ${d.band}</b><br>${fmt.int(d.loans)} loans<br>Charged ${fmt.pct(d.charged)} a year<br>Kept ${fmt.pct(d.kept)} after losses<br>Net loss ${fmt.pct(d.loss)} of the money lent`);
    return pts;
  }
  const WEDGE_COLUMNS = [{ name: "Interest rate", text: true, value: (d) => d.band }, { name: "Loans", value: (d) => fmt.int(d.loans) }, { name: "Charged, a year", value: (d) => fmt.pct(d.charged) },
    { name: "Kept after losses, a year", value: (d) => fmt.pct(d.kept) }, { name: "Net loss, share of money lent", value: (d) => fmt.pct(d.loss) }];

  /* The four boxes, filled in from one picker cell. */
  function boxes(el, cell) {
    const last = (k) => cell[k][cell[k].length - 1], put = (name, text) => { const spot = $(el).querySelector(`[data-box="${name}"]`); if (spot) spot.textContent = text; };
    put("charged", fmt.pct(last("charged"))), put("cost", fmt.points(last("charged") - last("return"))), put("kept", fmt.pct(last("return"))), put("treasury", fmt.pct(last("treasury")));
    const tenths = (v) => round(v * 100, 1), note = $(`${el}-round`);
    if (note) note.hidden = Math.abs(tenths(last("charged")) - tenths(last("charged") - last("return")) - tenths(last("return"))) < 0.05;
  }

  /* Every year on a long axis, every half year on a middling one, every month on a short one. */
  const monthTicks = (last) => d3.range(0, last + 1, last > 40 ? 12 : last > 9 ? 6 : 1);

  // ------------------------------------------------------------------ losses by month, with any forecasts
  /* series: [{name, color, width, dash, points: [[age, share]]}]. The first one drives the tooltip. */
  function losses(el, series, opts = {}) {
    const f = frame(el, { height: opts.height || ((w) => Math.max(280, Math.min(400, w * 0.48))), margin: Object.assign({ top: 30, right: opts.right || 16, bottom: 46, left: 46 }, opts.margin || {}), label: opts.label });
    const all = series.flatMap((s) => s.points), x = d3.scaleLinear().domain([0, opts.months || d3.max(all, (p) => p[0])]).range([0, f.w]);
    const highest = Math.max(d3.max(all, (p) => p[1]), d3.max(opts.band || [], (p) => p[2]) || 0), y = d3.scaleLinear().domain([Math.min(0, d3.min(all, (p) => p[1])), opts.top || Math.max(0.002, highest * 1.06)]).nice().range([f.h, 0]);
    axisLeft(f, y, { format: (v) => `${round(v * 100, 2)}%`, title: opts.yTitle ?? "Net loss, share of the money lent" });
    axisBottom(f, x, { title: "Months since the deal's cutoff date", values: monthTicks(x.domain()[1]), format: d3.format("d") });
    if (opts.band) f.g.append("path").attr("d", d3.area().x((p) => x(p[0])).y0((p) => y(p[1])).y1((p) => y(p[2]))(opts.band)).attr("fill", C.blue).attr("opacity", 0.13);
    const line = d3.line().x((p) => x(p[0])).y((p) => y(p[1]));
    series.forEach((s) => {
      f.g.append("path").attr("class", s.key ? `s-${s.key}` : null).attr("d", line(s.points)).attr("fill", "none").attr("stroke", s.color).attr("stroke-width", s.width || 2).attr("stroke-dasharray", s.dash || null).attr("stroke-linejoin", "round").attr("opacity", s.opacity || 1);
    });
    if (opts.ends) endLabels(f, series.filter((s) => s.name && s.points.length), x, y);
    if (opts.tip) {
      const rule = f.g.append("line").attr("y1", 0).attr("y2", f.h).attr("stroke", C.ink).style("display", "none");
      f.g.append("rect").attr("width", f.w).attr("height", f.h).attr("fill", "transparent").on("pointermove", (event) => {
        const month = Math.round(Math.max(0, Math.min(x.domain()[1], x.invert(d3.pointer(event)[0])))), html = opts.tip(month);
        if (!html) return;
        rule.style("display", null).attr("x1", x(month)).attr("x2", x(month));
        showTip(event, html);
      }).on("pointerleave", () => { rule.style("display", "none"); hideTip(); });
    }
    return { f, x, y, line };
  }
  /* Names at the right-hand ends of lines, pushed apart when they would touch. */
  function endLabels(f, series, x, y) {
    const spots = series.map((s) => { const p = s.points[s.points.length - 1]; return { s, x: x(p[0]), y0: y(p[1]), y: y(p[1]) }; }).sort((a, b) => a.y - b.y);
    for (let i = 1; i < spots.length; i++) if (spots[i].y - spots[i - 1].y < 16) spots[i].y = spots[i - 1].y + 16;
    const over = spots.length ? spots[spots.length - 1].y - f.h : 0;
    if (over > 0) { spots[spots.length - 1].y -= over; for (let i = spots.length - 2; i >= 0; i--) if (spots[i + 1].y - spots[i].y < 16) spots[i].y = spots[i + 1].y - 16; }
    spots.forEach((e) => {
      f.g.append("line").attr("x1", e.x + 3).attr("x2", f.w + 8).attr("y1", e.y0).attr("y2", e.y).attr("stroke", C.axis);
      f.g.append("text").attr("class", "label").attr("x", f.w + 12).attr("y", e.y).attr("dy", "0.35em").text(e.s.name);
    });
  }

  // ------------------------------------------------------------------ a grid of returns, colored by how they compare with the safe rate
  function returnColor(v, safe) {
    const gap = v - safe;
    if (Math.abs(gap) < 0.005) return C.mid;
    const i = Math.min(3, Math.floor((Math.abs(gap) - 0.005) / 0.03));
    return gap < 0 ? C.below[i] : C.above[i];
  }
  /* Each cell is set against the yields of the days its own loans were sold. */
  function heat(el, grid, opts) {
    const rows = grid.rows.map((r, i) => i).filter((i) => grid.return[i].some((v) => v != null)), cols = grid.columns.map((c, j) => j).filter((j) => rows.some((i) => grid.return[i][j] != null));
    const left = opts.left || 118, cellH = opts.cellH || 30;
    const f = frame(el, { height: 62 + rows.length * cellH, margin: { top: 56, right: 4, bottom: 6, left }, minWidth: left + cols.length * 47, label: opts.label });
    const x = d3.scaleBand().domain(cols).range([0, f.w]), y = d3.scaleBand().domain(rows).range([0, rows.length * cellH]);
    const cells = rows.flatMap((i) => cols.map((j) => ({ i, j, v: grid.return[i][j], n: grid.loans[i][j], loss: grid.loss[i][j], safe: grid.treasury[i][j] })));
    const g = f.g.selectAll("g.c").data(cells).join("g").attr("class", "c").attr("transform", (d) => `translate(${x(d.j) + 1},${y(d.i) + 1})`);
    g.append("rect").attr("width", x.bandwidth() - 2).attr("height", cellH - 2).attr("fill", (d) => (d.v == null ? C.wash : returnColor(d.v, d.safe)));
    g.filter((d) => d.v != null).append("text").attr("x", x.bandwidth() / 2 - 1).attr("y", cellH / 2 - 1).attr("dy", "0.35em").attr("text-anchor", "middle")
      .style("fill", (d) => { const c = d3.color(returnColor(d.v, d.safe)).rgb(); return c.r * 0.3 + c.g * 0.59 + c.b * 0.11 < 135 ? "#fff" : C.ink; }).text((d) => `${round(d.v * 100, 1).toFixed(1)}`);
    f.g.selectAll("text.rl").data(rows).join("text").attr("class", "rl label").attr("x", -8).attr("y", (i) => y(i) + cellH / 2).attr("dy", "0.35em").attr("text-anchor", "end").text((i) => grid.rows[i]);
    f.g.selectAll("text.cl").data(cols).join("text").attr("class", "cl").attr("x", (j) => x(j) + x.bandwidth() / 2).attr("y", -9).attr("text-anchor", "middle").text((j) => opts.short(grid.columns[j]));
    f.g.append("text").attr("x", 0).attr("y", -34).attr("class", "label").text(opts.colTitle);
    f.g.append("text").attr("x", -left).attr("y", -9).text(opts.rowTitle);
    hover(g, (d) => (d.v == null ? `<b>${grid.rows[d.i]}, ${grid.columns[d.j]}</b><br>Too few loans to show` : `<b>${grid.rows[d.i]}, rates of ${grid.columns[d.j]}</b><br>${fmt.int(d.n)} loans<br>Kept ${fmt.pct(d.v)} a year after losses<br>2-year Treasury ${fmt.pct(d.safe)}<br>Net loss ${fmt.pct(d.loss)} of the money lent`));
  }

  // ------------------------------------------------------------------ from charged to kept, one row per group
  function dumbbell(el, rows, opts) {
    const row = 30, f = frame(el, { height: rows.length * row + 70, margin: { top: 30, right: 20, bottom: 40, left: opts.left || 136 }, label: opts.label });
    const x = d3.scaleLinear().domain([Math.min(0, d3.min(rows, (d) => Math.min(d.low ?? d.kept, d.kept))), d3.max(rows, (d) => d.charged) * 1.03]).nice().range([0, f.w]), y = (i) => i * row + row / 2;
    gridBottom(f, x, { format: d3.format(".0%"), title: "Percent a year" });
    const g = f.g.selectAll("g.row").data(rows).join("g").attr("class", "row").attr("transform", (d, i) => `translate(0,${y(i)})`);
    g.append("line").attr("x1", (d) => x(d.kept)).attr("x2", (d) => x(d.charged)).attr("stroke", C.red).attr("stroke-width", 5).attr("opacity", 0.22);
    g.append("line").attr("x1", (d) => x(d.treasury)).attr("x2", (d) => x(d.treasury)).attr("y1", -9).attr("y2", 9).attr("stroke", C.ink2).attr("stroke-width", 1.5).attr("stroke-dasharray", "3 2");
    g.append("circle").attr("cx", (d) => x(d.charged)).attr("r", 5).attr("fill", C.red).attr("stroke", C.paper).attr("stroke-width", 2);
    g.append("circle").attr("cx", (d) => x(d.kept)).attr("r", 5.5).attr("fill", C.blue).attr("stroke", C.paper).attr("stroke-width", 2);
    g.append("text").attr("class", "label").attr("x", -10).attr("dy", "0.35em").attr("text-anchor", "end").text((d) => d.name);
    g.append("rect").attr("x", -f.m.left).attr("y", -row / 2).attr("width", f.width).attr("height", row).attr("fill", "transparent");
    if (opts.click) g.style("cursor", "pointer").on("click", (event, d) => opts.click(d));
    hover(g, (d) => `<b>${d.name}</b><br>${fmt.int(d.loans)} loans in ${fmt.int(d.deals)} deal${d.deals === 1 ? "" : "s"}<br>Charged ${fmt.pct(d.charged)} a year<br>Kept ${fmt.pct(d.kept)} after losses${d.low != null ? ` (95% interval ${fmt.pct(d.low)} to ${fmt.pct(d.high)})` : ""}<br>2-year Treasury ${fmt.pct(d.treasury)}`);
  }

  // ------------------------------------------------------------------ estimates with intervals, one row each
  function intervals(el, rows, opts) {
    const row = opts.row || 34, f = frame(el, { height: rows.length * row + 68, margin: { top: 28, right: opts.right || 54, bottom: 40, left: opts.left || 190 }, label: opts.label });
    const x = d3.scaleLinear().domain(opts.domain || [Math.min(0, d3.min(rows, (d) => d.low ?? d.value)), d3.max(rows, (d) => d.high ?? d.value) * 1.04]).nice().range([0, f.w]);
    gridBottom(f, x, { format: opts.format, title: opts.title, most: 5, room: 34 });
    const g = f.g.selectAll("g.row").data(rows).join("g").attr("class", "row").attr("transform", (d, i) => `translate(0,${i * row + row / 2})`);
    g.filter((d) => d.low != null).append("line").attr("x1", (d) => x(d.low)).attr("x2", (d) => x(d.high)).attr("stroke", (d) => d.color || C.blue).attr("stroke-width", 2).attr("opacity", 0.55);
    g.append("circle").attr("cx", (d) => x(d.value)).attr("r", 5.5).attr("fill", (d) => d.color || C.blue).attr("stroke", C.paper).attr("stroke-width", 2);
    g.append("text").attr("class", (d) => (d.strong ? "strong" : "label")).attr("x", -12).attr("dy", "0.35em").attr("text-anchor", "end").text((d) => d.name);
    g.append("text").attr("class", "label").attr("x", (d) => x(d.high ?? d.value) + 9).attr("dy", "0.35em").text((d) => opts.show(d.value));
    g.append("rect").attr("x", -f.m.left).attr("y", -row / 2).attr("width", f.width).attr("height", row).attr("fill", "transparent");
    hover(g, (d) => `<b>${d.name}</b><br>${opts.show(d.value)}${d.low != null ? `<br>95% interval ${opts.show(d.low)} to ${opts.show(d.high)}` : ""}${d.more ? `<br>${d.more}` : ""}`);
  }

  // ------------------------------------------------------------------ plain bars, one row each
  function bars(el, rows, opts) {
    const row = opts.row || 28, f = frame(el, { height: rows.length * row + 44, margin: { top: 4, right: opts.right || 62, bottom: 40, left: opts.left || 170 }, label: opts.label });
    const x = d3.scaleLinear().domain([Math.min(0, d3.min(rows, (d) => d.value)), opts.max || d3.max(rows, (d) => d.value) * 1.02]).nice().range([0, f.w]), thick = Math.min(18, row - 8);
    gridBottom(f, x, { format: opts.format, title: opts.title });
    const g = f.g.selectAll("g.row").data(rows).join("g").attr("class", "row").attr("transform", (d, i) => `translate(0,${i * row + (row - thick) / 2})`);
    g.append("rect").attr("x", (d) => x(Math.min(0, d.value))).attr("width", (d) => Math.max(1, Math.abs(x(d.value) - x(0)))).attr("height", thick).attr("rx", 2).attr("fill", (d) => d.color || C.blue);
    g.append("text").attr("class", "label").attr("x", -10).attr("y", thick / 2).attr("dy", "0.35em").attr("text-anchor", "end").text((d) => d.name);
    g.append("text").attr("class", "label").attr("x", (d) => x(Math.max(0, d.value)) + 7).attr("y", thick / 2).attr("dy", "0.35em").text((d) => opts.show(d.value, d));
    g.append("rect").attr("x", -f.m.left).attr("y", -4).attr("width", f.width).attr("height", row).attr("fill", "transparent");
    if (opts.tip) hover(g, opts.tip);
  }

  const json = (path) => fetch(window.ALF_BUILD ? `${path}?v=${window.ALF_BUILD}` : path).then((r) => { if (!r.ok) throw new Error(`${path}: ${r.status}`); return r.json(); });
  function failed(el, error) { const node = $(el); if (node) node.innerHTML = '<p class="note">This chart could not load its data. Reload the page to try again.</p>'; console.error(error); }
  const table = (t) => t.rows.map((r) => Object.fromEntries(t.columns.map((c, i) => [c, r[i]])));
  const EDGAR = (cik, accession) => `https://www.sec.gov/Archives/edgar/data/${cik}/${accession.replace(/-/g, "")}/${accession}-index.htm`;

  window.ALF = { C, fmt, round, frame, responsive, axisBottom, gridBottom, axisLeft, zero, reference, legend, numbers, wedge, WEDGE_COLUMNS, boxes, losses, endLabels, monthTicks, heat, returnColor, dumbbell, intervals, bars, hover, showTip, hideTip, json, failed, table, EDGAR, $ };
})();
