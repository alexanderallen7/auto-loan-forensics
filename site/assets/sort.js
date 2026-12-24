/* Tables that sort when a heading is chosen. */
document.querySelectorAll("table").forEach((table) => {
  const heads = [...table.querySelectorAll("th[data-sort]")];
  heads.forEach((th) => th.querySelector("button").addEventListener("click", () => {
    const column = [...th.parentNode.children].indexOf(th), number = th.dataset.sort === "number";
    const up = th.getAttribute("aria-sort") ? th.getAttribute("aria-sort") === "descending" : !number;                 // numbers start with the largest
    heads.forEach((h) => h.removeAttribute("aria-sort"));
    th.setAttribute("aria-sort", up ? "ascending" : "descending");
    const value = (row) => { const cell = row.children[column], v = cell.dataset.v ?? cell.textContent.trim(); return number ? (v === "" ? null : +v) : v.toLowerCase(); };
    const body = table.tBodies[0], rows = [...body.rows].map((row) => [value(row), row]);
    rows.sort(([a], [b]) => (a === null) - (b === null) || (a < b ? -1 : a > b ? 1 : 0) * (up ? 1 : -1));                // blanks always last
    rows.forEach(([, row]) => body.appendChild(row));
  }));
});
