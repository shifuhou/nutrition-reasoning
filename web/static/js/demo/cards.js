/* Tool-call cards in the transcript: one per tool_call event, filled in by
   the matching tool_result (by call_id). Cards stay in the log so the whole
   turn's tool activity remains readable after the animation is over. */
NR.Cards = (function () {
  const { $, esc } = NR;
  const cards = new Map();

  function add(ev) {
    const el = document.createElement("div");
    el.className = "toolcard"; el.dataset.callId = ev.call_id;
    el.innerHTML = `<div class="head"><span class="spin"></span>🔧 <span class="tname">${esc(ev.tool)}</span>`
      + `<span class="st">calling…</span></div>`
      + `<pre>${esc(JSON.stringify(ev.args || {}, null, 2))}</pre>`;
    $("chatlog").appendChild(el); cards.set(ev.call_id, el);
    $("chatlog").scrollTop = $("chatlog").scrollHeight;
    NR.Tools && NR.Tools.highlight(ev.tool);
    return el;
  }

  function finish(ev) {
    const el = cards.get(ev.call_id); if (!el) return;
    el.classList.add(ev.ok ? "ok" : "err");
    const spin = el.querySelector(".spin"); if (spin) spin.remove();
    el.querySelector(".st").textContent = ev.ok ? "✓ result" : "✗ error";
    const res = document.createElement("div"); res.className = "res";
    res.textContent = ev.ok ? (ev.summary || "(empty)") : `error: ${ev.error}`;
    el.appendChild(res);
    $("chatlog").scrollTop = $("chatlog").scrollHeight;
    NR.Tools && NR.Tools.highlight(null);
  }

  // A call the stopping policy refused (budget, repeated call) never gets a
  // tool_result, so close its card with the stop reason instead.
  function block(ev) {
    for (const el of cards.values()) {
      if (el.querySelector(".spin")) {
        el.classList.add("err");
        el.querySelector(".spin").remove();
        el.querySelector(".st").textContent = `✗ blocked: ${ev.stop_reason}`;
        const res = document.createElement("div"); res.className = "res";
        res.textContent = `Not executed — the loop's stopping policy ended the turn (${ev.stop_reason}).`;
        el.appendChild(res);
      }
    }
    NR.Tools && NR.Tools.highlight(null);
  }

  function on(ev) {
    if (ev.type !== "phase") return;
    if (ev.phase === "tool_call") add(ev);
    else if (ev.phase === "tool_exec") { const el = cards.get(ev.call_id); if (el) el.querySelector(".st").textContent = "running…"; }
    else if (ev.phase === "tool_result") finish(ev);
    else if (ev.phase === "loop_check" && !ev.continue) block(ev);
  }

  return { on };
})();
