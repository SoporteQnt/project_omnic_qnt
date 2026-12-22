"""
agente_marcador.py — Agentes del marcador (jcdelgadillo 03/11/2026): automatizan los apoyos
predictivos de Analítica en EstaQ para asegurar el mayor volumen de contacto.

Dos agentes que se hablan por la tabla agente_eventos de app.db:
  - Vigía (cada hora, minuto `minuto_vigia`, de `horas_vigia`): mira SOLO las campañas que el
    propio agente cargó hoy (perímetro) con el informe del marcador (informe_marcador: Mover ya /
    Revisar / Reforzar, contacto vs su tipo) y el listado de EstaQ (líneas, avance) y deja alertas.
    Las alertas no salen por correo: los correos del marcador siguen como están.
  - Estratega (a las `hora_plan`, por defecto 06:45, antes de que Comercial empiece a marcar ~07:00–08:00, y después de cada revisión del Vigía):
      · a las 7:00 se asegura de que cada operación configurada tenga su predictivo AM de hoy
        (aprueba la propuesta del Ciclo si nadie lo hizo ayer) y lo carga en EstaQ con la skill,
        el horario y las líneas de su operación, quitando antes los clientes que Comercial ya
        cargó hoy en sus campañas;
      · con las alertas sube o baja líneas (solo de sus campañas, entre lineas_min y lineas_max)
        y monta una base de relleno cuando una campaña se agota o no contacta;
      · cada base que carga o ajusta va en un correo al equipo con un Excel por operación, para
        que descarten esos clientes.
  - Comité (a las `hora_comite`, solo para jcdelgadillo): qué se cargó ayer y qué funcionó por
    contacto, qué se carga hoy y cuánto contacto se espera.

Configuración en config.json, sección "agente_marcador" (pantalla Performance › Agente del
marcador; ver leer_config). Con activo = false no corre nada solo. Con modo = "simular" (por
defecto) arma todo, deja las decisiones y los correos pero no toca EstaQ. La copia de prueba
(WOLKVOX_COPIA_PRUEBA=1) siempre simula.

Sin Flask ni red: todo llega como parámetro, para probarlo con datos falsos.
"""

import io
import re
import smtplib
from datetime import date, datetime, time, timedelta
from email.message import EmailMessage
from html import escape

# ─── Configuración ────────────────────────────────────────────────────────────

MODOS = ("simular", "cargar")
USUARIO_AGENTE = "Agente Omnic"     # así queda en el historial de cargues y en Omnic_Ciclo_Cargas

OPERACION_DEFECTO = {"activa": False, "skill": "", "hora_inicio": "07:30", "hora_fin": "19:00",
                     "lineas_inicio": 2, "lineas_min": 2, "lineas_max": 2}
LINEAS_TOPE = 50                     # ninguna operación pasa de aquí aunque la configuren más alto
# Las líneas son fijas: 2 en toda campaña (jcdelgadillo 04/11/2026: «las líneas son una constante, 2
# siempre»). La tabla ya no las pide y lo guardado antes se ignora; el Vigía no las mueve (mínimo = máximo).
LINEAS_FIJAS = 2


def _hora(texto, defecto: str) -> str:
    texto = str(texto or "").strip()
    return texto if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", texto) else defecto


def _entero(valor, defecto: int, minimo: int = 0, maximo: int = LINEAS_TOPE) -> int:
    try:
        return max(minimo, min(maximo, int(valor)))
    except (TypeError, ValueError):
        return defecto


def leer_operacion(d: dict) -> dict:
    """Una operación de la tabla (skill, horario y líneas), con los valores por defecto y
    los límites ya aplicados: lineas_min ≤ lineas_inicio ≤ lineas_max."""
    d = {**OPERACION_DEFECTO, **(d or {})}
    lmin = lmax = LINEAS_FIJAS
    inicio = _hora(d["hora_inicio"], OPERACION_DEFECTO["hora_inicio"])
    fin = _hora(d["hora_fin"], OPERACION_DEFECTO["hora_fin"])
    if fin <= inicio:
        fin = OPERACION_DEFECTO["hora_fin"]
    return {"activa": bool(d["activa"]), "skill": str(d["skill"] or "").strip(), "hora_inicio": inicio,
            "hora_fin": fin, "lineas_min": lmin, "lineas_max": lmax,
            "lineas_inicio": LINEAS_FIJAS}


def leer_config(config: dict) -> dict:
    """Sección agente_marcador de config.json con sus valores por defecto.
    operaciones = {archivo del Ciclo (DIGITAL, RBK, …, QNT_COBRO, AVALOGIC…): leer_operacion}."""
    a = dict((config or {}).get("agente_marcador") or {})
    gmail = (config or {}).get("gmail") or {}
    modo = a.get("modo") if a.get("modo") in MODOS else "simular"
    correos = lambda v: [str(c).strip().lower() for c in (v or []) if "@" in str(c)]
    return {
        "activo": bool(a.get("activo")),
        "modo": modo,
        "hora_plan": _hora(a.get("hora_plan"), "06:45"),
        # La tarde del Ciclo (proponer_tarde) se arma desde las 11:30 con lo que pasó en la mañana;
        # "" = el agente no carga la tarde.
        "hora_tarde": _hora(a.get("hora_tarde"), "12:30") if a.get("hora_tarde", "12:30") else "",
        "hora_comite": _hora(a.get("hora_comite"), "07:45"),
        "horas_vigia": [h for h in (a.get("horas_vigia") or list(range(8, 19))) if isinstance(h, int) and 0 <= h <= 23],
        "minuto_vigia": _entero(a.get("minuto_vigia"), 10, 0, 59),
        "max_ajustes_hora": _entero(a.get("max_ajustes_hora"), 6, 0, 100),
        "max_rellenos_dia": _entero(a.get("max_rellenos_dia"), 1, 0, 5),
        # Meta de contacto del mes de la empresa (el contacto de Performance › Diario), para ver cuánto falta
        # y cuánto de eso cubre el agente (jcdelgadillo 03/11/2026: «la meta de contacto está sobre los 18000»).
        "meta_contacto": _entero(a.get("meta_contacto"), 18000, 0, 1_000_000),
        # Modelo de probabilidad de contacto (modelo_contacto.py): ordena cada base antes de cargarla
        # y da los contactos esperados del comité. Apagado hasta que gane en la prueba y se encienda.
        "modelo_contacto": bool(a.get("modelo_contacto")),
        "correo_equipo": correos(a.get("correo_equipo")),
        "correo_comite": correos(a.get("correo_comite")) or correos([gmail.get("usuario")]),
        "operaciones": {str(k).upper(): leer_operacion(v) for k, v in (a.get("operaciones") or {}).items()},
    }


def es_principal(t: dict) -> bool:
    """Predictivo principal del Ciclo (tipo pred… o tarde…; en las tareas guardadas, la última parte
    de propuesta_id)."""
    tipo = str(t.get("tipo") or str(t.get("propuesta_id") or "").split("|")[-1])
    return tipo.startswith(("pred", "tarde"))


def una_por_operacion(tareas: list) -> list:
    """El predictivo de cada operación y franja (jcdelgadillo 04/11/2026: «todos los días 2 tareas por
    operación, una AM y otra PM, máximo 6.000 clientes»). Desde 05/11/2026 el predictivo principal del
    Ciclo puede ir en varias tareas (una por etapa principal, ciclo._tareas_pred) que juntas no pasan
    del tope de la franja: se toman todas. Si la operación no tiene principal, la primera en su orden;
    así siempre se carga algo. Conserva el orden del Ciclo."""
    out, con_principal = [], {t["archivo"] for t in tareas if es_principal(t)}
    vistas = set()
    for t in tareas:
        if t["archivo"] in con_principal:
            if es_principal(t):
                out.append(t)
        elif t["archivo"] not in vistas:
            vistas.add(t["archivo"])
            out.append(t)
    return out


def operaciones_listas(cfg: dict) -> dict:
    """Operaciones que el agente puede cargar: activas y con skill."""
    return {k: o for k, o in cfg["operaciones"].items() if o["activa"] and o["skill"]}


def simula(cfg: dict, copia_prueba: bool) -> bool:
    return copia_prueba or cfg["modo"] != "cargar"


# ─── Clientes que ya cargó Comercial ──────────────────────────────────────────

def _tel10(valor) -> str:
    d = re.sub(r"\D", "", str(valor or ""))
    return d[-10:] if len(d) >= 10 else ""


def campanas_de_comercial(listado: list, es_de_analitica, dia: date) -> list:
    """Campañas del listado de EstaQ que NO son de Analítica y marcan el día dado.
    es_de_analitica(campana) → bool (aviso_campanas.motivo_analitica con el creador)."""
    d = dia.isoformat()
    fuera = []
    for c in listado or []:
        inicio, fin = str(c.get("inicio") or "")[:10], str(c.get("fin") or c.get("inicio") or "")[:10]
        if inicio and not (inicio <= d <= (fin or inicio)):
            continue
        if not es_de_analitica(c):
            fuera.append(c)
    return fuera


def clientes_de_registros(registros: list) -> dict:
    """{"contactos", "telefonos"} de los registros de una campaña (EstaqClient.registros_campana:
    Info 1 = Contacto__c cuando la cargó Omnic; Comercial puede usar otro dato, por eso también
    el teléfono)."""
    contactos, telefonos = set(), set()
    for r in registros or []:
        c = str(r.get("Info 1") or "").strip()
        if c:
            contactos.add(c)
        t = _tel10(r.get("Teléfono") or r.get("Telefono"))
        if t:
            telefonos.add(t)
    return {"contactos": contactos, "telefonos": telefonos}


def quitar_de_comercial(filas: list, comercial: dict, col_contacto="Contacto__c", col_telefono="Telefono") -> tuple:
    """(filas que quedan, cuántas se quitaron): fuera todo cliente o teléfono que Comercial ya
    tiene hoy en una campaña suya."""
    contactos = comercial.get("contactos") or set()
    telefonos = comercial.get("telefonos") or set()
    quedan = [f for f in filas
              if str(f.get(col_contacto) or "").strip() not in contactos and _tel10(f.get(col_telefono)) not in telefonos]
    return quedan, len(filas) - len(quedan)


# ─── Campaña predictiva ───────────────────────────────────────────────────────

def campos_predictivo(nombre: str, dia: date, op: dict) -> dict:
    """Campos de Campanna_Nueva.php para el predictivo de una operación (skill = ColaDestino,
    Factor = líneas con las que arranca). estaq_service.preparar_campos_tipo pone los fijos;
    el horario de la operación se vuelve a poner después (ver horario_operacion). Vueltas, remarcado
    y estados a remarcar, los de todo predictivo (revision_predictivos: 4, cada 5 min, 1-3-4-5)."""
    from revision_predictivos import campos_estaq
    return {"Nombre": nombre, "DiaInicio": dia.isoformat(), "DiaFinal": dia.isoformat(),
            "HoraInicio": op["hora_inicio"], "ColaDestino": op["skill"], "Factor": str(op["lineas_inicio"]),
            **campos_estaq()}


def horario_operacion(campos: dict, op: dict) -> dict:
    """El horario depende de cada operación (jcdelgadillo 03/11/2026): CAMPOS_FIJOS_IVR deja
    HoraFinal en 19:00; aquí se usa la de la operación."""
    return {**campos, "HoraInicio": op["hora_inicio"], "HoraFinal": op["hora_fin"]}


# ─── Vigía: alertas de las campañas del agente ───────────────────────────────

SEVERIDAD = {"alta": 0, "media": 1, "oportunidad": 2, "info": 3}
MIN_SIN_LLAMADAS = 30       # minutos después de la hora de inicio sin llamadas → alerta
AVANCE_AGOTA = 85           # % de la base ya marcada…
HORAS_PARA_AGOTAR = 1.5     # …con más de estas horas por delante → se agota


def _min(hhmm: str) -> int:
    h, m = (hhmm or "00:00").split(":")[:2]
    return int(h) * 60 + int(m)


def alertas_campana(camp: dict, fila: dict, detalle: dict, previas: list, ahora: datetime, op: dict) -> list:
    """Alertas de UNA campaña del agente en esta revisión.
    camp: {campana_id, nombre, archivo, …} (agente_campanas); fila: la del informe del marcador
    (informe_marcador.armar_informe) o None si BigQuery aún no la trae; detalle: la del listado de
    EstaQ (líneas, estado, progreso) o None; previas: tipos de alerta de esta campaña en la revisión
    anterior; op: la operación (leer_operacion).
    Cada alerta: {tipo, severidad, texto}."""
    out = []
    minuto = ahora.hour * 60 + ahora.minute
    if minuto >= _min(op["hora_fin"]):
        return out
    fila = fila or {}
    accion = fila.get("accion") or ""
    activa = bool(fila.get("activa"))
    if not activa and minuto >= _min(op["hora_inicio"]) + MIN_SIN_LLAMADAS:
        estado = (detalle or {}).get("estado") or "sin dato de EstaQ"
        out.append({"tipo": "sin_llamadas", "severidad": "alta",
                    "texto": f"Sin llamadas en los últimos 30 min (EstaQ: {estado}). Revisar agentes en la skill "
                             f"{op['skill']} o el estado de la campaña."})
    if activa and accion == "Mover ya":
        out.append({"tipo": "mover_ya", "severidad": "alta",
                    "texto": f"Contacta menos de la mitad que su tipo ({fila.get('contactabilidad')} vs "
                             f"{fila.get('referencia')}). {fila.get('que_hacer') or ''}".strip()})
    elif activa and accion == "Revisar":
        seguida = "revisar" in (previas or [])
        out.append({"tipo": "revisar", "severidad": "alta" if seguida else "media",
                    "texto": ("Segunda hora seguida " if seguida else "") + "contactando por debajo de su tipo. "
                             + (fila.get("que_hacer") or "")})
    elif activa and accion == "Reforzar":
        out.append({"tipo": "reforzar", "severidad": "oportunidad",
                    "texto": f"Contacta 15 % o más por encima de su tipo: hay espacio para más líneas. "
                             f"{fila.get('que_hacer') or ''}".strip()})
    avance = fila.get("avance")
    progreso = (detalle or {}).get("progreso")   # [hechos, total] del listado de EstaQ, al minuto
    if progreso and progreso[1]:
        avance = 100 * (progreso[0] or 0) / progreso[1]
    horas_quedan = (_min(op["hora_fin"]) - minuto) / 60
    if avance is not None and float(avance) >= AVANCE_AGOTA and horas_quedan > HORAS_PARA_AGOTAR:
        out.append({"tipo": "se_agota", "severidad": "alta",
                    "texto": f"Lleva {round(float(avance))} % de la base marcada y quedan {horas_quedan:.1f} h: "
                             f"se queda sin registros antes de las {op['hora_fin']}."})
    return out


# ─── Estratega: qué hacer con las alertas ────────────────────────────────────

ENFRIAMIENTO_LINEAS = timedelta(minutes=50)   # una campaña cambia de líneas a lo sumo una vez por hora


def decidir(alertas: list, campanas: dict, ahora: datetime, cfg: dict, ultimos_cambios: dict,
            rellenos_hoy: dict) -> list:
    """Decisiones del Estratega para las alertas nuevas.
    alertas: [{id, campana_id, tipo, severidad}]; campanas: {campana_id: {archivo, lineas}} (líneas
    actuales según EstaQ); ultimos_cambios: {campana_id: datetime del último cambio de líneas};
    rellenos_hoy: {archivo: rellenos ya montados hoy}.
    Devuelve [{alerta_id, campana_id, archivo, accion: subir|bajar|relleno|ninguna, veces, motivo}],
    con a lo sumo cfg.max_ajustes_hora acciones (las alertas más graves primero)."""
    salida, hechas, rellenos = [], 0, dict(rellenos_hoy)
    por_campana = {}
    for a in sorted(alertas, key=lambda a: SEVERIDAD.get(a["severidad"], 9)):
        por_campana.setdefault(a["campana_id"], []).append(a)

    def nada(a, motivo):
        salida.append({"alerta_id": a["id"], "campana_id": a["campana_id"],
                       "archivo": (campanas.get(a["campana_id"]) or {}).get("archivo", ""),
                       "accion": "ninguna", "veces": 0, "motivo": motivo})

    for cid, lista in por_campana.items():
        c = campanas.get(cid)
        if not c:
            for a in lista:
                nada(a, "La campaña no es del agente: no se toca.")
            continue
        op = cfg["operaciones"].get(c["archivo"])
        if not op:
            for a in lista:
                nada(a, f"{c['archivo']} ya no está en la tabla de operaciones.")
            continue
        lineas = c.get("lineas")
        tipos = {a["tipo"] for a in lista}
        enfriando = cid in ultimos_cambios and ahora - ultimos_cambios[cid] < ENFRIAMIENTO_LINEAS
        hecho_lineas = False
        for a in lista:
            if hechas >= cfg["max_ajustes_hora"]:
                nada(a, f"Ya van {hechas} ajustes en esta hora (máximo {cfg['max_ajustes_hora']}).")
                continue
            t = a["tipo"]
            if t in ("mover_ya", "revisar", "reforzar"):
                if hecho_lineas:
                    nada(a, "Ya se movieron las líneas de esta campaña en esta revisión.")
                    continue
                if t == "revisar" and a["severidad"] != "alta":
                    nada(a, "Primera hora por debajo: se espera la siguiente revisión antes de bajar líneas.")
                    continue
                if enfriando:
                    nada(a, "Sus líneas cambiaron hace menos de una hora: se espera a ver el efecto.")
                    continue
                if lineas is None:
                    nada(a, "No se pudo leer en EstaQ cuántas líneas tiene: no se mueven a ciegas.")
                    continue
                if t == "reforzar":
                    if "se_agota" in tipos:
                        nada(a, "Contacta bien pero se está agotando: primero el relleno, sin subir líneas.")
                        continue
                    if lineas >= op["lineas_max"]:
                        nada(a, f"Ya tiene el máximo de su operación ({op['lineas_max']} líneas).")
                        continue
                    salida.append({"alerta_id": a["id"], "campana_id": cid, "archivo": c["archivo"], "accion": "subir",
                                   "veces": 1, "motivo": f"Contacta por encima de su tipo: {lineas} → {lineas + 1} líneas."})
                else:
                    destino = op["lineas_min"] if t == "mover_ya" else max(op["lineas_min"], lineas - 1)
                    if lineas <= destino:
                        nada(a, f"Ya está en el mínimo de su operación ({op['lineas_min']} líneas).")
                        continue
                    salida.append({"alerta_id": a["id"], "campana_id": cid, "archivo": c["archivo"], "accion": "bajar",
                                   "veces": lineas - destino,
                                   "motivo": f"{'Contacta menos de la mitad que su tipo' if t == 'mover_ya' else 'Dos horas por debajo de su tipo'}: "
                                             f"{lineas} → {destino} líneas."})
                hecho_lineas = True
                hechas += 1
            elif t == "se_agota":
                if rellenos.get(c["archivo"], 0) >= cfg["max_rellenos_dia"]:
                    nada(a, f"{c['archivo']} ya tuvo {rellenos[c['archivo']]} relleno(s) hoy (máximo {cfg['max_rellenos_dia']}).")
                    continue
                rellenos[c["archivo"]] = rellenos.get(c["archivo"], 0) + 1
                salida.append({"alerta_id": a["id"], "campana_id": cid, "archivo": c["archivo"], "accion": "relleno",
                               "veces": 1, "motivo": "La campaña se queda sin registros: se monta la siguiente base de la operación."})
                hechas += 1
            else:
                nada(a, "Alerta para revisar a mano: el agente no la resuelve solo.")
    return salida


MIN_RELLENO = 1500    # con menos clientes libres no se monta relleno (= ciclo.PRED_MIN: bases de 1.500 a 3.000)


def etapa_relleno(filas_conteo: list, archivo: str, minimo: int = MIN_RELLENO, orden=("venta", "sin_contacto", "recuperacion",
                                                                          "perdidos", "localizacion")) -> tuple:
    """(etapa, clientes libres) de la primera etapa del orden del predictivo que todavía tiene al
    menos `minimo` clientes libres hoy en esa operación (ciclo.conteos: archivo, etapa, libre_hoy).
    (None, 0) si ninguna alcanza."""
    libres = {}
    for f in filas_conteo or []:
        if f.get("archivo") == archivo:
            libres[f.get("etapa")] = libres.get(f.get("etapa"), 0) + int(f.get("libre_hoy") or 0)
    for e in orden:
        if libres.get(e, 0) >= minimo:
            return e, libres[e]
    return None, 0


# ─── Comité: qué funcionó ayer y qué se espera hoy ────────────────────────────

VEREDICTO_BUENO, VEREDICTO_MALO = 1.15, 0.85   # contacto vs su referencia (las mismas del informe)


def contactados_tarea(ev: dict) -> int:
    """Contacto que trajo la tarea: la cifra QNT de su campaña (primer contacto + recontactos),
    si no lo que hizo la campaña, si no los clientes de la tarea contactados."""
    ev = ev or {}
    if "q_contactos" in ev:
        return int((ev.get("q_contactos") or 0) + (ev.get("q_recontactos") or 0))
    if ev.get("c_contactados") is not None:
        return int(ev.get("c_contactados") or 0)
    return int(ev.get("contactados_tarea") or 0)


def marcados_tarea(ev: dict) -> int:
    ev = ev or {}
    return int(ev.get("c_marcados") or ev.get("marcados") or 0)


def tasas_historicas(tareas: list, evaluacion: dict, hasta: date) -> dict:
    """{archivo: {"por_marcado", "por_registro", "tareas"}, "_todas": …} de los predictivos con
    envío ANTES de `hasta` y algo marcado (evaluación del Ciclo, últimos 14 días)."""
    suma = {}
    for t in tareas:
        if t.get("canal") != "Predictivo" or t.get("estado") != "aprobada" or t["fecha_envio"] >= hasta.isoformat():
            continue
        ev = evaluacion.get(t["id"]) or {}
        m = marcados_tarea(ev)
        if not m:
            continue
        for k in (t["archivo"], "_todas"):
            s = suma.setdefault(k, {"contactos": 0, "marcados": 0, "registros": 0, "tareas": 0})
            s["contactos"] += contactados_tarea(ev)
            s["marcados"] += m
            s["registros"] += int(t.get("registros") or 0)
            s["tareas"] += 1
    return {k: {"por_marcado": s["contactos"] / s["marcados"] if s["marcados"] else 0.0,
                "por_registro": s["contactos"] / s["registros"] if s["registros"] else 0.0,
                "marcado_por_registro": min(1.0, s["marcados"] / s["registros"]) if s["registros"] else 0.0,
                "tareas": s["tareas"]} for k, s in suma.items()}


def _tasa(tasas: dict, archivo: str, clave: str, min_tareas: int = 3) -> tuple:
    """(tasa, de dónde sale): la de la operación si tiene al menos min_tareas, si no la de todas."""
    t = tasas.get(archivo)
    if t and t["tareas"] >= min_tareas and t[clave]:
        return t[clave], archivo
    return (tasas.get("_todas") or {}).get(clave, 0.0), "todas las operaciones"


def veredicto(tasa: float, referencia: float) -> str:
    if not referencia:
        return "Sin referencia"
    r = tasa / referencia
    return "Funcionó" if r >= VEREDICTO_BUENO else ("No funcionó" if r <= VEREDICTO_MALO else "Normal")


def datos_comite(hoy: date, ayer: date, tareas: list, evaluacion: dict, meta_venta: float,
                 bancos: list, campanas_agente: dict, cargadas: set = frozenset(), suma_prob: dict = None) -> dict:
    """Las tres respuestas del comité de las 8:30 (jcdelgadillo 03/11/2026):
      1. qué se cargó ayer y qué funcionó, por contacto (contacto ÷ marcados vs la referencia de
         la operación en los 14 días anteriores);
      2. qué se carga hoy;
      3. cuánto se espera obtener (registros × contacto por registro de la operación; acuerdos =
         contactos × meta de Venta / 100).
    tareas: ciclo_bq.tareas desde hace 15 días; evaluacion: _ciclo_medir; bancos:
    las filas de ciclo_bq.tablero_estrategias en una sola lista; campanas_agente: {tarea_id:
    [campana_id]} de lo que cargó el agente; cargadas: tareas con campaña en EstaQ (Omnic_Ciclo_Cargas);
    suma_prob: {tarea_id: suma de la probabilidad de contacto de sus clientes si se marcan} del modelo
    (modelo_contacto); con ella el esperado = suma × la parte de la base que la operación suele
    alcanzar a marcar, en vez de registros × contacto por registro."""
    pred = [t for t in tareas if t.get("canal") == "Predictivo" and t.get("estado") == "aprobada"]
    ref = tasas_historicas(tareas, evaluacion, ayer)
    filas_ayer = []
    for t in sorted((t for t in pred if t["fecha_envio"] == ayer.isoformat()), key=lambda t: (t["archivo"], t["franja"])):
        ev = evaluacion.get(t["id"]) or {}
        m, c = marcados_tarea(ev), contactados_tarea(ev)
        tasa = c / m if m else 0.0
        r, fuente = _tasa(ref, t["archivo"], "por_marcado")
        filas_ayer.append({"archivo": t["archivo"], "franja": t["franja"], "tarea": t["nombre"],
                           "estrategia": t.get("estrategia") or "", "registros": int(t.get("registros") or 0),
                           "marcados": m, "contactos": c, "acuerdos": int(ev.get("q_acuerdos") or ev.get("acuerdos_tarea") or 0),
                           "tasa": tasa, "referencia": r, "fuente": fuente,
                           "veredicto": veredicto(tasa, r) if m else "Sin marcar",
                           "agente": t["id"] in campanas_agente})
    ref_hoy = tasas_historicas(tareas, evaluacion, hoy)
    filas_hoy = []
    for t in sorted((t for t in pred if t["fecha_envio"] == hoy.isoformat()), key=lambda t: (t["archivo"], t["franja"])):
        tasa, fuente = _tasa(ref_hoy, t["archivo"], "por_registro")
        reg = int(t.get("registros") or 0)
        contactos = round(reg * tasa)
        if suma_prob and t["id"] in suma_prob and reg:
            marcado, _ = _tasa(ref_hoy, t["archivo"], "marcado_por_registro")
            contactos = round(suma_prob[t["id"]] * (marcado or 1.0))
            tasa, fuente = contactos / reg, "modelo de contacto"
        filas_hoy.append({"archivo": t["archivo"], "franja": t["franja"], "tarea": t["nombre"],
                          "estrategia": t.get("estrategia") or "", "registros": reg, "tasa": tasa, "fuente": fuente,
                          "esperado_contactos": contactos, "esperado_acuerdos": round(contactos * meta_venta / 100, 1),
                          "cargada": t["id"] in campanas_agente or t["id"] in cargadas,
                          "agente": t["id"] in campanas_agente})
    replicar = [b for b in bancos or [] if b.get("veredicto") == "gana"]
    descartar = [b for b in bancos or [] if b.get("veredicto") in ("pierde", "igual")]
    return {
        "hoy": hoy.isoformat(), "ayer": ayer.isoformat(), "ayer_filas": filas_ayer, "hoy_filas": filas_hoy,
        "ayer_total": {"registros": sum(f["registros"] for f in filas_ayer), "marcados": sum(f["marcados"] for f in filas_ayer),
                       "contactos": sum(f["contactos"] for f in filas_ayer), "acuerdos": sum(f["acuerdos"] for f in filas_ayer),
                       "funciono": sum(1 for f in filas_ayer if f["veredicto"] == "Funcionó"),
                       "no_funciono": sum(1 for f in filas_ayer if f["veredicto"] == "No funcionó")},
        "hoy_total": {"registros": sum(f["registros"] for f in filas_hoy),
                      "esperado_contactos": sum(f["esperado_contactos"] for f in filas_hoy),
                      "esperado_acuerdos": round(sum(f["esperado_acuerdos"] for f in filas_hoy), 1)},
        "replicar": replicar, "descartar": descartar, "meta_venta": meta_venta,
    }


# ─── HTML de los correos ──────────────────────────────────────────────────────

MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
CSS = """
.w{font-family:'Segoe UI',Roboto,Arial,sans-serif;color:#101828}
.t{border-collapse:collapse;width:100%;margin:6px 0 16px}
.t th{padding:6px 8px;font-size:11px;color:#667085;text-align:left;text-transform:uppercase;background:#f9fafb;border-bottom:1px solid #eaecf0}
.t td{padding:7px 8px;border-bottom:1px solid #eaecf0;font-size:13px;vertical-align:top}
.n{text-align:right;white-space:nowrap}
.s{color:#667085;font-size:12px}
.p{display:inline-block;padding:2px 8px;border-radius:10px;font-size:11px;font-weight:700;white-space:nowrap}
.ok{background:#d1fadf;color:#067647}.no{background:#fee4e2;color:#b42318}.nm{background:#eaecf0;color:#344054}
h2{font-size:16px;margin:18px 0 4px}
"""


def _fecha(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day} {MESES[d.month - 1]}"


def _n(v) -> str:
    return f"{int(round(v or 0)):,}".replace(",", ".")


def _pc(v) -> str:
    return f"{(v or 0) * 100:.1f} %".replace(".", ",")


def _pill(veredicto: str) -> str:
    clase = {"Funcionó": "ok", "No funcionó": "no"}.get(veredicto, "nm")
    return f'<span class="p {clase}">{escape(veredicto)}</span>'


def html_comite(d: dict) -> str:
    """Correo del comité (solo para jcdelgadillo): tres bloques que responden la reunión."""
    A, H = d["ayer_total"], d["hoy_total"]
    h = [f"<html><head><style>{CSS}</style></head><body class='w'>",
         f"<p class='s'>Comité 8:30 · {_fecha(d['hoy'])} · predictivos de Analítica</p>",
         f"<h2>1. Qué cargué ayer ({_fecha(d['ayer'])}) y qué funcionó</h2>",
         f"<p class='s'>{_n(A['registros'])} registros, {_n(A['marcados'])} marcados, {_n(A['contactos'])} contactos, "
         f"{_n(A['acuerdos'])} acuerdos. Funcionó {A['funciono']} · no funcionó {A['no_funciono']}. "
         "Funcionó = contacto ÷ marcados al menos 15 % por encima de lo que esa operación dio en los 14 días anteriores.</p>"]
    if d["ayer_filas"]:
        h.append("<table class='t'><tr><th>Operación</th><th>Franja</th><th>Estrategia</th><th class='n'>Registros</th>"
                 "<th class='n'>Marcados</th><th class='n'>Contactos</th><th class='n'>Contacto</th><th class='n'>Referencia</th>"
                 "<th>Resultado</th></tr>")
        for f in d["ayer_filas"]:
            h.append(f"<tr><td>{escape(f['archivo'])}{' ·&nbsp;agente' if f['agente'] else ''}</td><td>{f['franja']}</td>"
                     f"<td class='s'>{escape(f['estrategia'])}</td><td class='n'>{_n(f['registros'])}</td>"
                     f"<td class='n'>{_n(f['marcados'])}</td><td class='n'>{_n(f['contactos'])}</td>"
                     f"<td class='n'>{_pc(f['tasa'])}</td><td class='n'>{_pc(f['referencia'])}</td><td>{_pill(f['veredicto'])}</td></tr>")
        h.append("</table>")
    else:
        h.append("<p class='s'>Ayer no hubo predictivos de Analítica en el Ciclo.</p>")
    if d["replicar"] or d["descartar"]:
        h.append("<p><b>Replicar</b> (ganaron a la principal en el banco): "
                 + (", ".join(escape(f"{b['etapa']} · {b['estrategia']}") for b in d["replicar"]) or "ninguna")
                 + "<br><b>Dejar de probar</b> (perdieron o empataron): "
                 + (", ".join(escape(f"{b['etapa']} · {b['estrategia']}") for b in d["descartar"]) or "ninguna") + "</p>")
    h.append(f"<h2>2. Qué cargo hoy y 3. cuánto espero obtener</h2>"
             f"<p class='s'>{_n(H['registros'])} registros → se esperan <b>{_n(H['esperado_contactos'])} contactos</b> y "
             f"{str(H['esperado_acuerdos']).replace('.', ',')} acuerdos (meta de Venta {d['meta_venta']:g} por cada 100 contactados). "
             "Esperado = registros × contacto por registro de la operación en los 14 días anteriores.</p>")
    if d["hoy_filas"]:
        h.append("<table class='t'><tr><th>Operación</th><th>Franja</th><th>Estrategia</th><th class='n'>Registros</th>"
                 "<th class='n'>Contacto/registro</th><th class='n'>Contactos esperados</th><th class='n'>Acuerdos esperados</th>"
                 "<th>Estado</th></tr>")
        for f in d["hoy_filas"]:
            h.append(f"<tr><td>{escape(f['archivo'])}</td><td>{f['franja']}</td><td class='s'>{escape(f['estrategia'])}</td>"
                     f"<td class='n'>{_n(f['registros'])}</td><td class='n'>{_pc(f['tasa'])}<br><span class='s'>{escape(f['fuente'])}</span></td>"
                     f"<td class='n'>{_n(f['esperado_contactos'])}</td><td class='n'>{str(f['esperado_acuerdos']).replace('.', ',')}</td>"
                     f"<td>{'Cargada por el agente' if f['agente'] else 'Cargada' if f['cargada'] else 'Por cargar'}</td></tr>")
        h.append("</table>")
    else:
        h.append("<p class='s'>Todavía no hay predictivos aprobados para hoy.</p>")
    h.append("</body></html>")
    return "".join(h)


def html_equipo(bases: list, momento: str) -> str:
    """Correo al equipo: «Equipo, se ajustaron las siguientes bases» con una fila por base cargada
    (bases = [{archivo, campana_id, nombre, registros, quitados_comercial, estrategia, motivo}])."""
    h = [f"<html><head><style>{CSS}</style></head><body class='w'>",
         "<p>Equipo, se ajustaron las siguientes bases en el marcador. Van adjuntos los clientes de cada operación "
         "para que los descarten de sus cargas de hoy.</p>",
         "<table class='t'><tr><th>Operación</th><th>Campaña EstaQ</th><th>Estrategia</th><th class='n'>Clientes</th>"
         "<th>Por qué</th></tr>"]
    for b in bases:
        quitados = (f"<br><span class='s'>{_n(b['quitados_comercial'])} ya estaban en campañas de Comercial: no se cargaron</span>"
                    if b.get("quitados_comercial") else "")
        h.append(f"<tr><td>{escape(b['archivo'])}</td><td>{escape(str(b.get('campana_id') or 'simulada'))}<br>"
                 f"<span class='s'>{escape(b.get('nombre') or '')}</span></td><td class='s'>{escape(b.get('estrategia') or '')}</td>"
                 f"<td class='n'>{_n(b['registros'])}{quitados}</td><td class='s'>{escape(b.get('motivo') or '')}</td></tr>")
    h.append(f"</table><p class='s'>Agente del marcador · {escape(momento)}</p></body></html>")
    return "".join(h)


def texto_equipo(bases: list) -> str:
    lineas = ["Equipo, se ajustaron las siguientes bases en el marcador (adjuntos los clientes por operación):", ""]
    lineas += [f"- {b['archivo']}: campaña {b.get('campana_id') or 'simulada'} {b.get('nombre') or ''}, "
               f"{_n(b['registros'])} clientes. {b.get('motivo') or ''}" for b in bases]
    return "\n".join(lineas)


def excel_operacion(filas: list) -> bytes:
    """Excel de una operación: Contacto__c y Teléfono de lo que se cargó."""
    import pandas as pd
    salida = io.BytesIO()
    pd.DataFrame([{"Contacto__c": f.get("Contacto__c", ""), "Telefono": f.get("Telefono", "")} for f in filas]
                 ).to_excel(salida, sheet_name="Base", index=False)
    return salida.getvalue()


def enviar_correo(gmail: dict, destinatarios: list, asunto: str, texto: str, html: str, adjuntos=()) -> None:
    """Gmail (sección gmail de config.json, la misma del informe del marcador) con varios
    adjuntos [(nombre, bytes)]."""
    if not gmail.get("usuario") or not gmail.get("clave_app"):
        raise ValueError('Falta la sección "gmail" (usuario y clave_app) en config.json')
    if not destinatarios:
        raise ValueError("No hay destinatarios")
    msg = EmailMessage()
    msg["Subject"] = asunto
    msg["From"] = gmail.get("remitente") or gmail["usuario"]
    msg["To"] = ", ".join(destinatarios)
    msg.set_content(texto)
    msg.add_alternative(html, subtype="html")
    for nombre, contenido in adjuntos:
        msg.add_attachment(contenido, maintype="application",
                           subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename=nombre)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
        s.login(gmail["usuario"], gmail["clave_app"])
        s.send_message(msg)


def destinatarios_equipo(cfg: dict, avisos: dict, archivos: list, grupo_de) -> list:
    """correo_equipo si está; si no, los líderes de las operaciones tocadas (bitacora.avisos.lideres,
    por grupo: los satélites van a SATELITES) más avisos.para."""
    if cfg["correo_equipo"]:
        return cfg["correo_equipo"]
    out = []
    for a in archivos:
        for c in (avisos.get("lideres") or {}).get(grupo_de(a), []):
            if c.lower() not in out:
                out.append(c.lower())
    for c in avisos.get("para") or []:
        if c.lower() not in out:
            out.append(c.lower())
    return out
