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
        salida.append({"nombre": nombre, "canal": canal, "campanas": campanas, "buscar": buscar,
                       "crear": crear, "que_hacer": _texto(p.get("que_hacer"), 200), "ramas": p.get("ramas") or []})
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
