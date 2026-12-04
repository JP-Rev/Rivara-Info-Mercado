"""Lector de chats exportados desde WhatsApp ("Exportar chat" → sin multimedia).

Formato de cada mensaje:  ``16/8/2022, 14:22 - Nombre: texto`` (las líneas
siguientes sin fecha son continuación del mismo mensaje).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Iterator

_RE_INICIO = re.compile(
    r"^‎?\[?(\d{1,2}/\d{1,2}/\d{2,4}),?\s+(\d{1,2}:\d{2})(?::\d{2})?\s*(?:[ap]\.?\s?m\.?)?\]?\s*(?:-\s*)?(.*)$",
    re.IGNORECASE,
)


@dataclass
class MensajeExportado:
    fecha: datetime
    remitente: str | None
    texto: str


def _fecha(d: str, h: str) -> datetime:
    dia, mes, anio = d.split("/")
    anio = int(anio) + (2000 if len(anio) == 2 else 0)
    hh, mm = h.split(":")
    return datetime(anio, int(mes), int(dia), int(hh), int(mm))


def leer_export(contenido: str) -> Iterator[MensajeExportado]:
    actual: MensajeExportado | None = None
    for linea in contenido.splitlines():
        linea = linea.replace("‎", "").replace(" ", " ")
        m = _RE_INICIO.match(linea)
        if m:
            if actual:
                yield actual
            resto = m.group(3)
            if ": " in resto:
                remitente, texto = resto.split(": ", 1)
            else:  # mensaje de sistema ("Los mensajes están cifrados...")
                remitente, texto = None, resto
            actual = MensajeExportado(_fecha(m.group(1), m.group(2)), remitente, texto)
        elif actual:
            actual.texto += "\n" + linea
    if actual:
        yield actual
