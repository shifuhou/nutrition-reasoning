/* Per-recipe tool discovery and rendering. Tool descriptors and execution stay
   behind NR.Api so this module only owns the menu and result presentation. */
NR.Tools = (function () {
  const { $ } = NR;
  let descriptors = [], openMenu = null, menuCloser = null;

  const esc = (value) => String(value == null ? "" : value).replace(
    /[&<>"']/g,
    (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char],
  );

  async function init() {
    try {
      const data = await NR.Api.tools();
      descriptors = data.tools || [];
    } catch (e) {
      descriptors = [];
    }
  }

  function closeMenu() {
    if (menuCloser) {
      document.removeEventListener("click", menuCloser);
      menuCloser = null;
    }
    if (openMenu) {
      openMenu.remove();
      openMenu = null;
    }
  }

  function toggleMenu(card, recipe, patientSummary) {
    const host = card.querySelector(".tools");
    const wasOpenHere = openMenu && openMenu.parentNode === host;
    closeMenu();
    if (!host || wasOpenHere) return;

    const menu = document.createElement("div");
    menu.className = "toolsmenu";
    menu.onclick = (event) => event.stopPropagation();
    if (!descriptors.length) {
      menu.innerHTML = '<div class="mi"><span class="d">No tools available</span></div>';
    }
    descriptors.forEach((tool) => {
      const item = document.createElement("div");
      item.className = "mi";
      item.innerHTML = `<span class="ic">${tool.icon || "🔧"}</span><div><div>${esc(tool.label)}</div>`
        + `<div class="d">${esc(tool.description || "")}</div></div>`;
      item.onclick = () => {
        closeMenu();
        run(tool.name, recipe, patientSummary);
      };
      menu.appendChild(item);
    });
    host.appendChild(menu);
    openMenu = menu;
    menuCloser = (event) => {
      if (!menu.contains(event.target) && !host.contains(event.target)) closeMenu();
    };
    setTimeout(() => document.addEventListener("click", menuCloser), 0);
  }

  async function run(name, recipe, patientSummary) {
    NR.switchToTab("shop");
    const host = $("shop");
    host.innerHTML = `<div class="empty"><span class="spinner dark"></span> Loading goods for <b>${esc(recipe.recipe_name)}</b>…</div>`;
    try {
      const data = await NR.Api.runTool({
        tool: name,
        recipe_id: recipe.recipe_id,
        recipe_index: recipe.recipe_index,
        patient_summary: patientSummary || "",
      });
      if (data.error) {
        host.innerHTML = `<div class="empty" style="color:#e57373">Error: ${esc(data.error)}</div>`;
        return;
      }
      if (data.kind === "products") renderProducts(data);
      else host.innerHTML = `<div class="empty">No renderer for tool result: ${esc(data.kind)}</div>`;
    } catch (e) {
      host.innerHTML = `<div class="empty" style="color:#e57373">Error: ${esc(e.message)}</div>`;
    }
  }

  function productCard(product) {
    const price = product.price != null ? `$${Number(product.price).toFixed(2)}` : "—";
    const stars = product.rating != null
      ? `<span class="stars">★</span> ${product.rating}${product.num_reviews ? ` <span style="opacity:.65">(${product.num_reviews})</span>` : ""}`
      : "";
    const prepared = product.category === "prepared";
    const tag = prepared
      ? '<span class="tag tag-prepared">ready-made</span>'
      : '<span class="tag tag-ingredient">ingredient</span>';
    const thumbnail = product.image_url
      ? `<img src="${esc(product.image_url)}" alt="">`
      : (prepared ? "🍽️" : "🛒");
    const buy = product.product_url
      ? `<a class="buy" href="${esc(product.product_url)}" target="_blank" rel="noopener">View on Walmart →</a>`
      : "";
    return `<div class="good${product.in_stock ? "" : " oos"}"><div class="thumb">${thumbnail}</div>`
      + `<div class="body"><div class="gt">${esc(product.title)}</div>`
      + `<div class="meta"><span class="price">${price}</span>${stars ? `<span>${stars}</span>` : ""}${tag}</div></div>${buy}</div>`;
  }

  function renderProducts(result) {
    const host = $("shop"), data = result.data || {}, live = data.live;
    let html = `<div class="shop-head"><span class="rname">🛒 ${esc(data.recipe_name || result.title || "Shop")}</span>`
      + `<span class="src-badge ${live ? "src-live" : "src-demo"}">${live ? "WALMART · LIVE" : "DEMO DATA"}</span>`
      + `<span style="color:#8b98a8;font-size:12px">${data.total || 0} goods · finished products first</span></div>`;
    (result.notes || []).forEach((note) => { html += `<div class="shop-note">ℹ️ ${esc(note)}</div>`; });
    let any = false;
    (data.groups || []).forEach((group) => {
      if (!group.products || !group.products.length) return;
      any = true;
      html += `<div class="shop-group"><div class="gh">${esc(group.label)}`
        + `<span class="cnt">${group.products.length}</span></div><div class="goods">`;
      group.products.forEach((product) => { html += productCard(product); });
      html += "</div></div>";
    });
    if (!any) html += '<div class="empty">No goods found for this recipe.</div>';
    host.innerHTML = html;
  }

  return { init, toggleMenu, closeMenu };
})();
