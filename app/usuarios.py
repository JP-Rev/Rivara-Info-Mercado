"""Administración de usuarios por consola (sobre todo, crear el primer admin).

Dentro del contenedor:
    docker exec -it infomercado python -m app.usuarios crear --usuario jp --nombre "Nombre" --admin
    docker exec -it infomercado python -m app.usuarios listar
    docker exec -it infomercado python -m app.usuarios clave --usuario jp
    docker exec -it infomercado python -m app.usuarios desactivar --usuario jp

La contraseña se pide por teclado (no va en la línea de comandos: quedaría en el
historial del shell y en `ps`).
"""

from __future__ import annotations

import argparse
import getpass
import sys

from sqlalchemy import select

from .auth import cerrar_sesiones_de, hashear_clave, normalizar_usuario, validar_clave_nueva
from .db import Base, SessionLocal, engine
from .models import Usuario


def _pedir_clave() -> str:
    if not sys.stdin.isatty():
        sys.exit("Hace falta una terminal para pedir la contraseña: usá `docker exec -it ...`.")
    while True:
        clave = getpass.getpass("Contraseña nueva: ")
        try:
            validar_clave_nueva(clave)
        except ValueError as e:
            print(e)
            continue
        if getpass.getpass("Repetila: ") != clave:
            print("No coinciden, probá de nuevo.")
            continue
        return clave


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m app.usuarios")
    sub = ap.add_subparsers(dest="accion", required=True)
    c = sub.add_parser("crear", help="crea un usuario")
    c.add_argument("--usuario", required=True, help="nombre de usuario o correo")
    c.add_argument("--nombre", default=None, help="nombre para mostrar")
    c.add_argument("--admin", action="store_true", help="puede importar, activar fuentes y gestionar usuarios")
    sub.add_parser("listar", help="lista los usuarios")
    k = sub.add_parser("clave", help="cambia la contraseña y cierra sus sesiones")
    k.add_argument("--usuario", required=True)
    for nombre in ("desactivar", "activar"):
        d = sub.add_parser(nombre)
        d.add_argument("--usuario", required=True)
    a = ap.parse_args()

    Base.metadata.create_all(engine)
    with SessionLocal() as s:
        if a.accion == "listar":
            for u in s.scalars(select(Usuario).order_by(Usuario.usuario)):
                print(f"{u.usuario:30} {u.nombre or '':25} {'admin' if u.es_admin else 'usuario':8} "
                      f"{'activo' if u.activo else 'INACTIVO'}  último ingreso: {u.ultimo_ingreso or '-'}")
            return

        nombre = normalizar_usuario(a.usuario)
        u = s.scalar(select(Usuario).where(Usuario.usuario == nombre))

        if a.accion == "crear":
            if u:
                sys.exit(f"Ya existe el usuario «{nombre}». Para cambiarle la clave: python -m app.usuarios clave --usuario {nombre}")
            u = Usuario(usuario=nombre, nombre=a.nombre, clave_hash=hashear_clave(_pedir_clave()), es_admin=a.admin)
            s.add(u)
            s.commit()
            print(f"Listo: usuario «{nombre}» creado{' como administrador' if a.admin else ''}.")
            return

        if not u:
            sys.exit(f"No existe el usuario «{nombre}».")
        if a.accion == "clave":
            u.clave_hash = hashear_clave(_pedir_clave())
        else:
            u.activo = a.accion == "activar"
        cerrar_sesiones_de(s, u.id)
        s.commit()
        print(f"Listo: «{nombre}» actualizado y sus sesiones cerradas.")


if __name__ == "__main__":
    main()
