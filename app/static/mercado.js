// Mercado diario: mejor precio de cada destino en el día, comparado con el día
// anterior con datos, con flete, comisión y neto para el productor.
// Usa $, $$, esc, api, avisar, fallo, num y num2 de index.html.
(() => {
  let datos = null;
  let abiertos = new Set();  // destinos con las ofertas desplegadas

  const pesos = (v) => (v == null ? "–" : `$ ${num(v)}`);
  const dolares = (v) => (v == null ? "–" : num2(v));
  const dm = (iso) => (iso ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}` : "");
  const dma = (iso) => (iso ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(2, 4)}` : "");

  function difHtml(v) {
    if (v == null) return '<span class="md-nada">–</span>';
    if (v === 0) return '<span class="md-igual">= 0</span>';
    const sube = v > 0;
    return `<span class="${sube ? "md-sube" : "md-baja"}">${sube ? "▲ +" : "▼ −"}${num(Math.abs(v))}</span>`;
  }

  function ofertasHtml(f) {
    const filas = f.ofertas.map((o) => {
      const orig = o.moneda === "USD" ? `USD ${num2(o.precio)}` : `$ ${num(o.precio)}`;
      const conv = o.moneda === "USD" ? ` <small>≈ ${pesos(o.ars)}</small>` : "";
      const det = [o.calidad, o.entrega, o.plazo].filter(Boolean).map(esc).join(" · ");
      return `<li><span class="rv-num">${esc(o.hora)}</span> <strong>${esc(o.corredor || "–")}</strong>
        <span class="rv-num">${orig}</span>${conv}${det ? ` <small>${det}</small>` : ""}</li>`;
    }).join("");
    return `<ul class="md-ofertas">${filas}</ul>`;
  }

  function filaHtml(f, cols) {
    const n = cols.length;
    const l = (i) => ` data-l="${esc(cols[i])}"`;
    const abierto = abiertos.has(f.clave);
    const nOf = f.ofertas.length;
    const sub = [];
    if (f.corredor) sub.push(esc(f.corredor));
    if (nOf > 1) sub.push(`${nOf} precios`);
    if (f.moneda_original === "USD") sub.push("en USD");
    if (f.referencia_de_otro_grano) sub.push("km de otro grano");
    const boton = nOf
      ? `<button type="button" class="md-dest" data-clave="${esc(f.clave)}" aria-expanded="${abierto}">${esc(f.destino)}</button>`
      : `<span class="md-dest md-dest--sin">${esc(f.destino)}</span>`;
    const vs = f.desc_vs_mejor == null ? "–" : f.desc_vs_mejor === 0 ? '<span class="rv-chip rv-chip--tint">Mejor</span>' : `−${num(Math.abs(f.desc_vs_mejor))}`;
    let h = `<tr class="md-fila${f.precio == null ? " md-fila--sin" : ""}">
      <td class="md-c-dest">${boton}${sub.length ? `<small>${sub.join(" · ")}</small>` : ""}</td>
      <td class="rv-num md-num md-ant"${l(1)}>${pesos(f.precio_anterior)}</td>
      <td class="rv-num md-num md-hoy"${l(2)}>${pesos(f.precio)}</td>
      <td class="rv-num md-num md-c-dif"${l(3)}>${difHtml(f.diferencia)}</td>
      <td class="rv-num md-num md-c-km${f.criterio ? " md-km-criterio" : ""}"${l(4)}${f.criterio ? ` title="${esc(f.criterio)}"` : ""}>${f.km ?? "–"}</td>
      <td class="rv-num md-num md-c-flete"${l(5)}>${pesos(f.flete)}</td>
      <td class="rv-num md-num md-neto-origen"${l(6)}>${pesos(f.neto)}</td>
      <td class="rv-num md-num md-c-com"${l(7)}>${pesos(f.comision)}</td>
      <td class="rv-num md-num md-neto"${l(8)}>${pesos(f.neto_productor)}</td>
      <td class="rv-num md-num md-c-usdb"${l(9)}>${dolares(f.usd_bruto)}</td>
      <td class="rv-num md-num md-c-usdn"${l(10)}>${dolares(f.usd_neto)}</td>
      <td class="rv-num md-num md-c-vs"${l(11)}>${vs}</td>
    </tr>`;
    if (abierto && nOf) h += `<tr class="md-detalle"><td colspan="${n}">${ofertasHtml(f)}</td></tr>`;
    return h;
  }

  // ---- Filtro de destinos ----
  // Elegidos como chips (se recuerdan en este navegador) o texto libre mientras se escribe.
  // Sin tildes ni mayúsculas; cada palabra escrita puede ser el comienzo de una palabra del
  // destino ("c casares", "9 jul", "bahia"), y también busca en la clave del parser.
  const norm = (s) => (s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  let destElegidos = [];  // [{clave, destino}]
  try { destElegidos = JSON.parse(localStorage.getItem("md-destinos") || "[]"); } catch { destElegidos = []; }
  const guardarDest = () => { try { localStorage.setItem("md-destinos", JSON.stringify(destElegidos)); } catch { /* sin almacenamiento */ } };
  let sugActiva = -1;

  function coincide(f, q) {
    const tq = norm(q).split(" ").filter(Boolean);
    if (!tq.length) return true;
    const nombre = norm(f.destino), clave = norm(f.clave), palabras = (nombre + " " + clave).split(" ");
    const junto = nombre.replace(/ /g, ""), qjunto = tq.join("");
    if (tq.every((t) => palabras.some((p) => p.startsWith(t)))) return true;
    // Desde 3 letras, también en el medio ("casa" → Carlos Casares, "jul" → 9 de Julio)
    return qjunto.length >= 3 && (junto.includes(qjunto) || clave.replace(/ /g, "").includes(qjunto));
  }
  const textoDest = () => $("#md-dest").value.trim();
  function filtrarFilas(filas) {
    const q = textoDest();
    if (q) return filas.filter((f) => coincide(f, q));
    if (destElegidos.length) { const cl = new Set(destElegidos.map((x) => x.clave)); return filas.filter((f) => cl.has(f.clave)); }
    return filas;
  }
  function pintarChips() {
    const hay = new Set((datos?.grupos || []).flatMap((g) => g.filas.map((f) => f.clave)));
    $("#md-dest-chips").innerHTML = destElegidos.map((x) =>
      `<span class="rv-chip md-dest-chip${datos && !hay.has(x.clave) ? " md-dest-chip--sin" : ""}" title="${datos && !hay.has(x.clave) ? "Sin precios este día" : ""}">${esc(x.destino)}<button type="button" data-quitar="${esc(x.clave)}" aria-label="Quitar ${esc(x.destino)}">×</button></span>`).join("")
      + (destElegidos.length > 1 ? '<button type="button" class="md-dest-limpiar" data-limpiar>Limpiar</button>' : "");
    $("#md-dest").placeholder = destElegidos.length ? "Sumar destino…" : "Todos · escribí para buscar";
  }
  function sugerencias() {
    const q = textoDest(), lista = $("#md-dest-sug");
    const elegidos = new Set(destElegidos.map((x) => x.clave));
    const filas = (datos?.grupos || []).flatMap((g) => g.filas).filter((f) => !elegidos.has(f.clave) && coincide(f, q));
    if (!q && document.activeElement !== $("#md-dest") || !filas.length) {
      lista.classList.add("oculto"); lista.innerHTML = ""; $("#md-dest").setAttribute("aria-expanded", "false"); sugActiva = -1; return;
    }
    sugActiva = Math.min(sugActiva, filas.length - 1);
    lista.innerHTML = filas.slice(0, 12).map((f, i) => `<li role="option" id="md-sug-${i}" data-clave="${esc(f.clave)}" data-destino="${esc(f.destino)}"
      class="${i === sugActiva ? "md-sug--activa" : ""}" aria-selected="${i === sugActiva}"><span>${esc(f.destino)}</span><small class="rv-num">${
      f.neto_productor != null ? pesos(f.neto_productor) + " neto" : f.precio != null ? pesos(f.precio) : ""}</small></li>`).join("");
    lista.classList.remove("oculto"); $("#md-dest").setAttribute("aria-expanded", "true");
    $("#md-dest").setAttribute("aria-activedescendant", sugActiva >= 0 ? `md-sug-${sugActiva}` : "");
  }
  function elegirDest(clave, destino) {
    if (!destElegidos.some((x) => x.clave === clave)) destElegidos.push({ clave, destino });
    guardarDest(); $("#md-dest").value = ""; sugActiva = -1;
    pintarChips(); pintar(); sugerencias();
  }
  $("#md-dest").addEventListener("input", () => { sugActiva = -1; sugerencias(); pintar(); });
  $("#md-dest").addEventListener("focus", sugerencias);
  $("#md-dest").addEventListener("blur", () => setTimeout(() => { $("#md-dest-sug").classList.add("oculto"); $("#md-dest").setAttribute("aria-expanded", "false"); }, 150));
  $("#md-dest").addEventListener("keydown", (e) => {
    const items = $$("#md-dest-sug li");
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!items.length) return;
      sugActiva = (sugActiva + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
      sugerencias();
    } else if (e.key === "Enter") {
      e.preventDefault();
      const li = items[sugActiva >= 0 ? sugActiva : 0];
      if (li && !$("#md-dest-sug").classList.contains("oculto")) elegirDest(li.dataset.clave, li.dataset.destino);
    } else if (e.key === "Escape") {
      $("#md-dest").value = ""; sugerencias(); pintar();
    } else if (e.key === "Backspace" && !$("#md-dest").value && destElegidos.length) {
      destElegidos.pop(); guardarDest(); pintarChips(); pintar();
    }
  });
  $("#md-dest-sug").addEventListener("mousedown", (e) => {
    const li = e.target.closest("li");
    if (li) { e.preventDefault(); elegirDest(li.dataset.clave, li.dataset.destino); }
  });
  $("#md-dest-chips").onclick = (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    destElegidos = b.dataset.limpiar != null ? [] : destElegidos.filter((x) => x.clave !== b.dataset.quitar);
    guardarDest(); pintarChips(); pintar();
  };
  $("#md-dest-caja").onclick = (e) => { if (e.target === e.currentTarget) $("#md-dest").focus(); };

  function pintar() {
    const d = datos;
    const a = d.ajustes;
    const origen = esc(a.origen || "origen");
    const tabla = $("#md-tabla");
    const columnas = [
      "Destino", d.fecha_anterior ? dm(d.fecha_anterior) : "Anterior", d.fecha ? dm(d.fecha) : "Hoy", "Diferencia",
      "Km", `Flete ${origen}`, `Neto ${origen}`, `Comisión ${num(a.comision_pct, 2)}%`, "Neto productor",
      "USD dest.", `USD ${origen}`, "Vs. mejor",
    ];
    const cab = `<thead><tr>${columnas.map((c, i) => `<th${i ? ` class="md-num${i === 6 ? " md-neto-origen" : ""}"` : ""}>${c}</th>`).join("")}</tr></thead>`;
    const grupos = d.grupos.map((g) => ({ ...g, visibles: filtrarFilas(g.filas) })).filter((g) => g.visibles.length);
    const total = d.grupos.reduce((n, g) => n + g.filas.length, 0), vistos = grupos.reduce((n, g) => n + g.visibles.length, 0);
    const filtrando = vistos < total || !!textoDest() || destElegidos.length > 0;
    const cuerpo = grupos.map((g) => `<tbody>
      <tr class="md-grupo"><th colspan="${columnas.length}">${esc(g.titulo)} <small>${g.visibles.length < g.filas.length ? `${g.visibles.length} de ${g.filas.length}` : g.filas.length}</small></th></tr>
      ${g.visibles.map((f) => filaHtml(f, columnas)).join("")}
    </tbody>`).join("");
    tabla.innerHTML = grupos.length ? cab + cuerpo
      : `<tbody><tr><td class="md-vacio">${filtrando && total ? "Ningún destino con precios coincide con el filtro." : d.grano ? "No hay precios de este grano." : "Todavía no hay cotizaciones."}</td></tr></tbody>`;
    pintarChips();

    // Tarjetas de arriba
    const todas = d.grupos.flatMap((g) => g.filas);
    const mejor = todas.find((f) => f.es_mejor);
    $("#md-t-mejor").textContent = mejor ? pesos(mejor.neto_productor) : "–";
    $("#md-t-mejor-meta").textContent = mejor ? `${mejor.destino}${mejor.usd_neto != null ? ` · USD ${num2(mejor.usd_neto)} en ${a.origen}` : ""}` : "Sin destinos con km cargados";
    $("#md-t-tc-tit").textContent = `Dólar BNA divisa ${a.tc === "compra" ? "comprador" : "vendedor"}`;
    $("#md-t-tc").textContent = d.tc ? `$ ${num2(d.tc.valor)}` : "–";
    $("#md-t-tc-meta").textContent = d.tc ? (d.tc.fecha === d.fecha ? `del ${dma(d.tc.fecha)}` : `último publicado: ${dma(d.tc.fecha)}`) : "Sin dólar cargado: los precios en USD no se convierten";
    $("#md-t-ant").textContent = d.fecha_anterior ? dma(d.fecha_anterior) : "–";
    $("#md-t-ant-meta").textContent = d.fecha_anterior ? "último día anterior con precios" : "No hay un día anterior con precios";

    const sinRef = $("#md-sin-ref");
    if (!a.destinos) {
      sinRef.textContent = "Faltan los km de los destinos y el tarifario: un administrador los carga subiendo la planilla en Configuración → Mercado diario. Mientras tanto se ven solo los precios.";
      sinRef.className = "rv-nota rv-nota--error";
    } else if (d.sin_referencia.length) {
      sinRef.textContent = `Sin km en la planilla (no se calcula el flete): ${d.sin_referencia.join(", ")}.`
        + (puede("configuracion") ? " Se pueden cargar en Configuración → Destinos con km cargados a mano." : "");
      sinRef.className = "rv-nota rv-nota--info";
    } else sinRef.classList.add("oculto");
    let gl = "";
    if (d.gluten) {
      const fuera = (d.condiciones || []).filter((c) => !d.gluten.condiciones.includes(c.clave)).map((c) => c.nombre);
      if (d.gluten.desde != null || d.gluten.hasta != null) gl += `Gluten ${d.gluten.desde ?? "–"} a ${d.gluten.hasta ?? "–"}. `;
      if (fuera.length) gl += `Sin ${fuera.join(", ")}. `;
    }
    $("#md-nota").textContent = gl + `Mejor precio del día por destino, en pesos (los de dólares, con el dólar BNA del día). Flete con la tarifa «${a.tarifa || "sin cargar"}»${a.descuento_pct ? ` menos ${num(a.descuento_pct, 2)} %` : ""} según los km desde ${a.origen}. Neto productor = precio − flete − comisión. Tocá un destino para ver los precios de cada corredor.`;

    const i = d.fechas.indexOf(d.fecha);
    $("#md-ant").disabled = i < 0 || i >= d.fechas.length - 1;
    $("#md-sig").disabled = i <= 0;
  }

  let turno = 0;  // una respuesta vieja no pisa a una más nueva
  async function cargar(fecha) {
    const mio = ++turno;
    const p = new URLSearchParams();
    const g = $("#md-grano").value;
    if (g) p.set("grano", g);
    if (fecha) p.set("fecha", fecha);
    p.set("solo_disponible", $("#md-disponible").checked);
    if (g === "Trigo" || !g) {
      const gd = $("#md-gl-desde").value, gh = $("#md-gl-hasta").value;
      if (gd) p.set("gluten_desde", gd);
      if (gh) p.set("gluten_hasta", gh);
      const todas = [...$$("#md-cond input")], marcadas = todas.filter((x) => x.checked).map((x) => x.value);
      if (marcadas.length < todas.length) p.set("condiciones", marcadas.join(",") || "ninguna");
    }
    let r;
    try { r = await api(`/api/mercado-diario?${p}`); } catch (e) { return fallo(e); }
    if (mio !== turno) return;
    datos = r;
    $("#md-grano").innerHTML = datos.granos.map((x) => `<option${x === datos.grano ? " selected" : ""}>${esc(x)}</option>`).join("");
    $("#md-fecha").value = datos.fecha || "";
    $$(".md-gluten").forEach((el) => el.classList.toggle("oculto", datos.grano !== "Trigo"));
    // Desplegables con los valores de gluten que existen; se conserva lo elegido.
    for (const [id, valor] of [["#md-gl-desde", datos.gluten?.desde], ["#md-gl-hasta", datos.gluten?.hasta]]) {
      const vals = [...new Set([...(datos.glutenes || []), ...(valor != null ? [valor] : [])])].sort((a, b) => a - b);
      $(id).innerHTML = '<option value="">Todos</option>'
        + vals.map((v) => `<option value="${v}"${v === valor ? " selected" : ""}>${v}</option>`).join("");
    }
    const gd = datos.gluten?.desde, gh = datos.gluten?.hasta;
    $$("#md-gl-hasta option").forEach((o) => { o.disabled = o.value !== "" && gd != null && Number(o.value) < gd; });
    $$("#md-gl-desde option").forEach((o) => { o.disabled = o.value !== "" && gh != null && Number(o.value) > gh; });
    // Una casilla por condición que existe (con gluten, Cámara, Art. 12, sin dato).
    const incl = new Set(datos.gluten?.condiciones || []);
    $("#md-cond").innerHTML = (datos.condiciones || []).map((c) =>
      `<label class="md-pill"><input type="checkbox" value="${esc(c.clave)}"${incl.has(c.clave) ? " checked" : ""}><span>${esc(c.nombre)}</span></label>`).join("")
      || '<span class="rv-meta">—</span>';
    if (datos.fechas.length) { $("#md-fecha").max = datos.fechas[0]; $("#md-fecha").min = datos.fechas[datos.fechas.length - 1]; }
    pintar();
  }

  $("#md-grano").onchange = () => { abiertos = new Set(); cargar(); };  // los destinos elegidos se mantienen
  $("#md-fecha").onchange = () => { abiertos = new Set(); cargar($("#md-fecha").value); };
  $("#md-disponible").onchange = () => cargar(datos?.fecha);
  $("#md-gl-desde").onchange = $("#md-gl-hasta").onchange = () => cargar(datos?.fecha);
  $("#md-cond").onchange = () => cargar(datos?.fecha);
  $("#md-ant").onclick = () => { const i = datos.fechas.indexOf(datos.fecha); if (i >= 0 && i < datos.fechas.length - 1) cargar(datos.fechas[i + 1]); };
  $("#md-sig").onclick = () => { const i = datos.fechas.indexOf(datos.fecha); if (i > 0) cargar(datos.fechas[i - 1]); };
  $("#md-tabla").onclick = (e) => {
    const b = e.target.closest("button.md-dest");
    if (!b) return;
    const c = b.dataset.clave;
    abiertos.has(c) ? abiertos.delete(c) : abiertos.add(c);
    pintar();
  };

  // ---- Configuración (admin) ----
  function pintarCfg(a) {
    const chip = $("#md-cfg-chip");
    chip.textContent = a.destinos ? "Cargada" : "Sin cargar";
    chip.className = `rv-chip ${a.destinos ? "rv-chip--tint" : "rv-chip--neutro"}`;
    $("#md-cfg-meta").textContent = a.destinos
      ? `${a.destinos} destinos · ${a.tarifas.length} tarifas · subida ${a.importado || ""}`
      : "Todavía no se subió la planilla.";
    $("#md-comision").value = a.comision_pct;
    $("#md-tc").value = a.tc;
    $("#md-origen").value = a.origen;
    $("#md-tarifa").innerHTML = a.tarifas.length
      ? a.tarifas.map((t) => `<option${t === a.tarifa ? " selected" : ""}>${esc(t)}</option>`).join("")
      : "<option value=''>Sin tarifas</option>";
    $("#md-tarifa").disabled = !a.tarifas.length;
  }
  const errorMd = (t) => { $("#md-cfg-error").textContent = t; $("#md-cfg-error").classList.remove("oculto"); };

  // ---- Destinos con km cargados a mano ----
  let dmEditando = null, dmLista = [];
  const TIPO_DM = { exportacion: "Exportación", interno: "Consumo interno" };
  function pintarDm() {
    $("#dm-chip").textContent = dmLista.length ? `${dmLista.length} ${dmLista.length === 1 ? "destino" : "destinos"}` : "Ninguno";
    $("#dm-lista").innerHTML = dmLista.length ? dmLista.map((d) => `<tr>
      <td><strong>${esc(d.nombre)}</strong></td><td class="rv-num">${num(d.km)}</td><td>${TIPO_DM[d.tipo] || esc(d.tipo)}</td>
      <td class="dm-c-criterio">${esc(d.criterio) || nada}</td>
      <td class="dm-acc" data-l=""><button type="button" class="rv-btn rv-btn--fantasma dm-editar" data-id="${d.id}" aria-label="Editar ${esc(d.nombre)}" title="Editar">${icono("lapiz", 16)}</button>
        <button type="button" class="rv-btn rv-btn--fantasma dm-quitar tf-peligro" data-id="${d.id}" aria-label="Borrar ${esc(d.nombre)}" title="Borrar">${icono("papelera", 16)}</button></td></tr>`).join("")
      : '<tr><td colspan="5" class="rv-meta">Todavía no hay destinos cargados a mano.</td></tr>';
    $$(".dm-editar").forEach((b) => b.onclick = () => dmEditar(dmLista.find((d) => d.id === Number(b.dataset.id))));
    $$(".dm-quitar").forEach((b) => b.onclick = async () => {
      const d = dmLista.find((x) => x.id === Number(b.dataset.id));
      if (!confirm(`¿Borrar «${d.nombre}» (${d.km} km)?`)) return;
      try { await api(`/api/mercado-diario/destinos/${d.id}`, { method: "DELETE" }); avisar("Destino borrado."); if (dmEditando?.id === d.id) dmEditar(null); cargarDm(); } catch (e) { fallo(e); }
    });
  }
  function dmEditar(d) {
    dmEditando = d || null;
    $("#dm-nombre").value = d?.nombre || ""; $("#dm-km").value = d?.km ?? ""; $("#dm-tipo").value = d?.tipo || "exportacion"; $("#dm-criterio").value = d?.criterio || "";
    $("#dm-titulo").textContent = d ? `Editar «${d.nombre}»` : "Agregar destino";
    $("#dm-guardar").textContent = d ? "Guardar cambios" : "Agregar";
    $("#dm-cancelar").classList.toggle("oculto", !d);
    $("#dm-error").classList.add("oculto");
    if (d) $("#dm-nombre").focus();
  }
  async function cargarDm() {
    try { dmLista = await api("/api/mercado-diario/destinos"); pintarDm(); } catch (e) { fallo(e); }
  }
  $("#dm-cancelar").onclick = () => dmEditar(null);
  $("#dm-form").onsubmit = async (e) => {
    e.preventDefault();
    if ($("#dm-km").value.trim() === "") { $("#dm-error").textContent = "Faltan los km."; $("#dm-error").classList.remove("oculto"); return; }
    const cuerpo = { nombre: $("#dm-nombre").value, km: Number($("#dm-km").value), tipo: $("#dm-tipo").value, criterio: $("#dm-criterio").value };
    try {
      await api(dmEditando ? `/api/mercado-diario/destinos/${dmEditando.id}` : "/api/mercado-diario/destinos",
        { method: dmEditando ? "PUT" : "POST", json: cuerpo });
      avisar(dmEditando ? "Destino actualizado." : `«${cuerpo.nombre.trim()}» agregado.`);
      dmEditar(null); cargarDm();
    } catch (ex) { $("#dm-error").textContent = ex.message; $("#dm-error").classList.remove("oculto"); }
  };

  window.cargarMercadoCfg = async () => {
    cargarDm();
    $("#md-cfg-error").classList.add("oculto");
    try { pintarCfg(await api("/api/mercado-diario/referencias")); } catch (e) { errorMd(e.message); }
  };
  $("#md-subir").onclick = async () => {
    const f = $("#md-archivo").files[0];
    if (!f) return errorMd("Elegí la planilla .xlsx.");
    const b = $("#md-subir"); b.disabled = true; b.textContent = "Leyendo planilla…";
    $("#md-cfg-error").classList.add("oculto");
    const fd = new FormData(); fd.append("archivo", f);
    try {
      const r = await api("/api/mercado-diario/referencias", { method: "POST", body: fd });
      pintarCfg(r.ajustes);
      $("#md-archivo").value = "";
      avisar(`Planilla cargada: ${r.destinos} destinos y ${r.tarifas.length} tarifas. Tarifa en uso: ${r.tarifa}.`);
    } catch (e) { errorMd(e.message); }
    b.disabled = false; b.innerHTML = '<span data-icono="carpeta" data-tamano="17"></span>Subir planilla';
    if (window.pintarIconos) window.pintarIconos(b);
  };
  $("#f-md").onsubmit = async (e) => {
    e.preventDefault();
    $("#md-cfg-error").classList.add("oculto");
    const cuerpo = { comision_pct: Number($("#md-comision").value), tc: $("#md-tc").value, origen: $("#md-origen").value };
    if ($("#md-tarifa").value) cuerpo.tarifa = $("#md-tarifa").value;
    try { pintarCfg(await api("/api/mercado-diario/referencias", { method: "PUT", json: cuerpo })); avisar("Mercado diario: ajustes guardados."); }
    catch (ex) { errorMd(ex.message); }
  };

  window.cargarMercado = () => cargar(datos?.fecha);
})();
