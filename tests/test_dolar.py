from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from app import dolar
from app.db import SessionLocal, migrar
from app.models import Dolar

migrar()

PAGINA = (Path(__file__).parent / "fixtures" / "bna_personas.html").read_text(encoding="utf-8")


def test_lee_divisa_y_no_billete():
    # En la misma página Billetes dice 1600/1650: tiene que tomar Divisas.
    assert dolar.leer_pagina(PAGINA) == (date(2026, 12, 9), Decimal("1616.0000"), Decimal("1625.0000"))


@pytest.mark.parametrize("html, motivo", [
    ("<html>nada</html>", "solapa Divisas"),
    ('<div id="divisas"><table><tr><th>9/12/2026</th></tr><tr><td>Euro</td><td>1</td><td>2</td></tr></table></div>', "Dolar U.S.A"),
    ('<div id="divisas"><table><tr><th>9/12/2026</th></tr><tr><td>Dolar U.S.A</td><td>1625</td><td>1616</td></tr></table></div>', "no válidos"),
])
def test_pagina_rara_no_inventa_valor(html, motivo):
    with pytest.raises(dolar.DolarError, match=motivo):
        dolar.leer_pagina(html)


def test_horario():
    mie = datetime(2026, 12, 9)
    assert dolar.siguiente_espera(mie.replace(hour=10), date(2026, 12, 8)) == 4 * 3600      # espera a las 14
    assert dolar.siguiente_espera(mie.replace(hour=14, minute=5), date(2026, 12, 8)) == 1800  # cada 30 min
    assert dolar.siguiente_espera(mie.replace(hour=15), date(2026, 12, 9)) == 23 * 3600     # ya está: mañana 14 h
    vie = datetime(2026, 12, 11, 16)
    assert dolar.siguiente_espera(vie, date(2026, 12, 11)) == 70 * 3600   # lunes 14 h
    sab = datetime(2026, 12, 12, 15)
    assert not dolar.toca_consultar(sab, date(2026, 12, 11))
    assert dolar.toca_consultar(mie.replace(hour=14), date(2026, 12, 8))
    assert not dolar.toca_consultar(mie.replace(hour=13, minute=59), date(2026, 12, 8))


def test_actualizar_guarda_y_conversion_por_fecha():
    with SessionLocal() as s:
        s.query(Dolar).delete()
        s.add(Dolar(fecha=date(2026, 12, 1), venta=1500, fuente="manual"))
        s.commit()
        est = dolar.actualizar(s, datetime(2026, 12, 9, 15, 2), html=PAGINA)
        assert est["venta"] == 1625 and est["es_de_hoy"] and est["error"] is None
        assert est["leido_en"] == "2026-12-09T15:02"
        # repetir no duplica
        dolar.actualizar(s, datetime(2026, 12, 9, 15, 32), html=PAGINA)
        assert s.query(Dolar).count() == 2

        conv = dolar.Conversor(s)
        assert conv.para(datetime(2026, 11, 30)) is None            # antes del primer valor: sin conversión
        assert conv.para(datetime(2026, 12, 5, 11)) == (date(2026, 12, 1), 1500.0)  # el último anterior
        assert conv.para(datetime(2026, 12, 9, 10)) == (date(2026, 12, 9), 1625.0)

        # una falla deja el último valor y el error a la vista
        est = dolar.actualizar(s, datetime(2026, 12, 10, 14), html="<html></html>")
        assert est["venta"] == 1625 and not est["es_de_hoy"] and "Divisas" in est["error"]


def test_fecha_futura_no_se_guarda():
    with SessionLocal() as s:
        s.query(Dolar).delete()
        s.commit()
        est = dolar.actualizar(s, datetime(2026, 12, 8, 15), html=PAGINA)  # la página dice 9/12
        assert "futura" in est["error"] and s.query(Dolar).count() == 0
