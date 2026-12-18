// Compradores de granos: agenda con filtros inteligentes (texto, grano, tipo y ubicación).
// Usa $, $$, esc, api, avisar, fallo, icono y yo de index.html.
(() => {
  let lista = [], granos = [], cargado = false;
  const F = { q: "", granos: [], tipo: "todos", ubic: [] };  // ubic: [{clave, nombre}]
  try { Object.assign(F, JSON.parse(localStorage.getItem("cg-filtros") || "{}")); } catch { /* sin storage */ }
  const guardarF = () => { try { localStorage.setItem("cg-filtros", JSON.stringify(F)); } catch { /* sin storage */ } };
  const esAdmin = () => !!(yo && yo.es_admin);

  // Sin acentos ni mayúsculas, signos como espacio: "Cañuelas" → "canuelas".
  const norm = (t) => (t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^a-z0-9ñ]+/g, " ").trim();
  // Cada palabra buscada tiene que estar: como comienzo de una palabra, o
  // (desde 3 letras) en cualquier parte. "mol cañ" → Molino Cañuelas.
  function coincide(texto, q) {
    const palabras = texto.split(" "), junto = texto.replace(/ /g, "");
    return norm(q).split(" ").filter(Boolean).every((w) => palabras.some((p) => p.startsWith(w)) || (w.length >= 3 && junto.includes(w)));
  }
  const esCorredor = (c) => norm(c.ubicacion) === "corredor";
  // "9 de julio" → "9 de Julio", "junin" → "Junin"; lo que ya trae mayúsculas (PGSM) queda igual.
  const MINUS = new Set(["de", "del", "la", "las", "los", "y"]);
  const capital = (t) => t.split(/\s+/).map((w, i) => (i > 0 && MINUS.has(w) ? w : w.charAt(0).toUpperCase() + w.slice(1))).join(" ");
  // "Alberti/ Giles / Navarro" → localidades sueltas para el filtro.
  function localidades(c) {
    if (esCorredor(c)) return [];
    return (c.ubicacion || "").split(/\/|,|\by\b|;/).map((x) => x.trim()).filter((x) => x && norm(x) !== "puertos")
      .map((x) => ({ clave: norm(x), nombre: capital(x) }));
  }
  const textoDe = (c) => norm([c.empresa, c.ubicacion, c.contacto1, c.contacto2, c.observaciones, c.granos.join(" ")].join(" "));

  function filtrar() {
    const ub = new Set(F.ubic.map((x) => x.clave));
    return lista.filter((c) =>
      (!F.q || coincide(c._t, F.q))
      && (!F.granos.length || c.granos.some((g) => F.granos.includes(g)))
      && (F.tipo === "todos" || (F.tipo === "corredores") === esCorredor(c))
      && (!ub.size || c._loc.some((l) => ub.has(l.clave))));
  }

  // ---- Teléfonos: enlace para llamar y botón de WhatsApp ----
  const RE_TEL = /\+?\d[\d\s\-().]{7,}\d/g;
  function wa(digitos) {
    if (digitos.startsWith("54")) return digitos;
    if (digitos.startsWith("0")) digitos = digitos.slice(1);
    return digitos.length === 10 ? "549" + digitos : digitos;
  }
  function contacto(t) {
    if (!t) return "";
    let html = "", ultimo = 0, tels = [];
    for (const m of t.matchAll(RE_TEL)) {
      const d = m[0].replace(/\D/g, "");
      if (d.length < 10) continue;
      html += esc(t.slice(ultimo, m.index)) + `<a class="cg-tel rv-num" href="tel:+${wa(d)}">${esc(m[0].trim())}</a>`;
      ultimo = m.index + m[0].length;
      tels.push(wa(d));
    }
    html += esc(t.slice(ultimo));
    html = html.replace(/\(\s*(<a[^>]*>[^<]*<\/a>)\s*\)/g, "$1").replace(/\n/g, "<br>");
    const botones = tels.map((n) => `<a class="rv-btn rv-btn--secundario cg-wa" href="https://wa.me/${n}" target="_blank" rel="noopener" title="WhatsApp +${n}">${icono("chat", 16)}<span>WhatsApp</span></a>`).join("");
    return `<div class="cg-contacto"><span class="cg-contacto-ico">${icono("perfil", 16)}</span><div><div>${html}</div>${botones ? `<div class="cg-wa-fila">${botones}</div>` : ""}</div></div>`;
  }

  function tarjeta(c) {
    const ubic = esCorredor(c) ? '<span class="rv-chip rv-chip--neutro">Corredor</span>'
      : c._loc.map((l) => `<span class="rv-chip rv-chip--neutro cg-ubic-chip">${esc(l.nombre)}</span>`).join("");
    return `<article class="rv-card cg-tarjeta">
      <header class="cg-cab">
        <h3>${esc(c.empresa)}</h3>
        ${esAdmin() ? `<button type="button" class="rv-btn rv-btn--fantasma cg-editar" data-id="${c.id}" aria-label="Editar ${esc(c.empresa)}">${icono("lapiz", 16)}</button>` : ""}
      </header>
      <div class="cg-chips">${ubic}${c.granos.map((g) => `<span class="rv-chip rv-chip--tint">${esc(g)}</span>`).join("")}</div>
      ${contacto(c.contacto1)}${contacto(c.contacto2)}
      ${c.observaciones ? `<p class="cg-obs">${esc(c.observaciones)}</p>` : ""}
    </article>`;
  }

  function pintarFiltros() {
    $("#cg-granos").innerHTML = `<button type="button" data-g="" aria-pressed="${!F.granos.length}">Todos</button>` +
      granos.filter((g) => lista.some((c) => c.granos.includes(g)))
        .map((g) => `<button type="button" data-g="${esc(g)}" aria-pressed="${F.granos.includes(g)}">${esc(g)}</button>`).join("");
    $("#cg-tipos").innerHTML = [["todos", "Todos"], ["compradores", "Compradores"], ["corredores", "Corredores"]]
      .map(([v, n]) => `<button type="button" data-t="${v}" aria-pressed="${F.tipo === v}">${n}</button>`).join("");
    $("#cg-ubic-chips").innerHTML = F.ubic.map((x) =>
      `<span class="rv-chip md-dest-chip">${esc(x.nombre)}<button type="button" data-quitar="${esc(x.clave)}" aria-label="Quitar ${esc(x.nombre)}">×</button></span>`).join("");
  }

  function pintar() {
    pintarFiltros();
    const filas = filtrar();
    const hay = F.q || F.granos.length || F.tipo !== "todos" || F.ubic.length;
    $("#cg-limpiar").classList.toggle("oculto", !hay);
    $("#cg-conteo").textContent = !lista.length ? "" : hay ? `${filas.length} de ${lista.length}` : `${lista.length} en la agenda`;
    $("#cg-lista").innerHTML = filas.length ? filas.map(tarjeta).join("")
      : `<div class="rv-card cg-vacio rv-meta">${lista.length ? "Ningún comprador coincide con los filtros."
        : esAdmin() ? "Todavía no hay compradores: importá la planilla desde Configuración (abajo) o agregalos a mano." : "Todavía no hay compradores cargados."}</div>`;
    $$(".cg-editar").forEach((b) => b.onclick = () => abrir(lista.find((c) => c.id === Number(b.dataset.id))));
  }

  async function cargar() {
    let d;
    try { d = await api("/api/compradores"); } catch (e) { return fallo(e); }
    granos = d.granos;
    lista = d.compradores.map((c) => ({ ...c, _t: textoDe(c), _loc: localidades(c) }));
    if (!cargado) $("#cg-q").value = F.q;
    cargado = true;
    pintar();
  }
  window.cargarCompradores = cargar;

  // ---- Eventos de filtros ----
  let espera = null;
  const leerQ = () => { clearTimeout(espera); F.q = $("#cg-q").value.trim(); guardarF(); };
  $("#cg-q").oninput = () => { clearTimeout(espera); espera = setTimeout(() => { leerQ(); pintar(); }, 120); };
  $("#cg-granos").onclick = (e) => {
    const b = e.target.closest("button[data-g]"); if (!b) return;
    const g = b.dataset.g;
    leerQ();
    F.granos = !g ? [] : F.granos.includes(g) ? F.granos.filter((x) => x !== g) : [...F.granos, g];
    guardarF(); pintar();
  };
  $("#cg-tipos").onclick = (e) => { const b = e.target.closest("button[data-t]"); if (!b) return; leerQ(); F.tipo = b.dataset.t; guardarF(); pintar(); };
  $("#cg-limpiar").onclick = () => { Object.assign(F, { q: "", granos: [], tipo: "todos", ubic: [] }); $("#cg-q").value = ""; guardarF(); pintar(); };

  // Ubicación: autocompletar con varias elegidas a la vez (como Destinos en Mercado diario).
  function todasLasUbic() {
    const m = new Map();
    lista.forEach((c) => c._loc.forEach((l) => { const x = m.get(l.clave) || { ...l, n: 0 }; x.n++; m.set(l.clave, x); }));
    return [...m.values()].sort((a, b) => a.nombre.localeCompare(b.nombre, "es"));
  }
  function sugerir() {
    const q = $("#cg-ubic").value, ul = $("#cg-ubic-sug");
    const elegidas = new Set(F.ubic.map((x) => x.clave));
    const ops = todasLasUbic().filter((u) => !elegidas.has(u.clave) && (!q.trim() || coincide(u.clave, q)));
    if (!ops.length || document.activeElement !== $("#cg-ubic")) { ul.classList.add("oculto"); ul.innerHTML = ""; $("#cg-ubic").setAttribute("aria-expanded", "false"); return; }
    ul.innerHTML = ops.slice(0, 15).map((u, i) => `<li role="option" id="cg-sug-${i}" data-clave="${esc(u.clave)}" data-nombre="${esc(u.nombre)}"${i === 0 && q.trim() ? ' class="md-sug--activa"' : ""}>
      <span>${esc(u.nombre)}</span><small>${u.n} ${u.n === 1 ? "comprador" : "compradores"}</small></li>`).join("");
    ul.classList.remove("oculto");
    $("#cg-ubic").setAttribute("aria-expanded", "true");
  }
  function elegirUbic(clave, nombre) {
    leerQ();
    if (!F.ubic.some((x) => x.clave === clave)) F.ubic.push({ clave, nombre });
    $("#cg-ubic").value = ""; guardarF(); pintar(); sugerir();
  }
  $("#cg-ubic").oninput = sugerir;
  $("#cg-ubic").onfocus = sugerir;
  $("#cg-ubic").onblur = () => setTimeout(sugerir, 150);
  $("#cg-ubic").onkeydown = (e) => {
    const lis = [...$$("#cg-ubic-sug li")], i = lis.findIndex((li) => li.classList.contains("md-sug--activa"));
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault(); if (!lis.length) return;
      const j = e.key === "ArrowDown" ? (i + 1) % lis.length : (i - 1 + lis.length) % lis.length;
      lis.forEach((li, k) => li.classList.toggle("md-sug--activa", k === j));
    } else if (e.key === "Enter") {
      e.preventDefault(); const li = lis[i >= 0 ? i : 0]; if (li) elegirUbic(li.dataset.clave, li.dataset.nombre);
    } else if (e.key === "Backspace" && !e.target.value && F.ubic.length) {
      F.ubic.pop(); guardarF(); pintar();
    } else if (e.key === "Escape") { e.stopPropagation(); e.target.blur(); }
  };
  $("#cg-ubic-sug").onmousedown = (e) => { const li = e.target.closest("li"); if (li) { e.preventDefault(); elegirUbic(li.dataset.clave, li.dataset.nombre); } };
  $("#cg-ubic-caja").onclick = (e) => {
    const b = e.target.closest("button[data-quitar]");
    if (b) { F.ubic = F.ubic.filter((x) => x.clave !== b.dataset.quitar); guardarF(); pintar(); return; }
    $("#cg-ubic").focus();
  };

  // ---- Alta / edición (admin) ----
  let editando = null;
  function abrir(c) {
    editando = c || null;
    $("#cg-d-titulo").textContent = c ? `Editar «${c.empresa}»` : "Agregar comprador";
    $("#cg-empresa").value = c?.empresa || "";
    $("#cg-ubicacion").value = c?.ubicacion || "";
    $("#cg-c1").value = c?.contacto1 || "";
    $("#cg-c2").value = c?.contacto2 || "";
    $("#cg-obs").value = c?.observaciones || "";
    $("#cg-granos-form").innerHTML = granos.map((g) =>
      `<label class="md-pill"><input type="checkbox" value="${esc(g)}"${c?.granos.includes(g) ? " checked" : ""}><span>${esc(g)}</span></label>`).join("");
    $("#cg-borrar").classList.toggle("oculto", !c);
    $("#cg-error").classList.add("oculto");
    $("#capa-cg").classList.remove("oculto");
    $("#cg-empresa").focus();
  }
  const cerrar = () => $("#capa-cg").classList.add("oculto");
  $("#cg-nuevo").onclick = () => (cargado ? abrir(null) : cargar().then(() => abrir(null)));
  $("#cg-cancelar").onclick = cerrar;
  $("#capa-cg").onclick = (e) => { if (e.target === e.currentTarget) cerrar(); };
  $("#cg-form").onsubmit = async (e) => {
    e.preventDefault();
    const datos = {
      empresa: $("#cg-empresa").value, ubicacion: $("#cg-ubicacion").value, contacto1: $("#cg-c1").value,
      contacto2: $("#cg-c2").value, observaciones: $("#cg-obs").value,
      granos: [...$$("#cg-granos-form input:checked")].map((i) => i.value),
    };
    try {
      await api(editando ? `/api/compradores/${editando.id}` : "/api/compradores", { method: editando ? "PUT" : "POST", json: datos });
      avisar(editando ? "Comprador actualizado." : "Comprador agregado.");
      cerrar(); cargar();
    } catch (ex) { $("#cg-error").textContent = ex.message; $("#cg-error").classList.remove("oculto"); }
  };
  $("#cg-borrar").onclick = async () => {
    if (!editando || !confirm(`¿Borrar «${editando.empresa}» de la agenda? No se puede deshacer.`)) return;
    try { await api(`/api/compradores/${editando.id}`, { method: "DELETE" }); avisar("Comprador borrado."); cerrar(); cargar(); } catch (e) { fallo(e); }
  };

  $("#cg-f-importar").onsubmit = async (e) => {
    e.preventDefault();
    const f = $("#cg-xlsx").files[0];
    if (!f) return fallo(new Error("Elegí el archivo xlsx."));
    const b = $("#cg-b-importar"), fd = new FormData();
    fd.append("archivo", f);
    b.disabled = true; b.textContent = "Importando…";
    try {
      const r = await api("/api/compradores/importar", { method: "POST", body: fd });
      avisar(`Planilla importada: ${r.nuevos} nuevos, ${r.actualizados} actualizados (${r.total} en total).`);
      $("#cg-xlsx").value = "";
      cargar();
    } catch (err) { fallo(err); }
    b.disabled = false; b.textContent = "Importar";
  };
})();
