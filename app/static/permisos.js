// Permisos: qué áreas gestiona cada usuario del portal (solo admin del portal).
// Usa $, $$, esc, api, avisar, fallo, nada y fechaCorta de index.html.
(() => {
  let areas = [];

  function pintar(d) {
    areas = d.areas;
    const CORTO = { fuentes: "Fuentes", cotizaciones: "Correcciones", tarifario: "Tarifario", compradores: "Compradores", configuracion: "Configuración" };
    $("#pm-cab").innerHTML = `<tr><th>Usuario</th>${areas.map((a) => `<th class="pm-c-area" title="${esc(a.nombre)}">${esc(CORTO[a.clave] || a.nombre)}</th>`).join("")}<th class="ocultar-movil">Último ingreso</th></tr>`;
    $("#pm-areas").innerHTML = areas.map((a) => `<li><strong>${esc(CORTO[a.clave] || a.clave)}:</strong> ${esc(a.nombre)}</li>`).join("");
    $("#pm-lista").innerHTML = d.usuarios.length ? d.usuarios.map((u) => {
      const soyYo = u.id === yo.id;
      return `<tr data-id="${esc(u.id)}">
        <td><strong>${esc(u.nombre || u.email)}</strong>${soyYo ? ' <span class="rv-chip rv-chip--tint">Vos</span>' : ""}<small class="pm-mail">${esc(u.email || "")}</small></td>
        ${areas.map((a) => `<td class="pm-c-area"><label class="pm-check"><input type="checkbox" value="${a.clave}"${u.permisos.includes(a.clave) ? " checked" : ""}
          aria-label="${esc(a.nombre)} para ${esc(u.nombre || u.email)}"></label></td>`).join("")}
        <td class="ocultar-movil im-fecha rv-num">${esc(fechaCorta(u.ultimo_acceso)) || nada}</td>
      </tr>`;
    }).join("") : `<tr><td colspan="${areas.length + 2}" class="rv-meta">Todavía no entró nadie.</td></tr>`;
    $$("#pm-lista tr[data-id]").forEach((tr) => tr.onchange = async (e) => {
      const permisos = [...tr.querySelectorAll("input:checked")].map((i) => i.value);
      try {
        await api(`/api/permisos/${encodeURIComponent(tr.dataset.id)}`, { method: "PUT", json: { permisos } });
        avisar("Permisos guardados. Se aplican en su próximo pedido a la app.");
      } catch (err) { e.target.checked = !e.target.checked; fallo(err); }
    });
  }

  window.cargarPermisos = async () => {
    try { pintar(await api("/api/permisos")); } catch (e) { fallo(e); }
  };
})();
