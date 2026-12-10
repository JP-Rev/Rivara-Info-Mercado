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
