// Tarifario: tabla de la tarifa de flete, descuento y cotizador por km.
// Usa $, $$, esc, api, avisar, fallo, num y num2 de index.html.
(() => {
  let datos = null;
  let cotTurno = 0, espera = null;

  const pesos = (v) => (v == null ? "–" : `$ ${num2(v)}`);
  const pct = (v) => `${num(v, 2)} %`;
  const esAdmin = () => !!(yo && yo.es_admin);

  function pintar() {
    const d = datos;
    $("#tf-tarifa").innerHTML = d.tarifas.length
      ? d.tarifas.map((t) => `<option value="${esc(t)}"${t === d.tarifa ? " selected" : ""}>${esc(t)}${t === d.en_uso ? " · en uso" : ""}</option>`).join("")
      : "<option value=''>Sin tarifas cargadas</option>";
    $("#tf-tarifa").disabled = !d.tarifas.length;
    if (document.activeElement !== $("#tf-desc")) $("#tf-desc").value = d.descuento_pct;
    $("#tf-desc").disabled = !esAdmin();
    const enUso = d.tarifa === d.en_uso;
    $("#tf-en-uso").textContent = !d.tarifas.length
      ? "Todavía no hay tarifario: un administrador lo carga subiendo la planilla en Configuración → Mercado diario."
      : enUso ? "Es la tarifa que usa Mercado diario." : `Mercado diario usa «${d.en_uso || "ninguna"}». Esta se puede consultar y cotizar.`;
    $("#tf-usar").classList.toggle("oculto", !esAdmin() || enUso || !d.tarifas.length);
    $("#tf-borrar-una").classList.toggle("oculto", enUso || !d.tarifas.length);
    const otras = d.tarifas.filter((t) => t !== d.en_uso).length;
    $("#tf-borrar-otras").classList.toggle("oculto", !otras);
    $("#tf-borrar-otras").lastChild.textContent = `Borrar las otras ${otras} ${otras === 1 ? "tarifa" : "tarifas"} (queda «${d.en_uso}»)`;

    const desc = d.descuento_pct;
    $("#tf-titulo").textContent = d.tarifa ? `Tabla: ${d.tarifa}${desc ? ` con ${pct(desc)} de descuento` : ""}` : "Tabla de la tarifa";
    const paso = Number($("#tf-paso").value) || 10;
    // Siempre el km 1 y el último; en el medio, cada «paso» km.
    const filas = d.filas.filter((f, i) => f.km % paso === 0 || i === 0 || i === d.filas.length - 1);
    const conDesc = desc > 0;
    $("#tf-tabla").innerHTML = `<thead><tr><th class="rv-num">Km</th><th class="rv-num">Tarifa ($/t)</th>${conDesc
      ? `<th class="rv-num tf-col-desc">Descuento ${pct(desc)}</th><th class="rv-num">Con descuento ($/t)</th>` : ""}</tr></thead><tbody>` +
      filas.map((f) => `<tr><td class="rv-num">${num(f.km)}</td><td class="rv-num">${pesos(f.pesos)}</td>${conDesc
        ? `<td class="rv-num tf-menos tf-col-desc">− ${pesos(f.pesos - f.neto)}</td><td class="rv-num"><strong>${pesos(f.neto)}</strong></td>` : ""}</tr>`).join("") +
      "</tbody>";
    $("#tf-nota").textContent = d.filas.length
      ? `Pesos por tonelada según los km desde el origen. La tabla llega hasta ${num(d.km_max)} km; si los km no están, se toma el tramo anterior (como la planilla).`
        + (d.estadia ? ` Valor de estadía: ${pesos(d.estadia)}.` : "") + (d.de_pdf ? " Cargada desde el PDF de la tarifa de referencia." : "")
      : "";
  }

  async function cargar(tarifa) {
    const p = new URLSearchParams();
    if (tarifa) p.set("tarifa", tarifa);
    try { datos = await api("/api/tarifario?" + p); } catch (e) { return fallo(e); }
    pintar();
    cotizar();
  }

  async function cotizar() {
    const km = $("#tf-km").value.trim(), tn = $("#tf-tn").value.trim();
    const caja = $("#tf-resultado");
    if (km === "") { caja.innerHTML = '<span class="rv-meta">Escribí los kilómetros para ver el flete.</span>'; return; }
    const p = new URLSearchParams({ km });
    if (datos?.tarifa) p.set("tarifa", datos.tarifa);
    if (tn && Number(tn) > 0) p.set("toneladas", tn);
    const mio = ++cotTurno;
    let r;
    try { r = await api("/api/tarifario/cotizar?" + p); }
    catch (e) { if (mio === cotTurno) caja.innerHTML = `<span class="rv-nota rv-nota--error">${esc(e.message)}</span>`; return; }
    if (mio !== cotTurno) return;
    const tramo = r.km_tabla !== Math.trunc(r.km) && r.km > 0 ? ` (tramo de ${num(r.km_tabla)} km)` : "";
    const det = [`Tarifa${tramo}: ${pesos(r.pesos)} /t`];
    if (r.descuento_pct) det.push(`Descuento ${pct(r.descuento_pct)}: − ${pesos(r.descuento)} /t`);
    const usd = (v) => `USD ${num2(v)}`;
    const tcTxt = r.tc ? `Dólar BNA divisa ${r.tc.tipo === "venta" ? "vendedor" : "comprador"} ${pesos(r.tc.valor)} (${r.tc.fecha.split("-").reverse().join("/")})` : "";
    caja.innerHTML = `
      <small>Flete por tonelada · ${num(r.km, 1)} km</small>
      <div class="tf-montos"><strong class="rv-num tf-grande">${pesos(r.neto)}</strong>${
        r.neto_usd != null ? `<strong class="rv-num tf-usd">${usd(r.neto_usd)}</strong>` : ""}</div>
      <span class="rv-meta rv-num">${det.join(" · ")}</span>
      ${r.total != null ? `<div class="tf-total"><small>Total ${num(r.toneladas, 2)} t</small><div class="tf-montos"><strong class="rv-num">${pesos(r.total)}</strong>${
        r.total_usd != null ? `<strong class="rv-num tf-usd">${usd(r.total_usd)}</strong>` : ""}</div>${
        r.descuento_pct ? `<span class="rv-meta rv-num">sin descuento ${pesos(r.total_sin_descuento)}</span>` : ""}</div>` : ""}
      <span class="rv-meta rv-num tf-tc">${r.tc ? tcTxt : "Sin cotización del dólar todavía: no se puede pasar a USD."}</span>
      ${r.fuera_de_tabla ? `<p class="rv-nota rv-nota--error">Pasa el máximo de la tabla (${num(r.km_max)} km): se usa el último valor.</p>` : ""}`;
  }
  const cotizarPronto = () => { clearTimeout(espera); espera = setTimeout(cotizar, 250); };

  $("#tf-km").addEventListener("input", cotizarPronto);
  $("#tf-tn").addEventListener("input", cotizarPronto);
  $("#tf-f-cot").onsubmit = (e) => { e.preventDefault(); cotizar(); };
  $("#tf-tarifa").onchange = () => cargar($("#tf-tarifa").value);
  $("#tf-paso").onchange = () => datos && pintar();

  $("#tf-f-desc").onsubmit = async (e) => {
    e.preventDefault();
    $("#tf-error").classList.add("oculto");
    const v = Number(String($("#tf-desc").value).replace(",", "."));
    try {
      await api("/api/mercado-diario/referencias", { method: "PUT", json: { descuento_pct: v } });
      avisar(`Descuento del tarifario: ${pct(v)}.`);
      cargar(datos?.tarifa);
    } catch (ex) { $("#tf-error").textContent = ex.message; $("#tf-error").classList.remove("oculto"); }
  };
  $("#tf-usar").onclick = async () => {
    try {
      await api("/api/mercado-diario/referencias", { method: "PUT", json: { tarifa: datos.tarifa } });
      avisar(`Mercado diario ahora usa «${datos.tarifa}».`);
      cargar(datos.tarifa);
    } catch (ex) { fallo(ex); }
  };

  // ---- Borrar tarifas (administradores) ----
  async function borrar(cuerpo, pregunta) {
    if (!confirm(pregunta)) return;
    try {
      const r = await api("/api/tarifario/borrar", { method: "POST", json: cuerpo });
      avisar(r.borradas.length ? `Se borraron ${r.borradas.length} ${r.borradas.length === 1 ? "tarifa" : "tarifas"}.` : "No había nada para borrar.");
      cargar();
    } catch (ex) { fallo(ex); }
  }
  $("#tf-borrar-una").onclick = () => borrar({ tarifas: [datos.tarifa] },
    `¿Borrar la tarifa «${datos.tarifa}»?\n\nAl volver a subir la planilla no se recarga. Para recuperarla, se vuelve a cargar su PDF.`);
  $("#tf-borrar-otras").onclick = () => {
    const otras = datos.tarifas.filter((t) => t !== datos.en_uso);
    borrar({ todas_menos_en_uso: true },
      `¿Borrar ${otras.length} ${otras.length === 1 ? "tarifa" : "tarifas"} y dejar solo «${datos.en_uso}»?\n\n`
      + otras.slice(0, 12).join("\n") + (otras.length > 12 ? `\n… y ${otras.length - 12} más` : "")
      + "\n\nAl volver a subir la planilla no se recargan.");
  };

  // ---- Carga del PDF (administradores) ----
  const errorEn = (id, msg) => { $(id).textContent = msg; $(id).classList.toggle("oculto", !msg); };
  $("#tf-f-pdf").onsubmit = async (e) => {
    e.preventDefault();
    const f = $("#tf-pdf").files[0];
    if (!f) return errorEn("#tf-pdf-error", "Elegí el PDF de la tarifa.");
    errorEn("#tf-pdf-error", "");
    const b = $("#tf-pdf-subir"); b.disabled = true;
    const fd = new FormData(); fd.append("archivo", f); fd.append("usar", $("#tf-pdf-usar").checked ? "true" : "false");
    try {
      const r = await api("/api/tarifario/pdf", { method: "POST", body: fd });
      $("#tf-pdf").value = "";
      avisar(`Tarifa «${r.tarifa}» ${r.reemplazo ? "actualizada" : "cargada"}: ${num(r.km_max)} km, de ${pesos(r.primero)} a ${pesos(r.ultimo)} /t.`
        + (r.en_uso ? " Ya la usa Mercado diario." : ""));
      await cargar(r.tarifa);
      if (r.en_uso && !datos.descuento_pct) avisar(`Tarifa «${r.tarifa}» cargada. Recordá poner el descuento (%) si corresponde.`);
    } catch (ex) { errorEn("#tf-pdf-error", ex.message); }
    finally { b.disabled = false; }
  };

  // ---- Recordatorio por mail (administradores) ----
  const fecha = (iso) => (iso ? iso.slice(0, 10).split("-").reverse().join("/") : "");
  function pintarAviso(a) {
    if (document.activeElement !== $("#tf-aviso-para")) $("#tf-aviso-para").value = a.destinatarios.join(", ");
    if (document.activeElement !== $("#tf-aviso-fechas")) $("#tf-aviso-fechas").value = a.fechas;
    const partes = [];
    if (!a.correo_configurado) partes.push("El correo no está configurado en el servidor.");
    else if (!a.destinatarios.length) partes.push("Sin destinatarios: no se manda.");
    else if (a.proximo) partes.push(`Próximo aviso: ${fecha(a.proximo)}.`);
    if (a.ultimo_aviso) partes.push(`Último: ${fecha(a.ultimo_aviso)}.`);
    if (a.ultima_carga) partes.push(`Última tarifa cargada desde PDF: ${fecha(a.ultima_carga)}.`);
    $("#tf-aviso-meta").textContent = partes.join(" ");
  }
  async function cargarAviso() {
    if (!esAdmin()) return;
    try { pintarAviso(await api("/api/tarifario/aviso")); } catch (e) { fallo(e); }
  }
  $("#tf-f-aviso").onsubmit = async (e) => {
    e.preventDefault();
    errorEn("#tf-aviso-error", "");
    try {
      pintarAviso(await api("/api/tarifario/aviso", { method: "PUT",
        json: { destinatarios: $("#tf-aviso-para").value, fechas: $("#tf-aviso-fechas").value } }));
      avisar("Recordatorio de tarifas guardado.");
    } catch (ex) { errorEn("#tf-aviso-error", ex.message); }
  };
  $("#tf-aviso-prueba").onclick = async () => {
    errorEn("#tf-aviso-error", "");
    const b = $("#tf-aviso-prueba"); b.disabled = true;
    try {
      // Primero guarda lo escrito: la prueba sale a los destinatarios guardados.
      pintarAviso(await api("/api/tarifario/aviso", { method: "PUT",
        json: { destinatarios: $("#tf-aviso-para").value, fechas: $("#tf-aviso-fechas").value } }));
      const r = await api("/api/tarifario/aviso/prueba", { method: "POST" });
      avisar(`Mail de prueba enviado a ${r.destinatarios.join(", ")}. Revisá la bandeja (y el spam).`);
    } catch (ex) { errorEn("#tf-aviso-error", ex.message); }
    finally { b.disabled = false; }
  };

  window.cargarTarifario = () => { cargarAviso(); return cargar(datos?.tarifa); };
})();
