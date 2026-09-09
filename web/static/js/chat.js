/* Chat controller. Streams NDJSON from /api/chat via NR.Api.chatStream and
   renders bubbles; recommendation events feed the reasoning graph and the
   profile is mirrored into the manual form. Conversation persists locally. */
NR.Chat = (function () {
  const { $ } = NR;
  const KEY = "nr_chat";
  let messages = [], profile = {}, busy = false, available = true;
  // Last search_and_score payload, echoed back next turn so follow-up tools
  // (get_reasoning_path / check_price) can reuse it without re-searching.
  let lastSearch = null;

  const logEl = () => $("chatlog");
  const scroll = () => { logEl().scrollTop = logEl().scrollHeight; };
  const esc = (s) => { const d = document.createElement("div"); d.textContent = s ?? ""; return d.innerHTML; };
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
    bubble("bot", md("👋 Hi! Tell me about the patient — age, diagnosis, symptoms, and "
      + "what they like to eat — and I'll suggest recipes **with the reasoning** behind them.\n\n"
      + "_e.g. “Mi hija de 6 años con leucemia tiene náuseas y mucositis, le gusta el arroz.”_"));
  }
  function renderHistory() {
    logEl().innerHTML = "";
    if (!messages.length) { greeting(); return; }
    messages.forEach((m) => bubble(m.role === "user" ? "user" : "bot",
      m.role === "user" ? esc(m.content) : md(m.content)));
  }

  // Compact recipe cards inside a bot bubble; click jumps to the reasoning graph.
  function recCards(data) {
    const wrap = document.createElement("div"); wrap.className = "reccards";
    (data.recommendations || []).slice(0, 5).forEach((r) => {
      const p = (r.top_paths && r.top_paths[0]) ? r.top_paths[0].nodes : [];
      const why = p.slice(1, -1).map((n) => n.label).join(" › ");
      const priceBadge = r.price_mxn != null
        ? `<span class="badge price" title="${Math.round((r.price_coverage || 0) * 100)}% de ingredientes con precio${r.price_includes_estimates ? " (incl. estimaciones)" : ""}">$${r.price_mxn.toFixed(2)} MXN</span>`
        : "";
      const c = document.createElement("div"); c.className = "reccard";
      c.innerHTML = `<span class="badge">${r.score}</span>${priceBadge}<span>${esc(r.recipe_name)}</span>`
        + (why ? `<span class="rc-why">${esc(why)}</span>` : "");
      c.onclick = () => { NR.Graph.isolate(r); NR.switchToTab("graph"); };
      wrap.appendChild(c);
    });
    return wrap;
  }
  function seeGraphBtn() {
    const b = document.createElement("button"); b.className = "seegraph";
    b.textContent = "🔎 See reasoning graph"; b.onclick = () => NR.switchToTab("graph");
    return b;
  }

  function setBusy(b) { busy = b; $("chatsend").disabled = b; $("chatinput").disabled = b || !available; }

  async function send() {
    if (busy || !available) return;
    const text = $("chatinput").value.trim();
    if (!text) return;
    // The form is the source of truth: read it fresh right before sending, so
    // any manual edit since the last turn is what the model actually sees.
    // syncForm() below already writes everything the model learns back into
    // these same fields, so reading them here closes the loop -- edits are
    // never silently ignored, and facts learned from conversation persist
    // across turns without the two ever going out of sync.
    profile = NR.Recommend.buildProfile().profile;
    $("chatinput").value = ""; autoGrow();
    messages.push({ role: "user", content: text }); bubble("user", esc(text)); save();
    setBusy(true);
    const status = bubble("status", '<span class="dots"><i></i><i></i><i></i></span><span class="stx">Thinking…</span>');
    let recs = null;

    const on = (ev) => {
      if (ev.type === "status") { status.querySelector(".stx").textContent = ev.text; scroll(); }
      else if (ev.type === "profile") { profile = ev.profile; NR.Recommend.syncForm(profile); save(); }
      else if (ev.type === "recommendations") { recs = ev.data; NR.Graph.render(ev.data); if (ev.tool === "search_and_score") { lastSearch = ev.data; save(); } }
      // TEMP (remove after testing): surfaces a real structured-output retry
      // if one actually fires during live chat, instead of it being invisible.
      else if (ev.type === "debug" && ev.stage !== "agent_loop_summary") {
        const cls = "debug" + (ev.ok ? "" : " fail");
        const text = ev.ok
          ? `[attempt ${ev.attempt}] ✅ valid JSON — parsed successfully`
          : `[attempt ${ev.attempt}] ❌ ${esc(ev.error)} — retrying…`;
        bubble(cls, text);
      }
      // Agent-loop tracker: how many of the loop's own rounds this turn
      // actually used, and which stopping-policy guard ended it (or
      // "final_answer" if the model just decided it was done). One line,
      // persists in the transcript instead of vanishing with the status bubble.
      else if (ev.type === "debug" && ev.stage === "agent_loop_summary") {
        bubble("debug summary", `🔁 ${ev.iterations_used}/${ev.max_iterations} step(s) · `
          + `${ev.tool_calls_used}/${ev.max_tool_calls} tool call(s) · stopped: ${ev.stop_reason}`);
      }
      else if (ev.type === "message") {
        messages.push({ role: "assistant", content: ev.text }); save();
        const b = bubble("bot", md(ev.text));
        if (recs && (recs.recommendations || []).length) { b.appendChild(recCards(recs)); b.appendChild(seeGraphBtn()); }
      }
      else if (ev.type === "error") { bubble("error", esc(ev.text)); }
    };

    try {
      await NR.Api.chatStream({ messages, profile, use_llm: $("llm").checked, last_search_result: lastSearch }, on);
    } catch (e) { on({ type: "error", text: e.message }); }
    finally { status.remove(); setBusy(false); $("chatinput").focus(); }
  }

  // Credential-free demo of the structured-output retry mechanism
  // (reasoning.llm.complete_structured) — drives a scripted fake model
  // through the real retry code, so it's visible with no AWS/DeepSeek
  // credentials configured yet.
  async function runRetryDemo(scenario) {
    if (busy) return;
    setBusy(true);
    const status = bubble("status", '<span class="dots"><i></i><i></i><i></i></span><span class="stx">Simulating…</span>');
    const on = (ev) => {
      if (ev.type === "status") { status.querySelector(".stx").textContent = ev.text; scroll(); }
      else if (ev.type === "debug") {
        const cls = "debug" + (ev.ok ? "" : " fail");
        const text = ev.ok
          ? `[attempt ${ev.attempt}] ✅ valid JSON — parsed successfully`
          : `[attempt ${ev.attempt}] ❌ ${esc(ev.error)} — retrying with the error fed back into the next prompt…`;
        bubble(cls, text);
      }
      else if (ev.type === "message") { bubble("bot", md(ev.text)); }
      else if (ev.type === "error") { bubble("error", esc(ev.text)); }
    };
    try { await NR.Api.retryDemoStream(scenario, on); }
    catch (e) { on({ type: "error", text: e.message }); }
    finally { status.remove(); setBusy(false); }
  }

  function autoGrow() {
    const t = $("chatinput"); t.style.height = "auto";
    t.style.height = Math.min(t.scrollHeight, 150) + "px";
  }

  function setAvailable(a) {
    available = a;
    if (!a) {
      $("chatinput").disabled = true; $("chatsend").disabled = true;
      $("chatinput").placeholder = "Chat needs Bedrock credentials in .env";
    }
  }

  function init() {
    load(); renderHistory();
    $("chatsend").onclick = send;
    $("chatinput").addEventListener("input", autoGrow);
    $("chatinput").addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
    });
    // Retry demo buttons work with no LLM credentials at all — they drive a
    // scripted fake model through the real retry code in reasoning/llm.py.
    $("retrydemo-recover").onclick = () => runRetryDemo("recover");
    $("retrydemo-exhaust").onclick = () => runRetryDemo("exhaust");
  }

  return { init, setAvailable };
})();
