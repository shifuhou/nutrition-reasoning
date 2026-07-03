/* KG explorer (cytoscape, force-directed). Fetches the full graph once, then
   toggles the recipe / clinical layers client-side, dropping any nodes left
   isolated by the current toggles. */
NR.KG = (function () {
  const { $, colorOf, baseStyle, buildLegend } = NR;
  let cyKg = null, loaded = false, full = null;
  let showRecipes = true, showClinical = true;   // both layers visible by default

  async function load() {
    $("legendKg").innerHTML = '<div style="color:#6b7686">loading graph…</div>';
    full = await NR.Api.kg(true);   // fetch clinical + recipes once
    loaded = true;
    render();
  }

  function render() {
    if (!full) return;
    // Recipe nodes + "contains" edges are the recipe layer; everything else is
    // the clinical layer. FoodCategory is the shared bridge.
    const nodeVisible = (n) =>
      n.type === "Recipe" ? showRecipes :
      n.type === "FoodCategory" ? (showClinical || showRecipes) : showClinical;
    const edgeVisible = (e) => e.relation === "contains" ? showRecipes : showClinical;

    const visN = new Map();
    full.nodes.forEach((n) => { if (nodeVisible(n)) visN.set(n.id, n); });
    const edges = [], touched = new Set();
    full.edges.forEach((e, i) => {
      if (!edgeVisible(e) || !visN.has(e.source) || !visN.has(e.target)) return;
      edges.push({ data: { id: "k" + i, source: e.source, target: e.target, relation: e.relation } });
      touched.add(e.source); touched.add(e.target);
    });
    const els = [], types = new Set();
    visN.forEach((n, id) => {
      if (touched.has(id)) { types.add(n.type);
        els.push({ data: { id: n.id, label: n.label, type: n.type, color: colorOf(n.type) } }); }
    });

    if (cyKg) cyKg.destroy();
    cyKg = cytoscape({ container: $("cyKg"), elements: els.concat(edges), style: baseStyle(),
      layout: { name: "cose", idealEdgeLength: 70, nodeRepulsion: 9000, padding: 40,
                animate: false, randomize: true, componentSpacing: 80 } });
    const only = (showRecipes && showClinical) ? "" :
      ` · ${showRecipes ? "recipes" : ""}${showRecipes && showClinical ? "+" : ""}${showClinical ? "clinical" : ""} only`;
    buildLegend("legendKg", types, `${els.length} nodes · ${edges.length} edges${only}`);
  }

  function syncButtons() {
    $("kgRecipes").classList.toggle("off", !showRecipes);
    $("kgClinical").classList.toggle("off", !showClinical);
  }

  function toggleRecipes() {
    showRecipes = !showRecipes;
    if (!showRecipes && !showClinical) showClinical = true;   // never blank everything
    syncButtons(); render();
  }
  function toggleClinical() {
    showClinical = !showClinical;
    if (!showRecipes && !showClinical) showRecipes = true;
    syncButtons(); render();
  }
  const fit = () => cyKg && cyKg.fit(null, 40);
  const onShow = () => { if (!loaded) load(); else if (cyKg) { cyKg.resize(); cyKg.fit(null, 40); } };

  return { onShow, fit, toggleRecipes, toggleClinical };
})();
