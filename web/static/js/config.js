/* Shared namespace: constants, tiny helpers, and viz utilities used across
   modules. Mirrors CARLL2's single shared-config object.
   Load first — every other module reads from window.NR. */
window.NR = (function () {
  const TYPE_COLOR = {
    Patient: "#e74c3c", Symptom: "#e67e22", ClinicalRationale: "#9b59b6",
    Constraint: "#c79a06", NutrientGoal: "#1f9e54", NutritionalRisk: "#c0392b",
    FoodCategory: "#2f7fe0", Recipe: "#0fa98a", CancerGroup: "#8e44ad",
    CancerSubgroup: "#9b59b6", Treatment: "#138d75", Drug: "#d35400",
    Supplement: "#1e8449", AssessmentParam: "#6f7d8c", FeedingRoute: "#5f6f7e",
    Price: "#27ae60",
  };
  // Per-type shape + emoji, mirroring the original project's reasoning graph.
  const SHAPE = {
    Patient: "star", CancerGroup: "hexagon", CancerSubgroup: "hexagon",
    Symptom: "ellipse", Treatment: "ellipse", Drug: "ellipse",
    ClinicalRationale: "ellipse", NutritionalRisk: "ellipse",
    NutrientGoal: "diamond", Constraint: "diamond",
    FoodCategory: "box", Recipe: "box", Supplement: "diamond", Price: "diamond",
  };
  const EMOJI = {
    Patient: "👤", CancerGroup: "🦠", CancerSubgroup: "🦠", Symptom: "🤢",
    Treatment: "💊", Drug: "💊", NutrientGoal: "🎯", Constraint: "📐",
    FoodCategory: "🥗", Recipe: "🍳", ClinicalRationale: "🧠",
    NutritionalRisk: "⚖️", Supplement: "💊", AssessmentParam: "📊", FeedingRoute: "🍼",
    Price: "💲",
  };

  const $ = (id) => document.getElementById(id);
  // HTML-escape untrusted text before it goes into innerHTML.
  const esc = (s) => { const d = document.createElement("div"); d.textContent = s ?? ""; return d.innerHTML; };
  const splitList = (s) => s.split(",").map((x) => x.trim()).filter(Boolean);
  const colorOf = (t) => TYPE_COLOR[t] || "#7f8c8d";
  const shapeOf = (t) => SHAPE[t] || "dot";
  const emojiOf = (t) => EMOJI[t] || "🔹";
  // White label on dark-ish fills; dark label on the lighter ones.
  const whiteFont = (t) => !["Constraint", "Symptom", "FeedingRoute", "AssessmentParam"].includes(t);

  // Shared cytoscape style, used by the KG explorer (and available to any graph).
  function baseStyle() {
    return [
      { selector: "node", style: {
          "background-color": "data(color)", "label": "data(label)", "color": "#2a3340",
          "font-size": "9px", "text-wrap": "wrap", "text-max-width": "90px", "text-valign": "bottom",
          "text-margin-y": 3, "width": "22px", "height": "22px", "border-width": 1, "border-color": "#ffffff" } },
      { selector: 'node[type="Patient"]', style: { "width": "32px", "height": "32px", "font-size": "11px", "font-weight": "bold" } },
      { selector: 'node[type="Recipe"]', style: { "shape": "round-rectangle", "width": "30px", "height": "18px" } },
      { selector: "edge", style: {
          "width": 1.2, "line-color": "#aab4c2", "target-arrow-color": "#aab4c2",
          "target-arrow-shape": "triangle", "arrow-scale": .8, "curve-style": "bezier",
          "label": "data(relation)", "font-size": "7px", "color": "#7a8696", "text-rotation": "autorotate",
          "text-background-color": "#ffffff", "text-background-opacity": .85, "text-background-padding": 1 } },
      { selector: ".dim", style: { "opacity": .13 } },
      { selector: ".hot", style: { "opacity": 1 } },
      { selector: "edge.hot", style: { "width": 2.4, "line-color": "#1abc9c", "target-arrow-color": "#1abc9c" } },
      { selector: "node.hot", style: { "border-width": 2, "border-color": "#1abc9c" } },
    ];
  }

  // Shared legend renderer (reasoning graph + KG explorer).
  function buildLegend(elId, typeSet, subtitle) {
    const order = Object.keys(TYPE_COLOR).filter((t) => typeSet.has(t))
      .concat([...typeSet].filter((t) => !TYPE_COLOR[t]));
    let h = subtitle ? `<div style="color:#8b98a8;margin-bottom:6px;font-size:11px">${subtitle}</div>` : "";
    order.forEach((t) => { h += `<div class="item"><span class="dot" style="background:${colorOf(t)}"></span>${t}</div>`; });
    $(elId).innerHTML = h;
  }

  const switchToTab = (name) => document.querySelector(`.tab[data-pane="${name}"]`).click();

  return {
    TYPE_COLOR, SHAPE, EMOJI,
    $, esc, splitList, colorOf, shapeOf, emojiOf, whiteFont,
    baseStyle, buildLegend, switchToTab,
    lastResult: null,   // the current RecommendResult, shared by graph/recommend/chat
  };
})();
