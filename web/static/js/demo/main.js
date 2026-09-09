/* Demo page bootstrap: load the schema + tool registry, wire the chat column
   to the harness views (loop diagram, tool cards, mini graph). Loaded last. */
(function () {
  const { $ } = NR;

  async function boot() {
    NR.Loop.build();
    NR.DemoChat.init();
    NR.DemoChat.onEvent((ev) => {
      if (ev.type === "turn_start") { NR.Loop.reset(); NR.MiniGraph.reset(); return; }
      NR.Loop.on(ev); NR.Cards.on(ev); NR.MiniGraph.on(ev);
    });
    const d = await NR.Api.schema();
    if (!d.llm_available) { $("llm").disabled = true; $("llmLabel").textContent = "LLM (unavailable)"; }
    if (d.agent_loop_limits) NR.Loop.setLimits(d.agent_loop_limits);
    NR.DemoChat.setScenarios(d.demo_scenarios || [], d.chat_available);
    try { NR.Tools.render(await (await fetch("/api/tools")).json()); } catch (e) { console.error(e); }
  }
  boot();
})();
