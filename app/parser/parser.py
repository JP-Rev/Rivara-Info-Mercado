"""Parser de mensajes de corredores de cereales.

Convierte el texto libre de un mensaje de WhatsApp en una lista de cotizaciones
(grano, destino, precio, moneda, plazo de pago, entrega, ...).

Estrategia (sin IA, 100 % reglas, reproducible):

1. Se procesa el mensaje línea por línea manteniendo un *contexto* (grano, destino,
   cosecha, entrega/plazo por defecto) que los encabezados van actualizando, p. ej.
   "🌽 *MAIZ*" o "🛳️ *Ros Nort/Sur*".
2. Las líneas de fundamentos (CBOT, MATBA, dólar, USDA, clima, análisis) se descartan.
3. Cada línea con precio se tokeniza y se arma una cotización por precio. Esto cubre
   tanto los listados ("* 175 usd – Cttual") como las líneas compactas con varios
   destinos ("Trigo pilar 299100 a12 chacabuco 293000 a12 x 7").

Cuando el parser cambia, se pueden re-procesar todos los mensajes guardados porque
el texto original se conserva siempre.
"""

from __future__ import annotations

import re
import unicodedata
from contextvars import ContextVar
from datetime import datetime
from dataclasses import asdict, dataclass, field

from .diccionarios import (
    CONDICIONES,
    DESTINOS,
    ENTREGA,
    GRANOS,
    MESES,
    NO_DESTINO,
    PATRONES_FUNDAMENTOS,
    UNIDADES_NO_PRECIO,
)

VERSION_PARSER = 7

USD_MIN, USD_MAX = 60, 3000  # USD/tn razonables (descarta primas "+8 usd" y variaciones)
ARS_MIN, ARS_MAX = 10_000, 20_000_000


# --------------------------------------------------------------------------- utilidades


def sin_acentos(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


EMOJIS_LUGAR = ("📍", "🚢", "🛳", "🏭", "⚓", "🏢")
_RE_KEYCAP = re.compile("(\\d)️?⃣")
_RE_TACHADO = re.compile(r"~[^~\n]+~")
_RE_FUNDAMENTOS = re.compile("|".join(PATRONES_FUNDAMENTOS), re.IGNORECASE)


def _quitar_simbolos(s: str) -> str:
    out = []
    for c in s:
        cat = unicodedata.category(c)
        if cat in ("So", "Sk", "Cf", "Co", "Cs") or c in "️‍⃣":
            out.append(" ")
        else:
            out.append(c)
    return "".join(out)


def normalizar_linea(linea: str) -> tuple[str, list[str]]:
    """Devuelve (texto normalizado en minúsculas sin acentos, observaciones extraídas).

    Las observaciones son el contenido entre paréntesis o comillas, que se saca del
    texto para que no confunda precios (p. ej. "( 210 usd + 5 usd )").
    """
    s = _RE_KEYCAP.sub(r"\1", linea)
    s = s.replace("“", '"').replace("”", '"').replace("´", "'")
    s = re.sub(r"[*_\[\]]", " ", s)
    obs: list[str] = []

    def _obs(m: re.Match) -> str:
        txt = m.group(1).strip(" .")
        if txt:
            obs.append(re.sub(r"\s+", " ", _quitar_simbolos(txt)).strip())
        return " "

    s = re.sub(r"\(([^()]*)\)", _obs, s)
    s = re.sub(r'"([^"]*)"', _obs, s)
    s = _quitar_simbolos(s)
    s = sin_acentos(s).lower()
    s = s.replace("–", " - ").replace("—", " - ").replace("·", " ").replace("•", " ")
    # unidades y abreviaturas frecuentes
    s = re.sub(r"\bu\s?\$\s?s\b|\bu\$d\b|\bus\$|\bu\$(?=\s?\d)", " usd ", s)
    s = re.sub(r"\bc\s*/\s*d(esc(arga)?)?\b\.?|\bcon\s+desc(arga)?\b\.?|\bc/desc\b", " cdesc ", s)
    s = re.sub(r"\bs\s*/\s*d(esc(arga)?)?\b\.?|\bsin\s+desc(arga)?\b\.?", " sdesc ", s)
    s = re.sub(r"\ba\s?\.?\s?12\b|\bart\.?\s?12\b|\bart\s+12\b", " a12 ", s)
    s = re.sub(r"\bg\s(\d{1,2})\b", r" g\1 ", s)
    s = re.sub(r"\ba\s+fijar\b", " a_fijar ", s)
    # "Dic25", "Mzo26/Abr26", "May25": se descarta el año pegado al mes
    s = re.sub(r"\b(ene|feb|mar|mzo|abr|may|jun|jul|ago|agos|sep|sept|oct|nov|dic)(\d{2})(?=$|[\s/,.;-])", r"\1", s)
    s = re.sub(r"\bcon\s+pago\b", " pago ", s)
    s = re.sub(r"(\d)\s*(dls|usd)\b", r"\1 \2", s)
    s = re.sub(r"\s+", " ", s).strip(" .-:,;!")
    return s, obs


# Alias de destinos y granos → regex (alias más largos primero para que "ros norte" gane a "ros").
def _alias_regex(d: dict[str, list[str]]) -> tuple[re.Pattern, dict[str, str]]:
    mapa: dict[str, str] = {}
    for canon, aliases in d.items():
        for a in aliases + [sin_acentos(canon).lower()]:
            mapa[a] = canon
    ordenados = sorted(mapa, key=len, reverse=True)
    patron = "|".join(re.escape(a).replace(r"\ ", r"\s+") for a in ordenados)
    return re.compile(rf"(?<![\w/])(?:{patron})(?![\w/])"), mapa


_RE_DEST, _MAPA_DEST = _alias_regex(DESTINOS)
_RE_GRANO, _MAPA_GRANO = _alias_regex(GRANOS)


def _canon(mapa: dict[str, str], texto: str) -> str:
    return mapa[re.sub(r"\s+", " ", texto)]


# --------------------------------------------------------------------------- tokenizador

_TOKEN = re.compile(
    r"""
    (?P<ars_rango>\$\s*(?P<ar1>\d{1,3})\s*/\s*(?P<ar2>\d{1,3}(?:\.\d{3})+))         # $575/577.000
  | (?P<ars>\$\s*(?P<a1>\d{1,3}(?:\.\d{3})+|\d+)(?:\s*/\s*(?P<a2>\d{1,3}(?:\.\d{3})+|\d+))?)
  | (?P<usd_pre>(?:usd|dls)\s*(?P<u1>\d+(?:[.,]\d+)?))                               # usd 183
  | (?P<usd_post>(?P<u2>\d+(?:[.,]\d+)?)(?:\s*/\s*(?P<u3>\d+(?:[.,]\d+)?))?\s*(?:usd|dls|dolares)\b)
  | (?P<num_rango>\b(?P<n1>\d{4,8})\s*/\s*(?P<n2>\d{4,8})\b)                          # 159000/160000
  | (?P<plazo>\bx\s*(?P<p1>\d{1,3}(?:\s*/\s*\d{1,3})?)(?:\s*(?:ult|hab|habiles|d|dias)\b)?)
  | (?P<pago>\bpago\s+(?:a\s+)?(?P<pg>\d{1,3}(?:\s*/\s*\d{1,3})?\s*(?:d|dias)(?:\s*habiles)?\b|\d{1,2}/\d{1,2}(?:/\d{2,4})?|contado|\d{1,3}\s*%|\w+))
  | (?P<fecha>\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b)
  | (?P<num>(?<![/\d])\d{1,3}(?:\.\d{3})+(?![\d/])|(?<![/\d.,])\d+(?:[.,]\d+)?(?![\d/]))
  | (?P<palabra>[a-z][\w.'/]*)
  | (?P<signo>[+])
  | (?P<sep>[-:,;!])
    """,
    re.VERBOSE,
)


@dataclass
class Tok:
    tipo: str
    texto: str
    valor: object = None
    valor2: object = None


def _num(s: str) -> float:
    s = s.strip()
    if re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
        return float(s.replace(".", ""))
    return float(s.replace(",", "."))


# Mínimo de precio en pesos; depende del año del mensaje (ver parsear_mensaje).
# ContextVar para que sea seguro con requests concurrentes en threads distintos.
_ARS_MIN_CTX: ContextVar[int] = ContextVar("ars_min", default=ARS_MIN)


def _ars(v: float, explicito: bool) -> float | None:
    _ars_min = _ARS_MIN_CTX.get()
    if explicito and 100 <= v <= 999 and _ars_min >= ARS_MIN:  # "$300" en mensajes de pesos = $300.000
        v *= 1000
    return v if _ars_min <= v <= ARS_MAX else None


def tokenizar(s: str) -> list[Tok]:
    toks: list[Tok] = []
    pos = 0
    # Los alias de destinos/granos de varias palabras se reconocen primero.
    especiales: list[tuple[int, int, Tok]] = []
    for m in _RE_GRANO.finditer(s):
        especiales.append((m.start(), m.end(), Tok("grano", m.group(), _canon(_MAPA_GRANO, m.group()))))
    for m in _RE_DEST.finditer(s):
        if any(a <= m.start() < b for a, b, _ in especiales):
            continue
        especiales.append((m.start(), m.end(), Tok("lugar", m.group(), _canon(_MAPA_DEST, m.group()))))
    especiales.sort(key=lambda x: x[0])

    def _tokens_tramo(tramo: str) -> list[Tok]:
        res = []
        for m in _TOKEN.finditer(tramo):
            g = m.lastgroup
            t = m.group()
            if g == "ars_rango":
                v1 = _ars(_num(m["ar1"]) * 1000, False)
                v2 = _ars(_num(m["ar2"]), False)
                res.append(Tok("precio", t, ("ARS", v1, v2)) if v1 else Tok("otro", t))
            elif g == "ars":
                v1 = _ars(_num(m["a1"]), True)
                v2 = _ars(_num(m["a2"]), True) if m["a2"] else None
                res.append(Tok("precio", t, ("ARS", v1, v2)) if v1 else Tok("otro", t))
            elif g in ("usd_pre", "usd_post"):
                v1 = _num(m["u1"] or m["u2"])
                v2 = _num(m["u3"]) if m["u3"] else None
                prev = tramo[: m.start()].rstrip()
                if prev.endswith(("+", "-")) and g == "usd_post" and v1 < USD_MIN:
                    res.append(Tok("otro", t))
                elif USD_MIN <= v1 <= USD_MAX:
                    res.append(Tok("precio", t, ("USD", v1, v2 if v2 and USD_MIN <= v2 <= USD_MAX else None)))
                else:
                    res.append(Tok("otro", t))
            elif g == "num_rango":
                v1, v2 = _ars(_num(m["n1"]), False), _ars(_num(m["n2"]), False)
                res.append(Tok("num_precio", t, ("ARS", v1, v2)) if v1 and v2 else Tok("otro", t))
            elif g == "plazo":
                resto = tramo[m.end():].lstrip()
                pal = re.match(r"[a-z%]+", resto)
                if pal and pal.group() in UNIDADES_NO_PRECIO | {"lote", "p", "pto", "punto"}:
                    res.append(Tok("otro", t))
                else:
                    res.append(Tok("plazo", t, re.sub(r"\s+", "", m["p1"]) + " días"))
            elif g == "pago":
                pg = m["pg"]
                if re.fullmatch(r"\d{1,2}/\d{1,2}(/\d{2,4})?", pg):
                    res.append(Tok("plazo", t, f"Pago {pg}"))
                elif re.match(r"\d", pg) and "%" not in pg:
                    n = re.sub(r"\s+", "", re.match(r"\d+(\s*/\s*\d+)?", pg).group())
                    res.append(Tok("plazo", t, f"{n} días" + (" hábiles" if "habil" in pg else "")))
                elif pg in ("contado", "ce", "contraentrega"):
                    res.append(Tok("plazo", t, "Contado" if pg == "contado" else "Contra entrega"))
                else:
                    res.append(Tok("otro", t))
            elif g == "fecha":
                res.append(Tok("fecha", t, t))
            elif g == "num":
                res.append(Tok("num", t, _num(t)))
            elif g == "palabra":
                w = t.strip(".:'/")
                partes = [p for p in w.split("/") if p]
                if partes and all(p in MESES for p in partes):
                    res.append(Tok("mes", t, "/".join(MESES[p] for p in partes)))
                elif len(partes) > 1 and all(p in MESES or p in ENTREGA for p in partes):
                    res.append(Tok("mes", t, "/".join(MESES.get(p) or ENTREGA[p] for p in partes)))
                elif w in ENTREGA:
                    res.append(Tok("entrega", t, ENTREGA[w]))
                elif w in ("ctdo", "contado"):
                    res.append(Tok("plazo", t, "Contado"))
                elif re.fullmatch(r"cam(ara)?|a12|g\d{1,2}|grado|w\d{3}", w):
                    cal = {"cam": "Cámara", "camara": "Cámara", "a12": "Art. 12", "grado": "Grado"}.get(w, w.upper())
                    res.append(Tok("calidad", t, cal))
                elif w in CONDICIONES:
                    res.append(Tok("cond", t))
                else:
                    res.append(Tok("palabra", t, w))
            elif g == "signo":
                res.append(Tok("signo", t))
            else:
                res.append(Tok("sep", t))
        return res

    for a, b, tok in especiales:
        if a < pos:
            continue
        toks.extend(_tokens_tramo(s[pos:a]))
        toks.append(tok)
        pos = b
    toks.extend(_tokens_tramo(s[pos:]))
    return toks


# --------------------------------------------------------------------------- parser


@dataclass
class Cotizacion:
    grano: str | None
    destino: str | None
    precio: float | None          # None en los negocios a fijar
    moneda: str | None
    precio_hasta: float | None = None
    plazo_pago: str | None = None
    entrega: str | None = None
    cosecha: str | None = None
    calidad: str | None = None
    observaciones: str | None = None
    linea_original: str = ""
    modalidad: str = "precio"      # precio | a_fijar
    prima: float | None = None     # a fijar: +15 (USD) o -2,5 (%) sobre la referencia
    prima_unidad: str | None = None  # USD | %
    referencia: str | None = None  # a fijar: "Pizarra Rosario", "Mercado comprador"…
    fijacion: str | None = None    # a fijar: período, "Del 20/4/27 al 20/5/27", "Hasta Dic 26"

    def dict(self) -> dict:
        return asdict(self)


@dataclass
class _Ctx:
    grano: str | None = None
    destino: str | None = None
    cosecha: str | None = None
    entrega_pendiente: str | None = None
    entrega_default: str | None = None
    variante: str | None = None
    obs_encabezado: str | None = None
    plazo_default: str | None = None
    entrega_pie: str | None = None       # "Entrega 7 días corridos" en el bloque de condiciones
    cosecha_mensaje: str | None = None   # cosecha anunciada antes del primer destino
    en_condiciones: bool = False         # después de un encabezado "Condiciones"
    pie_entrega: tuple | None = None     # (filas al momento, entrega) de una línea "FW Dic/Ene" sin precio
    inicio_seccion: int = 0              # primera fila del último encabezado de grano
    fijar_encabezado: bool = False       # "*Trigo A Fijar*": las líneas "Gl 24: +10 USD" son primas
    referencia_fijar: str | None = None  # "_Por Pizarra Rosario_" bajo ese encabezado
    filas: list = field(default_factory=list)


_RE_COSECHA = re.compile(r"\b(?:cos(?:echa)?\.?|campana)\s*(\d{2})(?:\s*/\s*(\d{2}))?\b")
_RE_COSECHA_SOLA = re.compile(r"^(\d{2})\s*[/ -]\s*(\d{2})$")


def _cosecha(s: str) -> str | None:
    m = _RE_COSECHA.search(s)
    if m:
        a, b = m.group(1), m.group(2)
        return f"{a}/{b}" if b else f"{int(a) - 1:02d}/{a}"
    m = _RE_COSECHA_SOLA.match(s.strip())
    if m and int(m.group(2)) == int(m.group(1)) + 1:
        return f"{m.group(1)}/{m.group(2)}"
    return None


_EMOJI_GRANO = {"🌱": "Soja", "🌽": "Maíz", "🥖": "Trigo", "🌾": "Trigo", "🌰": "Sorgo", "🌻": "Girasol"}


def _grano_por_emoji(linea: str) -> str | None:
    """'📍🌱 *Fijaciones Expogranos*': el emoji al comienzo indica el grano."""
    inicio = linea.strip()[:4]
    for e, g in _EMOJI_GRANO.items():
        if e in inicio:
            return g
    return None


def es_fundamentos(linea_sin_parentesis: str) -> bool:
    if _RE_FUNDAMENTOS.search(linea_sin_parentesis):
        return True
    palabras = linea_sin_parentesis.split()
    # Prosa larga (análisis) que no arranca con un grano.
    if len(palabras) > 30 and not _RE_GRANO.match(sin_acentos(palabras[0]).lower().strip("*_")):
        return True
    return False


def _titulo(s: str) -> str:
    return " ".join(p if p.isupper() and len(p) <= 3 else p.capitalize() for p in s.split())


def _procesar_linea_con_precios(toks: list[Tok], ctx: _Ctx, linea: str, obs: list[str]) -> list[Cotizacion]:
    filas: list[Cotizacion] = []
    sin_plazo: list[Cotizacion] = []
    dest_run: list[str] = []
    dest_actual: str | None = None
    grano = ctx.grano
    entrega_pend: list[str] = []
    entrega_linea: list[str] = []  # "ent 10 d", "hasta 5/12": aplica a toda la línea
    calidad_pend: str | None = None
    plazo_pend: str | None = None
    modo_cond = False
    ultimo_fue_precio = False
    inicio_segmento = True  # al comienzo de línea o después de un precio/plazo
    sig_toks = [t for t in toks if t.tipo not in ("sep", "signo")]
    # Línea que arranca con el precio ("175 usd – Dic", "u$s 175 Mar - u$s 170 Jul"):
    # lo que sigue a cada precio le pertenece a ese precio.
    estilo_post = bool(sig_toks) and (
        sig_toks[0].tipo == "precio" or (sig_toks[0].tipo == "num" and sig_toks[0].valor >= 100)
    )
    dest_inline: list[bool] = []
    lugares_run: list[str] = []
    flags = []
    if any(t.tipo == "palabra" and t.valor in ("fijacion", "fijaciones") for t in toks):
        flags.append("Fijación")
    if any(t.tipo == "palabra" and t.valor == "a_fijar" for t in toks):
        flags.append("A fijar")
    vio_grano = False  # palabras desconocidas solo cuentan como destino en líneas "Grano lugar precio"

    for i, t in enumerate(toks):
        sig = toks[i + 1] if i + 1 < len(toks) else None
        if t.tipo == "grano":
            if grano and t.valor != grano and filas:
                dest_actual = None
            grano = t.valor
            vio_grano = True
            dest_run = []
            inicio_segmento = True
            ultimo_fue_precio = False
            continue
        if t.tipo == "lugar":
            # Lista sin grano en la línea: "$197.000 con desc Ros - $190.000 Del guazu"
            # → el lugar que sigue a un precio es de ese precio.
            if estilo_post and filas and not dest_inline[-1] and not dest_run:
                filas[-1].destino = t.valor
                dest_inline[-1] = True
                continue
            if not modo_cond or (sig and sig.tipo in ("precio", "num")):
                if not lugares_run:  # un lugar conocido descarta palabras sueltas previas
                    dest_run = []
                dest_run.append(t.valor)
                lugares_run.append(t.valor)
                modo_cond = False
            ultimo_fue_precio = False
            continue
        if t.tipo == "palabra":
            w = t.valor
            if (
                inicio_segmento
                and vio_grano
                and not lugares_run
                and not modo_cond
                and not any(p in NO_DESTINO for p in w.split("/"))
                and len(w) >= 3
                and re.fullmatch(r"[a-z][a-z.']*", w)
            ):
                dest_run.append(_titulo(w))
            elif w in ("entrega", "ent", "hasta", "desde", "al") and sig and sig.tipo in ("fecha", "mes", "num", "entrega", "palabra"):
                # "entrega hasta el 5/12", "ent 7 d", "hasta 10/12"
                frase = [w]
                for t2 in toks[i + 1 : i + 6]:
                    if t2.tipo in ("fecha", "mes", "entrega") or (t2.tipo == "palabra" and t2.valor in ("el", "al", "hasta", "desde", "d", "dias", "habiles", "fin", "de")) or (t2.tipo == "num" and t2.valor < 60):
                        frase.append(t2.texto if t2.tipo != "entrega" else t2.valor)
                    else:
                        break
                if len(frase) > 1:
                    txt = " ".join(frase)
                    txt = re.sub(r"^(ent|entrega)\s+", "", txt)
                    entrega_linea.append(txt.capitalize())
            if len(dest_run) > 3:
                dest_run = dest_run[-3:]
            ultimo_fue_precio = False
            continue
        if t.tipo == "cond":
            modo_cond = True
            ultimo_fue_precio = False
            continue
        if t.tipo == "calidad":
            if ultimo_fue_precio and filas and not filas[-1].calidad:
                filas[-1].calidad = t.valor
            else:
                calidad_pend = t.valor
            continue
        if t.tipo in ("mes", "entrega"):
            txt = t.valor
            if t.tipo == "mes" and sig and sig.tipo == "num" and 20 <= sig.valor <= 40:
                txt = f"{txt} {int(sig.valor)}"
            # Mes con "hasta/desde" ya capturado arriba en la frase.
            prev = toks[i - 1] if i else None
            if not (prev and prev.tipo == "palabra" and prev.valor in ("hasta", "desde", "al", "el", "entrega", "ent")):
                entrega_pend.append(txt)
            ultimo_fue_precio = False
            continue
        if t.tipo == "fecha":
            prev = toks[i - 1] if i else None
            if filas and ultimo_fue_precio and not (prev and prev.tipo == "palabra"):
                entrega_pend.append(t.valor)
            elif not filas and not (prev and prev.tipo == "palabra"):
                entrega_pend.append(t.valor)
            continue
        if t.tipo == "plazo":
            if sin_plazo:
                for f in sin_plazo:
                    f.plazo_pago = t.valor
                sin_plazo = []
            else:
                plazo_pend = t.valor
            inicio_segmento = True
            ultimo_fue_precio = False
            continue

        precio = None
        if t.tipo == "precio":
            precio = t.valor
        elif t.tipo == "num_precio" and not modo_cond:
            precio = t.valor
        elif t.tipo == "num" and not modo_cond:
            v = t.valor
            prev = toks[i - 1] if i else None
            unidad_sig = sig and sig.tipo in ("palabra", "cond") and sig.valor in UNIDADES_NO_PRECIO
            if prev and prev.tipo in ("cond", "signo"):
                pass
            elif unidad_sig:
                pass
            elif _ARS_MIN_CTX.get() <= v <= ARS_MAX and v == int(v):
                precio = ("ARS", v, None)
            elif 100 <= v <= 999 and v == int(v):
                precio = ("USD", v, None)

        if precio:
            moneda, v1, v2 = precio
            if estilo_post and entrega_pend and filas and not filas[-1].entrega:
                filas[-1].entrega = " ".join(dict.fromkeys(entrega_pend))
                entrega_pend = []
            tenia_dest = bool(dest_run)
            if dest_run:
                dest_actual = " - ".join(dict.fromkeys(dest_run))
                dest_run = []
                lugares_run = []
            entrega = None
            if entrega_pend and not (filas and ultimo_fue_precio is False and not inicio_segmento and False):
                entrega = " ".join(dict.fromkeys(entrega_pend))
                entrega_pend = []
            fila = Cotizacion(
                grano=grano,
                destino=dest_actual,
                precio=v1,
                precio_hasta=v2,
                moneda=moneda,
                entrega=entrega,
                calidad=calidad_pend,
                plazo_pago=plazo_pend,
                linea_original=linea.strip(),
                observaciones="; ".join(obs) or None,
            )
            calidad_pend = None
            filas.append(fila)
            dest_inline.append(tenia_dest)
            if not plazo_pend:
                sin_plazo.append(fila)
            ultimo_fue_precio = True
            inicio_segmento = True
            continue
        ultimo_fue_precio = False

    # Texto de entrega que quedó después del último precio ("175 usd – Dic").
    if entrega_pend and filas:
        txt = " ".join(dict.fromkeys(entrega_pend))
        for f in reversed(filas):
            if f.entrega:
                break
            f.entrega = txt
    if entrega_linea:
        txt = " ".join(dict.fromkeys(entrega_linea))
        for f in filas:
            if not f.entrega:
                f.entrega = txt
            elif len(filas) == 1 and txt.lower() not in f.entrega.lower():
                f.entrega = f"{f.entrega} {txt.lower()}"
    # "Soja 375 usd - Entrega Oct/Nov en Neco y Bahía": lugares al final de la línea.
    if lugares_run and filas:
        resto = " / ".join(dict.fromkeys(lugares_run))
        for f, inline in zip(filas, dest_inline):
            if not inline:
                f.destino = resto
    if flags:
        for f in filas:
            f.calidad = f.calidad or " ".join(flags)
    if filas:
        ctx.grano = grano or ctx.grano
    return filas


_VARIANTES = [
    (r"\balto\s+oleico\b|\bao\b", "Alto oleico"),
    (r"\beudr\b", "EUDR"),
    (r"\bepa\b", "EPA"),
    (r"\b2\s?bsvs\b|\bbsvs\b", "2BSVS"),
    (r"\brtrs\b", "RTRS"),
    (r"\bvisec\b", "VISEC"),
    (r"\bnutts\b", "NUTTS"),
    (r"\bsustentable\b", "Sustentable"),
    (r"\bforrajera\b|\bforr\b", "Forrajera"),
    (r"\bcervecera\b", "Cervecera"),
    (r"\bhb4\b(?!.*lib)", "HB4"),
    (r"\bfijacion(es)?\b", "Fijación"),
]


def _variante(norm: str) -> str | None:
    if re.search(r"\blib(re)?\b", norm):  # "Lib hb4", "libre EPA": son condiciones, no variantes
        norm = re.sub(r"\blib(re)?\b.*$", "", norm)
    v = [nombre for patron, nombre in _VARIANTES if re.search(patron, norm)]
    return "+".join(v) if v else None


def _texto_destino_encabezado(toks: list[Tok], con_emoji: bool) -> str | None:
    lugares = [t.valor for t in toks if t.tipo == "lugar"]
    if lugares:
        return " / ".join(dict.fromkeys(lugares))
    if con_emoji:
        pal = [t.valor for t in toks if t.tipo == "palabra" and t.valor not in NO_DESTINO and len(t.valor) > 2]
        if 0 < len(pal) <= 3:
            return _titulo(" ".join(pal))
    return None



# Mensajes que no nombran el grano pero son inequívocamente de trigo (calidad
# de molinería). Solo se usa si el mensaje no menciona ningún grano.
_RE_MARCAS_TRIGO = re.compile(
    r"\b(?:art(?:iculo|\.)?\s*12|gluten|hb4|molino|harina|fusarium|escudete|panader[oa]s?|panificable|w\s?\d{3}"
    r"|(?:gtn|glt|glut|gl)\.?\s*(?:min\.?\s*)?\d{2})\b"
)
_RE_ALGUN_GRANO = re.compile(
    r"\b(?:" + "|".join(sorted({re.escape(a) for al in GRANOS.values() for a in al}, key=len, reverse=True)) + r")\b"
)
# "Condiciones", "Condiciones generales", "Condiciones de compra"...
_RE_ENCAB_CONDICIONES = re.compile(r"^condiciones\b.{0,30}$")
# Calidad suelta delante del precio, bajo un encabezado de destino:
#   "26 400.000" (gluten), "CC 280.000", "Prot 11 360.000", "Grado 2 300.000"
_RE_CALIDAD_PRECIO = re.compile(
    r"^(?P<cal>\d{2}|cc|cam(?:ara)?|prot(?:eina)?\.?\s*\d{1,2}(?:[.,]\d)?|g(?:rado)?\s*[123]"
    r"|(?:gtn|glt|glut|gluten|gl|g)\.?\s*\d{2})\s*[:=-]?\s+"
    r"\$?\s*(?P<precio>\d{1,3}(?:\.\d{3})+|\d{5,8})$"
)



def _limpiar_no_precios(norm: str) -> str:
    """Quita números que nunca son una cotización."""
    norm = re.sub(r"\bw\s+(\d{3})\b", r"w\1", norm)                       # fuerza panadera: "w 350"
    norm = re.sub(r"\b(?:menos|mas|bonif\w*|reb\w*)\s*\$\s*\d{1,4}\b", " ", norm)  # "menos $ 800"
    norm = re.sub(r"\b\d{1,3}\s+pesos\b", " ", norm)                        # "le mejoro 100 pesos"
    # porcentajes, salvo "pago 50%"
    norm = re.sub(r"(pago\s+(?:a\s+)?)?\d+(?:[.,]\d+)?\s*%",
                  lambda m: m.group(0) if m.group(1) else " ", norm)
    return re.sub(r"\s{2,}", " ", norm).strip()


def _inferir_grano(texto_norm: str) -> str | None:
    """Grano del mensaje antes de leerlo línea por línea.

    Sin ningún grano nombrado, las marcas de molinería indican trigo. Si el único
    grano nombrado es el trigo (p. ej. recién al pie: "Trigo a fijar…") y hay
    marcas de trigo, también vale desde la primera línea.
    """
    nombrados = {_MAPA_GRANO.get(re.sub(r"\s+", " ", m.group())) for m in _RE_GRANO.finditer(texto_norm)}
    if not _RE_ALGUN_GRANO.search(texto_norm):
        return "Trigo" if _RE_MARCAS_TRIGO.search(texto_norm) else None
    if nombrados == {"Trigo"} and _RE_MARCAS_TRIGO.search(texto_norm):
        return "Trigo"
    return None


def _calidad_corta(cal: str, grano: str | None) -> str:
    cal = cal.strip()
    if re.fullmatch(r"\d{2}", cal):
        return f"Gluten {cal}" if grano == "Trigo" else cal
    if cal == "a12":
        return "Art. 12"
    if cal in ("cc", "cam", "camara"):
        return "Cámara" if cal != "cc" else "CC"
    m = re.match(r"prot(?:eina)?\.?\s*(.+)", cal)
    if m:
        return f"Prot. {m.group(1)}"
    m = re.fullmatch(r"(?:gtn|glt|glut|gluten|gl|g)\.?\s*(\d{2})", cal)  # "Gtn 26" = gluten 26
    if m:
        return f"Gluten {m.group(1)}"
    m = re.match(r"g(?:rado)?\s*([123])", cal)
    return f"Grado {m.group(1)}" if m else cal


# --------------------------------------------------------------------------- a fijar
# "A fijar por Piz Ros hasta Dic 26", "A fijar por mercado comprador ( Plus +15
# USD ) del 20/4/27 al 20/5/27", "Fix proporcional mensual hasta Dic 27",
# "Soja Chivilcoy a fijar prop - usd24 por mercado MOA hasta 31/10/24".
# No tienen precio: se guardan la prima, la referencia y el período de fijación.

_RE_FIJAR = re.compile(r"\b(?:a_fijar|fijar|fix|fijacion)\b")
_PIZARRAS = {"ros": "Rosario", "rosario": "Rosario", "bb": "Bahía Blanca", "bahia": "Bahía Blanca",
             "bahia blanca": "Bahía Blanca", "qq": "Quequén", "quequen": "Quequén",
             "cba": "Córdoba", "cordoba": "Córdoba", "necochea": "Necochea", "neco": "Necochea"}
_RE_REF_PIZARRA = re.compile(
    r"\bpiz(?:arra)?\.?(?:\s+(bahia blanca|ros(?:ario)?|bb|bahia|qq|quequen|necochea|neco|cba|cordoba)\b)?")
_RE_REF_MERCADO = re.compile(r"\b(?:mercado|mkt|mdo)\.?\s+comprador\b(?:\s+ros(?:ario)?\b)?")
_RE_REF_MATBA = re.compile(r"\b(?:mercado\s+)?(?:moa|matba|a3)\b")
_RE_REF_PROP = re.compile(r"\bprop(?:orcional)?\.?(\s+mensual)?\b")
_F = r"\d{1,2}/\d{1,2}(?:/\d{2,4})?"
_M = (r"(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre|octubre|noviembre|diciembre"
      r"|ene|feb|mar|mzo|abr|may|jun|jul|ago|agos|agost|sep|sept|set|oct|nov|dic)\.?(?:\s+\d{2,4}\b)?")
_RE_PERIODO_DEL = re.compile(rf"\bdel?\s+({_F})\s+(?:al|a|h|hasta)\s+({_F})")
_RE_PERIODO_HASTA = re.compile(rf"(?:\bdesde\s+(la\s+entrega|{_F}|{_M})\s+)?\b(?:hasta|h)\s+(?:el\s+)?({_F}|{_M})(?![\w/])")
_RE_PRIMA_PALABRA = re.compile(r"\b(?:plus|prima)\s*:?\s*([+-])?\s*(\d+(?:[.,]\d+)?)\s*(usd|dls|%)?")
_RE_PRIMA_USD_ANTES = re.compile(r"([+-])\s*(?:usd|dls)\s*(\d+(?:[.,]\d+)?)")
_RE_PRIMA_SIGNO = re.compile(r"([+-])\s*(\d+(?:[.,]\d+)?)\s*(usd|dls|%)")
# Bajo "*Trigo A Fijar*": "_Por Pizarra Rosario_", "_Por Mercado Lagomarsino_"
_RE_POR_REFERENCIA = re.compile(r"^por\s+(pizarra|piz\.?|mercado|mdo\.?)\s+(.+)$")
# … y las filas "Art 12: llena", "Gl 24: +10 USD", "Prot 8: -15 USD"
_RE_CALIDAD_PRIMA = re.compile(
    r"^(?P<cal>a12|cam(?:ara)?|g(?:rado)?\s*[123]|prot(?:eina)?\.?\s*\d{1,2}(?:[.,]\d)?"
    r"|(?:gtn|glt|glut|gluten|gl)\.?\s*\d{2})\s*[:=-]?\s*"
    r"(?P<v>llena|(?P<signo>[+-])\s*(?P<n>\d+(?:[.,]\d+)?)\s*(?P<u>usd|dls|%)?)(?P<resto>\s+\D.*)?$"
)
# Gluten pegado al precio: "$310.000,- gl min 24", "$315.000 min 22g", "$325.000 24 gl"
_RE_GLUTEN_LINEA = re.compile(r"\b(?:gtn|glt|glut|gluten|gl)\.?\s*(min\.?\s*)?(\d{2})\b")
_RE_GLUTEN_DESPUES = re.compile(r"(?:^|\s)(?<!max )(?<!max\. )(?<!maximo )(min(?:imo)?\.?\s*)?(\d{2})\s?(?:g|gl|gtn|glut|gluten)\b\.?(?!\s*/)")
# Condición cámara al final del precio: "$300.000 cc"
_RE_CAMARA_LINEA = re.compile(r"(?:\d{3}|\.\d{3})\s*(?:,-)?\s+(cc|cam|camara)\.?$")
# "Recibo hasta el 10/01" después de los precios de un destino
_RE_RECIBO_HASTA = re.compile(r"^(?:recibo|recibimos|recepcion|descarga)\s+hasta\s+(?:el\s+)?(\d{1,2}/\d{1,2}(?:/\d{2,4})?)$")


_RE_PLAZA = re.compile(r"^(bahia blanca|rosario|ros|bb|bahia|qq|quequen|necochea|neco|cba|cordoba)\b\s*(.*)$")


def _referencia_por(m: re.Match) -> tuple[str, str | None]:
    """→ (referencia, destino pegado detrás: "Por Pizarra Rosario SARANDÍ")."""
    tipo, resto = m.group(1), m.group(2).strip(" .")
    if tipo.startswith("piz"):
        mp = _RE_PLAZA.match(resto)
        if mp:
            dest = _texto_destino_encabezado(tokenizar(mp.group(2)), False) if mp.group(2) else None
            return f"Pizarra {_PIZARRAS[mp.group(1)]}", dest
        return f"Pizarra {_titulo(resto)}", None
    return (f"Mercado {_titulo(resto)}" if resto != "comprador" else "Mercado comprador"), None


def _mes_titulo(txt: str) -> str:
    return " ".join(p.capitalize() if p.isalpha() else p for p in txt.replace(".", "").split())


def _periodo(s: str) -> str | None:
    m = _RE_PERIODO_DEL.search(s)
    if m:
        return f"Del {m.group(1)} al {m.group(2)}"
    m = _RE_PERIODO_HASTA.search(s)
    if m:
        hasta = _mes_titulo(m.group(2))
        if m.group(1):
            return f"Desde {_mes_titulo(m.group(1)) if 'entrega' not in m.group(1) else 'la entrega'} hasta {hasta}"
        return f"Hasta {hasta}"
    return None


def _referencia(s: str) -> str | None:
    partes = []
    m = _RE_REF_PIZARRA.search(s)
    if m:
        partes.append(f"Pizarra {_PIZARRAS[m.group(1)]}" if m.group(1) else "Pizarra")
    elif _RE_REF_MERCADO.search(s):
        partes.append("Mercado comprador")
    elif _RE_REF_MATBA.search(s):
        partes.append("Matba/A3")
    m = _RE_REF_PROP.search(s)
    if m:
        partes.append("proporcional mensual" if m.group(1) else "proporcional")
    if not partes:
        return None
    ref = ", ".join(partes)
    return ref[0].upper() + ref[1:]


def _prima(textos: list[str]) -> tuple[float | None, str | None]:
    for t in textos:
        for rx in (_RE_PRIMA_PALABRA, _RE_PRIMA_USD_ANTES, _RE_PRIMA_SIGNO):
            m = rx.search(t)
            if not m:
                continue
            if rx is _RE_PRIMA_USD_ANTES:
                signo, valor, unidad = m.group(1), m.group(2), "usd"
            else:
                signo, valor, unidad = m.group(1), m.group(2), m.group(3) or "usd"
            v = float(valor.replace(",", "."))
            if v > 200:  # no es una prima: un precio o un volumen
                continue
            return (-v if signo == "-" else v), ("%" if unidad == "%" else "USD")
    return None, None


def _fila_a_fijar(linea: str, crudo: str, obs: list[str], ctx: "_Ctx") -> Cotizacion | None:
    """Una línea "a fijar" sin precio → fila con prima, referencia y período."""
    m = _RE_FIJAR.search(crudo)
    if not m:
        return None
    prefijo, sufijo = crudo[: m.start()], crudo[m.start():]
    obs_norm = [normalizar_linea(o)[0] for o in obs]
    periodo = _periodo(sufijo) or _periodo(" ".join(obs_norm))
    referencia = _referencia(sufijo) or _referencia(prefijo)
    prima, unidad = _prima(obs_norm + [sufijo, prefijo])
    if not (periodo or referencia or prima is not None):
        return None  # "Trabajamos Trigo a fijar": encabezado, no una oferta
    # Lo que está antes de "a fijar" puede traer grano, destino y entrega
    # ("Soja Chivilcoy a fijar…", "Entrega Nov : A fijar…"), sin confundir la
    # plaza de la pizarra ("piz ros") con el destino.
    limpio = _RE_REF_MATBA.sub(" ", _RE_REF_MERCADO.sub(" ", _RE_REF_PIZARRA.sub(" ", prefijo)))
    toks = tokenizar(limpio)
    granos = [t.valor for t in toks if t.tipo == "grano"]
    grano = granos[0] if granos else (ctx.grano or _grano_por_emoji(linea))
    if not grano:
        return None
    lugares = [t.valor for t in toks if t.tipo == "lugar"]
    entregas = [t.valor for t in toks if t.tipo in ("mes", "entrega")]
    notas = [o for o in obs if not _RE_PRIMA_PALABRA.match(normalizar_linea(o)[0])]
    if prima is None and not any(re.search(r"\b(?:plus|prima)\b", o) for o in obs_norm) \
            and re.search(r"\b(?:plus|prima)\b.*\b(?:convenir|consultar)\b", crudo):
        notas.insert(0, "Prima a convenir")
    return Cotizacion(
        grano=grano, destino=lugares[0] if lugares else ctx.destino, precio=None, moneda=None,
        entrega=" ".join(dict.fromkeys(entregas)) if entregas else (ctx.entrega_default or ctx.entrega_pendiente),
        cosecha=ctx.cosecha, calidad=ctx.variante,
        observaciones="; ".join(dict.fromkeys(notas)) or None, linea_original=linea.strip(),
        modalidad="a_fijar", prima=prima, prima_unidad=unidad if prima is not None else None,
        referencia=referencia, fijacion=periodo,
    )


def parsear_mensaje(texto: str, fecha: datetime | None = None) -> list[dict]:
    """Devuelve la lista de cotizaciones (dicts) encontradas en un mensaje.

    ``fecha`` (opcional) ajusta el rango de precios en pesos: hasta 2021 los precios
    por tonelada eran de 4-5 cifras (p. ej. maíz $8.900 en 2020).
    """
    _ARS_MIN_CTX.set(3_000 if fecha and fecha.year <= 2021 else ARS_MIN)
    if not texto or "multimedia omitido" in texto.lower():
        return []
    texto = _RE_TACHADO.sub(" ", texto)  # ~tachado~ = oferta retirada
    ctx = _Ctx()
    ctx.grano = _inferir_grano(" ".join(normalizar_linea(l)[0] or "" for l in texto.splitlines()))
    resultado: list[Cotizacion] = []

    for linea in texto.splitlines():
        if not linea.strip():
            continue
        sin_par = re.sub(r"\([^()]*\)", " ", linea)
        if es_fundamentos(sin_par):
            continue
        con_emoji_lugar = any(e in linea for e in EMOJIS_LUGAR)
        norm, obs = normalizar_linea(linea)
        crudo = norm or ""  # antes de limpiar: "- 2,5%" o "+15 usd" son la prima de un a fijar
        norm = _limpiar_no_precios(crudo)
        if not norm:
            continue

        # Bloque de condiciones al pie: no trae precios (el "100%" o "$1000 x
        # pto" de una rebaja no son cotizaciones), solo entrega y pago generales.
        if _RE_ENCAB_CONDICIONES.match(norm):
            ctx.en_condiciones = True
            continue
        if ctx.en_condiciones and not _RE_ALGUN_GRANO.search(norm):
            m_ent = re.search(r"\bentrega:?\s+(.+)$", linea.strip(), re.IGNORECASE)
            if m_ent and norm.startswith("entrega") and not ctx.entrega_pie:
                ctx.entrega_pie = m_ent.group(1).strip(" .*").capitalize()
            plazos = [t.valor for t in tokenizar(norm) if t.tipo == "plazo"]
            if plazos and not ctx.plazo_default:
                ctx.plazo_default = plazos[0]
            continue
        ctx.en_condiciones = False

        # Encabezado "*Trigo A Fijar*" seguido de "_Por Pizarra X_", destinos y
        # filas "Calidad: ±N USD" / "Calidad: llena".
        if ctx.fijar_encabezado:
            m_ref = _RE_POR_REFERENCIA.match(norm)
            if m_ref:
                ctx.referencia_fijar, dest = _referencia_por(m_ref)
                if dest:
                    ctx.destino = dest
                continue
            m_cp = _RE_CALIDAD_PRIMA.match(crudo)
            if m_cp and ctx.grano:
                if m_cp.group("v") == "llena":
                    prima, unidad, notas = 0.0, "USD", ["Llena"]
                else:
                    v = float(m_cp.group("n").replace(",", "."))
                    prima = -v if m_cp.group("signo") == "-" else v
                    unidad, notas = ("%" if m_cp.group("u") == "%" else "USD"), []
                resultado.append(Cotizacion(
                    grano=ctx.grano, destino=ctx.destino, precio=None, moneda=None,
                    entrega=ctx.entrega_default or ctx.entrega_pendiente, cosecha=ctx.cosecha,
                    calidad=_calidad_corta(m_cp.group("cal"), ctx.grano),
                    observaciones="; ".join(notas + obs) or None, linea_original=linea.strip(),
                    modalidad="a_fijar", prima=prima, prima_unidad=unidad,
                    referencia=ctx.referencia_fijar,
                ))
                # "Prot 11:llena    CARLOS CASARES*": el destino siguiente quedó pegado
                if m_cp.group("resto"):
                    dest = _texto_destino_encabezado(tokenizar(m_cp.group("resto")), False)
                    if dest:
                        ctx.destino = dest
                continue

        # "26 400.000" bajo un encabezado de destino: calidad + precio.
        m_cp = _RE_CALIDAD_PRECIO.match(norm)
        if m_cp and ctx.grano and ctx.destino:
            precio = _ars(float(m_cp.group("precio").replace(".", "")), False)
            if precio:
                resultado.append(Cotizacion(
                    grano=ctx.grano, destino=ctx.destino, precio=precio, moneda="ARS",
                    entrega=ctx.entrega_default or ctx.entrega_pendiente, cosecha=ctx.cosecha,
                    calidad=_calidad_corta(m_cp.group("cal"), ctx.grano),
                    observaciones="; ".join(obs) or None, linea_original=linea.strip(),
                ))
                continue

        toks = tokenizar(norm)
        if not any(t.tipo == "grano" for t in toks):
            em = _grano_por_emoji(linea)
            if em:
                toks.insert(0, Tok("grano", "", em))
        tiene_precio = any(t.tipo in ("precio", "num_precio") for t in toks) or any(
            t.tipo == "num" and (_ARS_MIN_CTX.get() <= t.valor <= ARS_MAX or 100 <= t.valor <= 999) for t in toks
        )
        granos = [t.valor for t in toks if t.tipo == "grano"]
        cos = _cosecha(norm)
        if cos:
            ctx.cosecha = cos
            if ctx.destino is None and not resultado:
                ctx.cosecha_mensaje = cos

        if granos and granos[0] != ctx.grano:
            if ctx.grano is not None:
                ctx.destino = None
                ctx.cosecha = cos
                ctx.entrega_pendiente = None
                ctx.entrega_default = None
            ctx.grano = granos[0]
            ctx.fijar_encabezado = False
            ctx.referencia_fijar = None
        if granos and not tiene_precio:
            ctx.inicio_seccion = len(resultado)
            ctx.variante = _variante(norm)
            ctx.obs_encabezado = "; ".join(obs) or None

        if not tiene_precio:
            # La fila a fijar se agrega, y la línea sigue valiendo como contexto
            # igual que antes (no cambia lo que se lee en las líneas con precio).
            fila = _fila_a_fijar(linea, crudo, obs, ctx)
            if fila:
                resultado.append(fila)
            elif granos and _RE_FIJAR.search(crudo) and len(toks) <= 4:
                ctx.fijar_encabezado = True  # "*Trigo A Fijar*" solo: las filas vienen abajo
                ctx.referencia_fijar = _referencia(crudo)
            m_rec = _RE_RECIBO_HASTA.match(norm)
            if m_rec and resultado:
                for f in resultado:
                    if f.destino == ctx.destino and not f.entrega:
                        f.entrega = f"Hasta {m_rec.group(1)}"
                continue
            # Encabezado o línea de contexto.
            m_dest = re.search(r"\bdestino:?\s+(.+)$", norm)
            dest = _texto_destino_encabezado(toks, con_emoji_lugar)
            if m_dest and not dest:
                dest = _titulo(m_dest.group(1).split(" opcion")[0])
            if dest:
                if dest != ctx.destino and not cos:
                    ctx.cosecha = ctx.cosecha_mensaje
                ctx.destino = dest
            entregas = [t.valor for t in toks if t.tipo in ("mes", "entrega")]
            if entregas and (norm.startswith(("entrega", "ent ")) or re.search(r"\bdescarga\s+(?:inmediata|inmediato|disponible)\b", norm)):
                ctx.entrega_default = " ".join(dict.fromkeys(entregas))
            elif entregas and len(toks) <= 6 and not dest:
                ctx.entrega_pendiente = " ".join(dict.fromkeys(entregas))
            m_ent = re.match(r"^entrega:?\s+(hasta|desde)\s+(.+)$", norm)
            if m_ent:
                ctx.entrega_default = f"{m_ent.group(1).capitalize()} {m_ent.group(2)}"
            plazos = [t.valor for t in toks if t.tipo == "plazo"]
            if plazos:
                ctx.plazo_default = plazos[0]
            # "FW DIC/ENE" / "Entrega Dic-Ene" después de los precios: vale para
            # todo el mensaje, si no vienen más precios detrás (se decide al final).
            solo_entrega = all(
                t.tipo in ("mes", "entrega", "sep") or (t.tipo == "palabra" and t.valor in ("fw", "forward", "entrega", "ent"))
                for t in toks
            )
            if resultado and entregas and solo_entrega and re.match(r"^(?:fw|forward|entrega|ent)\b", norm):
                ctx.pie_entrega = (len(resultado), " ".join(dict.fromkeys(entregas)))
            continue

        filas = _procesar_linea_con_precios(toks, ctx, linea, obs)
        plazo_obs = next(
            (t.valor for o in obs for t in tokenizar(normalizar_linea(o)[0]) if t.tipo == "plazo"), None
        )
        for f in filas:
            if not f.plazo_pago and plazo_obs:
                f.plazo_pago = plazo_obs
            if not f.entrega and ctx.entrega_default:
                f.entrega = ctx.entrega_default
            f.grano = f.grano or ctx.grano
            if not f.destino:
                f.destino = ctx.destino
            if not f.entrega and ctx.entrega_pendiente:
                f.entrega = ctx.entrega_pendiente
            f.cosecha = f.cosecha or ctx.cosecha
            if ctx.obs_encabezado and not granos:
                f.observaciones = "; ".join(x for x in (ctx.obs_encabezado, f.observaciones) if x)
            m_gl = _RE_GLUTEN_LINEA.search(norm)
            if not m_gl:
                m_gl = _RE_GLUTEN_DESPUES.search(norm)
                if m_gl and not 15 <= int(m_gl.group(2)) <= 45:
                    m_gl = None
            if m_gl and f.grano == "Trigo" and not f.calidad:
                f.calidad = f"Gluten {m_gl.group(2)}" + (" mín." if m_gl.group(1) else "")
            m_cc = _RE_CAMARA_LINEA.search(norm)
            if m_cc and f.grano == "Trigo" and not f.calidad:
                f.calidad = _calidad_corta(m_cc.group(1), f.grano)
            var = _variante(norm) if granos else ctx.variante
            if var:
                f.calidad = f"{var} {f.calidad}" if f.calidad else var
        if filas:
            ctx.entrega_pendiente = None
            if granos:  # línea estilo "Trigo navarro 275000 ..." → contexto para la siguiente
                ctx.destino = filas[-1].destino or ctx.destino
        resultado.extend(f for f in filas if f.grano)

    for f in resultado:
        if not f.plazo_pago and ctx.plazo_default:
            f.plazo_pago = ctx.plazo_default
        if not f.entrega and ctx.entrega_pie:
            f.entrega = ctx.entrega_pie
    if ctx.pie_entrega and ctx.pie_entrega[0] == len(resultado):
        for f in resultado[ctx.inicio_seccion:]:
            f.entrega = f.entrega or ctx.pie_entrega[1]
    return [f.dict() for f in resultado]
