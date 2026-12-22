"""
flujos_seguimiento.py — reglas puras de Performance › Flujos (FlujoSeguimiento en database.py).

Un flujo es una lista de pasos en orden (p. ej. RBK · Perdidos: 1) IVR audio al mejor teléfono,
2) puente → predictivo, 3) segunda ola a teléfonos alternos…). Cada paso son campañas del marcador:
IDs de EstaQ (CodCampanna) y/o un texto del nombre (el "buscar" del Tablero, p. ej. "RBK-PERD-IVR").
La página mide cada paso con /api/ivr/dashboard (resultados del marcador) y /api/ivr/resultados
(contactos, acuerdos, recaudo atribuidos a la campaña), las mismas cifras del Tablero y En vivo.
Cuando una campaña ID se comparte entre flujos, sus resultados se reparten por el origen registrado
en PuenteIvrEnviado; lo que no se puede atribuir no se suma a ningún flujo.

Sin Flask ni BigQuery.
"""

import re
from datetime import date, timedelta

MAX_PASOS = 10
MAX_CAMPANAS_PASO = 20
MAX_DIAS = 92          # el Tablero y los resultados no aceptan más de 3 meses
CANALES = ("Predictivo", "IVR audio", "IVR mudo", "Doble vía", "Triple vía", "SMS", "Email", "Otro")
OPERACIONES = ("RBK", "MANTENIMIENTO", "JURIDICO", "DIGITAL", "SATELITES", "RECAUDO", "OTRA", "TODAS")
TODAS = "TODAS"        # un solo flujo con una campaña por operación en cada paso (receta «Todas las operaciones»)
MAX_POR_OPERACION = 16

# Pasos sin ID: Omnic crea la campaña con valores fijos (rodri 04/12/2026), solo en los canales que no
# necesitan audio. Se crean al «Activar» el flujo (fase 2); hoy solo quedan guardados.
CANALES_CREAR = ("Predictivo", "IVR mudo")
# Canal SMS (bcrodriguez 10/12/2026): no es una campaña del marcador; «Activar» deja una programación SMS
# de una vez a la hora del paso con los clientes de la rama (o con la consulta, si es el paso 1).
CANAL_SMS = "SMS"
PROVEEDORES_SMS = ("cocom", "raptor")
MAX_MENSAJE_SMS = 480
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
MAX_CONSULTA = 30000   # caracteres de la consulta de un paso (de dónde salen los datos)
CODIGO_PASO = r"[A-Z0-9][A-Z0-9_-]{2,39}"   # JUR-PERD-REC-MUDO-1, QNT_COBRO-PERD-REC-PRED-3
PARAR = "parar"        # destino de una rama: dejar de marcar a esos clientes en este flujo
MAX_RAMAS_PASO = 8
CAMPOS_NEGOCIO = ("contactos", "recontactos", "nuevos", "acuerdos", "valor_acuerdos",
                  "clientes_recaudo", "recaudo")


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
        # «Predictivo de su operación»: cada cliente va a la campaña destino de su operación u operador en
        # la ruedita (bcrodriguez 10/12/2026: antes eran 8 IDs y Activar mandaba todo a la primera).
        destino_operacion = bool(p.get("destino_operacion")) and canal == "Predictivo" and not crear
        if destino_operacion:
            campanas, buscar = [], ""
        es_sms = canal == CANAL_SMS
        if es_sms:
            crear = False
        if crear and canal not in CANALES_CREAR:
            raise ValueError(f"Paso {i} ({nombre}): Omnic solo crea sola la campaña de {' o '.join(CANALES_CREAR)}; "
                             f"para {canal} pon el ID de una campaña ya creada (lleva audio).")
        if not crear and not campanas and len(buscar) < 3 and not destino_operacion and not es_sms:
            raise ValueError(f"Paso {i} ({nombre}): pon los IDs de las campañas, un texto del nombre de 3 letras o más, "
                             f"o marca «Crear con valores por defecto» (solo {' o '.join(CANALES_CREAR)}).")
        codigo = _texto(p.get("codigo"), 40).upper()
        if codigo and not re.fullmatch(CODIGO_PASO, codigo):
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
        consulta = str(p.get("consulta") or "").replace("\r\n", "\n").strip()
        if len(consulta) > MAX_CONSULTA:
            raise ValueError(f"Paso {i}: la consulta pasa de {MAX_CONSULTA:,} caracteres.".replace(",", "."))
        skill = _texto(p.get("skill"), 20)
        if skill and not re.fullmatch(r"\d{1,10}", skill):
            raise ValueError(f"Paso {i}: la skill es el número de la cola en EstaQ (p. ej. 9028).")
        salida.append({"nombre": nombre, "canal": canal, "campanas": campanas, "buscar": buscar,
                       "crear": crear, "que_hacer": _texto(p.get("que_hacer"), 200), "ramas": p.get("ramas") or [],
                       "codigo": codigo, "hora": _texto(p.get("hora"), 30), "lineas": lineas, "skill": skill,
                       "reintentos": _num(p.get("reintentos"), None, 0, 10, f"Paso {i}, reintentos"),
                       "remarcado_min": _num(p.get("remarcado_min"), None, 1, 120, f"Paso {i}, remarcado"),
                       "control_pct": _num(p.get("control_pct"), None, 0, 50, f"Paso {i}, % de control"),
                       "fuente": _texto(p.get("fuente"), 80), "consulta": consulta,
                       "telefono": _num(p.get("telefono"), 1, 1, 3, f"Paso {i}, teléfono")})
        if destino_operacion:
            salida[-1]["destino_operacion"] = True
        if es_sms:
            mensaje = str(p.get("mensaje") or "").replace("\r\n", "\n").strip()
            if len(mensaje) > MAX_MENSAJE_SMS:
                raise ValueError(f"Paso {i}: el mensaje del SMS pasa de {MAX_MENSAJE_SMS} caracteres.")
            proveedor = _texto(p.get("proveedor"), 10).lower() or PROVEEDORES_SMS[0]
            if proveedor not in PROVEEDORES_SMS:
                raise ValueError(f"Paso {i}: el proveedor del SMS es {' o '.join(PROVEEDORES_SMS)}.")
            salida[-1].update({"mensaje": mensaje, "proveedor": proveedor, "ramas": []})
        if p.get("por_operacion"):
            salida[-1]["por_operacion"] = normalizar_por_operacion(p["por_operacion"], i)
    for i, paso in enumerate(salida, 1):
        paso["ramas"] = normalizar_ramas(paso["ramas"], i, len(salida),
                                         {k for k, q in enumerate(salida, 1) if q["canal"] == CANAL_SMS})
        revisar_desconectados(salida, i)
    return salida


def exigir_consulta(pasos: list) -> list:
    """Al guardar (rodri 07/12/2026): el paso 1 siempre dice de dónde salen los datos con una consulta
    de BigQuery que trae Contacto__c; sin ella el flujo no puede funcionar. ValueError con el motivo."""
    consulta = (pasos[0].get("consulta") or "") if pasos else ""
    if not consulta:
        raise ValueError("Paso 1: falta la consulta de BigQuery (de dónde salen los datos). "
                         "Pégala o sube el archivo .sql en «De dónde salen los datos».")
    if "contacto__c" not in consulta.lower():
        raise ValueError("Paso 1: la consulta debe traer la columna Contacto__c.")
    return pasos


def revisar_desconectados(pasos: list, i: int) -> None:
    """Un «Desconectado» ya no contesta en ESE número: solo puede pasar a un paso que marca otro
    teléfono (2 o 3, que Omnic trae de Omnic_Telefonos_Cliente) o dejar de marcar (rodri 07/12/2026).
    ValueError con el motivo."""
    paso = pasos[i - 1]
    for r in paso["ramas"]:
        if "Desconectado" not in r["resultados"] or r["destino"] == PARAR:
            continue
        dest = pasos[r["destino"] - 1]
        if dest.get("telefono", 1) == paso.get("telefono", 1):
            raise ValueError(f"Paso {i}: «Desconectado» va al paso {r['destino']}, que marca el mismo teléfono "
                             f"({paso.get('telefono', 1)}); ese número ya no contesta. En el paso {r['destino']} "
                             f"escoge «Teléfono 2» o «Teléfono 3», o manda Desconectado a «dejar de marcar».")


def campanas_paso(flujo: dict, indice: int) -> list:
    """IDs conocidos de un paso, incluidos los creados en la última activación."""
    pasos = flujo.get("pasos") or []
    if not 0 <= indice < len(pasos):
        return []
    paso = pasos[indice]
    ids = list(paso.get("campanas") or [])
    for grupo in paso.get("por_operacion") or []:
        ids.extend(grupo.get("campanas") or [])
    activadas = (flujo.get("activado") or {}).get("campanas") or {}
    if activadas.get(str(indice)) not in (None, ""):
        ids.append(activadas[str(indice)])
    return list(dict.fromkeys(str(c).strip() for c in ids if str(c).strip()))


def _rutas_campanas(flujo: dict) -> list:
    """Pares de campañas origen → destino definidos por las ramas del flujo."""
    pasos = flujo.get("pasos") or []
    rutas = []
    for i, paso in enumerate(pasos):
        for rama in paso.get("ramas") or []:
            destino = rama.get("destino")
            if not str(destino or "").isdigit():
                continue
            j = int(destino) - 1
            if not i < j < len(pasos):
                continue
            rutas.extend((origen, final) for origen in campanas_paso(flujo, i)
                         for final in campanas_paso(flujo, j))
    return rutas


def campanas_compartidas(flujos: list) -> set:
    usos = {}
    for flujo in flujos:
        fid = str(flujo.get("id"))
        for i in range(len(flujo.get("pasos") or [])):
            for cid in campanas_paso(flujo, i):
                usos.setdefault(cid, set()).add(fid)
    return {cid for cid, fids in usos.items() if len(fids) > 1}


def atribuir_eventos_compartidos(flujos: list, eventos: list, envios: list, flujo_id: int) -> dict:
    """Reparte eventos de campañas repetidas por origen del Puente; lo ambiguo queda sin atribuir."""
    primeros = {}
    por_flujo = {}
    for flujo in flujos:
        fid = str(flujo.get("id"))
        ids = set()
        for i in range(len(flujo.get("pasos") or [])):
            ids.update(campanas_paso(flujo, i))
        por_flujo[fid] = ids
        if flujo.get("pasos"):
            for cid in campanas_paso(flujo, 0):
                primeros.setdefault(cid, set()).add(fid)
    compartidas = campanas_compartidas(flujos)
    del_flujo = sorted(compartidas & por_flujo.get(str(flujo_id), set()))
    if not del_flujo:
        return {"campanas_compartidas": [], "por_campana": {}, "sin_atribuir": {},
                "mostrar_sin_atribuir": False}

    rutas = {}
    for flujo in flujos:
        fid = str(flujo.get("id"))
        for origen, destino in _rutas_campanas(flujo):
            if destino in compartidas:
                rutas.setdefault((destino, origen), set()).add(fid)

    por_clave = {}
    destinos = set(del_flujo)
    for envio in envios:
        destino = str(envio.get("campana_destino") or "")
        clave = str(envio.get("clave") or "")
        origen = str(envio.get("campana_origen") or "")
        if destino not in destinos or not clave:
            continue
        candidatos = rutas.get((destino, origen), set())
        por_clave.setdefault((destino, clave), set()).update(candidatos)

    por_campana = {cid: {campo: 0 for campo in CAMPOS_NEGOCIO} for cid in del_flujo}
    sin_atribuir = {cid: {campo: 0 for campo in CAMPOS_NEGOCIO} for cid in del_flujo}
    mostrar_sin_atribuir = any(str(flujo.get("id")) == str(flujo_id)
                               and any(cid in compartidas for cid in campanas_paso(flujo, 0))
                               for flujo in flujos)
    for evento in eventos:
        cid = str(evento.get("campana_id") or "")
        if cid not in compartidas:
            continue
        clave = str(evento.get("clave") or "")
        candidatos = por_clave.get((cid, clave)) if clave else None
        if candidatos is not None:
            propietario = next(iter(candidatos)) if len(candidatos) == 1 else None
        else:
            candidatos = primeros.get(cid, set())
            propietario = next(iter(candidatos)) if len(candidatos) == 1 else None
        if propietario is not None and propietario != str(flujo_id):
            continue
        destino = por_campana.get(cid) if propietario is not None else sin_atribuir.get(cid)
        if destino is None:
            continue
        for campo in CAMPOS_NEGOCIO:
            destino[campo] += evento.get(campo) or 0
    return {"campanas_compartidas": del_flujo, "por_campana": por_campana,
            "sin_atribuir": sin_atribuir, "mostrar_sin_atribuir": mostrar_sin_atribuir}


def normalizar_por_operacion(lista, paso: int) -> list:
    """Campañas de un paso de «Todas las operaciones»: una por operación (o por operador con ajuste
    propio en la ruedita). [{clave, operacion, codigo, skill, campanas: [ID], crear, lineas, reintentos,
    remarcado_min}]. ValueError con el motivo."""
    if not isinstance(lista, list):
        raise ValueError(f"Paso {paso}: campañas por operación con formato inválido.")
    if len(lista) > MAX_POR_OPERACION:
        raise ValueError(f"Paso {paso}: máximo {MAX_POR_OPERACION} campañas por operación.")
    salida, vistas = [], set()
    for x in lista:
        if not isinstance(x, dict):
            raise ValueError(f"Paso {paso}: campaña por operación con formato inválido.")
        clave = _texto(x.get("clave"), 60).upper()
        if not clave or clave in vistas:
            raise ValueError(f"Paso {paso}: cada operación va una sola vez ({clave or 'sin nombre'}).")
        vistas.add(clave)
        codigo = _texto(x.get("codigo"), 40).upper()
        if not re.fullmatch(CODIGO_PASO, codigo):
            raise ValueError(f"Paso {paso} ({clave}): el código lleva solo letras, números, _ y guiones.")
        campanas = [c for c in (str(c).strip() for c in (x.get("campanas") or [])) if c][:1]
        if campanas and not re.fullmatch(r"\d{1,20}", campanas[0]):
            raise ValueError(f"Paso {paso} ({clave}): el ID de campaña es solo números.")
        skill = _texto(x.get("skill"), 20)
        if skill and not re.fullmatch(r"\d{1,10}", skill):
            raise ValueError(f"Paso {paso} ({clave}): la skill es el número de la cola en EstaQ.")
        salida.append({"clave": clave, "operacion": _texto(x.get("operacion"), 30).upper() or clave,
                       "codigo": codigo, "skill": skill, "campanas": campanas, "crear": not campanas,
                       "lineas": _num(x.get("lineas"), None, 1, MAX_LINEAS, f"Paso {paso} ({clave}), líneas"),
                       "reintentos": _num(x.get("reintentos"), None, 0, 10, f"Paso {paso} ({clave}), reintentos"),
                       "remarcado_min": _num(x.get("remarcado_min"), None, 1, 120, f"Paso {paso} ({clave}), remarcado")})
    return salida


def normalizar_ramas(ramas, paso: int, total: int, pasos_sms=frozenset()) -> list:
    """[{resultados: [..], destino: n.º de un paso POSTERIOR | "parar"}]. Un resultado va a una sola rama,
    salvo a un paso SMS (pasos_sms): el SMS sale a la vez que la otra rama (p. ej. predictivo + SMS a los
    positivos del IVR mudo). Los que no están en ninguna se quedan en el paso. ValueError con el motivo."""
    if not isinstance(ramas, list):
        raise ValueError(f"Paso {paso}: ramas con formato inválido.")
    if len(ramas) > MAX_RAMAS_PASO:
        raise ValueError(f"Paso {paso}: máximo {MAX_RAMAS_PASO} ramas.")
    validos = {r for r, _ in RESULTADOS}
    vistos, vistos_sms, salida = set(), set(), []
    for k, r in enumerate(ramas, 1):
        if not isinstance(r, dict):
            raise ValueError(f"Paso {paso}, rama {k}: formato inválido.")
        resultados = [x for x in dict.fromkeys(_texto(x, 60) for x in (r.get("resultados") or [])) if x]
        if not resultados:
            continue   # rama vacía en el formulario: se ignora
        raros = [x for x in resultados if x not in validos]
        if raros:
            raise ValueError(f"Paso {paso}: resultado desconocido «{raros[0]}».")
        destino = str(r.get("destino") or "").strip().lower()
        grupo = vistos_sms if destino.isdigit() and int(destino) in pasos_sms else vistos
        repetidos = [x for x in resultados if x in grupo]
        if repetidos:
            raise ValueError(f"Paso {paso}: «{repetidos[0]}» está en dos ramas; cada resultado va a un solo lado "
                             f"(solo se puede repetir hacia un SMS, que sale a la vez).")
        grupo.update(resultados)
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
            "desde": desde, "hasta": hasta, "pasos": exigir_consulta(normalizar_pasos(datos.get("pasos"))),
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
# En un predictivo, «contestó» es hablar con el asesor: esa rama es «Listo» (ya no se le marca más).
_CAJA["hablo_asesor"] = ["Predictivo - Contesto Agente"]

# Código corto de cada operación en los nombres OPERACION-OBJETIVO-SEGMENTO-CANAL-PASO.
# Valores por defecto: el que vale es el de la ruedita (⚙️ Ajustes de Flujos).
CODIGO_OPERACION = {"RBK": "RBK", "MANTENIMIENTO": "MANT", "JURIDICO": "JUR", "DIGITAL": "DIG",
                    "SATELITES": "SAT", "RECAUDO": "RECA", "OTRA": "OTRA", "TODAS": "TODAS"}
NOMBRE_OPERACION = {"RBK": "RBK", "MANTENIMIENTO": "Mantenimiento", "JURIDICO": "Jurídico", "DIGITAL": "Digital",
                    "SATELITES": "Satélites", "RECAUDO": "Recaudo", "OTRA": "Otra",
                    "TODAS": "Todas las operaciones"}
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
            {"nombre": "IVR mudo al teléfono 2 y 3", "canal": "IVR mudo", "hora": "hora_segunda", "lineas": None, "telefono": 2,
             "que_hacer": "Los que no contestaron o tenían el número malo, a sus otros teléfonos.",
             "ramas": ((("contesto",), 3), (("maquina",), 4), (("numero_malo",), PARAR))},
            {"nombre": "Predictivo a los que contestaron", "canal": "Predictivo", "hora": "puente", "destino": True,
             "lineas": None, "que_hacer": "El asesor confirma que es el titular y saca el teléfono.",
             "ramas": ((("hablo_asesor",), PARAR),)},
            {"nombre": "Predictivo por debajo a máquinas", "canal": "Predictivo", "hora": "hora_por_debajo", "lineas": 1,
             "que_hacer": "Una línea por debajo, mismo teléfono.", "ramas": ((("hablo_asesor",), PARAR),)},
        ),
    },
}
# Teléfonos nuevos QNT-1140 (bcrodriguez 14/12/2026): el proveedor de localización entregó teléfonos
# nuevos (ENV-002 entregas parciales 1 y 2). Mismo flujo que Perdidos; solo cambia de dónde salen los
# datos: los teléfonos de esos Excel que todavía no se han marcado (tabla TABLA_TELEFONOS_NUEVOS, una
# fila por cliente con hasta 3 teléfonos nuevos). Paso 1 al teléfono nuevo 1; paso 2 a los nuevos 2 y 3.
TABLA_TELEFONOS_NUEVOS = "capable-arbor-209819.Temporal.Omnic_Telefonos_Nuevos_QNT1140"
CONSULTA_TELEFONOS_NUEVOS = f"""-- Teléfonos nuevos QNT-1140 (Excel ENV-002) que aún no se han marcado
SELECT t.Contacto__c, t.Telefono_1, t.Telefono_2, t.Telefono_3
FROM `{TABLA_TELEFONOS_NUEVOS}` t
WHERE t.Telefono_1 IS NOT NULL
  AND t.Contacto__c NOT IN (   -- quien ya volvió a tener contacto efectivo este mes sale
    SELECT Contacto__c FROM `capable-arbor-209819.Campanas.Campanas_intradia`
    WHERE DATE(Fecha_Ultimo_contacto) >= DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH))"""
RECETAS["telefonos_nuevos"] = {
    **RECETAS["perdidos"],
    "nombre": "Teléfonos nuevos (QNT-1140)", "codigo": "TELN",
    "objetivo": "Encontrar a los no localizados y perdidos en los teléfonos nuevos del proveedor",
    "descripcion": "Igual que Perdidos, pero con los teléfonos nuevos de los Excel QNT-1140 que no han "
                   "tenido gestión: IVR mudo al teléfono nuevo 1; quien contesta pasa al predictivo con el "
                   "puente; en la segunda ola los nuevos 2 y 3; las máquinas al final por debajo.",
    "segmentos": (("NL", "No localizados", "nunca localizados, teléfonos nuevos QNT-1140"),
                  ("PER", "Perdidos", "perdidos, teléfonos nuevos QNT-1140"),
                  ("TOD", "No localizados y perdidos", "teléfonos nuevos QNT-1140")),
    "fuente": "Teléfonos nuevos QNT-1140 sin gestión",
    "consulta_por_segmento": {
        "NL": CONSULTA_TELEFONOS_NUEVOS + "\n  AND t.localizado_historico = 'NO_LOCALIZADO'",
        "PER": CONSULTA_TELEFONOS_NUEVOS + "\n  AND t.localizado_historico = 'PERDIDO'",
        "TOD": CONSULTA_TELEFONOS_NUEVOS,
    },
}


def _fuente_paso1(receta: dict, seg: tuple, i: int) -> dict:
    """De dónde salen los datos del paso 1 si la receta lo trae (Teléfonos nuevos)."""
    consultas = receta.get("consulta_por_segmento")
    if i != 1 or not consultas:
        return {}
    return {"fuente": receta.get("fuente", ""), "consulta": consultas.get(seg[0], "")}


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
# Mensajes de cada flujo (bcrodriguez 11/12/2026: «no general, por cada flujo»), uno por operación:
# SMS del flujo, lo que dice el audio de la doble vía (voz de Salomé, solo para leerlo) y el SMS a quien
# escuchó y no marcó. Un paso SMS sin mensaje propio manda a cada cliente el de su operación
# (Operado_Por__c del intradía). Se cambian en «Mensajes» de cada flujo.
LINEA_SMS = "(+601) 918 31 31"
LINK_SMS = "https://qnt.com.co/wp-content/llamar.html"
MENSAJES_SMS = {
    "RBK": f"QNT: Tienes una propuesta especial para tu obligacion. Llamanos al {LINEA_SMS} o ingresa a {LINK_SMS}",
    "MANTENIMIENTO": f"QNT: Recuerda el pago de tu acuerdo. Si necesitas ayuda llama al {LINEA_SMS} o ingresa a {LINK_SMS}",
    "JURIDICO": f"QNT: Tu obligacion esta en proceso juridico; aun puedes llegar a un acuerdo. Llama al {LINEA_SMS} o ingresa a {LINK_SMS}",
    "DIGITAL": f"QNT: Te intentamos contactar. Conoce tu propuesta de pago en {LINK_SMS} o llama al {LINEA_SMS}",
    "SATELITES": f"Te intentamos contactar por tu obligacion. Comunicate al {LINEA_SMS} o ingresa a {LINK_SMS}",
    "RECAUDO": f"QNT: Recuerda tu pago de este mes. Si necesitas ayuda llama al {LINEA_SMS} o ingresa a {LINK_SMS}",
}
MENSAJE_SMS_OTROS = f"QNT: Te intentamos contactar por tu obligacion. Llama al {LINEA_SMS} o ingresa a {LINK_SMS}"
LINEA_VOZ = "601 918 31 31"
MENSAJES_DOBLE_VIA = {
    "RBK": f"Hola, te llamamos de QNT. Tenemos una propuesta especial para que te pongas al dia con tu obligacion. Para hablar ahora con un asesor, marca 1. Si prefieres, llamanos al {LINEA_VOZ}.",
    "MANTENIMIENTO": f"Hola, te llamamos de QNT para recordarte el pago de tu acuerdo. Si necesitas ayuda para ponerte al dia, marca 1 y te atiende un asesor. Tambien puedes llamarnos al {LINEA_VOZ}.",
    "JURIDICO": f"Hola, te llamamos de QNT. Tu obligacion esta en proceso juridico, pero aun puedes llegar a un acuerdo. Marca 1 para hablar ahora con un asesor, o llamanos al {LINEA_VOZ}.",
    "DIGITAL": f"Hola, te llamamos de QNT. Tienes una propuesta de pago disponible. Marca 1 para hablar con un asesor, o llamanos al {LINEA_VOZ}.",
    "SATELITES": f"Hola, te llamamos por tu obligacion. Marca 1 para hablar ahora con un asesor, o llamanos al {LINEA_VOZ}.",
    "RECAUDO": f"Hola, te llamamos de QNT para recordarte tu pago de este mes. Marca 1 para hablar con un asesor, o llamanos al {LINEA_VOZ}.",
    "OTROS": f"Hola, te llamamos de QNT por tu obligacion. Marca 1 para hablar ahora con un asesor, o llamanos al {LINEA_VOZ}.",
}
_ESCUCHO = f"Te acabamos de llamar con una propuesta para tu obligacion. Llama al {LINEA_SMS} o ingresa a {LINK_SMS}"
MENSAJES_SMS_ESCUCHO = {op: ("" if op == "SATELITES" else "QNT: ") + _ESCUCHO
                        for op in ("RBK", "MANTENIMIENTO", "JURIDICO", "DIGITAL", "SATELITES", "RECAUDO", "OTROS")}
MAX_MENSAJE_VOZ = 600
# (clave, nombre en pantalla, largo máximo, ¿es SMS?)
TIPOS_MENSAJE = (("sms", "SMS del flujo", None, True),
                 ("doble_via", "Audio de la doble vía (lo que dice Salomé)", MAX_MENSAJE_VOZ, False),
                 ("sms_escucho", "SMS a quien escuchó y no marcó", None, True))
GENERAL_DEFECTO = {"hora_inicio": "08:00", "hora_segunda": "14:30", "hora_por_debajo": "17:00",
                   "control_pct": 10, "puente_min": 3}
CAMPANA_DEFECTO = {"skill": "", "campana_destino": "", "lineas": DEFECTO_CREAR["lineas"],
                   "reintentos": DEFECTO_CREAR["reintentos"], "remarcado_min": DEFECTO_CREAR["remarcado_min"]}
MAX_REINTENTOS = 10
MAX_REMARCADO_MIN = 120
MAX_CONTROL_PCT = 50
MAX_OPERADORES = 30
MIN_DIGITOS_CAMPANA = 6   # IDs de campaña de EstaQ: 181542; skills (colas): 9028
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
    # 10/12/2026 la ruedita tenía los dos cruzados (skill 181542, campaña 9020): la cola de EstaQ tiene
    # 4-5 dígitos y el ID de una campaña 6 o más.
    if len(skill) >= MIN_DIGITOS_CAMPANA:
        raise ValueError(f"{quien}: {skill} parece un ID de campaña, no una skill (la cola tiene 4 dígitos, "
                         f"p. ej. 9028). ¿Va en «Campaña predictivo destino»?")
    if destino and len(destino) < MIN_DIGITOS_CAMPANA:
        raise ValueError(f"{quien}: {destino} parece una skill, no un ID de campaña (los IDs tienen 6 dígitos, "
                         f"p. ej. 181542). ¿Va en «Skill»?")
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


def operaciones_mensaje() -> tuple:
    return OPERACIONES_AJUSTE + ("OTROS",)


def mensajes_defecto() -> dict:
    """{tipo: {OPERACION: texto}} con la línea y el link de QNT."""
    sms = dict(MENSAJES_SMS, OTROS=MENSAJE_SMS_OTROS)
    return {"sms": sms, "doble_via": dict(MENSAJES_DOBLE_VIA), "sms_escucho": dict(MENSAJES_SMS_ESCUCHO)}


def normalizar_mensajes(datos, estricto: bool = True) -> dict:
    """Lo que manda la pantalla (o lo guardado en el flujo) → los 3 tipos × operaciones, vacío = el de
    por defecto. estricto=False (lo guardado): un texto que ya no valida vuelve al de por defecto."""
    datos = datos if isinstance(datos, dict) else {}
    defecto = mensajes_defecto()
    salida = {}
    for clave, nombre, largo, _sms in TIPOS_MENSAJE:
        largo = largo or MAX_MENSAJE_SMS
        entrada = datos.get(clave) if isinstance(datos.get(clave), dict) else {}
        salida[clave] = {}
        for op in operaciones_mensaje():
            texto = _texto(entrada.get(op), largo + 1) or defecto[clave][op]
            if len(texto) > largo:
                if estricto:
                    raise ValueError(f"{nombre}, {NOMBRE_OPERACION.get(op, 'Otros')}: pasa de {largo} caracteres.")
                texto = defecto[clave][op]
            salida[clave][op] = texto
    return salida


def mensajes_del_flujo(flujo: dict) -> dict:
    return normalizar_mensajes((flujo or {}).get("mensajes"), estricto=False)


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
        return [f"{nombre} no está en Ajustes de Flujos."]
    faltan = []
    if not a["activa"]:
        faltan.append(f"{nombre} está apagada en Ajustes de Flujos.")
    if not a["skill"]:
        faltan.append(f"Falta en Ajustes la skill de {nombre}.")
    if con_puente and not a["campana_destino"]:
        faltan.append(f"Falta en Ajustes la campaña predictivo destino de {nombre} (para el puente).")
    return faltan


def grupos_todas(ajustes: dict) -> list:
    """Campañas de un paso de «Todas las operaciones», según la ruedita: una por operación encendida y,
    además, una por cada operador con ajuste propio (rodri 05/12/2026: por operación; baja a operador
    solo donde la ruedita tenga su campaña). Los clientes de ese operador van a la suya; los demás de
    su operación, a la de la operación. [{clave, operacion, codigo, ajuste}] en el orden de la ruedita."""
    ops = ajustes["operaciones"]
    grupos = [{"clave": op, "operacion": op, "codigo": a["codigo"], "ajuste": a}
              for op, a in ops.items() if a["activa"]]
    activas = {g["operacion"] for g in grupos}
    # Un operador con su propia skill o campaña cuenta aunque su operación esté apagada (10/12/2026:
    # Satélites apagada, pero CYC, AVALOGIC y QNT_COBRO tienen cada uno su predictivo).
    grupos += [{"clave": n, "operacion": a["operacion"], "codigo": a["codigo"], "ajuste": a}
               for n, a in ajustes["operadores"].items() if a["operacion"] in activas or _propio(a)]
    orden = {op: k for k, op in enumerate(ops)}
    return sorted(grupos, key=lambda g: (orden.get(g["operacion"], 99), g["clave"] != g["operacion"], g["clave"]))


def _propio(a: dict) -> bool:
    return bool(a.get("skill") or a.get("campana_destino"))


def faltantes_todas(ajustes: dict, con_puente: bool = True) -> list:
    """Lo que falta en la ruedita para «Todas»: lo de cada operación encendida y de cada operador propio."""
    faltan = []
    for g in grupos_todas(ajustes):
        if g["clave"] == g["operacion"]:
            faltan += faltantes(ajustes, g["operacion"], con_puente)
        else:
            a = g["ajuste"]
            if not a["skill"]:
                faltan.append(f"Falta en Ajustes la skill de {g['clave']}.")
            if con_puente and not a["campana_destino"]:
                faltan.append(f"Falta en Ajustes la campaña predictivo destino de {g['clave']} (para el puente).")
    return faltan


def rutas_del_puente(ajustes: dict) -> list:
    """Rutas del puente sacadas de la ruedita, en el formato de puente_ivr.leer_rutas: [{clave, campana}]
    con cada operador propio y cada operación encendida que tengan campaña destino. Con
    puente_ivr.destino_de cada cliente va a la de su operador, si no a la de su operación."""
    return [{"clave": g["clave"], "campana": g["ajuste"]["campana_destino"]}
            for g in grupos_todas(ajustes) if g["ajuste"]["campana_destino"]]


def agrupar_con_ajustes(grupos: list, ajustes: dict) -> tuple:
    """Grupos de ivr_validacion.separar_por_operacion (que siempre parte Satélites y Otros por operador)
    → (grupos según la ruedita, grupos sin ajuste). Un operador con ajuste propio queda solo; los demás
    operadores se juntan en su operación; lo de una operación apagada o que no está en la ruedita
    (p. ej. OTROS) queda aparte, sin campaña. Es lo que usará «Activar» para partir la consulta."""
    propios = set(ajustes["operadores"])
    activas = {op for op, a in ajustes["operaciones"].items() if a["activa"]}
    juntos, sin = {}, []
    for g in grupos or []:
        clave = str(g.get("clave") or "").upper()
        if clave in propios and (ajustes["operadores"][clave]["operacion"] in activas
                                 or _propio(ajustes["operadores"][clave])):
            destino, codigo = clave, ajustes["operadores"][clave]["codigo"]
        elif g.get("operacion") in activas:
            destino, codigo = g["operacion"], ajustes["operaciones"][g["operacion"]]["codigo"]
        else:
            sin.append(g)
            continue
        d = juntos.setdefault(destino, {"clave": destino, "operacion": g.get("operacion"), "etiqueta": codigo,
                                        "registros": []})
        d["registros"].extend(g.get("registros") or [])
    orden = {g["clave"]: k for k, g in enumerate(grupos_todas(ajustes))}
    return sorted(juntos.values(), key=lambda g: orden.get(g["clave"], 99)), sin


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
    if operacion == TODAS:
        return _armar_todas(receta, seg, lineas, desde, ajustes)
    general, a = ajustes["general"], ajustes["operaciones"][operacion]
    lineas = _num(lineas, a["lineas"], 1, MAX_LINEAS, "Líneas")
    con_puente = any(p.get("destino") for p in receta["pasos"])
    pasos = []
    for i, p in enumerate(receta["pasos"], 1):
        destino = a["campana_destino"] if p.get("destino") else ""
        pasos.append({
            "nombre": p["nombre"], "canal": p["canal"], "crear": not destino, "campanas": [destino] if destino else [],
            "buscar": "", "codigo": f"{a['codigo']}-{receta['codigo']}-{seg[0]}-{CODIGO_CANAL[p['canal']]}-{i}",
            "hora": _hora_paso(p["hora"], general), "telefono": p.get("telefono", 1), "lineas": p["lineas"] or lineas, "skill": a["skill"],
            "reintentos": a["reintentos"], "remarcado_min": a["remarcado_min"],
            "control_pct": general["control_pct"] if i == 1 else None,
            "que_hacer": p["que_hacer"].format(control=general["control_pct"], puente=general["puente_min"]),
            "ramas": [{"resultados": [r for c in cajas for r in _CAJA[c]], "destino": d} for cajas, d in p["ramas"]],
            **_fuente_paso1(receta, seg, i),
        })
    return {"nombre": f"{NOMBRE_OPERACION[operacion]} · {receta['nombre']} {seg[1].lower()}",
            "operacion": operacion, "objetivo": receta["objetivo"], "desde": desde.isoformat(), "hasta": "",
            "notas": f"Receta {receta['nombre']} · {seg[1]} ({seg[2]}). {receta['descripcion']}",
            "pasos": normalizar_pasos(pasos), "faltan": faltantes(ajustes, operacion, con_puente)}


def _armar_todas(receta: dict, seg: tuple, lineas, desde: date, ajustes: dict) -> dict:
    """Receta para todas las operaciones: UN flujo; cada paso lleva por_operacion (una campaña por grupo
    de grupos_todas, con su código, skill, líneas, reintentos, remarcado y, en el paso del puente, su
    campaña destino). El paso se mide con su código sin operación (p. ej. PERD-REC-MUDO-1, parte del
    nombre de todas sus campañas) más los IDs destino."""
    grupos = grupos_todas(ajustes)
    if not grupos:
        raise ValueError("No hay operaciones encendidas en Ajustes de Flujos.")
    general = ajustes["general"]
    lineas = _num(lineas, None, 1, MAX_LINEAS, "Líneas")
    con_puente = any(p.get("destino") for p in receta["pasos"])
    pasos = []
    for i, p in enumerate(receta["pasos"], 1):
        sufijo = f"{receta['codigo']}-{seg[0]}-{CODIGO_CANAL[p['canal']]}-{i}"
        por_op = []
        for g in grupos:
            a = g["ajuste"]
            destino = a["campana_destino"] if p.get("destino") else ""
            por_op.append({"clave": g["clave"], "operacion": g["operacion"], "codigo": f"{g['codigo']}-{sufijo}",
                           "skill": a["skill"], "campanas": [destino] if destino else [],
                           "lineas": p["lineas"] or lineas or a["lineas"], "reintentos": a["reintentos"],
                           "remarcado_min": a["remarcado_min"]})
        ids = list(dict.fromkeys(c for x in por_op for c in x["campanas"]))[:MAX_CAMPANAS_PASO]
        alguna_crea = any(not x["campanas"] for x in por_op)
        pasos.append({
            "nombre": p["nombre"], "canal": p["canal"], "campanas": ids, "codigo": sufijo,
            "crear": not ids, "buscar": sufijo if ids and alguna_crea else "",
            "hora": _hora_paso(p["hora"], general), "telefono": p.get("telefono", 1), "lineas": p["lineas"] or lineas,
            "control_pct": general["control_pct"] if i == 1 else None,
            "que_hacer": p["que_hacer"].format(control=general["control_pct"], puente=general["puente_min"]),
            "ramas": [{"resultados": [r for c in cajas for r in _CAJA[c]], "destino": d} for cajas, d in p["ramas"]],
            "por_operacion": por_op,
            **_fuente_paso1(receta, seg, i),
        })
    return {"nombre": f"Todas · {receta['nombre']} {seg[1].lower()}", "operacion": TODAS,
            "objetivo": receta["objetivo"], "desde": desde.isoformat(), "hasta": "",
            "notas": (f"Receta {receta['nombre']} · {seg[1]} ({seg[2]}), todas las operaciones: una consulta que "
                      f"Omnic parte por operación (ivr_validacion.separar_por_operacion + Ajustes de Flujos). "
                      f"{receta['descripcion']}"),
            "pasos": normalizar_pasos(pasos), "faltan": faltantes_todas(ajustes, con_puente),
            "rutas_puente": rutas_del_puente(ajustes)}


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
    if TODAS in (nueva, vieja):
        raise ValueError("Un flujo de todas las operaciones ya tiene una campaña por operación: no se copia.")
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
