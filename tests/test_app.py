from datetime import datetime

from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.main import app
from app.whatsapp_export import leer_export
from conftest import cliente_portal, token_portal

anonimo = TestClient(app)
cliente = cliente_portal(app, sub=1, role="ADMIN", email="admin@rivara.com.ar", name="Admin")


def payload(texto, jid="5491100000000@s.whatsapp.net", wa_id="ABC1", from_me=False):
    return {
        "event": "messages.upsert",
        "instance": "rivara",
        "data": {
            "key": {"remoteJid": jid, "fromMe": from_me, "id": wa_id},
            "pushName": "Corredor Test",
            "message": {"conversation": texto},
            "messageType": "conversation",
            "messageTimestamp": 1764770400,
        },
    }


def test_webhook_requiere_token():
    assert cliente.post("/webhook/evolution", json=payload("x")).status_code == 403


def test_flujo_webhook_fuente_y_cotizaciones():
    url = "/webhook/evolution?token=secreto-test"
    # 1) fuente nueva: queda inactiva, el mensaje se ignora
    r = cliente.post(url, json=payload("Soja Junin 550000 rosario 570000", wa_id="M1")).json()
    assert r["procesados"][0]["estado"].startswith("ignorado")
    fuente = cliente.get("/api/fuentes").json()[0]
    assert fuente["activo"] is False and fuente["corredor"] == "Corredor Test"

    # 2) se activa la fuente y el mensaje se procesa
    cliente.patch(f"/api/fuentes/{fuente['id']}", json={"activo": True})
    r = cliente.post(url, json=payload("Soja Junin 550000 rosario 570000", wa_id="M1")).json()
    assert r["procesados"][0] == {"wa_id": "M1", "estado": "ok", "cotizaciones": 2}
    # reenvío del mismo id → duplicado
    r = cliente.post(url, json=payload("Soja Junin 550000 rosario 570000", wa_id="M1")).json()
    assert r["procesados"][0]["estado"] == "duplicado"

    # 3) mensaje propio o de fundamentos
    cliente.post(url, json=payload("Soja 500000", wa_id="M2", from_me=True))
    cliente.post(url, json=payload("🌐 Cbot: Soja -1.0 usd / Maíz: -2.3 usd", wa_id="M3"))

    d = cliente.get("/api/cotizaciones").json()
    assert d["total"] == 2
    fila = d["items"][0]
    assert fila["grano"] == "Soja" and fila["mensaje_original"] == "Soja Junin 550000 rosario 570000"
    assert {i["destino"] for i in d["items"]} == {"Junín", "Rosario"}

    inf = cliente.get("/api/mensajes?tipo=informativo").json()
    assert inf["total"] == 1 and "Cbot" in inf["items"][0]["texto"]

    csv = cliente.get("/api/cotizaciones.csv?grano=Soja").text
    assert "mensaje_original" in csv and "550000,0" in csv

    assert cliente.post("/api/reprocesar").json() == {"mensajes": 2, "cotizaciones": 2}
    # desde una fecha posterior al mensaje: no toca nada y no borra lo anterior
    assert cliente.post("/api/reprocesar?desde=2099-01-01").json() == {"mensajes": 0, "cotizaciones": 0}
    assert cliente.post("/api/reprocesar?desde=2020-01-01").json()["mensajes"] == 2
    assert cliente.get("/api/cotizaciones").json()["total"] == 2

    # renombrar el corredor de la fuente corrige también lo ya guardado
    r = cliente.patch(f"/api/fuentes/{fuente['id']}", json={"corredor": "JV Agra"}).json()
    assert r["cotizaciones_actualizadas"] == 2
    assert {i["corredor"] for i in cliente.get("/api/cotizaciones").json()["items"]} == {"JV Agra"}


def test_importar_export():
    contenido = (
        "3/12/2026, 10:20 - Los mensajes y las llamadas están cifrados de extremo a extremo.\n"
        "3/12/2026, 10:20 - Corredor X: Trigo navarro 275000 cam 295000 a12 x 30\n"
        "3/12/2026, 15:47 - Corredor X: Trigo Mercedes\nCámara $300\nart 12 $315\n"
        "3/12/2026, 15:48 - Yo Mismo: dale gracias\n"
    )
    r = cliente.post(
        "/api/importar",
        files={"archivo": ("chat.txt", contenido.encode(), "text/plain")},
        data={"corredor": "Corredor X", "excluir": "Yo Mismo"},
    ).json()
    assert r == {"mensajes_nuevos": 2, "duplicados": 0, "cotizaciones": 4}
    d = cliente.get("/api/cotizaciones?corredor=Corredor X&destino=merc").json()
    assert [(i["precio"], i["calidad"]) for i in d["items"]] == [(300000, "Cámara"), (315000, "Art. 12")]


def test_leer_export_multilinea():
    msgs = list(leer_export("16/8/2022, 14:22 - Darijo: linea 1\nlinea 2\n17/8/2022, 09:00 - Otro: hola"))
    assert msgs[0].texto == "linea 1\nlinea 2" and msgs[0].fecha == datetime(2022, 8, 16, 14, 22)
    assert msgs[1].remitente == "Otro"


def test_health_y_estaticos():
    assert cliente.get("/api/health").json() == {"ok": True}
    assert cliente.get("/static/rivara-ui.css").status_code == 200
    assert "rivara-ui.css" in cliente.get("/").text


def test_sin_sesion_no_hay_datos():
    assert anonimo.get("/api/cotizaciones").status_code == 401
    r = anonimo.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "http://testserver:1003/"
    assert anonimo.get("/login", follow_redirects=False).headers["location"] == "http://testserver:1003/"
    assert anonimo.get("/api/health").json() == {"ok": True}
    assert anonimo.get("/static/fonts/archivo-latin-400-normal.woff2").status_code == 200


def test_sesion_del_portal():
    from app import auth, config
    # token de otro secreto, vencido o sin cookie: afuera
    for c in (cliente_portal(app, secreto="otro-secreto-cualquiera-de-largo-suficiente"), cliente_portal(app, exp_seg=-10)):
        assert c.get("/api/yo").status_code == 401
        assert c.get("/", follow_redirects=False).status_code == 303
    c = cliente_portal(app, sub=7, email="ana@rivara.com.ar", name="Ana")
    yo = c.get("/api/yo").json()
    assert yo["nombre"] == "Ana" and yo["es_admin"] is False and yo["portal_url"] == "http://testserver:1003/"
    assert c.get("/").status_code == 200
    r = c.post("/api/logout")
    sc = r.headers["set-cookie"]
    assert r.status_code == 200 and sc.startswith('rivara_he=""') and "Path=/" in sc and "Domain" not in sc
    # sin JWT_SECRET no entra nadie
    viejo = config.JWT_SECRET
    config.JWT_SECRET = ""
    try:
        assert cliente.get("/api/yo").status_code == 401
    finally:
        config.JWT_SECRET = viejo


def test_acceso_segun_apps_del_portal(monkeypatch):
    from app import auth, config
    respuestas = {}

    def falso(token):
        r = respuestas["r"]
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(config, "PORTAL_INTERNO_URL", "http://portal")
    monkeypatch.setattr(auth, "_consultar_portal", falso)
    auth.limpiar_cache()
    c = cliente_portal(app, sub=9, role="ADMIN")
    respuestas["r"] = None  # el portal dice que no tiene la app
    assert c.get("/api/yo").status_code == 401
    auth.limpiar_cache()
    respuestas["r"] = auth.UsuarioPortal(id="u-9", email="b@x", nombre="B", es_admin=False)
    assert c.get("/api/yo").json()["es_admin"] is False  # el rol vivo del portal manda
    assert c.get("/api/configuracion").status_code == 403
    respuestas["r"] = auth.PortalNoResponde("caído")
    assert c.get("/api/yo").status_code == 200  # cacheado
    auth.limpiar_cache()
    assert c.get("/api/yo").status_code == 503
    auth.limpiar_cache()


def test_respuesta_real_del_portal_con_id_uuid(monkeypatch):
    """/api/auth/me del portal: el id del usuario es un UUID (texto)."""
    import io, json
    from app import auth, config
    cuerpo = {"usuario": {"id": "6f1c2b0e-1d2a-4c5b-9e8f-0a1b2c3d4e5f", "email": "jp@rivara.com.ar", "nombre": "JP",
                          "esAdmin": True, "activo": True},
              "apps": [{"id": "info-mercado", "nombre": "Info Mercado", "puerto": 1014, "url": None}], "nav": []}

    class R(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): pass

    monkeypatch.setattr(config, "PORTAL_INTERNO_URL", "http://portal")
    monkeypatch.setattr(auth.urllib.request, "urlopen", lambda req, timeout: R(json.dumps(cuerpo).encode()))
    auth.limpiar_cache()
    c = cliente_portal(app, sub="6f1c2b0e-1d2a-4c5b-9e8f-0a1b2c3d4e5f")
    yo = c.get("/api/yo").json()
    assert yo["id"] == cuerpo["usuario"]["id"] and yo["es_admin"] is True
    assert c.get("/").status_code == 200
    auth.limpiar_cache()


def test_reconoce_la_app_en_la_lista_del_portal(monkeypatch):
    from app import auth, config
    monkeypatch.setattr(config, "PORTAL_APP_ID", "")
    assert auth._es_esta_app({"id": "info-mercado", "puerto": 1014})
    assert auth._es_esta_app({"id": "x", "puerto": None, "url": "http://192.168.0.200:1014/"})
    assert not auth._es_esta_app({"id": "x", "puerto": 1003, "url": ""})
    monkeypatch.setattr(config, "PORTAL_APP_ID", "info-mercado")
    assert auth._es_esta_app({"id": "info-mercado", "puerto": 9999})


def test_permisos_lector():
    c = cliente_portal(app, sub=2, role="OPERADOR")
    assert c.get("/api/cotizaciones").status_code == 200
    assert c.post("/api/reprocesar").status_code == 403
    assert c.get("/api/configuracion").status_code == 403
    assert c.post("/api/importar", files={"archivo": ("a.txt", b"", "text/plain")}).status_code == 403
    assert c.delete("/api/mensajes/1").status_code == 403
    assert c.patch("/api/cotizaciones/1", json={"precio": 1}).status_code == 403


def test_origen_ajeno_rechazado():
    r = cliente.post("/api/reprocesar", headers={"Origin": "http://192.168.0.200:1003"})
    assert r.status_code == 403
    assert cliente.post("/api/reprocesar", headers={"Origin": "http://testserver"}).status_code == 200


def test_mensaje_temporal_y_lid():
    from app.evolution import extraer_mensajes
    p = payload("x")
    p["data"]["key"] = {"remoteJid": "123@lid", "remoteJidAlt": "5492346000000@s.whatsapp.net", "fromMe": False, "id": "Z"}
    p["data"]["message"] = {"ephemeralMessage": {"message": {"extendedTextMessage": {"text": "Soja Rosario 300000"}}}}
    m = extraer_mensajes(p)[0]
    assert m["texto"] == "Soja Rosario 300000" and m["chat_jid"] == "5492346000000@s.whatsapp.net"


def test_alertas_de_mensajes_sin_precios():
    cliente.post("/api/alertas/descartar-todas")  # arrancar sin pendientes de otros tests
    url = "/webhook/evolution?token=secreto-test"
    jid = "5491199999999@s.whatsapp.net"
    cliente.post(url, json=payload("hola", jid=jid, wa_id="A0"))  # crea la fuente (inactiva)
    fuente = next(f for f in cliente.get("/api/fuentes").json() if f["jid"] == jid)
    cliente.patch(f"/api/fuentes/{fuente['id']}", json={"activo": True})
    cliente.post(url, json=payload("Mañana llueve en la zona núcleo", jid=jid, wa_id="A1"))
    cliente.post(url, json=payload("Soja Rosario 300000", jid=jid, wa_id="A2"))
    a = cliente.get("/api/alertas").json()
    assert a["pendientes"] == 1 and a["items"][0]["texto"].startswith("Mañana")
    # los importados no generan alertas
    assert cliente.get("/api/mensajes?tipo=informativo&pendientes=true").json()["total"] == 1
    assert cliente.get("/api/mensajes?tipo=informativo&q=llueve&desde=2020-01-01&hasta=2099-01-01").json()["total"] == 1
    assert cliente.get("/api/mensajes?tipo=informativo&q=llueve&desde=2099-01-01").json()["total"] == 0
    assert cliente.post(f"/api/mensajes/{a['items'][0]['id']}/revisado").json() == {"ok": True}
    assert cliente.get("/api/alertas").json()["pendientes"] == 0


def test_interruptor_de_avisos_emergentes():
    assert cliente.get("/api/alertas").json()["emergentes"] is True  # prendido por defecto
    assert cliente.put("/api/configuracion", json={"alertas_emergentes": False}).json()["alertas_emergentes"] is False
    assert cliente.get("/api/alertas").json()["emergentes"] is False
    assert cliente.put("/api/configuracion", json={"alertas_emergentes": True}).json()["alertas_emergentes"] is True


def test_correcciones_manuales_y_papelera():
    url = "/webhook/evolution?token=secreto-test"
    jid = "5491188888888@s.whatsapp.net"
    cliente.post(url, json=payload("hola", jid=jid, wa_id="E0"))
    fuente = next(f for f in cliente.get("/api/fuentes").json() if f["jid"] == jid)
    cliente.patch(f"/api/fuentes/{fuente['id']}", json={"activo": True})
    cliente.post(url, json=payload("Maiz Timbues 180000 Rosario 185000", jid=jid, wa_id="E1"))
    cots = [c for c in cliente.get("/api/cotizaciones?grano=Maíz").json()["items"] if c["destino"] == "Timbúes"]
    assert cots, "el parser debería leer Timbúes"
    c = cots[0]
    msg_id = c["mensaje_id"]

    # editar: valida y marca el mensaje como corregido
    assert cliente.patch(f"/api/cotizaciones/{c['id']}", json={"moneda": "EUR"}).status_code == 422
    assert cliente.patch(f"/api/cotizaciones/{c['id']}", json={"precio": 0}).status_code == 422
    r = cliente.patch(f"/api/cotizaciones/{c['id']}", json={"precio": 181000, "plazo_pago": " 30 días "}).json()
    assert r["precio"] == 181000 and r["plazo_pago"] == "30 días" and r["editada"] is True

    # reprocesar no pisa lo corregido
    cliente.post("/api/reprocesar")
    m = cliente.get(f"/api/mensajes/{msg_id}").json()
    assert m["editado"] and any(x["precio"] == 181000 for x in m["cotizaciones"])

    # borrar una cotización y agregar otra a mano
    otra = next(x for x in m["cotizaciones"] if x["id"] != c["id"])
    assert cliente.delete(f"/api/cotizaciones/{otra['id']}").json() == {"ok": True, "quedan": 1}
    assert cliente.post(f"/api/mensajes/{msg_id}/cotizaciones", json={"grano": "Maíz"}).status_code == 422
    nueva = cliente.post(f"/api/mensajes/{msg_id}/cotizaciones",
                         json={"grano": "Maíz", "destino": "San Lorenzo", "precio": 183000, "moneda": "ars"}).json()
    assert nueva["moneda"] == "ARS" and nueva["linea_original"] == "(cargada a mano)"

    # volver al parser deshace todo
    assert cliente.post(f"/api/mensajes/{msg_id}/reparsear").json()["cotizaciones"] == 2
    assert not cliente.get(f"/api/mensajes/{msg_id}").json()["editado"]

    # eliminar: sale de todos lados, va a la papelera y no vuelve con un reenvío
    antes = cliente.get("/api/cotizaciones").json()["total"]
    assert cliente.delete(f"/api/mensajes/{msg_id}").json()["cotizaciones_borradas"] == 2
    assert cliente.get("/api/cotizaciones").json()["total"] == antes - 2
    assert cliente.post(url, json=payload("Maiz Timbues 180000 Rosario 185000", jid=jid, wa_id="E1")).json()["procesados"][0]["estado"] == "duplicado"
    cliente.post("/api/reprocesar")
    assert cliente.get("/api/cotizaciones").json()["total"] == antes - 2
    papelera = cliente.get("/api/mensajes?eliminados=true").json()["items"]
    assert [x["id"] for x in papelera] == [msg_id]
    assert cliente.post(f"/api/mensajes/{msg_id}/cotizaciones", json={"precio": 1, "moneda": "ARS"}).status_code == 409

    # restaurar
    assert cliente.post(f"/api/mensajes/{msg_id}/restaurar").json()["cotizaciones"] == 2
    assert cliente.get("/api/cotizaciones").json()["total"] == antes


def test_csv_una_fila_por_cotizacion():
    from app.main import _celda_csv
    assert _celda_csv("mensaje_original", "TRIGO\n\n#PILAR\n *Gtn 24: $ 330000 ") == "TRIGO | #PILAR | *Gtn 24: $ 330000"
    assert _celda_csv("precio", 410000.5) == "410000,5" and _celda_csv("calidad", None) == ""
    filas = cliente.get("/api/cotizaciones.csv").text.splitlines()
    assert len(filas) == cliente.get("/api/cotizaciones").json()["total"] + 1


def test_migrar_base_vieja(tmp_path, monkeypatch):
    """Una base anterior (sin revisado/eliminado/editado) gana las columnas sin perder datos."""
    import sqlite3
    from sqlalchemy import create_engine, inspect
    from app import db
    ruta = tmp_path / "vieja.db"
    con = sqlite3.connect(ruta)
    con.execute("CREATE TABLE mensajes (id INTEGER PRIMARY KEY, huella VARCHAR(64) UNIQUE, origen VARCHAR(20), wa_id VARCHAR(120),"
                " chat_jid VARCHAR(120), remitente VARCHAR(200), corredor VARCHAR(200), fecha DATETIME, texto TEXT,"
                " tipo VARCHAR(20), version_parser INTEGER, creado_en DATETIME)")
    con.execute("INSERT INTO mensajes (huella, origen, fecha, texto, tipo, version_parser) VALUES ('h', 'importacion', '2026-01-01', 'x', 'informativo', 1)")
    con.commit(); con.close()
    monkeypatch.setattr(db, "engine", create_engine(f"sqlite:///{ruta}"))
    db.migrar()
    assert {"revisado", "eliminado", "editado"} <= {c["name"] for c in inspect(db.engine).get_columns("mensajes")}
    fila = sqlite3.connect(ruta).execute("SELECT revisado, eliminado, editado FROM mensajes").fetchone()
    assert fila == (1, 0, 0)


def test_negocios_a_fijar_api_y_edicion():
    url = "/webhook/evolution?token=secreto-test"
    jid = "5491177777777@s.whatsapp.net"
    cliente.post(url, json=payload("hola", jid=jid, wa_id="F0"))
    fuente = next(f for f in cliente.get("/api/fuentes").json() if f["jid"] == jid)
    cliente.patch(f"/api/fuentes/{fuente['id']}", json={"activo": True})
    texto = "🌱 Soja\n🏭 Fabrica Ros Norte\n. A fijar por mercado comprador ( Plus +15 USD ) del 20/4/27 al 20/5/27"
    r = cliente.post(url, json=payload(texto, jid=jid, wa_id="F1")).json()
    assert r["procesados"][0]["cotizaciones"] == 1
    d = cliente.get("/api/cotizaciones?modalidad=a_fijar&q=mercado comprador").json()
    c = next(x for x in d["items"] if x["linea_original"].startswith(". A fijar"))
    assert c["precio"] is None and c["prima"] == 15 and c["fijacion"] == "Del 20/4/27 al 20/5/27"
    assert all(x["modalidad"] == "precio" for x in cliente.get("/api/cotizaciones?modalidad=precio").json()["items"])
    csv = cliente.get("/api/cotizaciones.csv?modalidad=a_fijar").text
    assert "prima;prima_unidad;referencia;fijacion" in csv and "Del 20/4/27 al 20/5/27" in csv

    # editar: cambia la prima; pasar a precio exige precio y moneda; volver a fijar limpia el precio
    assert cliente.patch(f"/api/cotizaciones/{c['id']}", json={"prima": 12, "prima_unidad": "usd"}).json()["prima"] == 12
    assert cliente.patch(f"/api/cotizaciones/{c['id']}", json={"modalidad": "precio"}).status_code == 422
    r = cliente.patch(f"/api/cotizaciones/{c['id']}", json={"modalidad": "precio", "precio": 330, "moneda": "USD"}).json()
    assert r["precio"] == 330 and r["prima"] is None and r["fijacion"] is None
    r = cliente.patch(f"/api/cotizaciones/{c['id']}", json={"modalidad": "a_fijar", "referencia": "Pizarra Rosario"}).json()
    assert r["precio"] is None and r["moneda"] is None and r["referencia"] == "Pizarra Rosario"
    # cargar a mano un a fijar sin nada que lo describa
    assert cliente.post(f"/api/mensajes/{c['mensaje_id']}/cotizaciones", json={"modalidad": "a_fijar"}).status_code == 422
    nueva = cliente.post(f"/api/mensajes/{c['mensaje_id']}/cotizaciones",
                         json={"modalidad": "a_fijar", "grano": "Soja", "prima": -2.5, "prima_unidad": "%", "fijacion": "Hasta Dic 26"}).json()
    assert nueva["prima_unidad"] == "%" and nueva["precio"] is None


def test_conversion_con_dolar_de_su_fecha():
    from datetime import date as _date
    from app.db import SessionLocal
    from app.models import Dolar
    with SessionLocal() as s:
        s.query(Dolar).delete()
        s.add(Dolar(fecha=_date(2020, 1, 1), venta=1000, fuente="manual"))
        s.commit()
    url = "/webhook/evolution?token=secreto-test"
    jid = "5491166666666@s.whatsapp.net"
    cliente.post(url, json=payload("hola", jid=jid, wa_id="D0"))
    fuente = next(f for f in cliente.get("/api/fuentes").json() if f["jid"] == jid)
    cliente.patch(f"/api/fuentes/{fuente['id']}", json={"activo": True})
    cliente.post(url, json=payload("Soja Rosario 330 usd dispo\nTrigo Rosario 285000 dispo", jid=jid, wa_id="D1"))
    items = cliente.get("/api/cotizaciones?q=Rosario&corredor=").json()["items"]
    soja = next(c for c in items if c["grano"] == "Soja" and c["precio"] == 330)
    trigo = next(c for c in items if c["grano"] == "Trigo" and c["precio"] == 285000)
    assert (soja["equivalente"], soja["equivalente_moneda"], soja["tipo_cambio"]) == (330000, "ARS", 1000)
    assert (trigo["equivalente"], trigo["equivalente_moneda"]) == (285, "USD")
    csv = cliente.get("/api/cotizaciones.csv?q=Rosario").text
    assert "dolar_bna;precio_ars;precio_usd" in csv and "330,0;;USD;1000,0;330000,0;330,0" in csv
    assert cliente.get("/api/alertas").json()["dolar"]["venta"] == 1000


def test_estadisticas():
    r = cliente.get("/api/estadisticas?grano=Soja&moneda=USD&periodo=todo")
    assert r.status_code == 200
    d = r.json()
    assert d["grano"] == "Soja" and d["destinos"] == [d["todos"]] and d["agrupado"] == "mes"
    assert d["series"][0]["puntos"] and all(p["v"] > 0 for p in d["series"][0]["puntos"])
    # comparar con un destino: máximo 3 series, y las a fijar no entran
    otro = d["destinos_disponibles"][0]["destino"]
    d2 = cliente.get(f"/api/estadisticas?grano=Soja&moneda=USD&periodo=todo&destinos={d['todos']}|{otro}|a|b").json()
    assert d2["destinos"][:2] == [d["todos"], otro] and len(d2["series"]) == 3
    assert cliente.get("/api/estadisticas?grano=NoExiste&periodo=raro").json()["periodo"] == "1a"


def test_estadisticas_mediana_y_huecos():
    from datetime import date, datetime
    from app import estadisticas
    from app.db import SessionLocal
    from app.models import Cotizacion, Mensaje
    with SessionLocal() as s:
        m = Mensaje(huella="est-1", origen="importacion", fecha=datetime(2026, 3, 2), texto="x", tipo="cotizacion")
        s.add(m)
        for dia, precio in [(2, 100), (3, 110), (4, 3000), (5, 105), (6, 104)]:  # 3000: typo
            m.cotizaciones.append(Cotizacion(fecha=datetime(2026, 3, dia), grano="Colza", precio=precio, moneda="USD",
                                             destino="Necochea", linea_original="x"))
        s.commit()
        r = estadisticas.calcular(s, "Colza", "USD", "1a", hoy=date(2026, 3, 10))
        p, = r["series"][0]["puntos"]
        assert p == {"t": "2026-03-02", "v": 104.5, "n": 4}  # el 3000 queda afuera; mediana de 100,104,105,110
        assert r["resumen"]["ultimo"]["v"] == 104.5 and r["resumen"]["variacion"] is None


def test_corredores_de_chats_importados():
    contenido = (
        "5/3/2019, 10:20 - Corredor Imp: Trigo navarro 275000 a12 x 30\n"
        "5/3/2019, 10:21 - +54 9 11 6038-3763: hola, me sumo\n"
    ).encode()
    cliente.post("/api/importar", files={"archivo": ("c.txt", contenido, "text/plain")}, data={"corredor": ""})
    lista = {c["corredor"]: c for c in cliente.get("/api/corredores").json()}
    assert lista["+54 9 11 6038-3763"]["mensajes"] == 1 and lista["Corredor Imp"]["cotizaciones"] == 1
    assert not any(f["corredor"] in lista for f in cliente.get("/api/fuentes").json() if f["corredor"])

    # Eliminar: va a la papelera y sale del selector; restaurar lo devuelve.
    r = cliente.post("/api/corredores/eliminar", json={"corredor": "+54 9 11 6038-3763"}).json()
    assert r["mensajes"] == 1
    assert "+54 9 11 6038-3763" not in cliente.get("/api/opciones").json()["corredores"]
    fila = next(c for c in cliente.get("/api/corredores").json() if c["corredor"] == "+54 9 11 6038-3763")
    assert (fila["mensajes"], fila["eliminados"]) == (0, 1)
    assert cliente.post("/api/corredores/restaurar", json={"corredor": "+54 9 11 6038-3763"}).json()["mensajes"] == 1
    assert "+54 9 11 6038-3763" in cliente.get("/api/opciones").json()["corredores"]

    # Renombrar/unificar: mensajes y cotizaciones pasan al nombre nuevo.
    r = cliente.post("/api/corredores/renombrar", json={"de": "Corredor Imp", "a": "Corredor X"}).json()
    assert (r["mensajes"], r["cotizaciones"]) == (1, 1)
    assert "Corredor Imp" not in cliente.get("/api/opciones").json()["corredores"]
    assert cliente.get("/api/cotizaciones?corredor=Corredor X&destino=navarro&desde=2019-03-05&hasta=2019-03-05").json()["items"]

    # Los corredores de una fuente se cambian desde la fuente, no desde acá.
    f = next(f for f in cliente.get("/api/fuentes").json() if f["corredor"])
    assert cliente.post("/api/corredores/eliminar", json={"corredor": f["corredor"]}).status_code == 422
    assert cliente.post("/api/corredores/renombrar", json={"de": "No existe", "a": "X"}).status_code == 404


# --------------------------------------------------------------------------- nombres desde Evolution
from app import config as _config, nombres  # noqa: E402

GRUPO = "120363409324899071@g.us"
CONTACTO = "5493412132697@s.whatsapp.net"


def _evolution_falso(metodo, ruta, cuerpo=None, timeout=20):
    if ruta.startswith("/group/fetchAllGroups/"):
        return [{"id": GRUPO, "subject": "Duka Granos – Trigo"}, {"id": "1@g.us", "subject": "."}]
    if ruta.startswith("/group/findGroupInfos/"):
        return {"id": GRUPO, "subject": "Duka Granos – Trigo"}
    if ruta.startswith("/chat/findContacts/"):
        return [{"remoteJid": CONTACTO, "pushName": ".", "name": "Diaz Riganti Cereales"},
                {"remoteJid": "5491100000099@s.whatsapp.net", "pushName": "5491100000099"}]
    raise AssertionError(ruta)


def test_nombre_util():
    assert nombres.nombre_util(".") is None and nombres.nombre_util(" ~ ") is None
    assert nombres.nombre_util("+5491100000099", "5491100000099@s.whatsapp.net") is None
    assert nombres.nombre_util("  Duka   Granos ") == "Duka Granos"


def test_grupos_y_contactos(monkeypatch):
    monkeypatch.setattr(nombres, "_api", _evolution_falso)
    assert nombres.grupos() == {GRUPO: "Duka Granos – Trigo"}
    # name (agenda) gana sobre pushName "."; un pushName que es el número no sirve
    assert nombres.contactos() == {CONTACTO: "Diaz Riganti Cereales"}


def test_sin_api_key_no_consulta():
    if not _config.EVOLUTION_API_KEY:
        assert cliente.post("/api/fuentes/nombres").status_code == 503


def test_grupo_nuevo_trae_nombre_y_muestra_quien_escribio(monkeypatch):
    monkeypatch.setattr(nombres, "_api", _evolution_falso)
    monkeypatch.setattr(_config, "EVOLUTION_API_KEY", "clave-test")
    url = "/webhook/evolution?token=secreto-test"
    p = payload("hola", jid=GRUPO, wa_id="G0")
    cliente.post(url, json=p)
    f = next(f for f in cliente.get("/api/fuentes").json() if f["jid"] == GRUPO)
    assert f["nombre"] == "Duka Granos – Trigo"
    cliente.patch(f"/api/fuentes/{f['id']}", json={"activo": True, "corredor": "Duka 5"})
    p = payload("Soja Rosario 330 usd dispo", jid=GRUPO, wa_id="G1")
    p["data"]["key"]["participant"] = "5491155550000@s.whatsapp.net"
    p["data"]["pushName"] = "Juan Pérez"
    cliente.post(url, json=p)
    fila = next(c for c in cliente.get("/api/cotizaciones?corredor=Duka 5").json()["items"] if c["precio"] == 330)
    assert fila["corredor"] == "Duka 5" and fila["remitente"] == "Juan Pérez"

    # Botón "Traer nombres": completa el contacto con pushName "."
    cliente.post(url, json=payload("buen día", jid=CONTACTO, wa_id="C0"))
    r = cliente.post("/api/fuentes/nombres").json()
    assert r["errores"] == [] and r["contactos"] >= 1
    f = next(f for f in cliente.get("/api/fuentes").json() if f["jid"] == CONTACTO)
    assert f["nombre"] == "Diaz Riganti Cereales"


def test_comunidad_existente_sin_nombre_lo_completa_al_escribir(monkeypatch):
    """Fuente de grupo creada sin nombre (antes de tener la clave, o comunidad cuyo
    findGroupInfos no trae el nombre): el próximo mensaje lo completa desde fetchAllGroups."""
    from app import main as _main
    from app.models import Fuente
    comunidad = "120363407024346415@g.us"

    def falso(metodo, ruta, cuerpo=None, timeout=20):
        if ruta.startswith("/group/findGroupInfos/"):
            return {"id": comunidad}  # sin subject
        if ruta.startswith("/group/fetchAllGroups/"):
            return [{"id": comunidad, "subject": "McDonald Pelz - E. Rios"}]
        raise AssertionError(ruta)

    monkeypatch.setattr(nombres, "_api", falso)
    monkeypatch.setattr(_config, "EVOLUTION_API_KEY", "clave-test")
    monkeypatch.setattr(_main, "_grupos_consultados", set())
    with SessionLocal() as s:
        s.add(Fuente(jid=comunidad, nombre=None, corredor="Duka 4", activo=True))
        s.commit()
    cliente.post("/webhook/evolution?token=secreto-test", json=payload("Trigo Rosario 200000", jid=comunidad, wa_id="K1"))
    f = next(f for f in cliente.get("/api/fuentes").json() if f["jid"] == comunidad)
    assert f["nombre"] == "McDonald Pelz - E. Rios" and f["corredor"] == "Duka 4"


def test_fuente_desactivada_no_aparece_en_el_filtro_de_corredores():
    jid = "5492346000111@s.whatsapp.net"
    url = "/webhook/evolution?token=secreto-test"
    cliente.post(url, json=payload("hola", jid=jid, wa_id="FBAJA-0"))
    f = next(f for f in cliente.get("/api/fuentes").json() if f["jid"] == jid)
    cliente.patch(f"/api/fuentes/{f['id']}", json={"activo": True, "corredor": "Corredor Baja"})
    r = cliente.post(url, json=payload("Maiz Timbues 190 usd dispo", jid=jid, wa_id="FBAJA-1")).json()
    assert r["procesados"][0]["estado"] == "ok", r
    assert "Corredor Baja" in cliente.get("/api/opciones").json()["corredores"]
    cliente.patch(f"/api/fuentes/{f['id']}", json={"activo": False})
    assert "Corredor Baja" not in cliente.get("/api/opciones").json()["corredores"]
    cliente.patch(f"/api/fuentes/{f['id']}", json={"activo": True})
    assert "Corredor Baja" in cliente.get("/api/opciones").json()["corredores"]


def test_estadisticas_localidades_y_dolar():
    r = cliente.get("/api/estadisticas?grano=Soja&moneda=ARS&periodo=todo&metrica=precio").json()
    L = r["localidades"]
    assert L["metrica"] == "precio" and [m["clave"] for m in L["metricas"]] == ["neto", "precio", "neto_productor"]
    assert L["elegidas"] and len(L["series"]) == len(L["elegidas"]) <= 3
    assert all(p["v"] > 0 for x in L["series"] for p in x["puntos"])
    assert set(r["dolar"]) >= {"tipo", "puntos", "ultimo", "variacion"}
    # Elegir una localidad que existe; una inventada se ignora
    una = L["disponibles"][0]["destino"]
    r = cliente.get(f"/api/estadisticas?grano=Soja&moneda=ARS&periodo=todo&metrica=precio&localidades={una}|Inventada").json()
    assert r["localidades"]["elegidas"] == [una]
    # Sin km ni tarifario, el neto no tiene datos (y no falla)
    r = cliente.get("/api/estadisticas?grano=Soja&moneda=ARS&periodo=todo").json()
    assert r["localidades"]["metrica"] == "neto"


def test_compradores_alta_edicion_y_permisos():
    from app.compradores import granos_de
    assert granos_de("Maiz/ Trigo / Soja") == ["Soja", "Trigo", "Maíz"]
    assert granos_de("Soja y girasol, Pepino") == ["Soja", "Girasol"]
    lector = cliente_portal(app, sub=33, role="OPERADOR")
    nuevo = {"empresa": " Acopio  Uno ", "ubicacion": "Pueblo A/ Pueblo B", "contacto1": "Juan\n+54 9 2346 00-0000",
             "granos": ["Trigo", "Soja", "Pepino"], "observaciones": ""}
    assert lector.post("/api/compradores", json=nuevo).status_code == 403
    assert cliente.post("/api/compradores", json={**nuevo, "empresa": " "}).status_code == 422
    c = cliente.post("/api/compradores", json=nuevo).json()
    assert c["empresa"] == "Acopio Uno" and c["granos"] == ["Soja", "Trigo"] and c["observaciones"] is None
    cliente.post("/api/compradores", json={"empresa": "(Bodega) Zeta", "ubicacion": "corredor"})
    lista = lector.get("/api/compradores").json()
    assert [x["empresa"] for x in lista["compradores"]] == ["Acopio Uno", "(Bodega) Zeta"]  # sin signos al ordenar
    assert "Maíz" in lista["granos"]
    assert lector.put(f"/api/compradores/{c['id']}", json={"empresa": "X"}).status_code == 403
    r = cliente.put(f"/api/compradores/{c['id']}", json={"empresa": "Acopio Uno", "granos": ["Maíz", "Soja"]}).json()
    assert r["granos"] == ["Soja", "Maíz"] and r["ubicacion"] is None
    assert cliente.put("/api/compradores/99999", json={"empresa": "X"}).status_code == 404
    assert lector.delete(f"/api/compradores/{c['id']}").status_code == 403
    assert cliente.delete(f"/api/compradores/{c['id']}").json() == {"ok": True}
    assert cliente.delete(f"/api/compradores/{c['id']}").status_code == 404
    assert cliente.post("/api/compradores/importar").status_code in (404, 405)


def test_permisos_por_area_sin_ser_admin_del_portal():
    from app import auth
    op = cliente_portal(app, sub="op-1", role="OPERADOR", email="op@rivara.com.ar", name="Operador")
    yo = op.get("/api/yo").json()  # al entrar queda anotado para la pantalla Permisos
    assert yo["permisos"] == [] and yo["es_admin"] is False
    assert op.get("/api/corredores").status_code == 403
    assert op.get("/api/permisos").status_code == 403
    # el admin del portal le da Fuentes y Tarifario
    lista = cliente.get("/api/permisos").json()
    assert {a["clave"] for a in lista["areas"]} == set(auth.AREAS)
    assert any(u["id"] == "op-1" and u["email"] == "op@rivara.com.ar" for u in lista["usuarios"])
    assert cliente.put("/api/permisos/op-1", json={"permisos": ["nada"]}).status_code == 422
    assert cliente.put("/api/permisos/no-entro", json={"permisos": []}).status_code == 404
    r = cliente.put("/api/permisos/op-1", json={"permisos": ["tarifario", "fuentes"]}).json()
    assert r["permisos"] == ["fuentes", "tarifario"]
    assert op.get("/api/yo").json()["permisos"] == ["fuentes", "tarifario"]
    assert op.get("/api/corredores").status_code == 200
    assert op.post("/api/fuentes/nombres").status_code != 403
    # Tarifario: puede el descuento, no el resto de la configuración del mercado
    assert op.put("/api/mercado-diario/referencias", json={"descuento_pct": 0}).status_code == 200
    assert op.put("/api/mercado-diario/referencias", json={"comision_pct": 1}).status_code == 403
    assert op.get("/api/configuracion").status_code == 403
    assert op.post("/api/compradores", json={"empresa": "X"}).status_code == 403
    assert op.delete("/api/mensajes/999999").status_code == 403
    assert op.put("/api/permisos/op-1", json={"permisos": ["configuracion"]}).status_code == 403  # no se autoasigna
    # se los saca
    cliente.put("/api/permisos/op-1", json={"permisos": []})
    assert op.get("/api/corredores").status_code == 403
