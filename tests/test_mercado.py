"""Mercado diario: planilla sintética (los datos reales del negocio no van al repo)."""
import io
from datetime import date, datetime

import openpyxl
import pytest

from app import mercado
from app.db import SessionLocal, migrar
from app.models import Cotizacion, Dolar, Mensaje

migrar()


def _planilla() -> bytes:
    wb = openpyxl.Workbook()
    ref = wb.active
    ref.title = "Ref"
    ref.append([])
    ref.append([None, "Compradores"])
    ref.append([None, "Destino", "Tipo", "KM", "Flete ($)", "Cereal", "comprador"])
    ref.append([None, "C CASARES", "Mkdo INTERNO", 100, 1, "Girasol", "X"])
    ref.append([None, "ROSARIO", "EXPORTACION", 300, 1, "Girasol", None])
    ref.append([None, "CHIVILCOY 2", "Mkdo INTERNO", 30, 1, "Maiz", None])
    tar = wb.create_sheet("Tarifario")
    tar.append([])
    tar.append([None, "Tarifario", "Vieja", "Nueva"])
    tar.append([None, "Km", "$", "$"])
    for km in range(1, 401):
        tar.append([None, km, km * 10, km * 100])
    hoja = wb.create_sheet("TRIGO")
    hoja["J12"] = "=+IF(B12=\"\",\"\",IFERROR(VLOOKUP(I12,Tarifario!$B$4:$D$500,3,0),\"\"))"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _cot(s, fecha, destino, precio, moneda="ARS", entrega=None, corredor="Corredor A"):
    m = Mensaje(huella=f"md-{fecha}-{destino}-{precio}-{entrega}", origen="importacion", corredor=corredor,
                fecha=fecha, texto="x", tipo="cotizacion")
    m.cotizaciones.append(Cotizacion(fecha=fecha, corredor=corredor, grano="Girasol", destino=destino,
                                     precio=precio, moneda=moneda, entrega=entrega, linea_original="x"))
    s.add(m)


def test_clave_destino_usa_los_alias_del_parser():
    assert mercado.clave_destino("C CASARES") == mercado.clave_destino("Carlos Casares") == "carlos casares"
    assert mercado.clave_destino("CHIVILCOY 2") == "chivilcoy"
    assert mercado.clave_destino("Pehuajó ") == "pehuajo"


def test_planilla_que_no_es_la_esperada():
    with SessionLocal() as s, pytest.raises(mercado.ReferenciaError):
        mercado.importar_xlsx(s, b"no es un xlsx")


def test_importa_y_calcula_neto_productor():
    with SessionLocal() as s:
        r = mercado.importar_xlsx(s, _planilla(), "prueba.xlsx")
        # La tarifa sale del BUSCARV de la hoja TRIGO (3.ª columna = "Nueva")
        assert r == {"destinos": 3, "tarifas": ["Vieja", "Nueva"], "tarifa": "Nueva", "tarifa_de_la_planilla": "Nueva"}
        s.add(Dolar(fecha=date(2019, 3, 1), compra=40, venta=42, fuente="manual"))
        _cot(s, datetime(2019, 3, 4, 10), "Carlos Casares", 10000)
        _cot(s, datetime(2019, 3, 5, 10), "Carlos Casares", 9000)
        _cot(s, datetime(2019, 3, 5, 11), "Carlos Casares", 9500, corredor="Corredor B")
        _cot(s, datetime(2019, 3, 5, 12), "Carlos Casares", 9900, entrega="Jun")  # no es disponible
        _cot(s, datetime(2019, 3, 5, 10), "Rosario", 400, moneda="USD")
        _cot(s, datetime(2019, 3, 5, 10), "Pergamino", 8000)
        s.commit()

        d = mercado.calcular(s, "Girasol", date(2019, 3, 5))
        assert (d["fecha"], d["fecha_anterior"]) == ("2019-03-05", "2019-03-04")
        assert d["tc"] == {"tipo": "compra", "valor": 40.0, "fecha": "2019-03-01"}
        filas = {f["destino"]: f for g in d["grupos"] for f in g["filas"]}
        cc = filas["Carlos Casares"]
        assert (cc["precio"], cc["precio_anterior"], cc["diferencia"]) == (9500, 10000, -500)
        assert (cc["corredor"], len(cc["ofertas"]), cc["km"], cc["flete"]) == ("Corredor B", 2, 100, 10000)
        assert (cc["neto"], cc["comision"], cc["neto_productor"]) == (-500, 190, -690)
        ros = filas["Rosario"]  # 400 USD × 40 = 16000 − flete 30000 − 2 %
        assert (ros["precio"], ros["tipo"], ros["usd_bruto"], ros["neto_productor"]) == (16000, "exportacion", 400, -14320)
        assert cc["es_mejor"] and cc["desc_vs_mejor"] == 0 and ros["desc_vs_mejor"] == -14320 + 690
        assert d["sin_referencia"] == ["Pergamino"] and filas["Pergamino"]["neto"] is None
        assert [g["tipo"] for g in d["grupos"]] == ["interno", "exportacion", "sin_referencia"]

        # Con todo: entra la entrega de junio y pasa a ser el mejor precio
        d = mercado.calcular(s, "Girasol", date(2019, 3, 5), solo_disponible=False)
        cc = next(f for g in d["grupos"] for f in g["filas"] if f["destino"] == "Carlos Casares")
        assert cc["precio"] == 9900

        mercado.cambiar_ajustes(s, comision_pct=0, tc="venta", tarifa="Vieja")
        d = mercado.calcular(s, "Girasol", date(2019, 3, 5))
        ros = next(f for g in d["grupos"] for f in g["filas"] if f["destino"] == "Rosario")
        assert (ros["precio"], ros["flete"], ros["neto_productor"]) == (16800, 3000, 13800)
        with pytest.raises(mercado.ReferenciaError):
            mercado.cambiar_ajustes(s, tarifa="No existe")


def test_filtro_de_gluten_solo_en_trigo():
    def cot(s, destino, precio, calidad):
        f = datetime(2018, 6, 4, 10)
        m = Mensaje(huella=f"gl-{destino}-{precio}", origen="importacion", corredor="C", fecha=f, texto="x",
                    tipo="cotizacion")
        m.cotizaciones.append(Cotizacion(fecha=f, corredor="C", grano="Trigo", destino=destino, precio=precio,
                                         moneda="ARS", calidad=calidad, linea_original="x"))
        s.add(m)

    assert [mercado.gluten(c) for c in ("Gluten 24 mín.", "G26", "HB4 Gluten 28", "Art. 12", "G2", None)] == \
        [24, 26, 28, None, None, None]
    with SessionLocal() as s:
        cot(s, "Navarro", 300000, "Art. 12")
        cot(s, "Navarro", 320000, "Gluten 24")
        cot(s, "Navarro", 340000, "G28")
        cot(s, "Lobos", 310000, "Gluten 26 mín.")
        s.commit()

        def precios(**kw):
            d = mercado.calcular(s, "Trigo", date(2018, 6, 4), **kw)
            return {f["destino"]: f["precio"] for g in d["grupos"] for f in g["filas"] if f["precio"]}

        assert precios() == {"Navarro": 340000, "Lobos": 310000}
        assert {24, 26, 28} <= set(mercado.calcular(s, "Trigo", date(2018, 6, 4))["glutenes"])
        assert mercado.calcular(s, "Girasol")["glutenes"] == []
        assert precios(gluten_desde=24, gluten_hasta=26) == {"Navarro": 320000, "Lobos": 310000}
        assert precios(gluten_hasta=22) == {"Navarro": 300000}  # Art. 12 no tiene gluten: entra por su condición
        assert {"gluten", "art12"} <= {c["clave"] for c in mercado.calcular(s, "Trigo", date(2018, 6, 4))["condiciones"]}
        assert precios(incluir={"art12"}) == {"Navarro": 300000}
        assert precios(incluir={"gluten"}) == {"Navarro": 340000, "Lobos": 310000}
        assert [mercado.condicion(c) for c in ("G24 Cámara", "Cámara", "Art. 12", "a12", "HB4", None)] == \
            ["gluten", "camara", "art12", "art12", "otras", "otras"]
        assert precios(gluten_hasta=22, sin_gluten=False) == {}
        assert precios(gluten_desde=26, gluten_hasta=24, sin_gluten=False) == {"Navarro": 320000, "Lobos": 310000}


def test_tarifario_descuento_y_cotizador():
    with SessionLocal() as s:
        mercado.importar_xlsx(s, _planilla(), "seguimiento.xlsx")
        mercado.cambiar_ajustes(s, tarifa="Nueva", descuento_pct=0)
        s.commit()
        t = mercado.tarifario(s)
        assert t["tarifa"] == "Nueva" and t["en_uso"] == "Nueva" and t["km_max"] == 400
        assert t["filas"][99] == {"km": 100, "pesos": 10000.0, "neto": 10000.0}
        assert mercado.tarifario(s, "Vieja")["filas"][0]["pesos"] == 10.0
        assert mercado.tarifario(s, "no existe")["tarifa"] == "Nueva"

        r = mercado.cotizar_flete(s, 100)
        assert r["pesos"] == r["neto"] == 10000 and r["descuento"] == 0 and "total" not in r

        mercado.cambiar_ajustes(s, descuento_pct=5)
        s.commit()
        assert mercado.tarifario(s)["filas"][99]["neto"] == 9500
        r = mercado.cotizar_flete(s, 100, toneladas=30)
        assert (r["pesos"], r["descuento"], r["neto"], r["total"], r["total_sin_descuento"]) == (10000, 500, 9500, 285000, 300000)
        if r["tc"]:  # en dólares con el último BNA cargado
            assert r["neto_usd"] == round(9500 / r["tc"]["valor"], 2) and r["total_usd"] == round(285000 / r["tc"]["valor"], 2)
        assert mercado.cotizar_flete(s, 100.7)["km_tabla"] == 100
        assert mercado.cotizar_flete(s, 50, "Vieja")["neto"] == 475
        fuera = mercado.cotizar_flete(s, 900)
        assert fuera["fuera_de_tabla"] and fuera["pesos"] == 40000
        # El flete de Mercado diario también lleva el descuento
        assert mercado._Flete(s, "Nueva")(100) == 9500
        with pytest.raises(mercado.ReferenciaError):
            mercado.cambiar_ajustes(s, descuento_pct=60)
        with pytest.raises(mercado.ReferenciaError):
            mercado.cotizar_flete(s, -1)
        mercado.cambiar_ajustes(s, descuento_pct=0)
        s.commit()


def _pdf_tarifa(filas: int = 300) -> bytes:
    """PDF mínimo con el formato de la tarifa de referencia: "km valor" en columnas."""
    lineas = ["TARIFA DE REFERENCIA 31 ENERO 2026", "Valor de estadia: $187.847,96"]
    for km in range(1, filas + 1):
        v = f"{1000 + km * 10:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        k = f"{km:,}".replace(",", ".")
        lineas.append(f"{k} {v}")
    contenido = "BT /F1 8 Tf 10 TL 20 780 Td " + " ".join(f"({x}) Tj T*" for x in lineas) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 4000] /Contents 4 0 R "
            "/Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(contenido)} >>\nstream\n{contenido}\nendstream",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, pos = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        pos.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{p:010d} 00000 n \n" for p in pos).encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


def test_tarifa_desde_pdf_y_la_planilla_no_la_borra():
    from app import tarifas
    with SessionLocal() as s:
        mercado.importar_xlsx(s, _planilla(), "seguimiento.xlsx")
        s.commit()
        leido = tarifas.leer_pdf(_pdf_tarifa(1100))
        assert leido["fecha"] == date(2026, 1, 31) and leido["estadia"] == 187847.96
        assert len(leido["valores"]) == 1100 and leido["valores"][1050] == 11500.0
        r = tarifas.importar_pdf(s, _pdf_tarifa(1100))
        assert r["tarifa"] == "Catac Enero 26" and r["en_uso"] and r["km_max"] == 1100
        assert mercado.ajustes(s)["tarifa"] == "Catac Enero 26"
        assert mercado.cotizar_flete(s, 100)["pesos"] == 2000
        # Volver a subir la planilla no borra ni cambia la tarifa del PDF
        mercado.importar_xlsx(s, _planilla(), "seguimiento.xlsx")
        s.commit()
        aj = mercado.ajustes(s)
        assert "Catac Enero 26" in aj["tarifas"] and "Nueva" in aj["tarifas"] and aj["tarifa"] == "Catac Enero 26"
        assert tarifas.estadias(s)["Catac Enero 26"] == 187847.96
        with pytest.raises(tarifas.TarifaError):
            tarifas.leer_pdf(b"%PDF-1.4 basura")
        mercado.cambiar_ajustes(s, tarifa="Nueva")
        s.commit()


def test_recordatorio_de_tarifas(monkeypatch):
    from app import config, correo, tarifas
    enviados = []
    monkeypatch.setattr(config, "SMTP_HOST", "notificador")
    monkeypatch.setattr(config, "MAIL_FROM", "avisos@example.com")
    monkeypatch.setattr(correo, "enviar", lambda para, asunto, cuerpo: enviados.append((para, asunto)))
    with SessionLocal() as s:
        for k in ("tarifas_aviso_ultimo", "tarifas_aviso_destinatarios", "tarifas_aviso_fechas"):
            mercado.guardar(s, k, None)
        assert tarifas.fechas_aviso(s) == [(10, 1), (10, 4)]
        assert not tarifas.revisar(s, datetime(2027, 1, 10, 10))  # sin destinatarios no manda
        tarifas.cambiar_aviso(s, "Tarifas@Example.com", "10/04, 10/01")
        assert tarifas.destinatarios(s) == ["tarifas@example.com"]
        assert not tarifas.revisar(s, datetime(2027, 1, 9, 12))
        assert not tarifas.revisar(s, datetime(2027, 1, 10, 8))       # antes de las 9
        assert tarifas.revisar(s, datetime(2027, 1, 10, 9, 5))
        assert not tarifas.revisar(s, datetime(2027, 1, 10, 15))      # una sola vez
        assert tarifas.revisar(s, datetime(2027, 4, 12, 7))           # la app estuvo apagada el 10/04
        assert not tarifas.revisar(s, datetime(2027, 5, 1, 10))       # pasada una semana, no
        assert [a for _, a in enviados] == ["[Info Mercado] Actualizar la tarifa de fletes (10/01)",
                                            "[Info Mercado] Actualizar la tarifa de fletes (10/04)"]
        with pytest.raises(tarifas.TarifaError):
            tarifas.cambiar_aviso(s, fechas="31/02")
        with pytest.raises(tarifas.TarifaError):
            tarifas.cambiar_aviso(s, destinatarios_txt="no-es-mail")
        s.rollback()


def test_borrar_tarifas_y_que_la_planilla_no_las_traiga_de_nuevo():
    from app import tarifas
    with SessionLocal() as s:
        mercado.guardar(s, "tarifas_descartadas", None)
        mercado.importar_xlsx(s, _planilla(), "seguimiento.xlsx")
        tarifas.importar_pdf(s, _pdf_tarifa(200))
        assert mercado.ajustes(s)["tarifa"] == "Catac Enero 26"
        with pytest.raises(tarifas.TarifaError):
            tarifas.borrar(s, ["Catac Enero 26"])  # la que está en uso, no
        assert tarifas.borrar(s, ["Vieja", "Nueva", "no existe"]) == ["Nueva", "Vieja"]
        assert mercado.ajustes(s)["tarifas"] == ["Catac Enero 26"]
        mercado.importar_xlsx(s, _planilla(), "seguimiento.xlsx")
        s.commit()
        aj = mercado.ajustes(s)
        assert aj["tarifas"] == ["Catac Enero 26"] and aj["tarifa"] == "Catac Enero 26"
        # Volver a cargar el PDF con el nombre de una borrada la recupera
        tarifas.importar_pdf(s, _pdf_tarifa(200), usar=False, nombre="Vieja")
        assert "Vieja" not in tarifas.descartadas(s) and "Vieja" in mercado.ajustes(s)["tarifas"]
        tarifas.borrar(s, ["Vieja"])
        mercado.guardar(s, "tarifas_descartadas", None)
        mercado.guardar(s, "tarifas_pdf", None)
        mercado.importar_xlsx(s, _planilla(), "seguimiento.xlsx")
        mercado.cambiar_ajustes(s, tarifa="Nueva")
        s.commit()


def test_destinos_cargados_a_mano():
    """Mandan sobre la planilla, valen para todo grano y subir la planilla no los borra."""
    from fastapi.testclient import TestClient
    from app.main import app
    from conftest import cliente_portal
    admin, lector = cliente_portal(app, sub="a", role="ADMIN"), cliente_portal(app, sub="l")
    with SessionLocal() as s:
        mercado.importar_xlsx(s, _planilla(), "prueba.xlsx")
        _cot(s, datetime(2017, 5, 2, 10), "Puerto Uno/Dos", 9000)
        _cot(s, datetime(2017, 5, 2, 10), "Rosario", 9000)
        s.commit()
    assert lector.get("/api/mercado-diario/destinos").status_code == 403
    assert TestClient(app).post("/api/mercado-diario/destinos", json={"nombre": "X", "km": 1}).status_code == 401
    alta = {"nombre": " Puerto  Uno/Dos ", "km": 120, "tipo": "exportacion", "criterio": "se toma el más lejano"}
    d = admin.post("/api/mercado-diario/destinos", json=alta).json()
    assert d["nombre"] == "Puerto Uno/Dos" and d["km"] == 120
    assert admin.post("/api/mercado-diario/destinos", json={**alta, "nombre": "puerto uno/dos"}).status_code == 422
    assert admin.post("/api/mercado-diario/destinos", json={**alta, "tipo": "otro"}).status_code == 422
    assert admin.post("/api/mercado-diario/destinos", json={**alta, "nombre": "Z", "km": -1}).status_code == 422
    ros = admin.post("/api/mercado-diario/destinos", json={"nombre": "Rosario", "km": 290, "tipo": "exportacion"}).json()

    def filas():
        with SessionLocal() as s:
            r = mercado.calcular(s, "Girasol", date(2017, 5, 2))
        return {f["destino"]: f for g in r["grupos"] for f in g["filas"]}

    f = filas()
    assert (f["Puerto Uno/Dos"]["km"], f["Puerto Uno/Dos"]["tipo"], f["Puerto Uno/Dos"]["criterio"]) == (120, "exportacion", "se toma el más lejano")
    assert f["Rosario"]["km"] == 290  # la planilla dice 300: manda el cargado a mano
    with SessionLocal() as s:
        mercado.importar_xlsx(s, _planilla(), "prueba.xlsx")
    assert len(admin.get("/api/mercado-diario/destinos").json()) == 2
    assert admin.put(f"/api/mercado-diario/destinos/{d['id']}", json={**alta, "km": 130}).json()["km"] == 130
    assert admin.delete(f"/api/mercado-diario/destinos/{ros['id']}").json() == {"ok": True}
    assert filas()["Rosario"]["km"] == 300
    assert admin.delete(f"/api/mercado-diario/destinos/{ros['id']}").status_code == 404
    admin.delete(f"/api/mercado-diario/destinos/{d['id']}")
