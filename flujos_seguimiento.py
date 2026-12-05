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
OPERACIONES = ("RBK", "MANTENIMIENTO", "JURIDICO", "DIGITAL", "SATELITES", "RECAUDO", "OTRA")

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
        skill = _texto(p.get("skill"), 20)
        if skill and not re.fullmatch(r"\d{1,10}", skill):
            raise ValueError(f"Paso {i}: la skill es el número de la cola en EstaQ (p. ej. 9028).")
        salida.append({"nombre": nombre, "canal": canal, "campanas": campanas, "buscar": buscar,
                       "crear": crear, "que_hacer": _texto(p.get("que_hacer"), 200), "ramas": p.get("ramas") or [],
                       "codigo": codigo, "hora": _texto(p.get("hora"), 30), "lineas": lineas, "skill": skill,
                       "reintentos": _num(p.get("reintentos"), None, 0, 10, f"Paso {i}, reintentos"),
                       "remarcado_min": _num(p.get("remarcado_min"), None, 1, 120, f"Paso {i}, remarcado"),
                       "control_pct": _num(p.get("control_pct"), None, 0, 50, f"Paso {i}, % de control")})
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
# Valores por defecto: el que vale es el de la ruedita (⚙️ Ajustes de Flujos).
CODIGO_OPERACION = {"RBK": "RBK", "MANTENIMIENTO": "MANT", "JURIDICO": "JUR", "DIGITAL": "DIG",
                    "SATELITES": "SAT", "RECAUDO": "RECA", "OTRA": "OTRA"}
NOMBRE_OPERACION = {"RBK": "RBK", "MANTENIMIENTO": "Mantenimiento", "JURIDICO": "Jurídico", "DIGITAL": "Digital",
                    "SATELITES": "Satélites", "RECAUDO": "Recaudo", "OTRA": "Otra"}
CODIGO_CANAL = {"Predictivo": "PRED", "IVR audio": "IVR", "IVR mudo": "MUDO", "Doble vía": "IVR2V",
                "Triple vía": "IVR3V", "SMS": "SMS", "Email": "EMAIL", "Otro": "OTRO"}

# Cada paso: canal, hora, si Omnic lo crea, qué se hace y sus ramas por caja (destino = n.º de un paso
# POSTERIOR o PARAR). «hora» = clave de la ruedita (hora_inicio, hora_segunda, hora_por_debajo) o
# "puente" (cada N min de la ruedita); «lineas» = None toma las de la operación en la ruedita (o las
# que escoja la persona); «destino» = el paso es la campaña predictivo destino del puente (ruedita).
# En los textos, {control} y {puente} se llenan con la ruedita. Segmentos de perdidos por confirmar
# con rodri (05/12/2026).
RECETAS = {
    "perdidos": {
        "nombre": "Perdidos", "codigo": "PERD",
        "objetivo": "Encontrar perdidos que contestan y pasarlos al asesor el mismo día",
        "descripcion": "IVR mudo al mejor teléfono; quien contesta pasa al predictivo con el puente; "
                       "en la segunda ola el teléfono 2 y 3; las máquinas al final por debajo.",
        "segmentos": (("REC", "Recientes", "6 a 12 meses sin contacto"),
                      ("ANT", "Antiguos", "1 a 2 años sin contacto"),
                      ("HIS", "Históricos", "más de 2 años sin contacto")),
        "pasos": (
            {"nombre": "IVR mudo al mejor teléfono", "canal": "IVR mudo", "hora": "hora_inicio", "lineas": None,
             "que_hacer": "Hasta la segunda ola. El {control} % de control no se carga.",
             "ramas": ((("contesto",), 3), (("no_contesto", "numero_malo"), 2), (("maquina",), 4))},
            {"nombre": "IVR mudo al teléfono 2 y 3", "canal": "IVR mudo", "hora": "hora_segunda", "lineas": None,
             "que_hacer": "Los que no contestaron o tenían el número malo, a sus otros teléfonos.",
             "ramas": ((("contesto",), 3), (("maquina",), 4), (("numero_malo",), PARAR))},
            {"nombre": "Predictivo a los que contestaron", "canal": "Predictivo", "hora": "puente", "destino": True,
             "lineas": None, "que_hacer": "El asesor confirma que es el titular y saca el teléfono.",
             "ramas": ((("contesto",), PARAR),)},
            {"nombre": "Predictivo por debajo a máquinas", "canal": "Predictivo", "hora": "hora_por_debajo", "lineas": 1,
             "que_hacer": "Una línea por debajo, mismo teléfono.", "ramas": ()},
        ),
    },
}


def _hora_paso(clave: str, general: dict) -> str:
    if clave == "puente":
        return f"Puente cada {general['puente_min']} min"
    return general.get(clave, clave)


# ── Ruedita: Ajustes de Flujos (rodri 05/12/2026) ───────────────────────────────────────────────
# Lo que antes se escribía en cada flujo queda configurado una vez (AjusteFlujos en app.db, una fila
# por clave: "general", "op:RBK", "operador:QNT_COBRO"; datos en JSON). Las recetas leen de aquí; lo
# que falte se avisa en el flujo («Falta en ⚙️ …»), nunca se inventa. Sin Flask ni base de datos:
# las filas llegan como parámetro.

# Operaciones de la ruedita: las del cargue por operación (ivr_validacion.ORDEN_OPERACION sin OTROS,
# que se configura por operador). RECAUDO viene apagada: no estaba en las recetas.
OPERACIONES_AJUSTE = ("RBK", "MANTENIMIENTO", "JURIDICO", "DIGITAL", "SATELITES", "RECAUDO")
GENERAL_DEFECTO = {"hora_inicio": "08:00", "hora_segunda": "14:30", "hora_por_debajo": "17:00",
                   "control_pct": 10, "puente_min": 3}
CAMPANA_DEFECTO = {"skill": "", "campana_destino": "", "lineas": DEFECTO_CREAR["lineas"],
                   "reintentos": DEFECTO_CREAR["reintentos"], "remarcado_min": DEFECTO_CREAR["remarcado_min"]}
MAX_REINTENTOS = 10
MAX_REMARCADO_MIN = 120
MAX_CONTROL_PCT = 50
MAX_OPERADORES = 30
_HORA = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


def _num(valor, defecto, minimo, maximo, que):
    if valor in (None, ""):
        return defecto
    try:
        n = int(valor)
    except (TypeError, ValueError):
        raise ValueError(f"{que}: debe ser un número.")
    if not minimo <= n <= maximo:
        raise ValueError(f"{que}: va de {minimo} a {maximo}.")
    return n


def _ajuste_campana(d: dict, quien: str) -> dict:
    """Skill, campaña destino, líneas, reintentos y remarcado de una operación u operador."""
    skill = _texto(d.get("skill"), 20)
    if skill and not re.fullmatch(r"\d{1,10}", skill):
        raise ValueError(f"{quien}: la skill es el número de la cola en EstaQ (p. ej. 9028).")
    destino = _texto(d.get("campana_destino"), 20)
    if destino and not re.fullmatch(r"\d{1,20}", destino):
        raise ValueError(f"{quien}: la campaña predictivo destino es el ID de EstaQ (solo números).")
    return {"skill": skill, "campana_destino": destino,
            "lineas": _num(d.get("lineas"), CAMPANA_DEFECTO["lineas"], 1, MAX_LINEAS, f"{quien}, líneas"),
            "reintentos": _num(d.get("reintentos"), CAMPANA_DEFECTO["reintentos"], 0, MAX_REINTENTOS,
                               f"{quien}, reintentos"),
            "remarcado_min": _num(d.get("remarcado_min"), CAMPANA_DEFECTO["remarcado_min"], 1, MAX_REMARCADO_MIN,
                                  f"{quien}, remarcado")}


def _codigo_corto(valor, defecto, quien) -> str:
    codigo = _texto(valor, 12).upper() or defecto
    if not re.fullmatch(r"[A-Z0-9_]{2,12}", codigo or ""):
        raise ValueError(f"{quien}: el código corto lleva de 2 a 12 letras, números o _, sin guiones (p. ej. JUR).")
    return codigo


def normalizar_ajustes(datos: dict) -> dict:
    """Lo que manda la ruedita (o lo guardado) → ajustes completos con valores por defecto.
    {general, operaciones: {OP: …}, operadores: {OPERADOR: …}}. ValueError con el motivo."""
    datos = datos if isinstance(datos, dict) else {}
    g = datos.get("general") or {}
    general = {}
    for k in ("hora_inicio", "hora_segunda", "hora_por_debajo"):
        h = _texto(g.get(k), 5) or GENERAL_DEFECTO[k]
        if not _HORA.fullmatch(h):
            raise ValueError(f"Las horas van como HH:MM ({h}).")
        general[k] = h
    if not general["hora_inicio"] < general["hora_segunda"] < general["hora_por_debajo"]:
        raise ValueError("Las horas de los pasos van en orden: inicio, segunda ola y por debajo.")
    general["control_pct"] = _num(g.get("control_pct"), GENERAL_DEFECTO["control_pct"], 0, MAX_CONTROL_PCT,
                                  "% de control")
    general["puente_min"] = _num(g.get("puente_min"), GENERAL_DEFECTO["puente_min"], 1, 60, "Minutos del puente")

    ops_in = datos.get("operaciones") or {}
    operaciones = {}
    for op in OPERACIONES_AJUSTE:
        d = ops_in.get(op) or {}
        quien = NOMBRE_OPERACION[op]
        operaciones[op] = {"activa": bool(d.get("activa", op != "RECAUDO")),
                           "codigo": _codigo_corto(d.get("codigo"), CODIGO_OPERACION[op], quien),
                           **_ajuste_campana(d, quien)}

    crudo = datos.get("operadores") or {}
    if isinstance(crudo, list):   # la pantalla manda una lista de filas
        crudo = {str(r.get("operador") or ""): r for r in crudo if isinstance(r, dict)}
    operadores = {}
    for nombre, d in crudo.items():
        d = d if isinstance(d, dict) else {}
        operador = re.sub(r"\s+", "_", _texto(nombre, 60).upper())
        if not operador:
            continue
        if len(operadores) >= MAX_OPERADORES:
            raise ValueError(f"Máximo {MAX_OPERADORES} operadores con ajuste propio.")
        operacion = _texto(d.get("operacion"), 30).upper() or "SATELITES"
        if operacion not in OPERACIONES_AJUSTE:
            raise ValueError(f"{operador}: escoge su operación.")
        defecto = re.sub(r"[^A-Z0-9_]", "_", operador)[:12]
        operadores[operador] = {"operacion": operacion, "codigo": _codigo_corto(d.get("codigo"), defecto, operador),
                                **_ajuste_campana(d, operador)}

    usados = {}
    for quien, a in [(NOMBRE_OPERACION[k], v) for k, v in operaciones.items()] + list(operadores.items()):
        if a["codigo"] in usados:
            raise ValueError(f"El código {a['codigo']} está en {usados[a['codigo']]} y en {quien}: cada uno lleva el suyo.")
        usados[a["codigo"]] = quien
    return {"general": general, "operaciones": operaciones, "operadores": operadores}


def ajustes_de_filas(filas) -> dict:
    """[(clave, datos dict)] guardados en app.db → ajustes completos. Si lo guardado ya no pasa la
    validación (p. ej. de otra versión) vale el valor por defecto en vez de romper la página."""
    datos = {"general": {}, "operaciones": {}, "operadores": {}}
    for clave, d in filas or []:
        if clave == "general":
            datos["general"] = d or {}
        elif clave.startswith("op:"):
            datos["operaciones"][clave[3:]] = d or {}
        elif clave.startswith("operador:"):
            datos["operadores"][clave[9:]] = d or {}
    try:
        return normalizar_ajustes(datos)
    except ValueError:
        return normalizar_ajustes({})


def filas_de_ajustes(ajustes: dict) -> list:
    """Ajustes completos → [(clave, datos)] para guardar, una fila por clave."""
    return ([("general", ajustes["general"])]
            + [(f"op:{k}", v) for k, v in ajustes["operaciones"].items()]
            + [(f"operador:{k}", v) for k, v in ajustes["operadores"].items()])


def faltantes(ajustes: dict, operacion: str, con_puente: bool = True) -> list:
    """Lo que falta en la ruedita para que una operación se pueda activar: encendida, skill y, si la
    receta usa el puente, la campaña predictivo destino. Textos para mostrar en el flujo."""
    a = (ajustes or {}).get("operaciones", {}).get(operacion)
    nombre = NOMBRE_OPERACION.get(operacion, operacion)
    if not a:
        return [f"{nombre} no está en ⚙️ Ajustes de Flujos."]
    faltan = []
    if not a["activa"]:
        faltan.append(f"{nombre} está apagada en ⚙️ Ajustes de Flujos.")
    if not a["skill"]:
        faltan.append(f"Falta en ⚙️ la skill de {nombre}.")
    if con_puente and not a["campana_destino"]:
        faltan.append(f"Falta en ⚙️ la campaña predictivo destino de {nombre} (para el puente).")
    return faltan


def recetas_para_pantalla() -> list:
    """Lo que la página necesita para el formulario «Nuevo desde receta»."""
    return [{"clave": k, "nombre": r["nombre"], "descripcion": r["descripcion"],
             "segmentos": [{"clave": c, "nombre": n, "detalle": d} for c, n, d in r["segmentos"]]}
            for k, r in RECETAS.items()]


def armar_receta(clave: str, operacion: str, segmento: str, lineas, desde: date, ajustes: dict = None) -> dict:
    """Receta + operación + segmento (+ líneas) → datos del flujo (como los manda el formulario).
    Horas, código, skill, líneas, reintentos, remarcado, % de control y la campaña destino del puente
    salen de la ruedita (ajustes; sin ella, los valores por defecto). Lo que falte en la ruedita va en
    "faltan" (no se inventa). lineas vacías = las de la operación. No guarda nada. ValueError con el motivo."""
    receta = RECETAS.get(str(clave or "").lower())
    if not receta:
        raise ValueError("Escoge una receta.")
    operacion = str(operacion or "").upper()
    if operacion not in CODIGO_OPERACION or operacion == "OTRA":
        raise ValueError("Escoge la operación.")
    seg = next((s for s in receta["segmentos"] if s[0] == str(segmento or "").upper()), None)
    if not seg:
        raise ValueError("Escoge el segmento.")
    ajustes = ajustes or normalizar_ajustes({})
    general, a = ajustes["general"], ajustes["operaciones"][operacion]
    lineas = _num(lineas, a["lineas"], 1, MAX_LINEAS, "Líneas")
    con_puente = any(p.get("destino") for p in receta["pasos"])
    pasos = []
    for i, p in enumerate(receta["pasos"], 1):
        destino = a["campana_destino"] if p.get("destino") else ""
        pasos.append({
            "nombre": p["nombre"], "canal": p["canal"], "crear": not destino, "campanas": [destino] if destino else [],
            "buscar": "", "codigo": f"{a['codigo']}-{receta['codigo']}-{seg[0]}-{CODIGO_CANAL[p['canal']]}-{i}",
            "hora": _hora_paso(p["hora"], general), "lineas": p["lineas"] or lineas, "skill": a["skill"],
            "reintentos": a["reintentos"], "remarcado_min": a["remarcado_min"],
            "control_pct": general["control_pct"] if i == 1 else None,
            "que_hacer": p["que_hacer"].format(control=general["control_pct"], puente=general["puente_min"]),
            "ramas": [{"resultados": [r for c in cajas for r in _CAJA[c]], "destino": d} for cajas, d in p["ramas"]],
        })
    return {"nombre": f"{NOMBRE_OPERACION[operacion]} · {receta['nombre']} {seg[1].lower()}",
            "operacion": operacion, "objetivo": receta["objetivo"], "desde": desde.isoformat(), "hasta": "",
            "notas": f"Receta {receta['nombre']} · {seg[1]} ({seg[2]}). {receta['descripcion']}",
            "pasos": normalizar_pasos(pasos), "faltan": faltantes(ajustes, operacion, con_puente)}


def copiar_a_operacion(flujo: dict, operacion: str, desde: date, ajustes: dict = None) -> tuple:
    """Flujo guardado (to_dict) → (datos del flujo para otra operación, avisos). Cambia el código de
    la operación en el nombre, los códigos y el texto de búsqueda; los IDs de campaña son de la otra
    operación: se quitan y el paso queda «Omnic la crea» si se puede, si no busca por su código.
    Con la ruedita (ajustes): el código, la skill, reintentos y remarcado son los de la operación nueva y
    el paso que era la campaña destino del puente pasa a la campaña destino de la nueva; lo que falte en
    la ruedita va en los avisos. No guarda nada. ValueError con el motivo."""
    nueva = str(operacion or "").upper()
    if nueva not in CODIGO_OPERACION or nueva == "OTRA":
        raise ValueError("Escoge la operación a la que se copia.")
    vieja = str(flujo.get("operacion") or "").upper()
    if nueva == vieja:
        raise ValueError("El flujo ya es de esa operación.")
    ajustes = ajustes or normalizar_ajustes({})
    a_v, a_n = ajustes["operaciones"].get(vieja), ajustes["operaciones"].get(nueva)
    cod_n = a_n["codigo"] if a_n else CODIGO_OPERACION[nueva]
    # el de la ruedita y el de siempre: un flujo viejo puede traer el código de antes
    cods_v = [c for c in dict.fromkeys([a_v["codigo"] if a_v else None, CODIGO_OPERACION.get(vieja)]) if c]

    def cambiar_codigo(texto):
        texto = texto or ""
        for cod_v in cods_v:
            if re.match(rf"{re.escape(cod_v)}(?=[-_ ])", texto, re.I):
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
        if a_n:
            q.update(skill=a_n["skill"], reintentos=a_n["reintentos"], remarcado_min=a_n["remarcado_min"])
        era_destino = bool(a_v and a_v["campana_destino"] and a_v["campana_destino"] in (p.get("campanas") or []))
        if era_destino and a_n and a_n["campana_destino"]:
            q["campanas"], q["crear"] = [a_n["campana_destino"]], False
        elif p.get("campanas"):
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
    if a_n:
        avisos += faltantes(ajustes, nueva, any(p.get("campanas") for p in pasos))
    return ({"nombre": nombre[:200], "operacion": nueva, "objetivo": flujo.get("objetivo") or "",
             "desde": desde.isoformat(), "hasta": "", "notas": flujo.get("notas") or "",
             "pasos": normalizar_pasos(pasos)}, avisos)
