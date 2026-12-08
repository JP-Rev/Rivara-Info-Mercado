from datetime import datetime

from fastapi.testclient import TestClient

from app.main import app
from app.whatsapp_export import leer_export

cliente = TestClient(app)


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
