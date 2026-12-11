from datetime import datetime

from app.parser import parsear_mensaje


def filas(texto):
    return [(f["grano"], f["destino"], f["precio"], f["moneda"], f["plazo_pago"], f["entrega"]) for f in parsear_mensaje(texto)]


def test_linea_compacta_varios_destinos():
    r = filas("Trigo pilar 299100 a12 chacabuco 293000 a12 cañuelas 293000 3 arroyos 330000 a12 max 1 fus min 250 fn Lib hb4 x 7")
    assert r == [
        ("Trigo", "Pilar", 299100, "ARS", "7 días", None),
        ("Trigo", "Chacabuco", 293000, "ARS", "7 días", None),
        ("Trigo", "Cañuelas", 293000, "ARS", "7 días", None),
        ("Trigo", "Tres Arroyos", 330000, "ARS", "7 días", None),
    ]


def test_escalera_de_calidades_y_entrega():
    out = parsear_mensaje("Trigo Avellaneda 305000 cam 315000 g20 x 20 ent 10 d ph 76 fus h 2%")
    assert [(f["precio"], f["calidad"], f["plazo_pago"], f["entrega"]) for f in out] == [
        (305000, "Cámara", "20 días", "10 d"),
        (315000, "G20", "20 días", "10 d"),
    ]


def test_puertos_bs_as_y_mdp():
    r = filas("Maíz Chivilcoy bs as 52000 x 25 m d p 50000 x 20")
    assert r[0][1] == "Chivilcoy - Buenos Aires (puerto)" and r[0][4] == "25 días"
    assert r[1][1] == "Mar del Plata" and r[1][4] == "20 días"


def test_usd_sin_moneda_y_meses():
    r = filas("Trigo del.guazu diciembre 185 Alvear dic 185 enero 205 Lib hb4")
    assert r == [
        ("Trigo", "Delta Guazú", 185, "USD", None, "Dic"),
        ("Trigo", "General Alvear", 185, "USD", None, "Dic"),
        ("Trigo", "General Alvear", 205, "USD", None, "Ene"),
    ]


def test_bloque_con_encabezados():
    texto = """🥖 *Mkt e ideas de Trigo*

🚢 *Bahía Blanca*
. 203 usd  – Dispo/Cttual
. 205 usd – Agosto

📌 *Cosecha 2️⃣7️⃣*
. 207 usd – Dic/Ene

🛳️ *Necochea*
. 200/202 usd – Cttual “Lote of proponer”
💰 . 207 usd – Agosto/Sep  - Con Pago 07/08"""
    out = parsear_mensaje(texto)
    assert [(f["destino"], f["precio"], f["precio_hasta"], f["entrega"], f["cosecha"], f["plazo_pago"]) for f in out] == [
        ("Bahía Blanca", 203, None, "Disponible/Contractual", None, None),
        ("Bahía Blanca", 205, None, "Ago", None, None),
        ("Bahía Blanca", 207, None, "Dic/Ene", "26/27", None),
        ("Necochea", 200, 202, "Contractual", None, None),
        ("Necochea", 207, None, "Ago/Sep", None, "Pago 07/08"),
    ]


def test_formato_ideas_de_precio():
    texto = """*JV AGRA SRL Corredores de Cereales*
*Ideas de Precio*

🌱*Soja*
Fabrica con descarga $575.000
*EUDR* Px de fijaciones *+8 usd*

*26/27*
342 usd Abril

🌽 *MAIZ*
170 usd con desc,
185 usd Febrero (menos 5 usd lo q llegue Marzo)

🌾 *TRIGO*
Rosario
180 usd con desc"""
    r = filas(texto)
    assert r == [
        ("Soja", None, 575000, "ARS", None, "Con descarga"),
        ("Soja", None, 342, "USD", None, "Abr"),
        ("Maíz", None, 170, "USD", None, "Con descarga"),
        ("Maíz", None, 185, "USD", None, "Feb"),
        ("Trigo", "Rosario", 180, "USD", None, "Con descarga"),
    ]


def test_listado_por_destino_con_pago_general():
    texto = """🌾 *MERCADO TRIGO – 27/11/2026*
_Entrega Nov/Dic · USD/tn_

📍 *BUENOS AIRES*
⭐ Tandil – Cámara – *USD 200*
• Pilar – Art.12 – *USD 183*

💵 *Pago a 6 días hábiles en todos los casos* (95% en la liquidación parcial)."""
    out = parsear_mensaje(texto)
    assert [(f["destino"], f["precio"], f["calidad"], f["entrega"], f["plazo_pago"]) for f in out] == [
        ("Tandil", 200, "Cámara", "Nov/Dic", "6 días hábiles"),
        ("Pilar", 183, "Art. 12", "Nov/Dic", "6 días hábiles"),
    ]


def test_destino_despues_del_precio():
    r = filas("🌾 *TRIGO*\n$197.000 con desc Ros - $ 190.000 Del guazu")
    assert [(x[1], x[2]) for x in r] == [("Rosario", 197000), ("Delta Guazú", 190000)]


def test_una_linea_con_pago():
    r = filas("🌽 *Maiz Bahía entrega Ene $288/290.000 con pago 09/12*")
    assert r == [("Maíz", "Bahía Blanca", 288000, "ARS", "Pago 09/12", "Ene")]


def test_descarta_fundamentos():
    texto = """*DRC*
Resumen e Ideas de Mercado – 30/11/2026
💵 Dólar Nación: 1.601 / 1.610
🌐 Cbot: 🌱 Soja: - 1.7 usd / 🌽 Maíz: - 2.4 usd /🌾 Trigo: - 2.4 usd

🌱 *Soja*

🏭 *Junín*
💵 . 343 usd – Hasta 5/12"""
    assert filas(texto) == [("Soja", "Junín", 343, "USD", None, "Hasta 5/12")]


def test_mensajes_sin_precios():
    for t in [
        "🌐 *Cbot 12:45 hs*\n\n🌱 Soja: + 4.2 usd ⬆️\n🌽 Maíz: + 2.2 usd ⬆️\n💵 . Dólar mayorista operando $1618",
        "📊🌱 Las posiciones de SOJA en el MATBA están bajando u$s 15",
        "*Información BCR - 💵 Dólar Divisa Banco Nación*\n\n*ARS 135,13/USD Comprador - ARS 135,33/USD Vendedor*",
        "🏛️ *Recuerden informe del USDA a las 13.00 hs*",
        "•\tLa apreciacion del Real tambien es un dato alcista ya que esto haria que el productor Brasilero no tenga incentivos de venta.",
        "<Multimedia omitido>",
        "Soja Chivilcoy ret",
    ]:
        assert parsear_mensaje(t) == [], t


def test_oferta_tachada_se_ignora():
    assert parsear_mensaje("[_~Maiz con descarga 180 usd cupos mañana~_]\n*Comprador retirado*") == []


def test_variante_en_calidad():
    out = parsear_mensaje("🌍 *Soja EPA/RTRS* ( Prima +5 usd )\n* $437.000 – Disponible al 30/04")
    assert out[0]["calidad"] == "EPA+RTRS"
    assert out[0]["entrega"] == "Disponible al 30/04"
    assert out[0]["observaciones"] == "Prima +5 usd"


def test_trigo_sin_nombrar_grano_con_condiciones_al_pie():
    """Mensaje de molino: no dice "trigo", calidad delante del precio y condiciones al final."""
    texto = (
        "Invertimos a precios de cosecha nueva\n*Cosecha 25/26 consultar*\n\n"
        "*Navarro*\n30 410.000\n26 390.000\nArt 12 290.000\nCC 280.000\n\n"
        "*25 de Mayo*\nProt 11 360.000\n\n"
        "*Condiciones*\n• Entrega 7 días corridos\n• Pago 30 de cada entrega\n"
        "• Escudete libre hasta 10%. Rebaja $1000 x pto excedente. Máx 20%.\n"
        "• Libre harina amarilla, libre HB4.\n"
        "• 100% sin bonificaciones *ni rebajas x proteína*, no bonifica grado 1, sin final.\n"
    )
    filas = parsear_mensaje(texto, datetime(2026, 12, 9))
    assert [(f["destino"], f["precio"], f["calidad"]) for f in filas] == [
        ("Navarro", 410000, "Gluten 30"), ("Navarro", 390000, "Gluten 26"), ("Navarro", 290000, "Art. 12"),
        ("Navarro", 280000, "CC"), ("Veinticinco de Mayo", 360000, "Prot. 11"),
    ]
    assert {(f["grano"], f["plazo_pago"], f["entrega"], f["cosecha"]) for f in filas} == {
        ("Trigo", "30 días", "7 días corridos", "25/26")}


def test_numeros_que_no_son_precios():
    assert parsear_mensaje("La soja me la mejora 100 pesos a 30600", datetime(2024, 1, 1))[0]["precio"] == 30600
    assert parsear_mensaje("Trigo Alberti 230000 w 300", datetime(2026, 1, 1))[0]["precio"] == 230000
    assert len(parsear_mensaje("Trigo Alberti 230000 w 300", datetime(2026, 1, 1))) == 1


def test_gtn_es_gluten_y_fw_al_pie():
    texto = (
        "🌾 TRIGO MOLCA 🌾\n\n#CHACABUCO\nConsultar.\n\n#PILAR.\n\n*Gtn 24: $ 330000.\n*Gtn 26: $ 370000.\n\n"
        "#CAÑUELAS.\n\n*Gtn 30: $ 410000.\n\n✅ Pago 18 días Hábiles de Aplicación/Fijación.\n✅ FW DIC/ENE (12:00-15:00)\n"
    )
    filas = parsear_mensaje(texto, datetime(2026, 12, 9))
    assert [(f["destino"], f["precio"], f["calidad"]) for f in filas] == [
        ("Pilar", 330000, "Gluten 24"), ("Pilar", 370000, "Gluten 26"), ("Cañuelas", 410000, "Gluten 30")]
    assert {(f["grano"], f["plazo_pago"], f["entrega"]) for f in filas} == {("Trigo", "18 días hábiles", "Dic/Ene")}


def _fijar(texto):
    return [f for f in parsear_mensaje(texto, datetime(2026, 12, 3)) if f["modalidad"] == "a_fijar"]


def test_a_fijar_con_prima_y_periodo():
    filas = _fijar("""🌱 *Soja a fijar Disponible / Pase de Campaña!*

🏭  *Fabrica Ros Norte*

📍 *Opción 1 – Ent Disponible*
. A fijar por mercado comprador ( Plus +15 USD ) del 20/4/27 al 20/5/27

📍 *Opción 2 – Ent Disponible*
. A fijar por mercado comprador ( Plus +10 usd ) del 1/5/27 al 30/7/27

☝🏻 . *Soja Esquema – Prima a convenir* 🌍""")
    assert [(f["grano"], f["destino"], f["precio"], f["prima"], f["prima_unidad"], f["referencia"], f["fijacion"], f["entrega"])
            for f in filas] == [
        ("Soja", "Rosario Norte", None, 15.0, "USD", "Mercado comprador", "Del 20/4/27 al 20/5/27", "Disponible"),
        ("Soja", "Rosario Norte", None, 10.0, "USD", "Mercado comprador", "Del 1/5/27 al 30/7/27", "Disponible"),
    ]


def test_a_fijar_formatos():
    casos = {
        "🌽  *Maiz Ros Cos* 2️⃣7️⃣\n🛳️  *Ros Nort/Sur!*\n📍. A fijar por Piz Ros hasta Sep 27":
            ("Maíz", "Rosario Norte/Sur", None, None, "Pizarra Rosario", "Hasta Sep 27"),
        "🥖 *Trabajamos Trigo Ros a fijar Cos* 2️⃣7️⃣\n🛳️  *Ros Norte/Sur*\n📌. Fix proporcional mensual hasta Dic 27":
            ("Trigo", "Rosario Norte/Sur", None, None, "Proporcional mensual", "Hasta Dic 27"),
        "Soja Chivilcoy a fijar mercado moa - 28 dls hasta 30/09/2025 vol 0,5":
            ("Soja", "Chivilcoy", -28.0, "USD", "Matba/A3", "Hasta 30/09/2025"),
        "Soja Manuel Ocampo piz ros - 2,5% a fijar piz ros - 2,5% del 1/5 h 30/12 x 20":
            ("Soja", "Manuel Ocampo", -2.5, "%", "Pizarra Rosario", "Del 1/5 al 30/12"),
        "🌽 Maiz Ros\n📍. A fijar por Piz Ros desde la entrega hasta Dic 26":
            ("Maíz", "Rosario", None, None, "Pizarra Rosario", "Desde la entrega hasta Dic 26"),
        "🌽 Maiz BB\n. A fijar por Piz BB hasta Dic 26":
            ("Maíz", "Bahía Blanca", None, None, "Pizarra Bahía Blanca", "Hasta Dic 26"),
    }
    for texto, esperado in casos.items():
        f, = _fijar(texto)
        assert (f["grano"], f["destino"], f["prima"], f["prima_unidad"], f["referencia"], f["fijacion"]) == esperado, texto


def test_a_fijar_sin_oferta_no_genera_filas():
    for texto in (
        "📌 *Soja Ros EUDR + EPA y/o EUDR+Epa+NUTTS con destino Cofco... Trabajamos oferta a fijar, a pesificar y/o a precio... ( Mostrar Oferta )*",
        "🥖 *Trabajamos Trigo Ros a fijar Cos* 2️⃣7️⃣",
        "Trigo chivilcoy  ofrecer a12 x 15/20 ph 76 fus 0,5 tol h 1,5 lib hb4 escudete h 2% de 2 a 8% reb 1 x pto vol 0,3 ent enseguida",
    ):
        assert parsear_mensaje(texto, datetime(2026, 12, 3)) == [], texto


def test_prima_a_convenir_queda_en_observaciones():
    f, = _fijar("🥖 Trigo Ros\n. A fijar por piz Ros hasta Dic 27 ( Plus a convenir según lote y Prot )")
    assert f["prima"] is None and f["observaciones"] == "Plus a convenir según lote y Prot"


def test_a_fijar_no_toca_las_filas_con_precio():
    filas = parsear_mensaje("🌱 SOJA\nGualeguay a fijar Piz Ros + u$s 10 hasta 28-2.\n2024\n340 usd Abril/Mayo", datetime(2023, 10, 1))
    assert [f["modalidad"] for f in filas] == ["a_fijar", "precio"]
    assert filas[0]["prima"] == 10.0 and filas[1]["precio"] == 340.0


def test_gluten_sin_grano_y_destino_con_hashtag():
    out = parsear_mensaje("#Chacabuco. Descarga inmediata.\nGtn 24 $ 360000\nGtn 26 $ 380000\nGtn 30 $ 420000",
                          datetime(2026, 12, 10))
    assert [(f["grano"], f["destino"], f["precio"], f["calidad"], f["entrega"]) for f in out] == [
        ("Trigo", "Chacabuco", 360000, "Gluten 24", "Inmediata"),
        ("Trigo", "Chacabuco", 380000, "Gluten 26", "Inmediata"),
        ("Trigo", "Chacabuco", 420000, "Gluten 30", "Inmediata"),
    ]


def test_destinos_como_titulo_y_trigo_recien_al_pie():
    texto = ("*OSSA*\n(Libre OGM)\nVenado:\n*$310.000,-* gl min 24\nPago *21 días corridos* de cada descarga.\n"
             "Recibo hasta el *10/01*\nArrecifes:\n*$310.000,-* gl min 24\nPago *21 días corridos* de cada descarga.\n"
             "Recibo hasta el *10/01*\nTrigo a fijar campaña 26/27 ofrecer para ambos molinos\nNEGOCIOS EN PESOS.")
    out = parsear_mensaje(texto, datetime(2026, 12, 10))
    assert [(f["grano"], f["destino"], f["precio"], f["calidad"], f["plazo_pago"], f["entrega"], f["modalidad"])
            for f in out] == [
        ("Trigo", "Venado Tuerto", 310000, "Gluten 24 mín.", "21 días", "Hasta 10/01", "precio"),
        ("Trigo", "Arrecifes", 310000, "Gluten 24 mín.", "21 días", "Hasta 10/01", "precio"),
    ]


def test_a_fijar_con_encabezado_y_primas_por_calidad():
    texto = ("*LAGOMARSINO -*\n*Trigo A Fijar**\n_Por Pizarra Rosario_\n*SARANDÍ* Humedad hasta 14,5%\n"
             "Art 12: llena\nGl 24: +10 USD\n*NAVARRO*\nArt 12: -5 USD\n*25 DE MAYO*\nProt 11:llena    CARLOS CASARES*\n"
             "Gl 24: -10 USD\n_Por Pizarra Necochea_\n*TANDIL*\nProt 8: -7 USD")
    out = parsear_mensaje(texto, datetime(2026, 12, 10))
    assert [(f["destino"], f["calidad"], f["prima"], f["referencia"]) for f in out] == [
        ("Sarandí", "Art. 12", 0.0, "Pizarra Rosario"),
        ("Sarandí", "Gluten 24", 10.0, "Pizarra Rosario"),
        ("Navarro", "Art. 12", -5.0, "Pizarra Rosario"),
        ("Veinticinco de Mayo", "Prot. 11", 0.0, "Pizarra Rosario"),
        ("Carlos Casares", "Gluten 24", -10.0, "Pizarra Rosario"),
        ("Tandil", "Prot. 8", -7.0, "Pizarra Necochea"),
    ]
    assert all(f["grano"] == "Trigo" and f["modalidad"] == "a_fijar" and f["precio"] is None for f in out)
    assert out[0]["observaciones"] == "Llena"


def test_lineas_calidad_prima_sin_encabezado_a_fijar_no_generan_filas():
    assert parsear_mensaje("Trigo Navarro\nGl 24: +10 USD", datetime(2026, 12, 10)) == []


def test_gluten_despues_del_numero_y_cc_al_final():
    texto = """Molino Pronexo Chivilcoy Trigo Nuevo:

$300.000 cc
$315.000 min 22g
$325.000 min 24g
$350.000 min 30g

• Min cond. cámara grado 2. máximo 1.5% fusarium. 30g/Pmg. Min 76ph. Pago 25 días de última entrega."""
    filas = [f for f in parsear_mensaje(texto, datetime(2026, 12, 10, 12, 26)) if f["precio"]]
    assert [(f["precio"], f["calidad"]) for f in filas] == [
        (300000, "CC"), (315000, "Gluten 22 mín."), (325000, "Gluten 24 mín."), (350000, "Gluten 30 mín.")]
    assert {f["destino"] for f in filas} == {"Chivilcoy"}
    # "max 22 g" es un máximo, no el gluten; "x 3/4 cam" no es la condición del precio
    f = parsear_mensaje("Trigo navarro 275000 max 22 g x 20 ph 76", datetime(2026, 1, 5))[0]
    assert f["calidad"] is None
    f = parsear_mensaje("Trigo chivilcoy 255000 ph 76 vol 0,3 x 3/4 cam", datetime(2026, 1, 5))[0]
    assert f["calidad"] is None
