/* Recommendations tab: the manual profile form, the ranked recipe list, and
   the bridge into the reasoning graph. Also exposes helpers the chat module
   reuses (buildProfile / syncForm). */
NR.Recommend = (function () {
  const { $, splitList, colorOf } = NR;

  function buildProfile() {
    return {
      profile: {
        basic_info: { age: $("age").value, sex: $("sex").value, weight: $("weight").value },
        medical_info: { diagnosis: $("diagnosis").value, treatment_type: $("treatment").value,
                        current_symptoms: splitList($("symptoms").value) },
        dietary_info: { likes: splitList($("likes").value), dislikes: splitList($("dislikes").value),
                        allergies: splitList($("allergies").value) },
      },
      intent_symptoms: splitList($("symptoms").value),
      use_llm: $("llm").checked,
    };
  }

  // Mirror an extracted profile into the form, so the user sees what was understood.
  function syncForm(p) {
    if (!p) return;
    const b = p.basic_info || {}, m = p.medical_info || {}, d = p.dietary_info || {};
    const set = (id, v) => { if (v) $(id).value = v; };
    set("age", b.age); set("weight", b.weight); if (b.sex) $("sex").value = b.sex;
    set("diagnosis", m.diagnosis); set("treatment", m.treatment_type);
    if ((m.current_symptoms || []).length) $("symptoms").value = m.current_symptoms.join(", ");
    if ((d.likes || []).length) $("likes").value = d.likes.join(", ");
    if ((d.dislikes || []).length) $("dislikes").value = d.dislikes.join(", ");
    if ((d.allergies || []).length) $("allergies").value = d.allergies.join(", ");
  }

  async function run() {
    const btn = $("run"); btn.disabled = true; const old = btn.textContent;
    btn.innerHTML = '<span class="spinner"></span>reasoning…';
    try {
      const data = await NR.Api.recommend(buildProfile());
      if (data.error) { renderError(data.error); return; }
      renderRecs(data);
      NR.Graph.render(data);
    } catch (e) { renderError(e.message); }
    finally { btn.disabled = false; btn.textContent = old; }
  }

  function renderError(msg) {
    $("recs").innerHTML = `<div class="empty" style="color:#e57373">Error: ${msg}</div>`;
  }

  function chainHtml(nodes) {
    return nodes.map((n, i) => {
      const c = colorOf(n.type);
      const chip = `<span class="chip" style="border-color:${c}55"><span style="color:${c}">${n.label}</span><span class="ty">${n.type}</span></span>`;
      return i ? `<span class="arrow">▶</span>${chip}` : chip;
    }).join("");
  }

  function renderRecs(d) {
    const el = $("recs");
    let h = `<div class="summary"><b>${d.patient_summary || "—"}</b> · ${d.recommendations.length} recommendations`
      + `${d.blocked.length ? ` · ${d.blocked.length} blocked` : ""}`
      + ` · <span style="color:${d.llm_active ? "#1abc9c" : "#8b98a8"}">LLM ${d.llm_active ? "active" : "off"}</span></div>`;
    if (!d.recommendations.length) h += `<div class="empty">No recipes matched. Try other symptoms/likes.</div>`;
    d.recommendations.forEach((r, i) => {
      const priceBadge = r.price_mxn != null
        ? `<span class="badge price" title="${Math.round((r.price_coverage || 0) * 100)}% de ingredientes con precio${r.price_includes_estimates ? " (incl. estimaciones)" : ""}">$${r.price_mxn.toFixed(2)} MXN</span>`
        : "";
      const chainsLine = r.price_store_chains && r.price_store_chains.length
        ? `<div class="chains">Dónde comprar: ${r.price_store_chains.join(", ")}</div>`
        : "";
      h += `<div class="rec" data-i="${i}"><div class="top"><span class="badge">${r.score}</span>`
        + `${priceBadge}<span class="name">${r.recipe_name}</span></div>${chainsLine}`;
      r.top_paths.forEach((p) => { h += `<div class="path"><span class="pscore">${p.score}</span>${chainHtml(p.nodes)}</div>`; });
      h += `</div>`;
    });
    if (d.blocked.length) {
      h += `<div class="blocked"><h2 style="color:#8b98a8;font-size:12px;text-transform:uppercase">Blocked</h2>`;
      d.blocked.forEach((b) => { h += `<div class="rec"><div class="top"><span class="badge">✕</span>`
        + `<span class="name">${b.recipe_name}</span></div><div class="path">${b.reason}</div></div>`; });
      h += `</div>`;
    }
    el.innerHTML = h;
    el.querySelectorAll(".rec[data-i]").forEach((card) => card.onclick = () => {
      el.querySelectorAll(".rec").forEach((c) => c.classList.remove("sel"));
      card.classList.add("sel");
      NR.Graph.isolate(d.recommendations[+card.dataset.i]);
      NR.switchToTab("graph");
    });
  }

  function loadExample() {
    $("age").value = "3"; $("weight").value = "11"; $("sex").value = "male";
    $("diagnosis").value = "Tumor de Wilms"; $("treatment").value = "Quimioterapia";
    $("symptoms").value = "diarrea, falta de apetito";
    $("likes").value = "plátano"; $("dislikes").value = ""; $("allergies").value = "";
  }

  return { run, buildProfile, syncForm, loadExample };
})();
