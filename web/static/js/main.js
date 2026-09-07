/* App bootstrap: wire the tabs, load the schema, init the modules, and run an
   initial recommendation so the manual tabs are populated. Loaded last. */
(function () {
  const { $ } = NR;

  // Tab switching + per-tab lazy work (graphs need a visible container).
  document.querySelectorAll(".tab").forEach((t) => t.onclick = () => {
    document.querySelectorAll(".tab").forEach((x) => x.classList.remove("active"));
    document.querySelectorAll(".pane").forEach((x) => x.classList.remove("active"));
    t.classList.add("active");
    $("pane-" + t.dataset.pane).classList.add("active");
    if (t.dataset.pane === "graph") NR.Graph.onShow();
    if (t.dataset.pane === "kg") NR.KG.onShow();
  });

  // Recommendations tab controls.
  $("run").onclick = NR.Recommend.run;
  $("ex2").onclick = NR.Recommend.loadExample;

  // Reasoning graph toolbar.
  $("showAll").onclick = NR.Graph.showAll;
  $("fit").onclick = NR.Graph.fit;

  // KG explorer toolbar.
  $("kgFit").onclick = NR.KG.fit;
  $("kgRecipes").onclick = NR.KG.toggleRecipes;
  $("kgClinical").onclick = NR.KG.toggleClinical;

  async function loadSchema() {
    const d = await NR.Api.schema();
    if (!d.llm_available) { $("llm").disabled = true; $("llmLabel").textContent = "LLM (unavailable)"; }
    NR.Chat.setAvailable(!!d.chat_available);
    NR.Meta.render(d);
  }

  // Boot.
  NR.Chat.init();
  loadSchema();
  NR.Recommend.run(false); // warm up the recs tab without yanking focus off Chat
})();
