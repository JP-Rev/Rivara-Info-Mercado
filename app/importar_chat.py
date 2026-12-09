"""Importa chats exportados de WhatsApp desde la línea de comandos.

Uso:
    python -m app.importar_chat chat.txt --corredor "Ricardo Ellif" --excluir "Alejandro Bustamante"
    python -m app.importar_chat --reprocesar
"""

import argparse
from datetime import datetime

from .db import Base, SessionLocal, engine
from .ingesta import guardar_mensaje, reprocesar
from .whatsapp_export import leer_export


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("archivos", nargs="*", help="archivos .txt exportados de WhatsApp")
    ap.add_argument("--corredor", default="", help="nombre del corredor (por defecto, el remitente)")
    ap.add_argument("--excluir", action="append", default=[], help="remitente a ignorar (repetible)")
    ap.add_argument("--reprocesar", action="store_true", help="re-parsear los mensajes guardados")
    ap.add_argument("--desde", help="con --reprocesar: solo desde esta fecha (AAAA-MM-DD)")
    args = ap.parse_args()

    Base.metadata.create_all(engine)
    excluidos = {e.lower() for e in args.excluir}
    with SessionLocal() as s:
        for ruta in args.archivos:
            with open(ruta, encoding="utf-8-sig", errors="replace") as fh:
                contenido = fh.read()
            nuevos = dup = filas = 0
            for m in leer_export(contenido):
                if not m.remitente or m.remitente.lower() in excluidos:
                    continue
                msg, n = guardar_mensaje(
                    s, texto=m.texto, fecha=m.fecha, corredor=args.corredor or m.remitente,
                    origen="importacion", remitente=m.remitente,
                )
                if msg is None:
                    dup += 1
                else:
                    nuevos += 1
                    filas += n
                if (nuevos + dup) % 2000 == 0:
                    s.commit()
            s.commit()
            print(f"{ruta}: {nuevos} mensajes nuevos, {dup} duplicados, {filas} cotizaciones")
        if args.reprocesar:
            desde = datetime.strptime(args.desde, "%Y-%m-%d") if args.desde else None
            print("Reprocesado:", reprocesar(s, desde=desde))


if __name__ == "__main__":
    main()
