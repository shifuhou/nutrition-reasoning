/* Compact reasoning graph for the demo's right column (vis-network). Shows
   what a tool pulled out of the knowledge graph: first the patient overlay
   ("profile injected": the Patient node and its edges), then the top
   Patient -> ... -> Recipe paths, lit node by node so the extraction reads as
   a traversal rather than appearing all at once. */
NR.MiniGraph = (function () {
  const { $, colorOf, shapeOf, emojiOf, whiteFont, buildLegend } = NR;
  let net = null, nodesDS = null, edgesDS = null, timers = [];
  const DIM = "#e3e7ee", DIM_FONT = "#a0a8b4";

  function clearTimers() { timers.forEach(clearTimeout); timers = []; }
  const later = (fn, ms) => { timers.push(setTimeout(fn, ms)); };

  function nodeSpec(n, lit) {
    const c = colorOf(n.type), white = whiteFont(n.type);
    return {
      id: n.id, type: n.type, label: emojiOf(n.type) + " " + n.label, shape: shapeOf(n.type),
      color: lit ? { background: c, border: n.type === "Recipe" ? "#0fa98a" : c } : { background: DIM, border: DIM },
      font: { color: lit ? (white ? "#ffffff" : "#1f2733") : DIM_FONT, size: 12, face: "system-ui" },
      borderWidth: n.type === "Recipe" ? 3 : 2, margin: 6,
      _c: c, _white: white,
    };
  }
  function edgeSpec(s, t, rel, lit) {
    return {
      id: s + "|" + t + "|" + rel, from: s, to: t, label: rel,
      font: { size: 9, color: lit ? "#7a8696" : DIM_FONT, strokeWidth: 3, strokeColor: "#ffffff", align: "top" },
      arrows: { to: { enabled: true, scaleFactor: .6 } },
      color: { color: lit ? "#8fa0b5" : DIM },
      smooth: { type: "cubicBezier", forceDirection: "horizontal", roundness: .45 },
    };
  }

  function lightNode(id) {
    const n = nodesDS.get(id); if (!n) return;
    nodesDS.update({ id, color: { background: n._c, border: n.type === "Recipe" ? "#0fa98a" : n._c },
                     font: { color: n._white ? "#ffffff" : "#1f2733", size: 12, face: "system-ui" } });
  }
  function lightEdge(id, strong) {
    if (!edgesDS.get(id)) return;
    edgesDS.update({ id, color: { color: strong ? "#0fa98a" : "#8fa0b5" }, width: strong ? 2.5 : 1,
                     font: { size: 9, color: "#7a8696", strokeWidth: 3, strokeColor: "#ffffff", align: "top" } });
  }

  /* Render a recommendations payload dimmed, then light it up in traversal
     order. `mode` = tool name: a search lights the patient overlay first and
     then the top paths; get_reasoning_path lights one recipe's paths;
     check_price lights the recipe and its has_price branch only. */
  function show(data, mode) {
    clearTimers();
    const nodes = new Map(), edges = new Map(), types = new Set();
    const addN = (n) => { if (!nodes.has(n.id)) { nodes.set(n.id, nodeSpec(n, false)); types.add(n.type); } };
    const addE = (s, t, rel) => { const e = edgeSpec(s, t, rel, false); if (!edges.has(e.id)) edges.set(e.id, e); };

    (data.context_nodes || []).forEach(addN);
    (data.context_edges || []).forEach((e) => addE(e.source, e.target, e.relation));
    const recs = (data.recommendations || []).slice(0, mode === "search_and_score" ? 3 : 1);
    recs.forEach((r) => (r.top_paths || []).slice(0, mode === "search_and_score" ? 1 : 2).forEach((p) => {
      p.nodes.forEach(addN);
      (p.edges || []).forEach((e) => addE(e.source, e.target, e.relation));
    }));

    if (net) net.destroy();
    nodesDS = new vis.DataSet([...nodes.values()]);
    edgesDS = new vis.DataSet([...edges.values()]);
    net = new vis.Network($("minigraph"), { nodes: nodesDS, edges: edgesDS }, {
      layout: { hierarchical: { enabled: true, direction: "LR", sortMethod: "directed", levelSeparation: 150, nodeSpacing: 70 } },
      physics: false, interaction: { hover: true, zoomView: true, dragView: true },
      edges: { arrows: { to: { enabled: true } } },
    });
    requestAnimationFrame(() => net && net.fit({ animation: false }));
    buildLegend("minilegend", types, "");

    // --- staged lighting ---
    let t = 0, step = 160;
    const patientEdges = [...edges.values()].filter((e) => e.from === "_patient");
    if (patientEdges.length) {
      later(() => { lightNode("_patient"); $("graphmeta").textContent = "profile injected → Patient node + edges"; }, t); t += step;
      patientEdges.forEach((e) => { later(() => { lightEdge(e.id, false); lightNode(e.to); }, t); t += step / 2; });
      (data.context_edges || []).forEach((e) => { later(() => { lightEdge(e.source + "|" + e.target + "|" + e.relation, false); lightNode(e.target); }, t); t += step / 3; });
    }
    recs.forEach((r, ri) => {
      const p = (r.top_paths || [])[0]; if (!p) return;
      later(() => { $("graphmeta").textContent = `path ${ri + 1}: ${p.nodes.map((n) => n.type).join(" → ")}`; }, t);
      const isPrice = mode === "check_price";
      (p.edges || []).forEach((e) => {
        if (isPrice && e.relation !== "has_price" && e.target !== r.recipe_id) return;
        later(() => { lightNode(e.source); lightEdge(e.source + "|" + e.target + "|" + e.relation, true); lightNode(e.target); }, t);
        t += step;
      });
      if (isPrice) { later(() => lightNode(r.recipe_id), t); t += step; }
    });
    later(() => { $("graphmeta").textContent = `${recs.length} recipe path(s) extracted`; net && net.fit({ animation: { duration: 300 } }); }, t);
  }

  function reset() {
    clearTimers();
    if (net) { net.destroy(); net = null; }
    $("minigraph").innerHTML = "";
    $("minilegend").innerHTML = "";
    $("graphmeta").textContent = "";
  }

  // Event hook: only the recommendations event carries graph data.
  function on(ev) {
    if (ev.type === "recommendations") show(ev.data, ev.tool || "search_and_score");
  }

  return { on, reset, show };
})();
