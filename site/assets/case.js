/* A case study's replay: 100 squares and the loss line, moved by one slider. */
(function () {
  const A = window.ALF, D = window.ALF_DEAL, { C, fmt, $ } = A, deal = document.querySelector("[data-deal]").dataset.deal;
  /* Shares turned into whole squares that always add up to 100: round down, then give the rest to the largest remainders. */
  function squares(shares) {
    const raw = shares.map((v) => v * 100), out = raw.map(Math.floor), left = 100 - d3.sum(out);
    d3.range(raw.length).sort((a, b) => (raw[b] - out[b]) - (raw[a] - out[a])).slice(0, left).forEach((i) => { out[i] += 1; });
    return out;
  }
  A.json(`data/deals/${deal}.json`).then((d) => {
    const slider = $("#r-month"), play = $("#r-play"), now = $("#r-now"), cells = $("#r-cells"), n = Math.min(d.months.age.length, d.hundred.paying.length - 1), real = D.actual(d);      // the squares stop at the last full study
    slider.max = n;
    cells.innerHTML = "<span></span>".repeat(100);
    const spots = [...cells.children];
    let step = 0, timer = null, chart = null;
    D.legend("#l-case", d);
    function squaresAt(i) {
      const got = squares(D.WENT.map(([k]) => d.hundred[k][i] ?? 0));
      let at = 0;
      got.forEach((count, w) => { for (let j = 0; j < count; j++) spots[at++].style.backgroundColor = D.WENT[w][2]; });
      A.legend("#l-cells", D.WENT.map(([, name, color], w) => ({ name: `${name}: ${got[w]}`, color })));
    }
    function draw() { chart = D.lossChart("#c-case", d, { height: (w) => Math.max(300, Math.min(400, w * 0.55)) }); chart.f.g.append("circle").attr("class", "dot").attr("r", 6).attr("fill", C.red).attr("stroke", C.paper).attr("stroke-width", 2); move(); }
    function move() {                                                            // the line is redrawn up to the month, never past it
      const upto = real.slice(0, step + 1), last = upto[upto.length - 1];
      chart.f.g.select(".s-actual").attr("d", chart.line(upto));
      chart.f.g.select(".dot").attr("cx", chart.x(last[0])).attr("cy", chart.y(last[1]));
    }
    function set(i) {
      step = i; slider.value = i;
      squaresAt(i); move();
      if (i === 0) now.innerHTML = `The cutoff date, ${fmt.date(d.cutoff)}<small>${fmt.int(d.loans)} loans, ${fmt.big(d.pool)} owed</small>`;
      else {
        const j = i - 1, m = d.months;
        now.innerHTML = `Month ${m.age[j]}, ${fmt.monthLong(m.month[j])}: ${fmt.pct(m.net[j], 2)} lost so far<small>${fmt.big(m.charged_off[j])} charged off this month, ${fmt.big(m.recovered[j])} recovered. Report filed ${fmt.date(m.filed[j])}</small>`;
      }
      slider.setAttribute("aria-valuetext", now.textContent);
    }
    function stop() { clearInterval(timer); timer = null; play.textContent = step >= n ? "Play again" : "Play"; }
    play.addEventListener("click", () => {
      if (timer) { stop(); return; }
      if (step >= n) set(0);
      play.textContent = "Pause";
      timer = setInterval(() => { if (step >= n) stop(); else { set(step + 1); if (step >= n) stop(); } }, 260);
    });
    slider.addEventListener("input", () => { if (timer) stop(); set(+slider.value); play.textContent = step >= n ? "Play again" : "Play"; });
    A.responsive("#c-case", draw);
    set(n); play.textContent = "Play again";
    D.monthly("#t-case", d);
    window.ALF_REPLAY = { set, months: n };
    if (d.bands) A.json("data/picker.json").then((menu) => {
      A.boxes("#r-boxes", d.bands);
      A.responsive("#c-bands", () => A.wedge("#c-bands", d.bands, menu.bands, { label: `Interest charged and return after losses in ${d.name}` }));
      A.numbers("#t-bands", A.WEDGE_COLUMNS, menu.bands.map((band, i) => ({ band, loans: d.bands.loans[i], charged: d.bands.charged[i], kept: d.bands.return[i], loss: d.bands.loss[i] })).filter((r) => r.kept != null));
    });
  }).catch((e) => A.failed("#c-case", e));
})();
