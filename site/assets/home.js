/* The chart on the home page: what lenders charged and what they kept, by interest rate. */
(function () {
  const A = window.ALF;
  A.json("data/home.json").then(({ cell, bands }) => {
    A.responsive("#c-wedge", () => A.wedge("#c-wedge", cell, bands, { label: "Interest charged and return after losses, by interest rate" }));
    A.numbers("#t-wedge", A.WEDGE_COLUMNS, bands.map((band, i) => ({ band, loans: cell.loans[i], charged: cell.charged[i], kept: cell.return[i], loss: cell.loss[i] })).filter((d) => d.kept != null));
  }).catch((e) => A.failed("#c-wedge", e));
})();
