// Estadísticas: evolución de precios (mediana) y actividad. SVG propio, sin librerías.
// Usa $, api, esc, num, num2, fallo y pintarIconos de index.html.
(() => {
  const SERIES = ["var(--est-s1)", "var(--est-s2)", "var(--est-s3)"];  // orden fijo: el color sigue al destino
  const SALTO_DIAS = { dia: 4, semana: 22, mes: 63 };  // más separación que esto = hueco, la línea se corta
  const MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];
  let datos = null, elegidos = null;

  const svg = (tag, attrs = {}) => {
    const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    return el;
  };
  const aFecha = (t) => new Date(t.slice(0, 10) + "T12:00:00");
  const etiquetaPeriodo = (t, agrupado) => {
    const d = aFecha(t);
    if (agrupado === "mes") return `${MESES[d.getMonth()]} ${d.getFullYear()}`;
    const f = `${String(d.getDate()).padStart(2, "0")}/${String(d.getMonth() + 1).padStart(2, "0")}/${String(d.getFullYear()).slice(2)}`;
    return agrupado === "semana" ? `semana del ${f}` : f;
  };
  const precio = (v, moneda) => moneda === "ARS" ? `$ ${num(v)}` : `USD ${num(v, 2)}`;
  const precioCorto = (v, moneda) => moneda === "ARS"
    ? (v >= 1e6 ? `$ ${num(v / 1e6, 2)} M` : v >= 1e3 ? `$ ${num(v / 1e3, 0)} mil` : `$ ${num(v)}`)
    : `${num(v)}`;

  // Escala "linda": 4-6 marcas en múltiplos de 1, 2 o 5.
  function marcas(min, max, cuantas = 5) {
    if (min === max) { min -= 1; max += 1; }
    const paso0 = (max - min) / cuantas, mag = 10 ** Math.floor(Math.log10(paso0));
    const paso = [1, 2, 5, 10].map((m) => m * mag).find((p) => p >= paso0);
    const ini = Math.floor(min / paso) * paso, fin = Math.ceil(max / paso) * paso;
    const r = [];
    for (let v = ini; v <= fin + paso / 2; v += paso) r.push(+v.toFixed(10));
    return r;
  }

  const tip = () => $("#est-tip");
  function mostrarTip(html, x, y) {
    const t = tip(); t.innerHTML = html; t.classList.remove("oculto");
    const caja = t.parentElement.getBoundingClientRect(), w = t.offsetWidth, h = t.offsetHeight;
    let left = x - caja.left + 14, top = y - caja.top - h - 12;
    if (left + w > caja.width) left = x - caja.left - w - 14;
    if (top < 0) top = y - caja.top + 16;
    t.style.left = `${Math.max(0, left)}px`; t.style.top = `${top}px`;
  }
  const ocultarTip = () => tip().classList.add("oculto");

  // ---- Línea: una serie por destino, mediana por período ----
  function linea(el, series, moneda, agrupado) {
    el.innerHTML = "";
    const con = series.filter((s) => s.puntos.length);
    if (!con.length) { el.innerHTML = '<p class="pt-vacio">No hay precios en esta moneda para el período elegido.</p>'; return; }
    const angosto = el.clientWidth < 560;
    const W = el.clientWidth, H = angosto ? 240 : 320;
    const m = { t: 12, r: angosto || con.length > 3 ? 12 : 150, b: 28, l: angosto ? 56 : 70 };
    const todas = con.flatMap((s) => s.puntos);
    const tiempos = [...new Set(todas.map((p) => p.t))].sort();
    const t0 = aFecha(tiempos[0]).getTime(), t1 = aFecha(tiempos.at(-1)).getTime();
    const ys = marcas(Math.min(...todas.map((p) => p.v)), Math.max(...todas.map((p) => p.v)), angosto ? 4 : 5);
    const X = (t) => t1 === t0 ? m.l + (W - m.l - m.r) / 2 : m.l + (aFecha(t).getTime() - t0) / (t1 - t0) * (W - m.l - m.r);
    const Y = (v) => H - m.b - (v - ys[0]) / (ys.at(-1) - ys[0]) * (H - m.t - m.b);
    const s = svg("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img",
      "aria-label": `Evolución de la mediana de precios: ${con.map((x) => x.destino).join(", ")}` });

    // Grilla y ejes, recesivos
    for (const v of ys) {
      s.append(svg("line", { x1: m.l, x2: W - m.r, y1: Y(v), y2: Y(v), class: "est-grilla" }));
      const tx = svg("text", { x: m.l - 8, y: Y(v) + 4, class: "est-eje", "text-anchor": "end" });
      tx.textContent = precioCorto(v, moneda); s.append(tx);
    }
    const nx = angosto ? 3 : 6, pasoX = Math.max(1, Math.ceil(tiempos.length / nx));
    tiempos.forEach((t, i) => {
      if (i % pasoX && i !== tiempos.length - 1) return;
      if (i === tiempos.length - 1 && i % pasoX && tiempos.length > 1 && X(t) - X(tiempos[i - (i % pasoX)]) < 70) return;
      const d = aFecha(t);
      const tx = svg("text", { x: X(t), y: H - 8, class: "est-eje", "text-anchor": "middle" });
      tx.textContent = agrupado === "mes" ? `${MESES[d.getMonth()]} ${String(d.getFullYear()).slice(2)}` : `${d.getDate()}/${d.getMonth() + 1}${tiempos.length > 60 ? "/" + String(d.getFullYear()).slice(2) : ""}`;
      s.append(tx);
    });

    // Series: se cortan en los huecos; un punto aislado lleva marcador
    const salto = SALTO_DIAS[agrupado] * 864e5;
    con.forEach((serie) => {
      const color = SERIES[series.indexOf(serie)];
      const tramos = [];
      serie.puntos.forEach((p, i) => {
        if (!i || aFecha(p.t) - aFecha(serie.puntos[i - 1].t) > salto) tramos.push([]);
        tramos.at(-1).push(p);
      });
      for (const tr of tramos) {
        if (tr.length === 1) s.append(svg("circle", { cx: X(tr[0].t), cy: Y(tr[0].v), r: 4, fill: color, class: "est-anillo" }));
        else s.append(svg("path", { d: tr.map((p, i) => `${i ? "L" : "M"}${X(p.t).toFixed(1)},${Y(p.v).toFixed(1)}`).join(""), stroke: color, class: "est-linea" }));
      }
    });
    // Etiqueta directa al final de cada línea (alivio de contraste), separadas para no pisarse
    if (m.r > 100) {
      // Solo las que llegan al final: una que termina antes dejaría el rótulo encima de otra línea (la leyenda la nombra)
      const fin = con.filter((serie) => serie.puntos.at(-1).t === tiempos.at(-1))
        .map((serie) => ({ serie, y: Y(serie.puntos.at(-1).v), x: X(serie.puntos.at(-1).t) })).sort((a, b) => a.y - b.y);
      fin.forEach((f, i) => { if (i && f.y - fin[i - 1].y < 15) f.y = fin[i - 1].y + 15; });
      for (const f of fin) {
        const tx = svg("text", { x: f.x + 8, y: f.y + 4, class: "est-rotulo" });
        tx.textContent = f.serie.destino.length > 22 ? f.serie.destino.slice(0, 21) + "…" : f.serie.destino;
        s.append(tx);
      }
    }

    // Capa de lectura: línea vertical + puntos + tooltip en el período más cercano
    const guia = svg("line", { y1: m.t, y2: H - m.b, class: "est-guia", visibility: "hidden" });
    const marcadores = con.map((serie) => svg("circle", { r: 5, fill: SERIES[series.indexOf(serie)], class: "est-anillo", visibility: "hidden" }));
    s.append(guia, ...marcadores);
    const zona = svg("rect", { x: m.l, y: m.t, width: W - m.l - m.r, height: H - m.t - m.b, fill: "transparent" });
    s.append(zona);
    const leer = (ev) => {
      const r = s.getBoundingClientRect(), px = ev.clientX - r.left;
      const t = tiempos.reduce((a, b) => Math.abs(X(b) - px) < Math.abs(X(a) - px) ? b : a);
      guia.setAttribute("x1", X(t)); guia.setAttribute("x2", X(t)); guia.setAttribute("visibility", "visible");
      const filas = con.map((serie, i) => {
        const p = serie.puntos.find((q) => q.t === t);
        marcadores[i].setAttribute("visibility", p ? "visible" : "hidden");
        if (p) { marcadores[i].setAttribute("cx", X(t)); marcadores[i].setAttribute("cy", Y(p.v)); }
        return `<div class="est-tip-fila"><span class="est-punto" style="background:${SERIES[series.indexOf(serie)]}"></span>${esc(serie.destino)}<strong>${p ? precio(p.v, moneda) : "—"}</strong>${p ? `<small>${p.n} ${p.n === 1 ? "precio" : "precios"}</small>` : ""}</div>`;
      }).join("");
      mostrarTip(`<div class="est-tip-titulo">${esc(etiquetaPeriodo(t, agrupado))}</div>${filas}`, ev.clientX, ev.clientY);
    };
    zona.addEventListener("pointermove", leer);
    zona.addEventListener("pointerdown", leer);
    zona.addEventListener("pointerleave", () => { ocultarTip(); guia.setAttribute("visibility", "hidden"); marcadores.forEach((c) => c.setAttribute("visibility", "hidden")); });
    el.append(s);
  }

  // ---- Barras: precios recibidos por mes ----
  function barras(el, meses) {
    el.innerHTML = "";
    if (!meses.length) { el.innerHTML = '<p class="pt-vacio">Sin precios en el período.</p>'; return; }
    const angosto = el.clientWidth < 560;
    const W = el.clientWidth, H = angosto ? 170 : 200, m = { t: 10, r: 8, b: 26, l: 44 };
    const ys = marcas(0, Math.max(...meses.map((x) => x.n)), 4);
    const banda = (W - m.l - m.r) / meses.length, ancho = Math.max(1, banda - 2);  // 2 px de aire entre barras
    const Y = (v) => H - m.b - v / ys.at(-1) * (H - m.t - m.b);
    const s = svg("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Precios recibidos por mes" });
    for (const v of ys) {
      s.append(svg("line", { x1: m.l, x2: W - m.r, y1: Y(v), y2: Y(v), class: "est-grilla" }));
      const tx = svg("text", { x: m.l - 6, y: Y(v) + 4, class: "est-eje", "text-anchor": "end" });
      tx.textContent = num(v); s.append(tx);
    }
    const paso = Math.max(1, Math.ceil(meses.length / (angosto ? 4 : 8)));
    meses.forEach((x, i) => {
      const bx = m.l + i * banda + 1, alto = H - m.b - Y(x.n), r = Math.min(4, ancho / 2, alto);
      // Extremo redondeado arriba, base recta sobre el eje
      const d = `M${bx},${H - m.b}V${Y(x.n) + r}Q${bx},${Y(x.n)} ${bx + r},${Y(x.n)}H${bx + ancho - r}Q${bx + ancho},${Y(x.n)} ${bx + ancho},${Y(x.n) + r}V${H - m.b}Z`;
      s.append(svg("path", { d, class: "est-barra" }));
      const hit = svg("rect", { x: m.l + i * banda, y: m.t, width: banda, height: H - m.t - m.b, fill: "transparent" });
      const [a, mm] = x.mes.split("-");
      const ver = (ev) => mostrarTip(`<div class="est-tip-titulo">${MESES[+mm - 1]} ${a}</div><div class="est-tip-fila"><strong>${num(x.n)}</strong> precios</div>`, ev.clientX, ev.clientY);
      hit.addEventListener("pointermove", ver); hit.addEventListener("pointerdown", ver);
      hit.addEventListener("pointerleave", ocultarTip);
      s.append(hit);
      if (i % paso === 0) {
        const tx = svg("text", { x: m.l + i * banda + banda / 2, y: H - 8, class: "est-eje", "text-anchor": "middle" });
        tx.textContent = `${MESES[+mm - 1]} ${a.slice(2)}`; s.append(tx);
      }
    });
    el.append(s);
  }

  // ---- Pantalla ----
  function pintar() {
    const d = datos;
    ocultarTip();  // el de la consulta anterior no puede quedar encima del gráfico nuevo
    $("#est-grano").innerHTML = d.granos.map((g) => `<option${g === d.grano ? " selected" : ""}>${esc(g)}</option>`).join("");
    $("#est-moneda").value = d.moneda; $("#est-periodo").value = d.periodo;
    const nombreMon = d.moneda === "ARS" ? "pesos" : "dólares";
    const porQue = { dia: "día", semana: "semana", mes: "mes" }[d.agrupado];

    // Destinos elegidos (chips) y para sumar
    $("#est-elegidos").innerHTML = d.destinos.map((x, i) => `<span class="rv-chip est-chip"><span class="est-punto" style="background:${SERIES[i]}"></span>${esc(x)}${d.destinos.length > 1 ? `<button type="button" data-quitar="${esc(x)}" aria-label="Quitar ${esc(x)}">×</button>` : ""}</span>`).join("");
    const libres = [d.todos, ...d.destinos_disponibles.map((x) => x.destino)].filter((x) => !d.destinos.includes(x));
    $("#est-sumar").innerHTML = `<option value="">${d.destinos.length >= 3 ? "Máximo 3 a la vez" : "Comparar con…"}</option>` + libres.map((x) => `<option>${esc(x)}</option>`).join("");
    $("#est-sumar").disabled = d.destinos.length >= 3;

    // Indicadores
    const r = d.resumen;
    $("#est-t-ultimo").textContent = r.ultimo ? precio(r.ultimo.v, d.moneda) : "–";
    $("#est-t-ultimo-meta").textContent = r.ultimo ? `Mediana ${esc(r.serie)} · ${etiquetaPeriodo(r.ultimo.t, d.agrupado)} (${r.ultimo.n} precios)` : "Sin períodos con 3 precios o más";
    const v = r.variacion;
    $("#est-t-var").textContent = v == null ? "–" : `${v > 0 ? "▲ +" : v < 0 ? "▼ −" : ""}${num(Math.abs(v), 1)} %`;
    $("#est-t-var-meta").textContent = r.previo ? `contra ${etiquetaPeriodo(r.previo.t, d.agrupado)}: ${precio(r.previo.v, d.moneda)}` : "Falta un período anterior para comparar";
    $("#est-t-n").textContent = num(r.cotizaciones);
    $("#est-t-n-meta").textContent = `de ${d.grano}${d.desde ? " desde el " + d.desde.split("-").reverse().join("/") : ", todo el historial"} · ${r.corredores} ${r.corredores === 1 ? "corredor" : "corredores"}`;

    $("#est-titulo-linea").textContent = `${d.grano}: mediana del precio en ${nombreMon}, por ${porQue}`;
    linea($("#est-linea"), d.series, d.moneda, d.agrupado);
    $("#est-leyenda").innerHTML = d.series.length > 1
      ? d.series.map((x, i) => `<span><span class="est-punto" style="background:${SERIES[i]}"></span>${esc(x.destino)}</span>`).join("") : "";

    // Tabla (la misma información, accesible y sin depender del color)
    const tiempos = [...new Set(d.series.flatMap((x) => x.puntos.map((p) => p.t)))].sort().reverse();
    $("#est-tabla").innerHTML = `<thead><tr><th>Período</th>${d.series.map((x) => `<th class="rv-num">${esc(x.destino)}</th>`).join("")}</tr></thead><tbody>` +
      tiempos.map((t) => `<tr><td>${esc(etiquetaPeriodo(t, d.agrupado))}</td>${d.series.map((x) => {
        const p = x.puntos.find((q) => q.t === t);
        return `<td class="rv-num">${p ? `${precio(p.v, d.moneda)} <small>(${p.n})</small>` : "—"}</td>`;
      }).join("")}</tr>`).join("") + "</tbody>";

    barras($("#est-barras"), d.por_mes);

    const max = Math.max(1, ...d.destinos_disponibles.map((x) => x.n));
    $("#est-ranking").innerHTML = d.destinos_disponibles.filter((x) => x.n).slice(0, 10).map((x) => `
      <button type="button" class="est-rank-fila" data-sumar="${esc(x.destino)}" title="Sumar ${esc(x.destino)} al gráfico">
        <span class="est-rank-nombre">${esc(x.destino)}</span>
        <span class="est-rank-barra"><span style="width:${(x.n / max * 100).toFixed(1)}%"></span></span>
        <span class="est-rank-n rv-num">${num(x.n)}</span>
      </button>`).join("") || '<p class="pt-vacio">Sin precios con destino en el período.</p>';
    $("#est-ranking-titulo").textContent = `Destinos con más precios en ${nombreMon}`;
  }

  let turno = 0;  // una respuesta vieja no pisa a una más nueva
  async function cargar() {
    const mio = ++turno;
    const p = new URLSearchParams({ moneda: $("#est-moneda").value || "USD", periodo: $("#est-periodo").value || "1a" });
    if ($("#est-grano").value) p.set("grano", $("#est-grano").value);
    if (elegidos) p.set("destinos", elegidos.join("|"));
    $("#est-cuerpo").classList.add("est-cargando");
    let r;
    try { r = await api("/api/estadisticas?" + p); } catch (e) { return fallo(e); } finally { if (mio === turno) $("#est-cuerpo").classList.remove("est-cargando"); }
    if (mio !== turno) return;
    datos = r;
    elegidos = datos.destinos;
    pintar();
  }
  const sumar = (x) => { if (x && elegidos.length < 3 && !elegidos.includes(x)) { elegidos = [...elegidos, x]; cargar(); } };

  $("#est-grano").onchange = () => { elegidos = null; cargar(); };
  $("#est-moneda").onchange = cargar;
  $("#est-periodo").onchange = cargar;
  $("#est-sumar").onchange = (e) => sumar(e.target.value);
  $("#est-elegidos").onclick = (e) => {
    const b = e.target.closest("[data-quitar]");
    if (b) { elegidos = elegidos.filter((x) => x !== b.dataset.quitar); cargar(); }
  };
  $("#est-ranking").onclick = (e) => { const b = e.target.closest("[data-sumar]"); if (b) sumar(b.dataset.sumar); };
  $("#est-ver-tabla").onclick = () => {
    const oculta = $("#est-tabla-caja").classList.toggle("oculto");
    $("#est-ver-tabla").textContent = oculta ? "Ver como tabla" : "Ocultar tabla";
  };
  let redibujo;
  addEventListener("resize", () => { clearTimeout(redibujo); redibujo = setTimeout(() => { if (datos && !$('[data-seccion="estadisticas"]').classList.contains("oculto")) pintar(); }, 200); });

  window.cargarEstadisticas = cargar;
})();
