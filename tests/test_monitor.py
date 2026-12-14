from datetime import datetime, timedelta

import pytest
from sqlalchemy import delete

from app import config, correo, monitor
from app.db import SessionLocal, migrar
from app.models import Ajuste

T0 = datetime(2026, 12, 1, 10, 0)


@pytest.fixture
def entorno(monkeypatch):
    migrar()
    with SessionLocal() as s:
        s.execute(delete(Ajuste))
        s.commit()
    enviados, estado = [], {"ok": True, "detalle": "Conectado."}
    monkeypatch.setattr(config, "SMTP_HOST", "notificador")
    monkeypatch.setattr(config, "MAIL_FROM", "avisos@example.com")
    monkeypatch.setattr(config, "MONITOR_FALLOS_PARA_AVISAR", 2)
    monkeypatch.setattr(config, "MONITOR_SILENCIO_HORAS", 0)
    monkeypatch.setattr(monitor, "_ultimo_webhook", None)
    monkeypatch.setattr(monitor, "consultar_evolution", lambda: (estado["ok"], estado["detalle"]))
    monkeypatch.setattr(correo, "enviar", lambda para, asunto, cuerpo: enviados.append((para, asunto, cuerpo)))
    with SessionLocal() as s:
        monitor.guardar(s, "avisos_destinatarios", "yo@example.com")
        s.commit()
        yield s, estado, enviados


def test_caida_aviso_y_reconexion(entorno):
    s, estado, enviados = entorno
    assert monitor.controlar(s, T0)["estado"] == "conectado" and enviados == []

    estado.update(ok=False, detalle="La sesión de WhatsApp está cerrada")
    assert monitor.controlar(s, T0 + timedelta(minutes=2))["estado"] == "conectado"  # un fallo: todavía no avisa
    assert enviados == []
    r = monitor.controlar(s, T0 + timedelta(minutes=4))
    assert r["estado"] == "caido" and r["caido_desde"] == "2026-12-01T10:02:00"
    assert [a for _, a, _ in enviados] == ["[Info Mercado] WhatsApp desconectado"]
    assert "escaneá el QR" in enviados[0][2] and enviados[0][0] == ["yo@example.com"]

    monitor.controlar(s, T0 + timedelta(minutes=6))  # sigue caído: no repite
    assert len(enviados) == 1

    estado.update(ok=True, detalle="Conectado.")
    r = monitor.controlar(s, T0 + timedelta(minutes=64))
    assert r["estado"] == "conectado" and r["caido_desde"] is None
    assert enviados[-1][1] == "[Info Mercado] WhatsApp reconectado" and "1 h 2 min" in enviados[-1][2]


def test_corte_corto_no_avisa(entorno):
    s, estado, enviados = entorno
    estado["ok"] = False
    monitor.controlar(s, T0)
    estado["ok"] = True
    monitor.controlar(s, T0 + timedelta(minutes=2))
    assert enviados == []


def test_informe_periodico(entorno):
    s, estado, enviados = entorno
    monitor.controlar(s, T0)  # primer control: solo arranca a contar
    monitor.controlar(s, T0 + timedelta(days=14, hours=23))
    assert enviados == []
    monitor.controlar(s, T0 + timedelta(days=15))
    assert enviados[-1][1] == "[Info Mercado] Control de WhatsApp: conectado"
    assert "cada 15 días" in enviados[-1][2]
    monitor.controlar(s, T0 + timedelta(days=16))
    assert len(enviados) == 1
    monitor.guardar(s, "informe_dias", 3)
    monitor.controlar(s, T0 + timedelta(days=18))
    assert len(enviados) == 2


def test_mail_que_falla_se_reintenta(entorno, monkeypatch):
    s, estado, enviados = entorno

    def roto(*a):
        raise ConnectionRefusedError("relay caído")

    monkeypatch.setattr(correo, "enviar", roto)
    estado["ok"] = False
    monitor.controlar(s, T0)
    r = monitor.controlar(s, T0 + timedelta(minutes=2))
    assert r["estado"] == "caido" and "relay caído" in r["error_mail"]
    monkeypatch.setattr(correo, "enviar", lambda para, asunto, cuerpo: enviados.append(asunto))
    r = monitor.controlar(s, T0 + timedelta(minutes=4))
    assert enviados == ["[Info Mercado] WhatsApp desconectado"] and r["error_mail"] is None


def test_destinatarios():
    assert monitor.normalizar_destinatarios("A@Rivara.com.ar; b@x.com,a@rivara.com.ar") == ["a@rivara.com.ar", "b@x.com"]
    with pytest.raises(ValueError):
        monitor.normalizar_destinatarios("no-es-mail")


def test_api_configuracion(monkeypatch):
    from fastapi.testclient import TestClient
    from sqlalchemy import select
    from app.auth import hashear_clave
    from app.main import app
    from app.models import Usuario
    with SessionLocal() as s:
        for nombre, admin in (("mon-admin", True), ("mon-lector", False)):
            if not s.scalar(select(Usuario).where(Usuario.usuario == nombre)):
                s.add(Usuario(usuario=nombre, clave_hash=hashear_clave("clave-monitor-1"), es_admin=admin))
        s.commit()
    c = TestClient(app)
    assert c.get("/api/configuracion").status_code == 401
    c.post("/api/login", json={"usuario": "mon-admin", "clave": "clave-monitor-1"})
    assert c.put("/api/configuracion", json={"destinatarios": "x"}).status_code == 422
    assert c.put("/api/configuracion", json={"informe_dias": 0}).status_code == 422
    r = c.put("/api/configuracion", json={"destinatarios": "yo@example.com", "informe_dias": 15}).json()
    assert r["destinatarios"] == ["yo@example.com"] and r["informe_dias"] == 15
    monkeypatch.setattr(config, "SMTP_HOST", "")
    assert c.post("/api/configuracion/probar-mail").status_code == 503
    monkeypatch.setattr(config, "SMTP_HOST", "notificador")
    monkeypatch.setattr(config, "MAIL_FROM", "avisos@example.com")
    enviados = []
    monkeypatch.setattr(correo, "enviar", lambda para, asunto, cuerpo: enviados.append(asunto))
    assert c.post("/api/configuracion/probar-mail").json()["ok"] and enviados == ["[Info Mercado] Mail de prueba"]
    assert "whatsapp" in c.get("/api/alertas").json()
    lector = TestClient(app)
    lector.post("/api/login", json={"usuario": "mon-lector", "clave": "clave-monitor-1"})
    assert lector.get("/api/configuracion").status_code == 403


def test_correo_real_contra_smtp_falso(monkeypatch):
    """correo.enviar habla SMTP de verdad (sin auth, sin TLS), como con el relay."""
    import socketserver
    import threading

    recibido = {}

    class Manejador(socketserver.StreamRequestHandler):
        def handle(self):
            w = lambda t: self.wfile.write(t.encode() + b"\r\n")
            w("220 falso")
            datos = False
            while linea := self.rfile.readline():
                t = linea.decode().rstrip("\r\n")
                if datos:
                    if t == ".":
                        datos = False
                        w("250 ok")
                    else:
                        recibido.setdefault("cuerpo", []).append(t)
                    continue
                cmd = t.split(" ")[0].upper()
                if cmd in ("EHLO", "HELO"):
                    w("250 falso")
                elif cmd == "MAIL":
                    recibido["de"] = t
                    w("250 ok")
                elif cmd == "RCPT":
                    recibido.setdefault("para", []).append(t)
                    w("250 ok")
                elif cmd == "DATA":
                    datos = True
                    w("354 dale")
                elif cmd == "QUIT":
                    w("221 chau")
                    return
                else:
                    w("250 ok")

    srv = socketserver.TCPServer(("127.0.0.1", 0), Manejador)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(config, "SMTP_HOST", "127.0.0.1")
    monkeypatch.setattr(config, "SMTP_PORT", srv.server_address[1])
    monkeypatch.setattr(config, "MAIL_FROM", "avisos@example.com")
    correo.enviar(["a@example.com", "b@example.com"], "[Info Mercado] Prueba ñ", "Hola, día")
    srv.shutdown()
    assert "avisos@example.com" in recibido["de"] and len(recibido["para"]) == 2
    cuerpo = "\n".join(recibido["cuerpo"])
    assert "Subject:" in cuerpo and "From: Info Mercado <avisos@example.com>" in cuerpo


def test_por_defecto_controla_todo_el_dia():
    t = lambda h, m=0: datetime(2026, 12, 9, h, m)
    assert all(monitor.en_horario(t(h, m)) for h in range(24) for m in (0, 59))
    assert monitor.siguiente_espera(t(23, 30), "conectado", 0) == 3600
    assert monitor.siguiente_espera(t(2), "conectado", 1) == 600
    assert config.MONITOR_FALLOS_PARA_AVISAR == 3


def test_horario_y_esperas(monkeypatch):
    monkeypatch.setattr(config, "MONITOR_HORA_DESDE", 5)
    monkeypatch.setattr(config, "MONITOR_HORA_HASTA", 21)
    monkeypatch.setattr(config, "MONITOR_REINTENTO_SEG", 300)
    t = lambda h, m=0: datetime(2026, 12, 9, h, m)
    assert monitor.en_horario(t(5)) and monitor.en_horario(t(21)) and monitor.en_horario(t(12, 30))
    assert not monitor.en_horario(t(4, 59)) and not monitor.en_horario(t(21, 1))
    assert monitor.siguiente_espera(t(10), "conectado", 0) == 3600
    assert monitor.siguiente_espera(t(10), "conectado", 1) == 300       # confirmar el fallo
    assert monitor.siguiente_espera(t(10), "caido", 3) == 3600          # ya avisado: ritmo normal
    assert monitor.siguiente_espera(t(20, 30), "conectado", 0) == 8.5 * 3600  # 21:30 queda afuera → 05:00
    assert monitor.siguiente_espera(t(22), "conectado", 0) == 7 * 3600
    assert monitor.siguiente_espera(t(3), "conectado", 0) == 2 * 3600


def test_migrar_cotizaciones_viejas(tmp_path, monkeypatch):
    """Base con precio NOT NULL y sin columnas de a fijar: se reconstruye sin perder filas."""
    import sqlite3
    from sqlalchemy import create_engine, inspect
    from app import db
    ruta = tmp_path / "vieja.db"
    con = sqlite3.connect(ruta)
    con.executescript("""
    CREATE TABLE mensajes (id INTEGER PRIMARY KEY, huella VARCHAR(64) UNIQUE, origen VARCHAR(20), wa_id VARCHAR(120),
      chat_jid VARCHAR(120), remitente VARCHAR(200), corredor VARCHAR(200), fecha DATETIME, texto TEXT,
      tipo VARCHAR(20), version_parser INTEGER, creado_en DATETIME);
    CREATE TABLE cotizaciones (id INTEGER PRIMARY KEY, mensaje_id INTEGER NOT NULL REFERENCES mensajes(id) ON DELETE CASCADE,
      fecha DATETIME, corredor VARCHAR(200), grano VARCHAR(40), destino VARCHAR(200), precio NUMERIC(14,2) NOT NULL,
      precio_hasta NUMERIC(14,2), moneda VARCHAR(3) NOT NULL, plazo_pago VARCHAR(100), entrega VARCHAR(200),
      cosecha VARCHAR(10), calidad VARCHAR(100), observaciones TEXT, linea_original TEXT);
    CREATE INDEX ix_cot_fecha ON cotizaciones (fecha);
    INSERT INTO mensajes (id, huella, origen, fecha, texto, tipo, version_parser) VALUES (1, 'h', 'importacion', '2026-01-01', 'x', 'cotizacion', 4);
    INSERT INTO cotizaciones (mensaje_id, fecha, grano, precio, moneda, linea_original) VALUES (1, '2026-01-01', 'Soja', 330, 'USD', 'x');
    INSERT INTO cotizaciones (mensaje_id, fecha, grano, precio, moneda, linea_original) VALUES (1, '2026-01-01', 'Maíz', 180000, 'ARS', 'y');
    """)
    con.commit(); con.close()
    monkeypatch.setattr(db, "engine", create_engine(f"sqlite:///{ruta}"))
    db.migrar()
    db.migrar()  # la segunda no hace nada
    cols = {c["name"]: c for c in inspect(db.engine).get_columns("cotizaciones")}
    assert cols["precio"]["nullable"] and {"modalidad", "prima", "referencia", "fijacion"} <= set(cols)
    filas = sqlite3.connect(ruta).execute("SELECT grano, precio, moneda, modalidad FROM cotizaciones ORDER BY id").fetchall()
    assert filas == [("Soja", 330, "USD", "precio"), ("Maíz", 180000, "ARS", "precio")]


def test_conectado_pero_sin_mensajes(entorno, monkeypatch):
    s, estado, enviados = entorno
    monkeypatch.setattr(config, "MONITOR_SILENCIO_HORAS", 3)
    martes = datetime(2026, 12, 1, 9, 0)
    monitor.registrar_webhook(martes)
    monitor.controlar(s, martes + timedelta(hours=2, minutes=59))
    assert enviados == []
    r = monitor.controlar(s, martes + timedelta(hours=3))
    assert [a for _, a, _ in enviados] == ["[Info Mercado] WhatsApp conectado pero no entran mensajes"]
    assert "docker restart evolution-api" in enviados[0][2]
    assert r["estado"] == "conectado" and r["silencio_desde"] == "2026-12-01T09:00:00"
    monitor.controlar(s, martes + timedelta(hours=4))  # no repite
    assert len(enviados) == 1

    monitor.registrar_webhook(martes + timedelta(hours=4, minutes=30))
    r = monitor.controlar(s, martes + timedelta(hours=5))
    assert enviados[-1][1] == "[Info Mercado] Volvieron a entrar mensajes" and r["silencio_desde"] is None


def test_silencio_no_cuenta_noche_ni_fin_de_semana(entorno, monkeypatch):
    s, estado, enviados = entorno
    monkeypatch.setattr(config, "MONITOR_SILENCIO_HORAS", 3)
    monitor.registrar_webhook(datetime(2026, 12, 4, 18, 0))  # viernes 18 h
    monitor.controlar(s, datetime(2026, 12, 5, 12, 0))   # sábado: no controla
    monitor.controlar(s, datetime(2026, 12, 7, 7, 0))    # lunes antes de las 8
    monitor.controlar(s, datetime(2026, 12, 7, 10, 59))  # lunes, menos de 3 h desde las 8
    assert enviados == []
    monitor.controlar(s, datetime(2026, 12, 7, 11, 0))
    assert len(enviados) == 1 and "08:00" in enviados[0][2]
