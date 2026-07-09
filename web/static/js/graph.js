/* Reasoning graph (vis-network, left-to-right hierarchical layout).
   Renders the Patient -> ... -> Recipe paths of the current result; clicking a
   recipe isolates its paths. */
NR.Graph = (function () {
  const { $, colorOf, shapeOf, emojiOf, whiteFont, buildLegend } = NR;
  let rg = null;   // the vis.Network instance

  function render(data) {
    NR.lastResult = data;
    renderReasoning(null);
  }

  function renderReasoning(focusRecipeId) {
    const d = NR.lastResult;
    if (!d) return;
    const nodes = new Map(), edges = [], seenE = new Set();

    const addNode = (n) => {
      if (nodes.has(n.id)) return;
      const c = colorOf(n.type), white = whiteFont(n.type);
      nodes.set(n.id, {
        id: n.id, type: n.type, label: emojiOf(n.type) + " " + n.label, shape: shapeOf(n.type),
        color: { background: c, border: n.type === "Recipe" ? "#0fa98a" : c,
                 highlight: { background: c, border: "#0b5" }, hover: { background: c, border: "#0fa98a" } },
        font: { color: white ? "#ffffff" : "#1f2733", size: 13, face: "system-ui" },
        borderWidth: n.type === "Recipe" ? 3 : 2, margin: 7,
        shadow: { enabled: true, size: 5, x: 0, y: 2, color: "rgba(30,40,60,.15)" },
      });
    };
    const addEdge = (s, t, rel) => {
      const k = s + "|" + t + "|" + rel;
      if (seenE.has(k)) return;
      seenE.add(k);
      edges.push({ from: s, to: t, label: rel,
        font: { size: 10, color: "#7a8696", strokeWidth: 4, strokeColor: "#ffffff", align: "top" },
        arrows: { to: { enabled: true, scaleFactor: .65 } },
        color: { color: "#b3bcca", highlight: "#0fa98a", hover: "#0fa98a" },
        smooth: { type: "cubicBezier", forceDirection: "horizontal", roundness: .45 } });
    };

    // Context halo only in the "all paths" view.
    if (!focusRecipeId) {
      (d.context_nodes || []).forEach(addNode);
      (d.context_edges || []).forEach((e) => addEdge(e.source, e.target, e.relation));
    }
    d.recommendations.forEach((r) => {
      if (focusRecipeId && r.recipe_id !== focusRecipeId) return;
      r.top_paths.forEach((p) => {
        p.nodes.forEach(addNode);
        for (let i = 0; i < p.nodes.length - 1; i++)
          addEdge(p.nodes[i].id, p.nodes[i + 1].id, (p.edges[i] && p.edges[i].relation) || "");
      });
    });

    const options = {
      autoResize: true, height: "100%", width: "100%",
      layout: { hierarchical: { enabled: true, direction: "LR", sortMethod: "directed",
        levelSeparation: 250, nodeSpacing: 130, treeSpacing: 100,
        blockShifting: true, edgeMinimization: true, parentCentralization: true } },
      physics: { enabled: false },
      interaction: { hover: true, dragNodes: true, zoomView: true, dragView: true, tooltipDelay: 150 },
    };
    if (rg) rg.destroy();
    rg = new vis.Network($("cy"),
      { nodes: new vis.DataSet([...nodes.values()]), edges: new vis.DataSet(edges) }, options);

    const refit = () => { if (!rg) return; rg.setSize("100%", "100%"); rg.redraw(); rg.fit({ animation: false }); };
    requestAnimationFrame(refit);
    if (window._rgResize) window.removeEventListener("resize", window._rgResize);
    window._rgResize = refit;
    window.addEventListener("resize", refit);

    rg.on("click", (params) => {
      if (params.nodes && params.nodes.length) {
        const rec = d.recommendations.find((r) => r.recipe_id === params.nodes[0]);
        if (rec) renderReasoning(rec.recipe_id);
      }
    });
    buildLegend("legend", new Set([...nodes.values()].map((n) => n.type)),
      focusRecipeId ? "isolated · click 'Show all paths' to reset" : "click a recipe to isolate its paths");
  }

  const isolate = (rec) => renderReasoning(rec.recipe_id);
  const showAll = () => renderReasoning(null);
  const fit = () => rg && rg.fit({ animation: true });
  const onShow = () => { if (rg) { rg.setSize("100%", "100%"); rg.redraw(); rg.fit({ animation: false }); } };

  return { render, isolate, showAll, fit, onShow };
})();
