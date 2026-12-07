"""
flujos_seguimiento.py — reglas puras de Performance › Flujos (FlujoSeguimiento en database.py).

Un flujo es una lista de pasos en orden (p. ej. RBK · Perdidos: 1) IVR audio al mejor teléfono,
2) puente → predictivo, 3) segunda ola a teléfonos alternos…). Cada paso son campañas del marcador:
IDs de EstaQ (CodCampanna) y/o un texto del nombre (el "buscar" del Tablero, p. ej. "RBK-PERD-IVR").
La página mide cada paso con /api/ivr/dashboard (resultados del marcador) y /api/ivr/resultados
(contactos, acuerdos, recaudo atribuidos a la campaña), las mismas cifras del Tablero y En vivo.

Activar (fase 2, bcrodriguez 04/12/2026): cada rama hacia otro paso es un Puente en vivo (puente_ivr_web)
de las campañas del paso a la campaña del paso destino (puentes_del_flujo). Cada resultado pasa por el
camino más rápido que lo sabe:
  - Contestó (escuchó el audio, contestó y colgó, marcó 1…): en vivo desde EstaQ, cada
    CADA_MINUTOS_PUENTE minutos.
  - No contestó (buzón, no contestó, ocupado…): también desde EstaQ, pero solo cuando la campaña del
    paso TERMINÓ sus vueltas (puente_ivr.RESULTADOS_AL_TERMINAR): mientras siga marcando, EstaQ los
    vuelve a llamar y pasarlos antes los marcaría en dos campañas a la vez.
  - Tipificación del asesor (localizado sin acuerdo, tercero, no contesta…; solo en pasos con asesor):
    EstaQ no la sabe, sale de BigQuery (tipificacion_marcador.sql_clientes, ~1,6 GB por corrida y con
    26–30 min de retraso), por eso va como «consulta generadora» cada CADA_MINUTOS_CONSULTA_FLUJO minutos,
    solo con los clientes que llegaron por los pasos anteriores del flujo.
«Desconectado» nunca pasa (ese número ya no se marca).

Sin Flask ni BigQuery.
"""

import re
from datetime import date, timedelta

import puente_ivr as pi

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

# Activar: los resultados que un Puente en vivo pasa solo y cada cuántos minutos (lo más rápido que deja
# el puente). Los que contestaron pasan en vivo; los no contestados, cuando la campaña del paso termina.
RESULTADOS_VIVO = tuple(pi.RESULTADOS_OPCIONES)
RESULTADOS_AL_TERMINAR = tuple(pi.RESULTADOS_AL_TERMINAR)
RESULTADOS_PUENTE = RESULTADOS_VIVO + RESULTADOS_AL_TERMINAR
CADA_MINUTOS_PUENTE = min(pi.CADA_MINUTOS_OPCIONES)
LARGO_NOMBRE_PUENTE = 120

# Tipificación del asesor (ges_resultadoPrincipal de la gestión que el asesor guardó en esa llamada,
# tipificacion_marcador): solo en pasos donde contesta un asesor. Lista medida el 04/12/2026 con las
# llamadas a asesor de los predictivos RBK del 20/11 al 04/12 (NO CONTESTA 55.112 clientes, sin tipificar
# 33.589, localizado sin acuerdo 3.901, mensaje con tercero 1.991…). EQUIVOCADO y NO PERTENECE no están:
# el número marcado no es del cliente y la consulta lo volvería a mandar.
CANALES_ASESOR = ("Predictivo", "Doble vía", "Triple vía")
SIN_TIPIFICAR = "Sin tipificar"   # = tipificacion_marcador.SIN_TIPIFICAR
TIPIFICACIONES = (
    ("LOCALIZADO SIN ACUERDO", "Localizado sin acuerdo"),
    ("MENSAJE CON TERCERO", "Mensaje con tercero"),
    ("CONTACTO CON TERCERO", "Contacto con tercero"),
    ("NO CONTESTA", "Asesor: no contesta"),
    ("NO CONTACTO", "No contacto"),
    ("BUZON DE VOZ", "Asesor: buzón de voz"),
    ("TITULAR CUELGA LLAMADA", "Titular cuelga"),
    ("NUEVO PRODUCTO", "Nuevo producto"),
    ("ACUERDO VIGENTE", "Acuerdo vigente"),
    (SIN_TIPIFICAR, "Sin tipificar"),
)
# BigQuery cobra cada corrida (~1,6 GB una campaña de hoy) y el marcador llega 26–30 min tarde: más
# seguido no trae a nadie antes y sí cuesta.
CADA_MINUTOS_CONSULTA_FLUJO = 30
SUFIJO_ASESOR = ":asesor"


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
        paso["ramas"] = normalizar_ramas(paso["ramas"], i, len(salida), paso["canal"])
    return salida


def normalizar_ramas(ramas, paso: int, total: int, canal: str = "") -> list:
    """[{resultados: [..], tipificaciones: [..], destino: n.º de un paso POSTERIOR | "parar"}]. Un resultado
    (o una tipificación) va a una sola rama; los que no están en ninguna se quedan en el paso. La
    tipificación del asesor solo en los canales con asesor (CANALES_ASESOR). ValueError con el motivo."""
    if not isinstance(ramas, list):
        raise ValueError(f"Paso {paso}: ramas con formato inválido.")
    if len(ramas) > MAX_RAMAS_PASO:
        raise ValueError(f"Paso {paso}: máximo {MAX_RAMAS_PASO} ramas.")
    validos, tip_validas = {r for r, _ in RESULTADOS}, {t for t, _ in TIPIFICACIONES}
    vistos, tip_vistas, salida = set(), set(), []
    for k, r in enumerate(ramas, 1):
        if not isinstance(r, dict):
            raise ValueError(f"Paso {paso}, rama {k}: formato inválido.")
        resultados = [x for x in dict.fromkeys(_texto(x, 60) for x in (r.get("resultados") or [])) if x]
        tipificaciones = [x for x in dict.fromkeys(_texto(x, 60) for x in (r.get("tipificaciones") or [])) if x]
        if not resultados and not tipificaciones:
            continue   # rama vacía en el formulario: se ignora
        raros = [x for x in resultados if x not in validos]
        if raros:
            raise ValueError(f"Paso {paso}: resultado desconocido «{raros[0]}».")
        raras = [x for x in tipificaciones if x not in tip_validas]
        if raras:
            raise ValueError(f"Paso {paso}: tipificación desconocida «{raras[0]}».")
        if tipificaciones and canal not in CANALES_ASESOR:
            raise ValueError(f"Paso {paso}: la tipificación del asesor solo existe en {', '.join(CANALES_ASESOR)}; "
                             f"este paso es {canal or 'otro canal'}.")
        repetidos = [x for x in resultados if x in vistos] + [x for x in tipificaciones if x in tip_vistas]
        if repetidos:
            raise ValueError(f"Paso {paso}: «{repetidos[0]}» está en dos ramas; cada resultado va a un solo lado.")
        vistos.update(resultados)
        tip_vistas.update(tipificaciones)
        destino = str(r.get("destino") or "").strip().lower()
        if destino != PARAR:
            if not destino.isdigit() or not (paso < int(destino) <= total):
                raise ValueError(f"Paso {paso}: cada rama va a un paso de más adelante (del {paso + 1} al {total}) "
                                 f"o a «dejar de marcar».")
            destino = int(destino)
        salida.append({"resultados": resultados, "tipificaciones": tipificaciones, "destino": destino})
    return salida


def prefijo_puente(flujo_id) -> str:
    """Inicio del nombre de los puentes de un flujo: así se reconocen en Marcador › Puente en vivo."""
    return f"Flujo #{flujo_id} · "


def clave_rama(origen: int, destino: int) -> str:
    """Un puente por par de pasos (las ramas de un paso que van al mismo destino se juntan)."""
    return f"{origen}>{destino}"


def puentes_del_flujo(flujo_id, nombre: str, pasos: list) -> tuple:
    """
    Ramas del flujo → (puentes, avisos).
      puentes = uno por par de pasos y fuente, ordenados por clave:
        en vivo   {clave "1>2", fuente "ivr", nombre, origen_ids, origen_nombre, campana_destino, resultados}
                  con los resultados del marcador que pasa un puente (RESULTADOS_PUENTE: los que contestaron
                  enseguida, los no contestados cuando la campaña termina);
        asesor    {clave "2>3:asesor", fuente "consulta", nombre, origen_ids, origen_nombre, campana_destino,
                  tipificaciones, previos_ids} — app.py arma la consulta (tipificacion_marcador.sql_clientes)
                  con las campañas del paso y, si hay, solo los clientes de previos_ids (las campañas de los
                  pasos que le mandan clientes a este paso);
      avisos  = textos de lo que no se puede pasar solo, con el motivo.
    El destino necesita UNA campaña con ID (el puente agrega los registros a una campaña que ya existe).
    """
    nombres = dict(RESULTADOS) | dict(TIPIFICACIONES)
    ver = lambda lista: ", ".join(f"«{nombres.get(x, x)}»" for x in lista)
    puentes, avisos = {}, []
    # Quién le manda clientes a cada paso (para que la tipificación tome solo a los que vienen del flujo).
    previos = {}
    for i, p in enumerate(pasos or [], 1):
        for r in p.get("ramas") or []:
            if r.get("destino") != PARAR:
                previos.setdefault(int(r["destino"]), set()).add(i)
    for i, p in enumerate(pasos or [], 1):
        for r in p.get("ramas") or []:
            resultados = list(r.get("resultados") or [])
            tipificaciones = list(r.get("tipificaciones") or [])
            if r.get("destino") == PARAR:
                avisos.append(f"Paso {i}: «Dejar de marcar» ({ver(resultados + tipificaciones)}) todavía no lo hace "
                              f"Omnic solo; esos registros siguen en la campaña según sus vueltas.")
                continue
            d = int(r["destino"])
            si = [x for x in resultados if x in RESULTADOS_PUENTE]
            no = [x for x in resultados if x not in RESULTADOS_PUENTE]
            if no:
                avisos.append(f"Paso {i} → paso {d}: {ver(no)} no se pasa(n): ese número ya no contesta "
                              f"(no se vuelve a marcar).")
            if not si and not tipificaciones:
                continue
            destino = pasos[d - 1] if 0 < d <= len(pasos) else {}
            if p.get("crear") or not (p.get("campanas") or p.get("buscar")):
                avisos.append(f"Paso {i} → paso {d}: el paso {i} todavía no tiene campaña (Omnic aún no la crea sola); "
                              f"créala en EstaQ y pon su ID en el paso.")
                continue
            ids_destino = list(destino.get("campanas") or [])
            if len(ids_destino) != 1:
                motivo = (f"tiene {len(ids_destino)} campañas y el puente manda a una sola: deja un solo ID"
                          if ids_destino else
                          "todavía no tiene campaña (Omnic aún no la crea sola): créala en EstaQ y pon su ID"
                          if destino.get("crear") else
                          "se busca por nombre y el puente necesita el ID de la campaña destino")
                avisos.append(f"Paso {i} → paso {d}: el paso {d} {motivo}.")
                continue
            base = {"origen_ids": list(p.get("campanas") or []), "origen_nombre": p.get("buscar") or "",
                    "campana_destino": ids_destino[0]}
            if si:
                clave = clave_rama(i, d)
                if clave not in puentes:
                    titulo = f"{prefijo_puente(flujo_id)}{nombre} · paso {i} → {d}"
                    puentes[clave] = {"clave": clave, "fuente": pi.FUENTE_IVR,
                                      "nombre": titulo[:LARGO_NOMBRE_PUENTE], **base, "resultados": []}
                puentes[clave]["resultados"] += [x for x in si if x not in puentes[clave]["resultados"]]
            if tipificaciones:
                clave = clave_rama(i, d) + SUFIJO_ASESOR
                if clave not in puentes:
                    de = sorted(previos.get(i, ()))
                    sin_id = [j for j in de if not pasos[j - 1].get("campanas")]
                    if sin_id:
                        avisos.append(f"Paso {i} → paso {d}: la tipificación toma a todos los clientes de la campaña "
                                      f"del paso {i} (el paso {sin_id[0]} no tiene ID de campaña para saber cuáles "
                                      f"llegaron por el flujo).")
                    ids_previos = [] if sin_id else sorted({c for j in de for c in pasos[j - 1].get("campanas") or []})
                    titulo = f"{prefijo_puente(flujo_id)}{nombre} · paso {i} → {d} · asesor"
                    puentes[clave] = {"clave": clave, "fuente": pi.FUENTE_CONSULTA,
                                      "nombre": titulo[:LARGO_NOMBRE_PUENTE], **base,
                                      "tipificaciones": [], "previos_ids": ids_previos}
                puentes[clave]["tipificaciones"] += [x for x in tipificaciones
                                                     if x not in puentes[clave]["tipificaciones"]]
    return [puentes[k] for k in sorted(puentes)], avisos


def datos_puente(d: dict, consulta_sql: str = "") -> dict:
    """Puente del flujo → los campos del formulario de Marcador › Puente en vivo (para validar_puente).
    Los de tipificación (fuente consulta) llevan la consulta que arma app.py."""
    consulta = d.get("fuente") == pi.FUENTE_CONSULTA
    return {"nombre": d["nombre"], "fuente": pi.FUENTE_CONSULTA if consulta else pi.FUENTE_IVR,
            "consulta_sql": consulta_sql if consulta else "", "rutas": [],
            "origen_ids": "" if consulta else ", ".join(d["origen_ids"]),
            "origen_nombre": "" if consulta else d["origen_nombre"],
            "campana_destino": d["campana_destino"], "resultados": [] if consulta else list(d["resultados"]),
            "cada_minutos": CADA_MINUTOS_CONSULTA_FLUJO if consulta else CADA_MINUTOS_PUENTE,
            "hora_inicio": "", "hora_fin": "", "max_por_vuelta": pi.MAX_POR_VUELTA_DEFECTO}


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
