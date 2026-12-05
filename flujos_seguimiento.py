"""
flujos_seguimiento.py — reglas puras de Performance › Flujos (FlujoSeguimiento en database.py).

Un flujo es una lista de pasos en orden (p. ej. RBK · Perdidos: 1) IVR audio al mejor teléfono,
2) puente → predictivo, 3) segunda ola a teléfonos alternos…). Cada paso son campañas del marcador:
IDs de EstaQ (CodCampanna) y/o un texto del nombre (el "buscar" del Tablero, p. ej. "RBK-PERD-IVR").
La página mide cada paso con /api/ivr/dashboard (resultados del marcador) y /api/ivr/resultados
(contactos, acuerdos, recaudo atribuidos a la campaña), las mismas cifras del Tablero y En vivo.

Sin Flask ni BigQuery.
"""

import re
from datetime import date, timedelta

MAX_PASOS = 8
MAX_CAMPANAS_PASO = 20
MAX_DIAS = 92          # el Tablero y los resultados no aceptan más de 3 meses
CANALES = ("Predictivo", "IVR audio", "IVR mudo", "Doble vía", "Triple vía", "SMS", "Email", "Otro")
OPERACIONES = ("RBK", "MANTENIMIENTO", "JURIDICO", "DIGITAL", "SATELITES", "OTRA")

# Pasos sin ID: Omnic crea la campaña con valores fijos (rodri 04/12/2026), solo en los canales que no
# necesitan audio. Se crean al «Activar» el flujo (fase 2); hoy solo quedan guardados.
CANALES_CREAR = ("Predictivo", "IVR mudo")
DEFECTO_CREAR = {"lineas": 7, "reintentos": 4, "remarcado_min": 5, "remarcar": "todos los resultados"}

# Resultados del marcador (columna resultado de Campanas_Marcador = «Estado» de Ver Teléfonos en
# EstaQ) que se pueden mandar por una rama, con el nombre que se ve en la pantalla.
RESULTADOS = (
    ("Efectiva Audio 1", "Escuchó el audio"),
    ("Contestada sin Procesar", "Contestó y colgó"),
    ("Cola Opcion (Marco 1)", "Marcó 1"),
    ("Predictivo - Contesto Agente", "Habló con asesor"),
    ("Ingreso Cola", "Entró a la cola"),
    ("Envia WhatsApp", "Pidió WhatsApp"),
    ("Maquina Contestadora", "Buzón / máquina"),
    ("Marcado, no contestado", "No contestó"),
    ("Ocupado", "Ocupado"),
    ("Remarcar", "Remarcar"),
    ("Desconectado", "Desconectado"),
    ("No Marcado", "No se marcó"),
    ("Pendiente Marcar Telefono 2", "Pendiente teléfono 2"),
    ("Pendiente Marcar Telefono 3", "Pendiente teléfono 3"),
)
MAX_LINEAS = 30
PARAR = "parar"        # destino de una rama: dejar de marcar a esos clientes en este flujo
MAX_RAMAS_PASO = 8


def _texto(valor, largo) -> str:
    return re.sub(r"\s+", " ", str(valor or "")).strip()[:largo]


def normalizar_pasos(pasos) -> list:
    """Valida y limpia los pasos → lista. ValueError con el motivo en español."""
    if not isinstance(pasos, list) or not pasos:
        raise ValueError("El flujo necesita al menos un paso.")
    if len(pasos) > MAX_PASOS:
        raise ValueError(f"Máximo {MAX_PASOS} pasos por flujo.")
    salida = []
    for i, p in enumerate(pasos, 1):
        if not isinstance(p, dict):
            raise ValueError(f"Paso {i}: formato inválido.")
        nombre = _texto(p.get("nombre"), 80) or f"Paso {i}"
        canal = _texto(p.get("canal"), 30)
        if canal not in CANALES:
            canal = "Otro"
        crudo = p.get("campanas") or []
        if isinstance(crudo, str):
            crudo = re.split(r"[\s,;]+", crudo)
        campanas = list(dict.fromkeys(str(c).strip() for c in crudo if str(c).strip()))
        malas = [c for c in campanas if not re.fullmatch(r"\d{1,20}", c)]
        if malas:
            raise ValueError(f"Paso {i}: los IDs de campaña son solo números ({', '.join(malas[:3])}).")
        if len(campanas) > MAX_CAMPANAS_PASO:
            raise ValueError(f"Paso {i}: máximo {MAX_CAMPANAS_PASO} campañas.")
        buscar = _texto(p.get("buscar"), 60)
        crear = bool(p.get("crear")) and not campanas and not buscar
        if crear and canal not in CANALES_CREAR:
            raise ValueError(f"Paso {i} ({nombre}): Omnic solo crea sola la campaña de {' o '.join(CANALES_CREAR)}; "
                             f"para {canal} pon el ID de una campaña ya creada (lleva audio).")
        if not crear and not campanas and len(buscar) < 3:
            raise ValueError(f"Paso {i} ({nombre}): pon los IDs de las campañas, un texto del nombre de 3 letras o más, "
                             f"o marca «Crear con valores por defecto» (solo {' o '.join(CANALES_CREAR)}).")
        codigo = _texto(p.get("codigo"), 40).upper()
        if codigo and not re.fullmatch(r"[A-Z0-9][A-Z0-9-]{2,39}", codigo):
            raise ValueError(f"Paso {i}: el código de campaña lleva solo letras, números y guiones (p. ej. JUR-PERD-REC-MUDO-1).")
        lineas = p.get("lineas")
        if lineas in (None, ""):
            lineas = None
        else:
            try:
                lineas = int(lineas)
            except (TypeError, ValueError):
                raise ValueError(f"Paso {i}: las líneas son un número.")
            if not 1 <= lineas <= MAX_LINEAS:
                raise ValueError(f"Paso {i}: las líneas van de 1 a {MAX_LINEAS}.")
        salida.append({"nombre": nombre, "canal": canal, "campanas": campanas, "buscar": buscar,
                       "crear": crear, "que_hacer": _texto(p.get("que_hacer"), 200), "ramas": p.get("ramas") or [],
                       "codigo": codigo, "hora": _texto(p.get("hora"), 30), "lineas": lineas})
    for i, paso in enumerate(salida, 1):
        paso["ramas"] = normalizar_ramas(paso["ramas"], i, len(salida))
    return salida


def normalizar_ramas(ramas, paso: int, total: int) -> list:
    """[{resultados: [..], destino: n.º de un paso POSTERIOR | "parar"}]. Un resultado va a una sola rama;
    los que no están en ninguna se quedan en el paso. ValueError con el motivo."""
    if not isinstance(ramas, list):
        raise ValueError(f"Paso {paso}: ramas con formato inválido.")
    if len(ramas) > MAX_RAMAS_PASO:
        raise ValueError(f"Paso {paso}: máximo {MAX_RAMAS_PASO} ramas.")
    validos = {r for r, _ in RESULTADOS}
    vistos, salida = set(), []
    for k, r in enumerate(ramas, 1):
        if not isinstance(r, dict):
            raise ValueError(f"Paso {paso}, rama {k}: formato inválido.")
        resultados = [x for x in dict.fromkeys(_texto(x, 60) for x in (r.get("resultados") or [])) if x]
        if not resultados:
            continue   # rama vacía en el formulario: se ignora
        raros = [x for x in resultados if x not in validos]
        if raros:
            raise ValueError(f"Paso {paso}: resultado desconocido «{raros[0]}».")
        repetidos = [x for x in resultados if x in vistos]
        if repetidos:
            raise ValueError(f"Paso {paso}: «{repetidos[0]}» está en dos ramas; cada resultado va a un solo lado.")
        vistos.update(resultados)
        destino = str(r.get("destino") or "").strip().lower()
        if destino != PARAR:
            if not destino.isdigit() or not (paso < int(destino) <= total):
                raise ValueError(f"Paso {paso}: cada rama va a un paso de más adelante (del {paso + 1} al {total}) "
                                 f"o a «dejar de marcar».")
            destino = int(destino)
        salida.append({"resultados": resultados, "destino": destino})
    return salida


def rango(desde: date, hasta: date | None, hoy: date) -> tuple:
    """(desde, hasta) que se mide: hasta = hoy si sigue corriendo; nunca más de MAX_DIAS."""
    fin = min(hasta or hoy, hoy)
    if desde > fin:
        raise ValueError("El flujo empieza después de hoy: todavía no tiene resultados.")
    if (fin - desde).days > MAX_DIAS:
        desde = fin - timedelta(days=MAX_DIAS)
    return desde, fin


def leer_flujo(datos: dict, hoy: date) -> dict:
    """Campos del formulario → dict listo para guardar. ValueError con el motivo."""
    nombre = _texto(datos.get("nombre"), 200)
    if len(nombre) < 3:
        raise ValueError("Ponle un nombre al flujo (p. ej. «RBK · Perdidos»).")
    operacion = _texto(datos.get("operacion"), 60).upper()
    if operacion and operacion not in OPERACIONES:
        operacion = "OTRA"
    try:
        desde = date.fromisoformat(str(datos.get("desde") or hoy.isoformat()))
        hasta = date.fromisoformat(str(datos["hasta"])) if datos.get("hasta") else None
    except ValueError:
        raise ValueError("Las fechas deben ser AAAA-MM-DD.")
    if hasta and hasta < desde:
        raise ValueError("La fecha final es anterior a la inicial.")
    return {"nombre": nombre, "operacion": operacion or None, "objetivo": _texto(datos.get("objetivo"), 200) or None,
            "desde": desde, "hasta": hasta, "pasos": normalizar_pasos(datos.get("pasos")),
            "notas": _texto(datos.get("notas"), 2000) or None}


# ── Recetas (rodri 05/12/2026) ──────────────────────────────────────────────────────────────────
# Para que cualquiera arme un flujo en minutos: una receta por grupo de clientes trae los pasos, las
# horas y las ramas; la persona solo escoge operación, segmento y líneas. Las ramas se arman con
# 4 CAJAS de resultados (lo que entiende cualquiera); el detalle de los 14 resultados sigue en el
# formulario. Armar no guarda ni carga nada: devuelve el flujo para revisarlo y guardarlo.

# Los resultados del marcador en 4 cajas. «Contestó y colgó» (Contestada sin Procesar) ya no es
# positivo (20/10/2026): va con No contestó. No Marcado y Pendiente teléfono 2/3 no están en
# ninguna caja: EstaQ los sigue marcando en el mismo paso.
CAJAS = (
    ("contesto", "Contestó", ("Efectiva Audio 1", "Cola Opcion (Marco 1)", "Predictivo - Contesto Agente",
                              "Ingreso Cola", "Envia WhatsApp")),
    ("no_contesto", "No contestó", ("Marcado, no contestado", "Ocupado", "Contestada sin Procesar", "Remarcar")),
    ("maquina", "Máquina", ("Maquina Contestadora",)),
    ("numero_malo", "Número malo", ("Desconectado",)),
)
_CAJA = {k: list(res) for k, _, res in CAJAS}

# Código corto de cada operación en los nombres OPERACION-OBJETIVO-SEGMENTO-CANAL-PASO.
CODIGO_OPERACION = {"RBK": "RBK", "MANTENIMIENTO": "MANT", "JURIDICO": "JUR", "DIGITAL": "DIG",
                    "SATELITES": "SAT", "OTRA": "OTRA"}
NOMBRE_OPERACION = {"RBK": "RBK", "MANTENIMIENTO": "Mantenimiento", "JURIDICO": "Jurídico", "DIGITAL": "Digital",
                    "SATELITES": "Satélites", "OTRA": "Otra"}
CODIGO_CANAL = {"Predictivo": "PRED", "IVR audio": "IVR", "IVR mudo": "MUDO", "Doble vía": "IVR2V",
                "Triple vía": "IVR3V", "SMS": "SMS", "Email": "EMAIL", "Otro": "OTRO"}

# Cada paso: canal, hora, si Omnic lo crea, qué se hace y sus ramas por caja (destino = n.º de un paso
# POSTERIOR o PARAR). «lineas» = None toma las que escoge la persona. Segmentos de perdidos por
# confirmar con rodri (05/12/2026).
RECETAS = {
    "perdidos": {
        "nombre": "Perdidos", "codigo": "PERD",
        "objetivo": "Encontrar perdidos que contestan y pasarlos al asesor el mismo día",
        "descripcion": "IVR mudo al mejor teléfono; quien contesta pasa al predictivo con el puente; "
                       "a las 14:30 el teléfono 2 y 3; las máquinas a las 17:00 por debajo.",
        "segmentos": (("REC", "Recientes", "6 a 12 meses sin contacto"),
                      ("ANT", "Antiguos", "1 a 2 años sin contacto"),
                      ("HIS", "Históricos", "más de 2 años sin contacto")),
        "pasos": (
            {"nombre": "IVR mudo al mejor teléfono", "canal": "IVR mudo", "hora": "08:00", "lineas": None,
             "que_hacer": "8:00 a 12:00. El 10 % de control no se carga.",
             "ramas": ((("contesto",), 3), (("no_contesto", "numero_malo"), 2), (("maquina",), 4))},
            {"nombre": "IVR mudo al teléfono 2 y 3", "canal": "IVR mudo", "hora": "14:30", "lineas": None,
             "que_hacer": "Los que no contestaron o tenían el número malo, a sus otros teléfonos.",
             "ramas": ((("contesto",), 3), (("maquina",), 4), (("numero_malo",), PARAR))},
            {"nombre": "Predictivo a los que contestaron", "canal": "Predictivo", "hora": "Puente cada 3 min",
             "lineas": None, "que_hacer": "El asesor confirma que es el titular y saca el teléfono.",
             "ramas": ((("contesto",), PARAR),)},
            {"nombre": "Predictivo por debajo a máquinas", "canal": "Predictivo", "hora": "17:00", "lineas": 1,
             "que_hacer": "Una línea por debajo, mismo teléfono.", "ramas": ()},
        ),
    },
}


def recetas_para_pantalla() -> list:
    """Lo que la página necesita para el formulario «Nuevo desde receta»."""
    return [{"clave": k, "nombre": r["nombre"], "descripcion": r["descripcion"],
             "segmentos": [{"clave": c, "nombre": n, "detalle": d} for c, n, d in r["segmentos"]]}
            for k, r in RECETAS.items()]


def armar_receta(clave: str, operacion: str, segmento: str, lineas, desde: date) -> dict:
    """Receta + operación + segmento + líneas → datos del flujo (como los manda el formulario).
    No guarda nada. ValueError con el motivo."""
    receta = RECETAS.get(str(clave or "").lower())
    if not receta:
        raise ValueError("Escoge una receta.")
    operacion = str(operacion or "").upper()
    if operacion not in CODIGO_OPERACION or operacion == "OTRA":
        raise ValueError("Escoge la operación.")
    seg = next((s for s in receta["segmentos"] if s[0] == str(segmento or "").upper()), None)
    if not seg:
        raise ValueError("Escoge el segmento.")
    try:
        lineas = int(lineas)
    except (TypeError, ValueError):
        raise ValueError("Las líneas son un número.")
    if not 1 <= lineas <= MAX_LINEAS:
        raise ValueError(f"Las líneas van de 1 a {MAX_LINEAS}.")
    op = CODIGO_OPERACION[operacion]
    pasos = []
    for i, p in enumerate(receta["pasos"], 1):
        pasos.append({
            "nombre": p["nombre"], "canal": p["canal"], "crear": True, "campanas": [], "buscar": "",
            "codigo": f"{op}-{receta['codigo']}-{seg[0]}-{CODIGO_CANAL[p['canal']]}-{i}",
            "hora": p["hora"], "lineas": p["lineas"] or lineas, "que_hacer": p["que_hacer"],
            "ramas": [{"resultados": [r for c in cajas for r in _CAJA[c]], "destino": destino}
                      for cajas, destino in p["ramas"]],
        })
    return {"nombre": f"{NOMBRE_OPERACION[operacion]} · {receta['nombre']} {seg[1].lower()}",
            "operacion": operacion, "objetivo": receta["objetivo"], "desde": desde.isoformat(), "hasta": "",
            "notas": f"Receta {receta['nombre']} · {seg[1]} ({seg[2]}). {receta['descripcion']}",
            "pasos": normalizar_pasos(pasos)}


def copiar_a_operacion(flujo: dict, operacion: str, desde: date) -> tuple:
    """Flujo guardado (to_dict) → (datos del flujo para otra operación, avisos). Cambia el código de
    la operación en el nombre, los códigos y el texto de búsqueda; los IDs de campaña son de la otra
    operación: se quitan y el paso queda «Omnic la crea» si se puede, si no busca por su código.
    No guarda nada. ValueError con el motivo."""
    nueva = str(operacion or "").upper()
    if nueva not in CODIGO_OPERACION or nueva == "OTRA":
        raise ValueError("Escoge la operación a la que se copia.")
    vieja = str(flujo.get("operacion") or "").upper()
    if nueva == vieja:
        raise ValueError("El flujo ya es de esa operación.")
    cod_v, cod_n = CODIGO_OPERACION.get(vieja), CODIGO_OPERACION[nueva]

    def cambiar_codigo(texto):
        texto = texto or ""
        if cod_v and re.match(rf"{re.escape(cod_v)}(?=[-_ ])", texto, re.I):
            return cod_n + texto[len(cod_v):]
        return texto

    nombre = flujo.get("nombre") or ""
    if vieja in NOMBRE_OPERACION and nombre.startswith(NOMBRE_OPERACION[vieja]):
        nombre = NOMBRE_OPERACION[nueva] + nombre[len(NOMBRE_OPERACION[vieja]):]
    else:
        nombre = f"{NOMBRE_OPERACION[nueva]} · {nombre}"
    avisos, pasos = [], []
    for i, p in enumerate(flujo.get("pasos") or [], 1):
        q = dict(p)
        q["codigo"] = cambiar_codigo(p.get("codigo"))
        q["buscar"] = cambiar_codigo(p.get("buscar"))
        if p.get("campanas"):
            q["campanas"] = []
            if not q["buscar"]:
                if q.get("canal") in CANALES_CREAR:
                    q["crear"] = True
                elif q["codigo"]:
                    q["buscar"] = q["codigo"]
                else:
                    q["campanas"] = list(p["campanas"])
                    avisos.append(f"Paso {i} ({p.get('nombre')}): cambia los IDs de campaña por los de {NOMBRE_OPERACION[nueva]}.")
        q["ramas"] = [{"resultados": r["resultados"], "destino": r["destino"]} for r in p.get("ramas") or []]
        pasos.append(q)
    return ({"nombre": nombre[:200], "operacion": nueva, "objetivo": flujo.get("objetivo") or "",
             "desde": desde.isoformat(), "hasta": "", "notas": flujo.get("notas") or "",
             "pasos": normalizar_pasos(pasos)}, avisos)
