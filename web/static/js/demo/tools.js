/* Registered-tools panel (right column, bottom): the three shapes of one
   tool contract — the harness's neutral dict (web/tool.py) and the two
   native wire formats it becomes (Anthropic tool_use, OpenAI function). The
   tool currently being called is outlined while its card is pending. */
NR.Tools = (function () {
  const { $, esc } = NR;

  function render(tools) {
    const el = $("toolreg"); el.innerHTML = "";
    tools.forEach((t) => {
      const n = t.neutral, req = (n.input_schema.required || []).join(", ");
      const d = document.createElement("details"); d.className = "treg"; d.dataset.tool = n.name;
      d.innerHTML = `<summary>🔧 ${esc(n.name)}<span class="req">args: ${esc(req) || "none"}</span></summary>`
        + `<div class="desc">${esc(n.description)}</div>`
        + `<div class="fmt"><button data-f="neutral" class="on">neutral</button><button data-f="anthropic">Anthropic tool_use</button><button data-f="openai">OpenAI function</button></div>`
        + `<pre>${esc(JSON.stringify(n, null, 2))}</pre>`;
      d.querySelectorAll(".fmt button").forEach((b) => b.onclick = () => {
        d.querySelectorAll(".fmt button").forEach((x) => x.classList.remove("on")); b.classList.add("on");
        d.querySelector("pre").textContent = JSON.stringify(t[b.dataset.f], null, 2);
      });
      el.appendChild(d);
    });
  }

  function highlight(name) {
    document.querySelectorAll(".treg").forEach((d) => d.classList.toggle("hot", d.dataset.tool === name));
  }

  return { render, highlight };
})();
