/* Agent-loop diagram (inline SVG). State-driven: NR.Loop.on(ev) maps each
   backend event to ONE current phase; the matching node carries .active and
   its marquee runs until the next phase event replaces it. Visited nodes stay
   solid; a stop lights the loop-check node red with the stop_reason. There
   are no timers here on purpose — the LLM's own latency is what the audience
   sees while Decision is lit. */
NR.Loop = (function () {
  const { $ } = NR;

  // Node geometry (viewBox 560 x 250).
  const NODES = {
    route:      { x: 20,  y: 20,  w: 110, h: 44, label: "Read / route",  sub: "intent + profile" },
    decision:   { x: 185, y: 20,  w: 110, h: 44, label: "Decision",       sub: "LLM: tool or answer?" },
    tool_call:  { x: 350, y: 20,  w: 110, h: 44, label: "Tool call",      sub: "name + args" },
    tool_exec:  { x: 350, y: 110, w: 110, h: 44, label: "Tool exec",      sub: "run the tool" },
    graph:      { x: 480, y: 110, w: 70,  h: 44, label: "KG",             sub: "graph", cls: "graph" },
    loop_check: { x: 185, y: 110, w: 110, h: 44, label: "Loop check",     sub: "continue / stop" },
    respond:    { x: 185, y: 195, w: 110, h: 44, label: "Respond",        sub: "compose reply" },
  };
  const cx = (n) => n.x + n.w / 2, cy = (n) => n.y + n.h / 2;

  // Edges: [id, from, to, path builder, label, {dashed}]
  const EDGES = [
    ["e_route_dec",   "route",      "decision",   (a, b) => `M${a.x + a.w},${cy(a)} L${b.x},${cy(b)}`, ""],
    ["e_dec_tc",      "decision",   "tool_call",  (a, b) => `M${a.x + a.w},${cy(a)} L${b.x},${cy(b)}`, "tool"],
    ["e_tc_exec",     "tool_call",  "tool_exec",  (a, b) => `M${cx(a)},${a.y + a.h} L${cx(b)},${b.y}`, ""],
    ["e_exec_graph",  "tool_exec",  "graph",      (a, b) => `M${a.x + a.w},${cy(a)} L${b.x},${cy(b)}`, "query", { dashed: true, noarrow: true }],
    ["e_exec_lc",     "tool_exec",  "loop_check", (a, b) => `M${a.x},${cy(a)} L${b.x + b.w},${cy(b)}`, "result", { labelDy: -8 }],
    ["e_dec_lc",      "decision",   "loop_check", (a, b) => `M${cx(a)},${a.y + a.h} L${cx(b)},${b.y}`, "text reply", { dashed: true }],
    ["e_tc_lc",       "tool_call",  "loop_check", (a, b) => `M${a.x + 6},${a.y + a.h} L${b.x + b.w - 6},${b.y}`, "invalid / refused", { dashed: true }],
    ["e_lc_dec",      "loop_check", "decision",   (a, b) => `M${a.x + 12},${a.y} C${a.x - 40},${a.y - 10} ${b.x - 40},${b.y + b.h + 10} ${b.x + 12},${b.y + b.h}`, "continue", { dashed: false }],
    ["e_lc_resp",     "loop_check", "respond",    (a, b) => `M${cx(a)},${a.y + a.h} L${cx(b)},${b.y}`, "stop"],
    ["e_route_resp",  "route",      "respond",    (a, b) => `M${cx(a)},${a.y + a.h} L${cx(a)},${cy(b)} L${b.x},${cy(b)}`, "general", { dashed: true }],
  ];

  let svg = null, phase = null, visited = new Set();
  let counters = { iteration: 0, tools: 0, stop: null };
  // Stopping-policy limits, from /api/schema (agent_loop_limits).
  let limits = { max_iterations: "?", max_tool_calls: "?" };
  function setLimits(l) { limits = Object.assign({}, limits, l || {}); }
  const budgetText = () => `step ${counters.iteration}/${limits.max_iterations} · tool calls ${counters.tools}/${limits.max_tool_calls}`;

  function build() {
    const el = $("loop");
    let h = `<svg viewBox="0 0 560 250" xmlns="http://www.w3.org/2000/svg">
      <defs><marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z"/></marker></defs>`;
    for (const [id, f, t, path, label, opt] of EDGES) {
      const a = NODES[f], b = NODES[t], o = opt || {};
      const d = path(a, b);
      h += `<path id="${id}" class="edge${o.dashed ? " dashed" : ""}" d="${d}"${o.noarrow ? "" : ' marker-end="url(#arr)"'}/>`;
      if (label) {
        // label at the path midpoint (approximate via a hidden path length later)
        h += `<text id="${id}_l" class="elabel" data-edge="${id}"></text>`;
      }
    }
    for (const [id, n] of Object.entries(NODES)) {
      h += `<g class="node ${n.cls || ""}" id="n_${id}">
        <rect x="${n.x}" y="${n.y}" width="${n.w}" height="${n.h}" rx="10"/>
        <rect class="ring" x="${n.x - 3}" y="${n.y - 3}" width="${n.w + 6}" height="${n.h + 6}" rx="12"/>
        <text x="${cx(n)}" y="${n.y + 18}">${n.label}</text>
        <text class="sub" x="${cx(n)}" y="${n.y + 33}" id="n_${id}_sub">${n.sub}</text>
      </g>`;
    }
    h += `</svg>`;
    el.innerHTML = h;
    svg = el.querySelector("svg");
    // Position edge labels at each path's midpoint.
    for (const [id, , , , label] of EDGES) {
      if (!label) continue;
      const p = svg.getElementById(id), t = svg.getElementById(id + "_l");
      const len = p.getTotalLength(), m = p.getPointAtLength(len / 2);
      const o = (EDGES.find((e) => e[0] === id)[5]) || {};
      t.setAttribute("x", m.x + 4); t.setAttribute("y", m.y + (o.labelDy != null ? o.labelDy : -4)); t.textContent = label;
    }
  }

  const node = (id) => svg && svg.getElementById("n_" + id);
  const edge = (id) => svg && svg.getElementById(id);
  const elabel = (id) => svg && svg.getElementById(id + "_l");

  function setSub(id, text) { const t = svg.getElementById(`n_${id}_sub`); if (t) t.textContent = text; }

  function litEdge(id, cls = "lit") {
    const e = edge(id); if (!e) return;
    e.classList.add(cls);
    const l = elabel(id); if (l) l.classList.add(cls);
  }

  function setPhase(id) {
    if (phase && node(phase)) { node(phase).classList.remove("active"); node(phase).classList.add("visited"); visited.add(phase); }
    phase = id;
    const n = node(id); if (n) { n.classList.remove("stop", "done"); n.classList.add("active"); }
  }

  function reset() {
    phase = null; visited = new Set(); counters = { iteration: 0, tools: 0, stop: null };
    if (!svg) build();
    svg.querySelectorAll(".node").forEach((n) => n.classList.remove("active", "visited", "stop", "done"));
    svg.querySelectorAll(".edge").forEach((e) => e.classList.remove("lit", "stoplit", "flow"));
    svg.querySelectorAll(".elabel").forEach((e) => e.classList.remove("lit", "stoplit"));
    for (const [id, n] of Object.entries(NODES)) setSub(id, n.sub);
    $("loopmeta").textContent = "";
  }

  function meta(text) { $("loopmeta").textContent = text; }

  // Map one backend event to the diagram. Unknown events are ignored.
  function on(ev) {
    if (!svg) build();
    if (ev.type === "status" && !phase && /Reading/.test(ev.text || "")) { setPhase("route"); return; }
    if (ev.type !== "phase") {
      if (ev.type === "done") { if (phase && node(phase)) { node(phase).classList.remove("active"); node(phase).classList.add("done"); } phase = null; }
      if (ev.type === "error") { if (phase && node(phase)) node(phase).classList.remove("active"); phase = null; }
      return;
    }
    switch (ev.phase) {
      case "routing":
        setPhase("route");
        setSub("route", `intent: ${ev.intent}${(ev.intent_symptoms || []).length ? " · " + ev.intent_symptoms.slice(0, 2).join(", ") : ""}`);
        if (ev.intent === "recommend") litEdge("e_route_dec"); else litEdge("e_route_resp");
        break;
      case "decision":
        counters.iteration = ev.iteration;
        setPhase("decision"); setSub("decision", `step ${ev.iteration} · thinking…`);
        if (ev.iteration > 1) litEdge("e_lc_dec");
        meta(budgetText());
        break;
      case "tool_call":
        setPhase("tool_call"); setSub("tool_call", ev.tool); litEdge("e_dec_tc");
        setSub("decision", `step ${ev.iteration} · tool chosen`);
        break;
      case "tool_exec":
        setPhase("tool_exec"); setSub("tool_exec", `running ${ev.tool}`); litEdge("e_tc_exec");
        edge("e_exec_graph").classList.add("flow"); node("graph").classList.add("active");
        meta(budgetText());
        break;
      case "tool_result":
        // Budget accounting matches the backend: a call counts once it passed
        // the budget/repeat checks, whether it then validated and ran or not.
        counters.tools += 1;
        meta(budgetText());
        if (phase === "tool_call") {
          // Never executed: the args failed schema validation (or the tool
          // name was unknown). Stay on the tool-call node; loop_check follows.
          setSub("tool_call", `${ev.tool} ✗ ${ev.error && /missing required/.test(ev.error) ? "invalid args" : "rejected"}`);
          node("tool_call").classList.add("stop");
          break;
        }
        edge("e_exec_graph").classList.remove("flow"); node("graph").classList.remove("active"); node("graph").classList.add("visited");
        setSub("tool_exec", ev.ok ? `${ev.tool} ✓` : `${ev.tool} ✗ error`);
        break;
      case "loop_check": {
        const from = phase;
        setPhase("loop_check");
        if (from === "decision") litEdge("e_dec_lc");
        else if (from === "tool_call") litEdge("e_tc_lc", ev.continue ? "lit" : "stoplit");
        else litEdge("e_exec_lc");
        if (ev.continue) { setSub("loop_check", "continue → decide again"); litEdge("e_lc_dec"); }
        else {
          counters.stop = ev.stop_reason;
          setSub("loop_check", `stop: ${ev.stop_reason}`);
          litEdge("e_lc_resp", "stoplit");
          if (ev.stop_reason !== "final_answer") node("loop_check").classList.add("stop");
          meta(`${budgetText()} · stopped: ${ev.stop_reason}`);
        }
        break;
      }
      case "respond":
        setPhase("respond");
        setSub("respond", ev.mode === "general" ? "general reply" : (ev.grounded ? "grounded in tools" : "no tool result"));
        break;
      default: break;
    }
  }

  return { build, reset, on, setLimits };
})();
