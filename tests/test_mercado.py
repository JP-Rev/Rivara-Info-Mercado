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
