/* Chat column for the demo page. Same transcript behaviour as the main
   page's chat.js (bubbles, markdown, retry-debug lines, recommendation
   cards, local persistence) plus: scenario selection, cross-turn echo of the
   last search result, and fan-out of every event to the harness views.

   Presentation pacing: the backend streams a whole turn as fast as the model
   answers, but the audience needs time at each stage. Events are therefore
   queued and replayed one at a time; every `phase` event (a new node on the
   loop diagram) pauses the replay until "Next ▶" (or Space) is pressed. The
   node's marquee keeps running while paused, so the pause reads as "we are
   here", not as a freeze. */
NR.DemoChat = (function () {
  const { $, esc } = NR;
  const KEY = "nr_demo_chat";
  let messages = [], profile = {}, lastSearch = null, busy = false, liveAvailable = false;
  const listeners = [];

  const logEl = () => $("chatlog");
  const scroll = () => { logEl().scrollTop = logEl().scrollHeight; };
  const md = (s) => { try { return marked.parse(s || "", { gfm: true, breaks: true }); } catch (e) { return esc(s); } };

  function save() { try { localStorage.setItem(KEY, JSON.stringify({ messages, profile, lastSearch })); } catch (e) {} }
  function load() {
    try { const d = JSON.parse(localStorage.getItem(KEY) || "{}"); messages = d.messages || []; profile = d.profile || {}; lastSearch = d.lastSearch || null; }
    catch (e) { messages = []; profile = {}; lastSearch = null; }
  }

  function bubble(cls, html) {
    const el = document.createElement("div");
    el.className = "msg " + cls; el.innerHTML = html;
    logEl().appendChild(el); scroll();
    return el;
  }

  function greeting() {
    bubble("bot", md("👋 Pick a **scripted scenario** (runs with no model credentials — the model is "
      + "replayed, every tool runs for real) or **Live LLM**, then send. Watch the loop on the right."));
  }

  function recCards(data) {
    const wrap = document.createElement("div"); wrap.className = "reccards";
    (data.recommendations || []).slice(0, 5).forEach((r) => {
      const p = (r.top_paths && r.top_paths[0]) ? r.top_paths[0].nodes : [];
      const why = p.slice(1, -1).filter((n) => n.type !== "Price").map((n) => n.label).join(" › ");
      const price = r.price_mxn != null ? `<span class="badge price">$${r.price_mxn.toFixed(2)} MXN</span>` : "";
      const c = document.createElement("div"); c.className = "reccard";
      c.innerHTML = `<span class="badge">${r.score}</span>${price}<span>${esc(r.recipe_name)}</span>`
        + (why ? `<span class="rc-why">${esc(why)}</span>` : "");
      c.onclick = () => NR.MiniGraph.show({ recommendations: [r], context_nodes: [], context_edges: [] }, "get_reasoning_path");
      wrap.appendChild(c);
    });
    return wrap;
  }

  function renderHistory() {
    logEl().innerHTML = "";
    if (!messages.length) { greeting(); return; }
    messages.forEach((m) => bubble(m.role === "user" ? "user" : "bot", m.role === "user" ? esc(m.content) : md(m.content)));
  }

  function setBusy(b) { busy = b; $("chatsend").disabled = b; $("chatinput").disabled = b; $("scenario").disabled = b; }

  // ---- step-by-step replay of the event stream ----
  let queue = [], waiting = false, apply = null;
  function drain() {
    if (waiting) return;
    while (queue.length) {
      const ev = queue.shift();
      apply(ev);
      if (ev.type === "phase") { waiting = true; $("nextstep").disabled = false; return; }
    }
  }
  function enqueue(ev) { queue.push(ev); drain(); }
  function next() {
    if (!waiting) return;
    waiting = false; $("nextstep").disabled = true; drain();
  }
  function autoGrow() { const t = $("chatinput"); t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 140) + "px"; }
  function emit(ev) { listeners.forEach((fn) => { try { fn(ev); } catch (e) { console.error(e); } }); }

  async function send() {
    if (busy) return;
    const text = $("chatinput").value.trim();
    if (!text) return;
    const scenario = $("scenario").value || null;
    if (!scenario && !liveAvailable) { bubble("error", "Live LLM needs credentials in .env — pick a scripted scenario."); return; }
    profile = NR.Recommend.buildProfile().profile;
    $("chatinput").value = ""; autoGrow();
    messages.push({ role: "user", content: text }); bubble("user", esc(text)); save();
    setBusy(true);
    emit({ type: "turn_start" });
    const status = bubble("status", '<span class="dots"><i></i><i></i><i></i></span><span class="stx">Thinking…</span>');
    let recs = null;

    const on = (ev) => {
      if (ev.type === "stream_end") { status.remove(); setBusy(false); $("chatinput").focus(); return; }
      emit(ev);
      if (ev.type === "status") { status.querySelector(".stx").textContent = ev.text; scroll(); }
      else if (ev.type === "profile") { profile = ev.profile; NR.Recommend.syncForm(profile); save(); }
      else if (ev.type === "recommendations") { recs = ev.data; if (ev.tool === "search_and_score") { lastSearch = ev.data; save(); } }
      else if (ev.type === "debug" && ev.stage === "read") {
        bubble("debug" + (ev.ok ? "" : " fail"), ev.ok
          ? `[read · attempt ${ev.attempt}] ✅ valid JSON`
          : `[read · attempt ${ev.attempt}] ❌ ${esc(ev.error)} — retrying…`);
      }
      else if (ev.type === "debug" && ev.stage === "agent_loop_summary") {
        bubble("debug summary", `🔁 ${ev.iterations_used}/${ev.max_iterations} step(s) · `
          + `${ev.tool_calls_used}/${ev.max_tool_calls} tool call(s) · stopped: ${ev.stop_reason}`);
      }
      else if (ev.type === "phase" && ev.phase === "routing") {
        bubble("phase", `↪ routed as <b>${esc(ev.intent)}</b>${(ev.intent_symptoms || []).length ? " · symptoms: " + esc(ev.intent_symptoms.join(", ")) : ""}`);
      }
      else if (ev.type === "message") {
        messages.push({ role: "assistant", content: ev.text }); save();
        const b = bubble("bot", md(ev.text));
        if (recs && (recs.recommendations || []).length) b.appendChild(recCards(recs));
      }
      else if (ev.type === "error") { bubble("error", esc(ev.text)); }
    };

    // Everything goes through the paced queue; the stream itself may finish
    // long before the audience has stepped through it.
    apply = on; queue = []; waiting = false; $("nextstep").disabled = true;
    try {
      await NR.Api.chatStream({ messages, profile, use_llm: $("llm").checked, scenario, last_search_result: lastSearch }, enqueue);
    } catch (e) { enqueue({ type: "error", text: e.message }); }
    finally { enqueue({ type: "stream_end" }); }
  }

  function clear() {
    messages = []; profile = {}; lastSearch = null; save(); renderHistory();
    queue = []; waiting = false; $("nextstep").disabled = true;
    emit({ type: "turn_start" });
  }

  function setScenarios(list, chatAvailable) {
    liveAvailable = !!chatAvailable;
    const sel = $("scenario"); sel.innerHTML = "";
    list.forEach((s) => { const o = document.createElement("option"); o.value = s.name; o.textContent = `▶ ${s.title}`; o.dataset.msg = s.user_message; sel.appendChild(o); });
    const live = document.createElement("option"); live.value = ""; live.textContent = liveAvailable ? "🤖 Live LLM" : "🤖 Live LLM (needs .env)";
    live.disabled = !liveAvailable; sel.appendChild(live);
    sel.onchange = () => { const o = sel.selectedOptions[0]; if (o && o.dataset.msg) { $("chatinput").value = o.dataset.msg; autoGrow(); } };
    sel.onchange();
  }

  function init() {
    load(); renderHistory();
    $("chatsend").onclick = send;
    $("chatinput").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } });
    $("chatinput").addEventListener("input", autoGrow);
    $("clearchat").onclick = clear;
    $("nextstep").onclick = next;
    document.addEventListener("keydown", (e) => {
      if (e.key === " " && waiting && !/^(TEXTAREA|INPUT|SELECT)$/.test(document.activeElement.tagName)) { e.preventDefault(); next(); }
    });
  }

  return { init, setScenarios, onEvent: (fn) => listeners.push(fn) };
})();
