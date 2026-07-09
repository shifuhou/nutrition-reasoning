/* Meta-paths tab: renders the Patient -> Recipe templates, the edge-weight
   table, and the node inventory from the /api/schema payload. */
NR.Meta = (function () {
  const { $, colorOf } = NR;

  function render(d) {
    let h = `<h2 style="font-size:12px;color:#8b98a8;text-transform:uppercase;letter-spacing:.6px">`
      + `The ${d.meta_paths.length} Patient→Recipe templates</h2>`
      + `<p style="color:#8b98a8;font-size:13px;max-width:760px">Only these typed templates may connect a Patient to a Recipe. `
      + `The beam search expands one edge per round and a path may only continue if it still matches some template.</p>`;

    d.meta_paths.forEach((mp, i) => {
      h += `<div class="mp"><div class="lbl">template #${i + 1}</div><div class="path">`;
      h += `<span class="chip" style="border-color:${colorOf("Patient")}55"><span style="color:${colorOf("Patient")}">Patient</span></span>`;
      mp.forEach((step) => {
        const c = colorOf(step.type);
        h += `<span class="arrow">▶<span style="color:#6b7888;font-size:10px"> ${step.relation} </span>▶</span>`;
        h += `<span class="chip" style="border-color:${c}55"><span style="color:${c}">${step.type}</span></span>`;
      });
      h += `</div></div>`;
    });

    const ew = Object.entries(d.edge_weights).sort((a, b) => b[1] - a[1]);
    h += `<h2 style="font-size:12px;color:#8b98a8;text-transform:uppercase;margin-top:22px">Edge weights (relation scores)</h2>`;
    h += `<table><tr><th>relation</th><th style="text-align:right">weight</th></tr>`;
    ew.forEach(([k, v]) => { h += `<tr><td>${k}</td><td class="w">${v}</td></tr>`; });
    h += `</table>`;

    const tc = Object.entries(d.node_type_counts).sort((a, b) => b[1] - a[1]);
    h += `<h2 style="font-size:12px;color:#8b98a8;text-transform:uppercase;margin-top:22px">Node inventory</h2>`;
    h += `<table><tr><th>type</th><th style="text-align:right">count</th></tr>`;
    tc.forEach(([k, v]) => { h += `<tr><td><span class="dot" style="display:inline-block;background:${colorOf(k)}"></span> ${k}</td><td class="w">${v}</td></tr>`; });
    h += `</table>`;

    $("meta").innerHTML = h;
  }

  return { render };
})();
