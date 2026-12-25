/* The deal lookup. */
(function () {
  const A = window.ALF, D = window.ALF_DEAL, { fmt, $ } = A;
  const KEEPS = { "bottom slice": "The lender kept the bottom slice of the deal, so it had to publish a loss assumption.", "slice of every class": "The lender kept a slice of every class of bonds, so it did not have to publish a loss assumption.", "none stated": "" };

  // Some lenders publish a second, lower number: the loss by the time they expect to buy back what is left.
  const toCall = (p) => (p.to_call != null && p.to_call !== p.life ? `, or ${fmt.pct(p.to_call, 2)} by the time the lender expected to buy back what was left` : "");

  function show(d, lenderName) {
    $("#d-name").textContent = d.name;
    document.title = `${d.name} | Auto Loan Forensics`;
    const facts = [`${d.trust}. Sold ${fmt.date(d.sold)} with ${fmt.int(d.loans)} loans and ${fmt.big(d.pool)} owed on them.`,
      `The average rate was ${fmt.pct(d.rate)}${d.score ? ` and the average credit score ${fmt.int(d.score)}` : ""}${d.used_share != null ? `, with ${fmt.pct(d.used_share, 0)} of the balance on used cars` : ""}.`];
    if (d.net_loss_share != null) facts.push(`${d.ended ? "It ended" : "It was still running"} after ${d.age} month${d.age === 1 ? "" : "s"} with ${fmt.pct(d.net_loss_share, 2)} of the money lost${d.published ? `, against a published assumption of ${fmt.pct(d.published.life, 2)} for its life${toCall(d.published)}` : ""}.`);
    const h = d.helped, big = (n) => n >= 0.001 * d.pool, years = (y) => (y.length < 2 ? `${y[0]}` : `${y.slice(0, -1).join(", ")} and ${y[y.length - 1]}`);
    if (h.late_loans && big(h.late)) facts.push(`${lenderName} bought back ${fmt.int(h.late_loans)} loans while they were 60 or more days late, for ${fmt.big(h.late)}. They are not in the loss, and the files don't say why it bought them.`);
    if (h.cash) facts.push(`An affiliate of ${lenderName} put ${fmt.big(h.cash)} of cash into the trust in ${years(h.years)}${h.fees ? `, and ${lenderName} gave up ${fmt.big(h.fees)} of its servicing fees` : ""}. That money went to the bonds and is not counted here.`);
    else if (h.fees) facts.push(`${lenderName} gave up ${fmt.big(h.fees)} of its servicing fees on this deal. That money went to the bonds and is not counted here.`);
    const safe = (text) => text.replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);
    $("#d-about").innerHTML = safe(facts.join(" ")).replace(/\b20\d\d-\w+/g, (name) => `<span class="keep">${name}</span>`);      // a deal's number never breaks at its hyphen
    const link = (href, text) => `<a href="${href}">${text}</a>`;
    $("#d-status").innerHTML = `${KEEPS[d.keeps] || ""} ${d.reconciles ? "" : "This deal's loan files do not match its own reports closely enough, so it is left out of the results."} ${d.prospectus ? `${link(d.prospectus, "Read the prospectus")}, or see` : "See"} ${link(`lender-${d.lender}.html`, `all ${lenderName} deals`)}.`;
    D.legend("#l-deal", d);
    $("#d-range").hidden = !d.ahead;
    if (d.ahead) $("#d-range").innerHTML = `My forecast from here was made ${fmt.date(d.ahead.made)}. The shaded area is a range meant to hold eight deals in ten, and <a href="open.html#held">how well it held on past dates</a> is on the open deals page.`;
    $("#d-source").innerHTML = `Source: monthly reports (Form 10-D) and prospectus (Form 424B) on SEC EDGAR. The forecasts made at the sale use only what was public that day.${d.published && d.published.sentence ? ` The lender's words: <span class="example">"${safe(d.published.sentence)}"</span>` : ""}`;
    A.responsive("#c-deal", () => D.lossChart("#c-deal", d));
    D.monthly("#t-deal", d);
    A.legend("#l-went", D.WENT.map(([, name, color]) => ({ name, color })));
    const counted = d.hundred.paying.length - 1;                                  // months whose loans were counted, one by one, in the full study
    $("#d-behind").textContent = counted < d.months.age.length ? ` Counted through month ${d.months.age[counted - 1]}, when the whole loan history was last read.` : "";
    A.responsive("#c-went", () => D.wentChart("#c-went", d));
    $("#s-late span").hidden = !$("#s-late").dataset.stops.split(",").includes(d.lender);
    A.responsive("#c-late", () => D.lateChart("#c-late", d));
    $("#d-rates").hidden = !d.bands; $("#d-young").hidden = !!d.bands;
    if (d.bands) {
      const last = d.bands.loans.length - 1, share = d.bands.balance[last] / d.pool;
      $("#d-judged").textContent = share > 0.9995 ? "All of the deal's loans count here. None had a subsidized rate." : `Only the ${fmt.int(d.bands.loans[last])} loans whose rate was not subsidized count here, ${fmt.pct(share, share < 0.01 || share > 0.99 ? 1 : 0)} of the money in the deal. They charged ${fmt.pct(d.bands.charged[last])} on average, against ${fmt.pct(d.rate)} for the whole deal.`;
    }
    if (d.bands) A.json("data/picker.json").then((menu) => { A.boxes("#d-boxes", d.bands); A.responsive("#c-bands", () => A.wedge("#c-bands", d.bands, menu.bands, { label: `Interest charged and return after losses in ${d.name}` })); });
  }

  A.json("data/deals.json").then((all) => {
    const deals = A.table(all), lender = $("#d-lender"), pick = $("#d-deal"), asked = new URLSearchParams(location.search).get("deal"), start = deals.find((d) => d.deal === asked) || deals.find((d) => d.deal === "santander-drive-2022-1") || deals[0];
    const names = Object.entries(all.lenders).sort((a, b) => d3.ascending(a[1], b[1]));
    lender.innerHTML = names.map(([slug, name]) => `<option value="${slug}">${name}</option>`).join("");
    const fill = (slug) => { pick.innerHTML = deals.filter((d) => d.lender === slug).reverse().map((d) => `<option value="${d.deal}">${d.name.slice(all.lenders[slug].length + 1)}, sold ${fmt.date(d.sold).replace(/ \d+,/, "")}${d.ended ? "" : ", still running"}</option>`).join(""); };
    const open = (deal, push) => A.json(`data/deals/${deal}.json`).then((d) => { show(d, all.lenders[d.lender]); if (push) history.replaceState(null, "", `?deal=${deal}`); }).catch((e) => A.failed("#c-deal", e));
    lender.value = start.lender; fill(start.lender); pick.value = start.deal;
    lender.addEventListener("change", () => { fill(lender.value); open(pick.value, true); });
    pick.addEventListener("change", () => open(pick.value, true));
    open(start.deal, false);
  }).catch((e) => A.failed("#c-deal", e));
})();
