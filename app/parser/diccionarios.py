"""Diccionarios usados por el parser.

Para agregar un destino nuevo, sumalo a DESTINOS: la clave es el nombre canónico
(lo que se guarda en la base) y la lista son los alias tal como los escriben los
corredores, en minúsculas y sin acentos. Los alias de varias palabras se reconocen
como una sola unidad ("carmen de areco", "m d p").
"""

GRANOS = {
    "Soja": ["soja", "soya"],
    "Maíz": ["maiz"],
    "Trigo": ["trigo"],
    "Sorgo": ["sorgo"],
    "Girasol": ["girasol"],
    "Cebada": ["cebada", "ceb"],
    "Colza": ["colza"],
    "Carinata": ["carinata"],
    "Arveja": ["arveja", "arvejas"],
    "Avena": ["avena"],
}

DESTINOS = {
    # Puertos / zonas de exportación
    "Rosario": ["rosario", "ros", "ros total", "rosario total"],
    "Rosario Norte": ["ros norte", "ros nort", "rosario norte", "ros n"],
    "Rosario Sur": ["ros sur", "rosario sur"],
    "Rosario Norte/Sur": ["ros nort/sur", "ros norte/sur", "ros n/s", "rosario norte/sur", "ros nort sur"],
    "Up River (U6)": ["u6", "u6/as"],
    "Bahía Blanca": ["bahia blanca", "bahia", "bb", "bbbl", "tbb", "ing white"],
    "Necochea": ["necochea", "neco", "qq", "quequen"],
    "Bahía Blanca/Necochea": ["bahia blanca o neco", "bahia blanca o necochea", "neco o bahia", "bb y qq", "bb/qq"],
    "Buenos Aires (puerto)": ["bs as", "bsas", "buenos aires", "bs.as", "bs. as"],
    "Mar del Plata": ["m d p", "mdp", "m.d.p", "mar del plata"],
    "Timbúes": ["timbues"],
    "San Lorenzo": ["san lorenzo", "s lorenzo"],
    "San Martín": ["san martin", "puerto san martin", "pto san martin"],
    "Arroyo Seco": ["arroyo seco", "arroyo"],
    "Ricardone": ["ricardone"],
    "Lima": ["lima"],
    "Ramallo": ["ramallo"],
    "Lima/Ramallo": ["lima/ramallo", "lima ramallo"],
    "San Pedro": ["san pedro", "s pedro"],
    "Baradero": ["baradero"],
    "Zárate": ["zarate"],
    "Delta Guazú": ["delguazu", "del guazu", "del.guazu", "delta guazu", "dguazu"],
    "Villa Constitución": ["villa constitucion", "v constitucion"],
    "Diamante": ["diamante"],
    "Ibicuy": ["ibicuy"],
    # Fábricas / consumos / acopios Buenos Aires
    "Chivilcoy": ["chivilcoy", "chivicloy"],
    "Navarro": ["navarro"],
    "Chacabuco": ["chacabuco"],
    "Burzaco": ["burzaco"],
    "Avellaneda": ["avellaneda", "avda"],
    "Arrecifes": ["arrecifes"],
    "Pilar": ["pilar"],
    "Alberti": ["alberti"],
    "Pehuajó": ["pehuajo"],
    "Carlos Casares": ["c casarez", "c casares", "carlos casares", "casares", "casarez"],
    "Cabred": ["cabred"],
    "San Antonio de Areco": ["s a areco", "san antonio de areco", "s.a. areco", "sa areco", "areco"],
    "San Andrés de Giles": ["s a giles", "san andres de giles", "s.a. giles", "sa giles", "giles"],
    "Junín": ["junin"],
    "Rojas": ["rojas"],
    "Carmen de Areco": ["carmen de areco", "c de areco", "c areco"],
    "General O'Brien": ["gral obrien", "obrien", "o brien", "general obrien"],
    "General Alvear": ["alvear", "gral alvear"],
    "Las Palmas": ["las palmas"],
    "Salto": ["salto"],
    "Veinticinco de Mayo": ["25 de mayo", "veinticinco de mayo"],
    "Mercedes": ["mercedes"],
    "Rawson": ["rawson"],
    "San Justo": ["san justo"],
    "Gualeguay": ["gualeguay"],
    "Cañuelas": ["canuelas"],
    "Pergamino": ["pergamino"],
    "Vedia": ["vedia"],
    "San Miguel del Monte": ["san miguel del monte", "monte"],
    "Villa Lía": ["villa lia"],
    "Las Heras": ["las heras", "gral las heras"],
    "Sarandí": ["sarandi"],
    "Olivera": ["olivera"],
    "Roque Pérez": ["roque perez"],
    "Manuel Ocampo": ["manuel ocampo"],
    "Tres Arroyos": ["3 arroyos", "tres arroyos"],
    "Tandil": ["tandil"],
    "Daireaux": ["daireaux"],
    "Necochea/Daireaux": ["necochea/daireaux"],
    "Villegas": ["villegas", "gral villegas", "general villegas"],
    "General Pico": ["pico", "gral pico", "general pico"],
    "Guaminí": ["guamini"],
    "Coronel Suárez": ["coronel suarez", "cnel suarez"],
    "Bolívar": ["bolivar"],
    "Nueve de Julio": ["9 de julio", "nueve de julio"],
    "Bragado": ["bragado"],
    "Lincoln": ["lincoln"],
    "Macía": ["macia"],
    "Venado Tuerto": ["venado tuerto", "venado"],
    "Villa María": ["villa maria"],
    "Laborde": ["laborde"],
    "Laboulaye": ["laboulaye"],
    "Adelia María": ["adelia maria"],
    "Realicó": ["realico"],
    "General Deheza": ["deheza", "gral deheza", "general deheza"],
    "Oriente": ["oriente"],
    "Expogranos": ["expogranos"],
}

# Palabras que nunca son destino aunque aparezcan donde suele ir uno.
NO_DESTINO = set(
    """
    a al el la las los lo de del y o u en con sin por para x of ofrecer proponer prop proponemos
    trabajando trabajamos trabajar trabajo anotando anotamos tomando tomamos negociado negociamos
    mkt mercado ideas idea valores valor vol volumen ltdo limitado limitada lote lotes seg segun
    cupo cupos cobertura pesif pesifica pesificar pesificacion ant ret retirado retirados retira
    quedan queda solo hay precio precios px fijaciones fijacion fijar fix fabrica fabricas piz pizarra
    prima plus esquema opcion opc comp comprador compradores total nuevo nueva viejo vieja alto oleico
    comun forrajera forr cervecera eudr epa 2bsvs bsvs nutts sustentable usd tn tns ton tons tonelada
    toneladas cam camion camiones recibo humedad seco log cos cosecha actualizamos ampliamos tenemos
    buscamos juntamos escuchamos ofertas oferta mostrar convenir conv disponible dispo cttual ctual cont
    contractual entrega ent pago con_pago condicion condiciones a_fijar destino destinos zona puerto
    planta fca fob cif hasta desde semana sem prox proxima manana pasado hoy dia dias hs ideas_de
    para_trabajar camara grado art articulo calidad min max ph lib libre h hd fus esc gl gluten prot
    proteina g2 g3 eq equivalente ya hoy dls dolares pesos ars bna mas menos sobre bajo
    conj conjunto proc cdo ctdo echep cto ver total minimo minima solo dif diferencia flete full cons
    consumo bonific bonifica gar fij fijadas fisico billete billetes ahora vto pto merc juntar ltda mitad
    antes humedo pagamos descarga llena unidad catap comt expeller ofrezca apertura igual combo dejada
    blanca lorenzo cobert cubierto cubierta tomamos subimos reconocemos mejoramos seguimos pausando
    estimados
    ok si no muy bien buen buenas buenos dias tardes gracias saludos jv agra rural srl corredores cereales
    """.split()
)

# Palabras que indican que lo que sigue son condiciones de calidad (no precios ni destinos).
CONDICIONES = set(
    """
    ph lib libre fus fusarium max min h hd hdad humedad esc escud escudete cond vol fn f don gs sec
    aflat afla aflatox aflatoxina merma prot proteina gluten peso dto reb rebaja tol brot dan dano danado
    pic bonif bonifica recibe sin_desc ins insec insectos olor verdin micotoxinas helada hel zeara vom
    analisis mermas tolerancia cuerpos chamico
    """.split()
)

UNIDADES_NO_PRECIO = set(
    """
    ppm ppb grs gr gramos tn tns ton tons toneladas kg kgs % hs hrs cam camion camiones gl d dias dia
    pts pto ptos punto puntos ha has hectareas mm ejes
    """.split()
)

MESES = {
    "ene": "Ene", "enero": "Ene",
    "feb": "Feb", "febrero": "Feb",
    "mar": "Mar", "mzo": "Mar", "marzo": "Mar",
    "abr": "Abr", "abril": "Abr",
    "may": "May", "mayo": "May",
    "jun": "Jun", "junio": "Jun", "juni": "Jun",
    "jul": "Jul", "julio": "Jul", "juli": "Jul",
    "ago": "Ago", "agos": "Ago", "agost": "Ago", "agosto": "Ago",
    "sep": "Sep", "sept": "Sep", "sep.": "Sep", "septiembre": "Sep", "set": "Sep", "setiembre": "Sep",
    "oct": "Oct", "octubre": "Oct",
    "nov": "Nov", "novi": "Nov", "noviembre": "Nov",
    "dic": "Dic", "diciembre": "Dic",
}

# Palabras de entrega (no meses). Valor = cómo se muestra.
ENTREGA = {
    "disponible": "Disponible",
    "dispo": "Disponible",
    "disp": "Disponible",
    "inmediata": "Inmediata",
    "inmediato": "Inmediata",
    "enseguida": "Inmediata",
    "cttual": "Contractual",
    "ctual": "Contractual",
    "cttal": "Contractual",
    "contractual": "Contractual",
    "cont": "Contractual",
    "cdesc": "Con descarga",
    "sdesc": "Sin descarga",
    "desc": "Con descarga",
}

# Una línea con alguno de estos patrones es información de fundamentos / contexto de
# mercado (CBOT, MATBA, dólar, USDA, clima, análisis) y se descarta completa.
PATRONES_FUNDAMENTOS = [
    r"\bcbot\b", r"\bchicago\b", r"\bmatba\b", r"\ba3\b", r"\busda\b", r"\bwasde\b",
    r"d[oó]lar\s+(divisa|naci[oó]n|mayorista|oficial|blue|mep|ccl|bna|billete|cripto)",
    r"\bd[oó]lar\b.*\b(compra|venta|comprador|vendedor)\b",
    r"informaci[oó]n\s+bcr", r"\bvariaci[oó]n\b", r"las posiciones de", r"\bfondos?\b",
    r"\bclima\b", r"\blluvias?\b", r"precipitaci", r"\bsequ[ií]a\b",
    r"\bstocks?\b", r"\b[aá]rea sembrada\b", r"\bexportadores\b",
    r"\bbrasil", r"\bchina\b", r"\bretenciones\b", r"derechos de exportaci", r"\btendencia\b",
    r"\balcista\b", r"\bbajista\b", r"\bpetr[oó]leo\b", r"aceite de soja",
    r"\bapertura\b.*\bhs\b", r"\bcierre\b.*\bhs\b", r"\breporte\b", r"\binforme\b", r"\bferiado\b",
    r"\bparo\b", r"\bdiv(isa)?\b.*\bbna\b", r"\bmerval\b", r"\binflaci[oó]n\b",
]
