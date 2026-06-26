/* The only module that talks to the backend. Every network call lives here,
   so the front/back boundary is a single small surface. */
NR.Api = (function () {
  async function schema() {
    return (await fetch("/api/schema")).json();
  }

  async function kg(includeRecipes) {
    return (await fetch("/api/kg" + (includeRecipes ? "?include_recipes=true" : ""))).json();
  }

  async function recommend(payload) {
    const r = await fetch("/api/recommend", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return r.json();
  }

  async function tools() {
    return (await fetch("/api/tools")).json();
  }

  async function runTool(payload) {
    const r = await fetch("/api/tools/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return r.json();
  }

  /* Stream a chat turn. Parses the NDJSON body line by line and calls
     onEvent(event) for each JSON event as it arrives. */
  async function chatStream(payload, onEvent) {
    const resp = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const reader = resp.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let nl;
      while ((nl = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, nl).trim();
        buf = buf.slice(nl + 1);
        if (line) { try { onEvent(JSON.parse(line)); } catch (e) { /* ignore partial */ } }
      }
    }
  }

  return { schema, kg, recommend, tools, runTool, chatStream };
})();
