"""
puente_ivr_web.py — Marcador › Puente en vivo: pantalla, rutas y job de cada puente (bcrodriguez 22/11/2026).

Reglas en puente_ivr.py (puras). Aquí:
  - Job puente_ivr_<id> (IntervalTrigger cada_minutos) para cada puente activo; al arrancar se
    vuelven a agendar los activos. Pausar o eliminar quita el job.
  - Cada vuelta: horario de contacto (horario_contacto) y franja propia → un solo PC por puente
    (programaciones_dueno, como las programaciones) → registros de las campañas de origen por la
    API de EstaQ (estaq_api.listado / telefonos, desde el 04/12/2026: sin la sesión web, así la
    vuelta ya no se salta cuando un cargue o el En vivo tienen SESION_UNICA; si la API falla no
    se envía nada) → positivos nuevos del día → API Solati_MarcadorAdd en lotes →
    PuenteIvrEnviado + logs/envios → si el listado de la API dice que la campaña destino está
    pausada (así amanece), se toma la sesión web solo para reanudarla con el enlace de EstaQ
    (_reanudar_destinos; la API no reanuda).
  - Destino por operación (rutas, 25/11/2026; desde el 16/12/2026 también la consulta generadora,
    que toma el operador de su columna Operado_Por__c si la trae): el operador de cada cliente sale
    del intradía (Campanas_intradia: Contacto__c → Operado_Por__c, ~0,02 GB por consulta) para
    todos los clientes de las campañas de origen, una vez por día (_operadores guarda en memoria).
    Con rutas la API trae todos los registros (no solo los positivos). Si BigQuery falla no se envía nada esa
    vuelta (nunca a la campaña de otra operación): se reintenta en la siguiente.
  - Fuente «consulta generadora» (jtortiz 30/11/2026): la vuelta corre la consulta en BigQuery
    (leer_consulta = mismos filtros de Enviar), lee «Ver Teléfonos» de la campaña destino (API) y envía
    solo a quien no está en ella (ni en su cargue de Omnic, ni enviado hoy por el puente). Con
    rutas, a la campaña de su operación (y no está en ninguna). El envío y la reanudación son los mismos de
    la fuente IVR (_enviar_y_cerrar).
  - Copia de prueba: no lee EstaQ ni llama la API (registra BLOQUEADO).
  - Nunca dos vueltas del mismo puente a la vez.
  - Puentes de los otros PCs (03/12/2026): cada PC sube los suyos a BigQuery (puentes_bq.py,
    desde programaciones_bq_sync de app.py, sincronizar_bq) y la página muestra los de todos,
    por PC. Pausar/Activar, Correr ahora, Editar y Eliminar uno de otro PC deja una orden
    (programaciones_remoto.py, canal «puente») que ese PC aplica en menos de un minuto contra
    sus propias rutas (/api/ivr/puente/<id>/…, mismas validaciones). Cada PC sigue corriendo
    solo los de su app.db.

Se instala desde app.py con puente_ivr_web.instalar(app, otro_pc=_otro_pc_la_corre,
leer_consulta=…, estimar_consulta=…, copia=_copia_nombre, bq=…).
"""
import json
import logging
import threading
from datetime import datetime

import pytz
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger
from flask import jsonify, render_template, request

import puente_ivr as pi
import registro_logs
from backend import db, log_activity, scheduler
from database import PuenteIvr, PuenteIvrEnviado
from modo_prueba import es_copia_prueba

logger = logging.getLogger(__name__)
TZ = pytz.timezone("America/Bogota")
_corriendo = set()
# Campañas destino de cada puente a las que se enviaron registros pero no se pudo revisar si
# estaban pausadas (EstaQ ocupado o un error): {puente_id: {campaña}}. La siguiente vuelta las
# revisa aunque no traiga positivos nuevos.
_reanudar_pendiente = {}
_candado = threading.Lock()
_app = None
_otro_pc = None
_leer_consulta = None      # sql → resultado de validar_registros_ivr (o None si no trajo filas)
_estimar_consulta = None   # sql → GB que lee (dry run; lanza si no es una consulta de lectura)
_revisar_consulta = None   # sql → {"gb", "columnas": [(nombre, tipo)]} (dry run, para el validador)
_copia = None              # () → nombre de este PC en lo compartido (config.json copia.nombre)
_bq = None                 # () → cliente de BigQuery (puentes de los otros PCs y órdenes)
ACCIONES_REMOTAS = {"activo": "Activar", "correr": "Correr ahora", "eliminar": "Eliminar"}

# Operador (Operado_Por__c del intradía) de cada Contacto__c ya consultado hoy: {"dia", "datos"}.
_operadores_hoy = {"dia": None, "datos": {}}
_candado_operadores = threading.Lock()
LOTE_OPERADORES = 10000


def _ahora():
    return datetime.now(TZ).replace(tzinfo=None)


def _job_id(puente_id):
    return f"puente_ivr_{puente_id}"


def _resultados(p) -> list:
    try:
        lista = json.loads(p.resultados or "[]")
    except ValueError:
        lista = []
    return lista or list(pi.RESULTADOS_DEFECTO)


def _enviados_hoy(puente_id, dia) -> set:
    filas = db.session.query(PuenteIvrEnviado.clave).filter_by(puente_id=puente_id, dia=dia).all()
    return {f[0] for f in filas}


def _enviados_dias_anteriores(puente_id, origenes, dia) -> set:
    """
    Claves que este puente ya mandó antes de «dia» desde esas campañas de origen. Una campaña de origen
    que sigue viva al otro día (pausada tarde, o de varios días) muestra en «Ver Teléfonos» los positivos
    de ayer: ya pasaron por el puente y no se vuelven a mandar (jtortiz 02/12/2026, 180621 → 180582).
    """
    if not origenes:
        return set()
    filas = (db.session.query(PuenteIvrEnviado.clave).distinct()
             .filter(PuenteIvrEnviado.puente_id == puente_id, PuenteIvrEnviado.dia < dia,
                     PuenteIvrEnviado.campana_origen.in_([str(o) for o in origenes])).all())
    return {k for (k,) in filas}


def _rutas(p) -> list:
    """Destino por operación (las dos fuentes): cada cliente a la campaña de su operador u operación."""
    return [r for r in pi.leer_rutas(p.rutas or "[]") if r["clave"] and r["campana"]]


def _destinos(p) -> list:
    return pi.destinos_del_puente(_rutas(p), p.campana_destino)


def _operadores(contactos, dia) -> dict:
    """
    {Contacto__c: Operado_Por__c} del intradía de hoy (Campanas.Campanas_intradia), "" si el
    cliente no está. Solo consulta los que no se han leído hoy, en lotes de LOTE_OPERADORES.
    Lanza la excepción de BigQuery si falla (la vuelta no envía).
    """
    from google.cloud import bigquery
    import conexion_bigquery
    import dashboard_marcador as dm
    with _candado_operadores:
        if _operadores_hoy["dia"] != dia:
            _operadores_hoy.update(dia=dia, datos={})
        faltan = sorted({c for c in contactos if c} - set(_operadores_hoy["datos"]))
    if faltan:
        client = conexion_bigquery.get_bigquery_client()
        sql = (f"SELECT Contacto__c AS c, ANY_VALUE(Operado_Por__c) AS o FROM `{dm.TABLA_INTRADIA}` "
               "WHERE Contacto__c IN UNNEST(@contactos) GROUP BY c")
        for i in range(0, len(faltan), LOTE_OPERADORES):
            parte = faltan[i:i + LOTE_OPERADORES]
            job = client.query(sql, job_config=bigquery.QueryJobConfig(
                query_parameters=[bigquery.ArrayQueryParameter("contactos", "STRING", parte)]))
            leidos = {r["c"]: pi.clave_ruta(r["o"]) for r in job.result()}
            with _candado_operadores:
                if _operadores_hoy["dia"] == dia:
                    _operadores_hoy["datos"].update({c: leidos.get(c, "") for c in parte})
    with _candado_operadores:
        return {c: _operadores_hoy["datos"].get(c, "") for c in contactos}


def _conteo_de_hoy(p, hoy):
    """Las cuentas de la última vuelta (puente_ivr.conteo_vuelta) si son de hoy; None si no hay."""
    try:
        c = json.loads(getattr(p, "conteo_vuelta", None) or "null")
    except ValueError:
        return None
    return c if isinstance(c, dict) and c.get("dia") == hoy.isoformat() else None


def _a_dict(p) -> dict:
    hoy = _ahora().date()
    enviados = PuenteIvrEnviado.query.filter_by(puente_id=p.id, dia=hoy).count()
    job = scheduler.get_job(_job_id(p.id))
    # Un job recién agregado con el scheduler sin arrancar todavía no tiene next_run_time.
    proxima = getattr(job, "next_run_time", None) if job else None
    rutas = _rutas(p)
    por_destino = dict(db.session.query(PuenteIvrEnviado.campana_destino, db.func.count())
                       .filter_by(puente_id=p.id, dia=hoy).group_by(PuenteIvrEnviado.campana_destino).all()) if rutas else {}
    return {
        "id": p.id, "nombre": p.nombre, "fuente": pi.fuente_de(p.fuente), "consulta_sql": p.consulta_sql or "",
        "origen_ids": p.origen_ids or "", "origen_nombre": p.origen_nombre or "",
        "campana_destino": p.campana_destino or "", "rutas": rutas,
        "destino_texto": pi.texto_rutas(rutas, p.campana_destino),
        "enviados_por_destino": {str(k or p.campana_destino or "?"): v for k, v in por_destino.items()},
        "resultados": _resultados(p), "cada_minutos": p.cada_minutos,
        "hora_inicio": p.hora_inicio or "", "hora_fin": p.hora_fin or "", "max_por_vuelta": p.max_por_vuelta,
        "activo": bool(p.activo), "enviados_hoy": enviados,
        "ultima_vuelta": p.ultima_vuelta.strftime("%Y-%m-%d %H:%M:%S") if p.ultima_vuelta else "",
        "resumen_vuelta": p.resumen_vuelta or "", "ultimo_error": p.ultimo_error or "",
        "ultima_respuesta": p.ultima_respuesta or "", "conteo": _conteo_de_hoy(p, hoy),
        "proxima": proxima.astimezone(TZ).strftime("%H:%M:%S") if proxima else "",
        "corriendo": p.id in _corriendo, "usuario": p.usuario or "",
    }


# ─── job ──────────────────────────────────────────────────────────────────────

def agendar(p):
    """Agenda (o quita) el job del puente según esté activo."""
    if p.activo:
        scheduler.add_job(correr_vuelta, trigger=IntervalTrigger(minutes=int(p.cada_minutos or pi.CADA_MINUTOS_DEFECTO),
                                                                 timezone=TZ),
                          args=[p.id], id=_job_id(p.id), replace_existing=True, max_instances=1, coalesce=True,
                          misfire_grace_time=60)
    elif scheduler.get_job(_job_id(p.id)):
        scheduler.remove_job(_job_id(p.id))


def _recargar():
    with _app.app_context():
        activos = PuenteIvr.query.filter_by(activo=True).all()
        for p in activos:
            agendar(p)
        if activos:
            log_activity(f"🌉 Puente en vivo: {len(activos)} puente(s) activo(s) agendado(s).")


def correr_vuelta(puente_id, manual=False):
    """Una vuelta del puente. Devuelve el resumen (texto) o el motivo por el que no corrió."""
    with _candado:
        if puente_id in _corriendo:
            return "Ya hay una vuelta de este puente en curso."
        _corriendo.add(puente_id)
    try:
        with _app.app_context():
            return _vuelta(puente_id, manual)
    except Exception as exc:   # nunca tumba el scheduler
        logger.exception(f"Puente IVR #{puente_id}: error en la vuelta")
        try:
            with _app.app_context():
                p = db.session.get(PuenteIvr, puente_id)
                if p:
                    p.ultimo_error = f"{_ahora():%H:%M} {exc}"[:1000]
                    db.session.commit()
        except Exception:
            pass
        return f"Error: {exc}"
    finally:
        with _candado:
            _corriendo.discard(puente_id)


def _guardar(p, resumen=None, error=None, respuesta=None):
    p.ultima_vuelta = _ahora()
    if resumen is not None:
        p.resumen_vuelta = resumen[:1000]
    p.ultimo_error = (f"{_ahora():%H:%M} {error}"[:1000]) if error else None
    if respuesta is not None:
        p.ultima_respuesta = respuesta[:1000]
    db.session.commit()


def _reanudar_destinos(p, destinos) -> tuple:
    """
    Las campañas destino amanecen pausadas y lo que agrega la API no se marca hasta que alguien
    las reanude. Después de enviarles registros: el estado de cada una sale del listado de la API
    (sin sesión, ~1 s); solo si alguna está «Pausada» se toma la sesión web, se reanuda con el
    mismo enlace del listado de EstaQ (Pausa=N lleva el estado final: repetirlo no la vuelve a
    pausar; la API no reanuda) y se lee el listado otra vez para confirmarlo. Programada o
    Terminada no se tocan. Una sola sesión y un listado para todas. Si la API falla, se revisa
    todo con la página, como antes. Devuelve (nota para el resumen, error o None).
    """
    from services import estaq_api
    from services.estaq_service import EstaqClient, SESION_UNICA
    destinos = [d for d in destinos if d]
    if not destinos:
        return "", None
    pendientes = _reanudar_pendiente.setdefault(p.id, set())
    pendientes.update(destinos)
    una = len(destinos) == 1 and destinos[0] == (p.campana_destino or "") and not _rutas(p)
    nombre = (lambda d: "campaña destino") if una else (lambda d: f"campaña {d}")
    notas, errores = [], []

    # 1. Estado por la API: las que ya marcan (o no se tocan) no necesitan la sesión.
    try:
        listado_api = estaq_api.listado()
    except estaq_api.EstaqApiError as exc:
        logger.warning(f"Puente IVR #{p.id}: el listado por API falló ({exc}); se revisa con la página")
        listado_api = None
    if listado_api is not None:
        pausadas = []
        for d in destinos:
            estado, campana = pi.situacion_destino(listado_api, d)
            if estado == "pausada":
                pausadas.append(d)
                continue
            pendientes.discard(d)
            if estado == "no_esta":
                notas.append(f"la {nombre(d)}" + (f" #{d}" if una else "") + " no aparece en el listado de EstaQ de hoy")
            elif estado == "otro":
                notas.append(f"la {nombre(d)} está «{campana['estado']}» (no se toca)")
        if not pausadas:
            if not pendientes:
                _reanudar_pendiente.pop(p.id, None)
            return "; ".join(notas), None
        destinos = pausadas

    # 2. Reanudar con el enlace de la página (sesión web).
    if not SESION_UNICA.acquire(timeout=20):
        return "; ".join(notas + [("campaña destino pausada sin reanudar" if una else
                                   "campañas destino pausadas sin reanudar") +
                                  " (EstaQ ocupado): se revisa en la siguiente vuelta"]), None
    try:
        cliente = EstaqClient()
        cliente.login()
        listado = cliente.campanas_detalle()
        reanudadas = {}
        for d in destinos:
            estado, campana = pi.estado_destino(listado, d)
            if estado == "reanudar":
                reanudadas[d] = cliente.accion_campana(campana, "pausa")
                continue
            pendientes.discard(d)
            if estado == "no_esta":
                notas.append(f"la {nombre(d)}" + (f" #{d}" if una else "") + " no aparece en el listado de EstaQ de hoy")
            elif estado == "otro":
                notas.append(f"la {nombre(d)} está «{campana['estado']}» (no se toca)")
        if reanudadas:
            # Confirmación por la API (~1 s); si no la muestra marcando, la página tiene la última palabra.
            try:
                confirmar = estaq_api.listado()
            except estaq_api.EstaqApiError:
                confirmar = []
            listado = None
            for d, mensaje in reanudadas.items():
                estado, campana = pi.situacion_destino(confirmar, d)
                if estado != "marcando":
                    listado = listado if listado is not None else cliente.campanas_detalle()
                    estado, campana = pi.estado_destino(listado, d)
                pendientes.discard(d)
                if estado != "marcando":
                    errores.append(f"EstaQ no reanudó la campaña destino #{d}"
                                   + (f" (sigue «{campana['estado']}»)" if campana else "")
                                   + (f": {mensaje}" if mensaje else "."))
                    continue
                log_activity(f"▶️ Puente en vivo #{p.id} '{p.nombre}': campaña destino #{d} "
                             f"estaba pausada y se reanudó.")
                notas.append(f"{nombre(d)} reanudada (estaba pausada)")
        return "; ".join(notas), (" | ".join(errores) or None)
    except Exception as exc:
        logger.exception(f"Puente IVR #{p.id}: error revisando las campañas destino")
        return "; ".join(notas), f"No se pudo revisar si la campaña destino está pausada: {exc}"
    finally:
        if not pendientes:
            _reanudar_pendiente.pop(p.id, None)
        SESION_UNICA.release()


def _vuelta(puente_id, manual):
    from horario_contacto import motivo_fuera_de_horario
    from services import estaq_api

    p = db.session.get(PuenteIvr, puente_id)
    if not p or (not p.activo and not manual):
        return "El puente no está activo."
    ahora = _ahora()
    rutas, destinos = _rutas(p), _destinos(p)
    etiqueta = (f"Puente en vivo #{p.id} '{p.nombre}' → " +
                (f"por operación ({pi.texto_rutas(rutas, p.campana_destino)})" if rutas else f"campaña {p.campana_destino}"))

    motivo = motivo_fuera_de_horario(ahora) or pi.motivo_fuera_de_franja(ahora, p.hora_inicio, p.hora_fin)
    if motivo:
        if manual:
            _guardar(p, resumen=f"No corrió: {motivo}")
        return motivo
    if es_copia_prueba():
        _guardar(p, resumen="Copia de prueba: no se lee EstaQ ni se llama la API.")
        registro_logs.registrar_envio("IVR", "BLOQUEADO", usuario=p.usuario, campana=etiqueta,
                                      datos={"Motivo": "copia de prueba"}, origen=f"puente en vivo #{p.id}")
        return "Copia de prueba: no se lee EstaQ ni se llama la API."
    if not estaq_api.configurada():
        _guardar(p, error="Falta la API de EstaQ en config.json (estaq → api → cliente y token).")
        return p.ultimo_error
    consulta = pi.fuente_de(p.fuente) == pi.FUENTE_CONSULTA
    if _otro_pc:
        firma = (f"consulta|{p.consulta_sql}|{p.campana_destino}" if consulta
                 else f"{p.origen_ids}|{p.origen_nombre}|{p.campana_destino}")
        otro = _otro_pc("puente_ivr", p.id, p.nombre, firma)
        if otro:
            m = f"Este puente también está en el PC «{otro}», que es el que lo corre hoy."
            _guardar(p, resumen=f"No corrió: {m}")
            return m
    if consulta:
        return _vuelta_consulta(p, ahora, etiqueta)

    # Registros de las campañas de origen por la API (sin la sesión web: ya no se salta la vuelta
    # porque EstaQ esté ocupado con un cargue o el En vivo). Sin destino por operación, la API trae
    # solo los registros en estado positivo; con rutas, todos (el operador de todos los clientes de
    # la campaña se consulta una vez por día).
    inicio = _ahora()
    try:
        listado = ([(c["id"], c["nombre"]) for c in estaq_api.listado()]
                   if (p.origen_nombre or "").strip() else [])
        origenes = pi.campanas_origen(p.origen_ids, p.origen_nombre, listado, destinos)
        if not origenes:
            _guardar(p, resumen="No hay campañas de origen hoy (revisa los IDs o el texto del nombre).")
            return p.resumen_vuelta
        positivos, leidos, contactos, marcar = [], 0, set(), 0
        resultados = _resultados(p)
        # No contestados (buzón, no contestó…): solo de las campañas de origen que ya terminaron.
        con_no_contestados = any(pi.es_al_terminar(r) for r in resultados)
        sin_terminar, solo_filtrados = [], not rutas
        for cid in origenes:
            terminada = False
            if con_no_contestados:
                estado = estaq_api.estado_campana(cid)
                terminada = bool(estado) and pi.campana_terminada(estado.get("estado"))
                if not terminada:
                    sin_terminar.append(cid)
            res_cid = pi.resultados_de_campana(resultados, terminada)
            if not res_cid:
                continue
            codigos = None if rutas else (estaq_api.codigos_de(res_cid) or None)
            if codigos and len(codigos) > pi.MAX_CODIGOS_POR_LECTURA:
                codigos = None   # una lectura de toda la campaña en vez de una por código
            solo_filtrados = solo_filtrados and bool(codigos)
            registros = estaq_api.telefonos(cid, status=codigos)
            leidos += len(registros)
            marcar += pi.por_marcar(registros)
            positivos += pi.positivos_de_registros(registros, res_cid, cid)
            if rutas:
                contactos.update(pi.contactos_de_registros(registros))
        total_origen = leidos
        if solo_filtrados:
            leidos = None   # solo trajo positivos: el resumen no muestra «registros leídos»
            # Lo que le falta por marcar al origen, del estado de cada campaña (Total y Pendientes de
            # EstaQ: lo mismo que contar sus registros No Marcado/Pendiente/Remarcar, 11/12/2026).
            try:
                estados = [estaq_api.estado_campana(cid) for cid in origenes]
                total_origen = sum(e["total"] or 0 for e in estados if e)
                marcar = sum(e["pendientes"] or 0 for e in estados if e)
            except Exception as exc:   # es solo para la tarjeta: nunca frena el envío
                logger.warning(f"Puente IVR #{p.id}: no se pudo leer el estado de las campañas de origen: {exc}")
                total_origen = marcar = None
        espera = pi.nota_sin_terminar(sin_terminar)
    except estaq_api.EstaqApiError as exc:
        logger.warning(f"Puente IVR #{p.id}: no se pudo leer EstaQ por la API: {exc}")
        _guardar(p, error=f"No se pudieron leer las campañas de origen por la API de EstaQ: {exc}. "
                          "No se envió nada (se reintenta en la siguiente vuelta).")
        log_activity(f"❌ {etiqueta}: {p.ultimo_error}", "ERROR")
        return p.ultimo_error

    # Un cliente en dos campañas de origen: una vez.
    unicos, vistos = [], set()
    for x in positivos:
        if x["clave"] not in vistos:
            vistos.add(x["clave"])
            unicos.append(x)
    hoy = ahora.date()
    nuevos, ya = pi.quitar_enviados(unicos, _enviados_hoy(p.id, hoy))
    # Positivos de días anteriores que la campaña de origen sigue mostrando: ya pasaron por el puente.
    nuevos, antes = pi.quitar_enviados(nuevos, _enviados_dias_anteriores(p.id, origenes, hoy))

    # A qué campaña va cada uno: sin rutas, todos a la destino; con rutas, por su operador.
    operadores, sin_campana = {}, 0
    if rutas and nuevos:
        try:
            operadores = _operadores(contactos | {x["contacto"] for x in nuevos if x["contacto"]}, hoy)
        except Exception as exc:
            logger.exception(f"Puente IVR #{p.id}: no se pudo leer la operación de los clientes")
            error = (f"No se pudo leer la operación de los clientes en BigQuery: {exc}. "
                     "No se envió nada (se reintenta en la siguiente vuelta).")
            _guardar(p, resumen=pi.resumen_vuelta(len(origenes), leidos, len(unicos), ya, 0, 0, antes=antes) + espera,
                     error=error)
            log_activity(f"❌ {etiqueta}: {error}", "ERROR")
            return p.ultimo_error
    import informe_marcador as im
    asignados, sin_campana = pi.repartir(nuevos, operadores, rutas, p.campana_destino, im.operacion)
    asignables = list(asignados)
    con_campana = {x["clave"] for x, _ in asignables}
    sin_por = {}
    for x in nuevos:
        if x["clave"] not in con_campana:
            op = operadores.get(x["contacto"]) or "sin operador"
            sin_por[op] = sin_por.get(op, 0) + 1

    def anotar_conteo():
        p.conteo_vuelta = json.dumps(pi.conteo_vuelta(
            len(unicos), asignables, _enviados_hoy(p.id, hoy), sin_por, antes, total_origen, marcar,
            ahora.strftime("%H:%M"), hoy.isoformat()))

    asignados = asignados[:max(1, int(p.max_por_vuelta or pi.MAX_POR_VUELTA_DEFECTO))]
    if not asignados:
        anotar_conteo()
        resumen = pi.resumen_vuelta(len(origenes), leidos, len(unicos), ya, 0, 0, sin_campana=sin_campana,
                                    antes=antes) + espera
        error = None
        if _reanudar_pendiente.get(p.id):   # la vuelta anterior no pudo revisar la destino
            nota, error = _reanudar_destinos(p, sorted(_reanudar_pendiente[p.id]))
            resumen += f"; {nota}" if nota else ""
        _guardar(p, resumen=resumen, error=error)
        if error:
            log_activity(f"❌ {etiqueta}: {error}", "ERROR")
        return resumen

    datos_log = {"Campañas origen": ", ".join(origenes)}
    if sin_campana:
        datos_log["Sin campaña para su operación"] = str(sin_campana)
    resumen = _enviar_y_cerrar(
        p, asignados, hoy, ahora, inicio, etiqueta,
        lambda env, err, por: pi.resumen_vuelta(len(origenes), leidos, len(unicos), ya, env, err,
                                                por_destino=por if rutas else None, sin_campana=sin_campana,
                                                antes=antes) + espera,
        clientes={"positivos": len(unicos), "ya enviados hoy": ya, "ya enviados otro día": antes},
        datos_log=datos_log, que="positivo(s)", rutas=rutas)
    try:
        anotar_conteo()
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.exception(f"Puente IVR #{p.id}: no se pudo guardar el conteo de la vuelta")
    return resumen


def _enviar_y_cerrar(p, asignados, hoy, ahora, inicio, etiqueta, armar_resumen, clientes, datos_log, que, rutas=None):
    """
    Envía «asignados» ([(registro, campaña destino)]) con Solati_MarcadorAdd en lotes por campaña,
    los anota en PuenteIvrEnviado, reanuda las destino que estén pausadas y deja el resumen
    (armar_resumen(enviados, errores, {campaña: enviados})), el log de envíos y la actividad.
    Igual para las dos fuentes. El POST nunca se repite: un POST repetido duplica tareas.
    """
    from services import estaq_api
    por_campana = {}
    for x, campana in asignados:
        por_campana.setdefault(campana, []).append(x)
    enviados, errores, respuesta, fallos = 0, 0, "", []
    enviados_a = {}
    consecutivo = int(_ahora().strftime("%H%M%S")) * 1000
    sin_api = False
    for campana, lista in por_campana.items():
        if sin_api:
            errores += len(lista)
            continue
        for lote in pi.lotes(lista):
            try:
                r = estaq_api.agregar_registros(campana, pi.armar_data(lote, consecutivo + enviados + errores))
            except estaq_api.EstaqApiError as exc:
                errores += len(lista) - enviados_a.get(campana, 0)
                fallos.append(str(exc))
                sin_api = True   # sin la API no tiene sentido seguir con los demás lotes ni campañas
                break
            respuesta = f"HTTP {r['status']}: {r['texto']}"
            if not pi.respuesta_ok(r["status"], r["texto"]):
                errores += len(lista) - enviados_a.get(campana, 0)
                fallos.append(f"La API respondió {respuesta[:300]}" + (f" (campaña {campana})" if rutas else ""))
                break   # esta campaña falló: las demás campañas siguen
            for x in lote:
                db.session.add(PuenteIvrEnviado(puente_id=p.id, dia=hoy, clave=x["clave"], campana_origen=x["campana"],
                                                campana_destino=campana, estado=x["estado"][:60]))
            db.session.commit()
            enviados += len(lote)
            enviados_a[campana] = enviados_a.get(campana, 0) + len(lote)
    error = " | ".join(fallos) or None

    # Lo enviado no se marca si la destino está pausada (así amanece): se reanuda.
    revisar = sorted(set(enviados_a) | _reanudar_pendiente.get(p.id, set()))
    nota, error_destino = _reanudar_destinos(p, revisar) if revisar else ("", None)
    resumen = armar_resumen(enviados, errores, enviados_a)
    resumen += f"; {nota}" if nota else ""
    errores_texto = " | ".join(e for e in (error, error_destino) if e) or None
    _guardar(p, resumen=resumen, error=errores_texto, respuesta=respuesta or None)
    datos_log = {**datos_log, "Vuelta": ahora.strftime("%H:%M")}
    if rutas:
        datos_log["Por campaña destino"] = ", ".join(f"{c}: {n}" for c, n in enviados_a.items()) or "ninguno"
    if nota:
        datos_log["Campaña destino"] = nota
    registro_logs.registrar_envio(
        "IVR", "ENVIADO" if not errores else ("PARCIAL" if enviados else "ERROR"), usuario=p.usuario,
        campana=etiqueta, clientes={**clientes, "enviados": enviados, "con error": errores},
        datos=datos_log, error=errores_texto,
        duracion=(_ahora() - inicio).total_seconds(), origen=f"puente en vivo #{p.id}")
    if enviados:
        log_activity(f"🌉 {etiqueta}: {enviados} {que} enviados ({resumen}).")
    if errores_texto:
        log_activity(f"❌ {etiqueta}: {errores_texto}", "ERROR")
    return resumen


def _cargados_en_destino(campana_id) -> list:
    """[(contacto_id, telefono)] que Omnic le cargó a la campaña (IvrCargueRegistro): al instante."""
    from database import IvrCargue, IvrCargueRegistro
    return (db.session.query(IvrCargueRegistro.contacto_id, IvrCargueRegistro.telefono)
            .join(IvrCargue, IvrCargue.id == IvrCargueRegistro.cargue_id)
            .filter(IvrCargue.campana_id == str(campana_id), IvrCargue.estado == "cargado").all())


class _SinEnvio(Exception):
    """La vuelta (o la prueba del validador) no puede seguir; el texto explica por qué."""


def _calcular_consulta(v, puente_id, campana_destino, rutas, hoy, leer_destino=True) -> dict:
    """
    A quién agrega la consulta generadora y a qué campaña: lo mismo para la vuelta y para «Probar con
    datos» del validador (que no envía). v = resultado de _leer_consulta. Lee quiénes ya están en las
    destino («Ver Teléfonos» por la API + el cargue de Omnic; con rutas, en cualquiera de ellas), quita
    lo enviado hoy por el puente y reparte por operación. leer_destino=False (copia de prueba o sin API)
    no lee EstaQ. Lanza _SinEnvio si no se puede leer la destino o la operación de los clientes.
    """
    from services import estaq_api
    destino = {"contactos": set(), "telefonos": set()}
    for cid in (pi.destinos_del_puente(rutas, campana_destino) if leer_destino else []):
        try:
            registros_destino = estaq_api.telefonos(cid)
        except Exception as exc:
            logger.exception(f"Puente IVR #{puente_id}: no se pudo leer la campaña destino {cid}")
            raise _SinEnvio(f"No se pudo leer la campaña destino #{cid} en EstaQ: {exc}.")
        d = pi.en_destino(registros_destino, _cargados_en_destino(cid))
        destino["contactos"] |= d["contactos"]
        destino["telefonos"] |= d["telefonos"]
    candidatos, en_campana = pi.nuevos_de_consulta(v["registros"], v["telefono_col"], destino)
    nuevos, ya = pi.quitar_enviados(candidatos, _enviados_hoy(puente_id, hoy) if puente_id else set())
    operadores, sin_campana = {}, 0
    if rutas and nuevos:
        # El operador sale de la misma consulta si trae Operado_Por__c; si no (o viene vacío), del
        # intradía. Si BigQuery falla no se envía nada (nunca a la campaña de otra operación).
        operadores = {x["contacto"]: x["operador"] for x in nuevos if x["contacto"] and x.get("operador")}
        faltan = {x["contacto"] for x in nuevos if x["contacto"] and x["contacto"] not in operadores}
        if faltan:
            try:
                operadores.update(_operadores(faltan, hoy))
            except Exception as exc:
                logger.exception(f"Puente IVR #{puente_id}: no se pudo leer la operación de los clientes")
                raise _SinEnvio(f"No se pudo leer la operación de los clientes en BigQuery: {exc}.")
        import informe_marcador as im
        asignados, sin_campana = pi.repartir(nuevos, operadores, rutas, campana_destino, im.operacion)
    else:
        asignados = [(x, campana_destino) for x in nuevos]
    return {"en_campana": en_campana, "ya": ya, "nuevos": nuevos, "asignados": asignados,
            "sin_campana": sin_campana, "operadores": operadores}


def _vuelta_consulta(p, ahora, etiqueta):
    """
    Fuente «consulta generadora»: corre la consulta (BigQuery, filtros de Enviar), lee quiénes ya
    están en la campaña destino («Ver Teléfonos» de EstaQ por la API + el cargue de Omnic) y envía
    el resto. Si no se puede leer la destino, no se envía nada (se duplicarían tareas).
    """
    from wolkvox_filtros import ErrorTutelas

    if not _leer_consulta:
        _guardar(p, error="Esta copia de Omnic no tiene la lectura de consultas para el puente.")
        return p.ultimo_error
    inicio = _ahora()
    try:
        v = _leer_consulta(p.consulta_sql)
    except ErrorTutelas as exc:   # sin la lista de tutelas no se envía nada
        _guardar(p, error=f"No se pudo leer la lista de tutelas: {exc}. No se envió nada.")
        log_activity(f"❌ {etiqueta}: {p.ultimo_error}", "ERROR")
        return p.ultimo_error
    except Exception as exc:
        _guardar(p, error=f"La consulta falló: {exc}")
        log_activity(f"❌ {etiqueta}: {p.ultimo_error}", "ERROR")
        return p.ultimo_error
    if not v or not v.get("registros"):
        filas = (v or {}).get("total_consulta", 0)
        resumen = pi.resumen_vuelta_consulta(filas, 0, 0, 0, 0, 0)
        _guardar(p, resumen=resumen)
        return resumen

    rutas = _rutas(p)
    hoy = ahora.date()
    try:
        c = _calcular_consulta(v, p.id, p.campana_destino, rutas, hoy)
    except _SinEnvio as exc:
        _guardar(p, error=f"{exc} No se envió nada.")
        return p.ultimo_error
    en_campana, ya, asignados, sin_campana = c["en_campana"], c["ya"], c["asignados"], c["sin_campana"]
    asignados = asignados[:max(1, int(p.max_por_vuelta or pi.MAX_POR_VUELTA_DEFECTO))]
    nuevos = [x for x, _ in asignados]
    filas, validos = v.get("total_consulta", 0), len(v["registros"])
    if not nuevos:
        resumen = pi.resumen_vuelta_consulta(filas, validos, en_campana, ya, 0, 0, sin_campana=sin_campana)
        error = None
        if _reanudar_pendiente.get(p.id):   # la vuelta anterior no pudo revisar la destino
            nota, error = _reanudar_destinos(p, sorted(_reanudar_pendiente[p.id]))
            resumen += f"; {nota}" if nota else ""
        _guardar(p, resumen=resumen, error=error)
        return resumen
    datos_log = {"Fuente": "consulta generadora"}
    if sin_campana:
        datos_log["Sin campaña para su operación"] = str(sin_campana)
    return _enviar_y_cerrar(
        p, asignados, hoy, ahora, inicio, etiqueta,
        lambda env, err, por: pi.resumen_vuelta_consulta(filas, validos, en_campana, ya, env, err,
                                                         por_destino=por if rutas else None, sin_campana=sin_campana),
        clientes={"filas consulta": filas, "marcables": validos, "ya en la campaña": en_campana,
                  "ya enviados hoy": ya},
        datos_log=datos_log, que="cliente(s) nuevo(s)", rutas=rutas)


def _probar_consulta(sql, d, rutas, campana, gb, sin_esquema=False) -> dict:
    """
    «Probar con datos» del validador: corre la consulta UNA vez (se cobra) con los filtros de Enviar y
    cuenta lo que haría una vuelta ahora (_calcular_consulta), sin enviar ni anotar nada.
    """
    import time as _time
    import informe_marcador as im
    from services import estaq_api
    from wolkvox_filtros import ErrorTutelas
    if not _leer_consulta:
        return {"error": "Esta copia de Omnic no tiene la lectura de consultas para el puente."}
    inicio = _time.monotonic()
    try:
        v = _leer_consulta(sql)
    except ErrorTutelas as exc:
        return {"error": f"No se pudo leer la lista de tutelas: {exc}. El puente no enviaría nada."}
    except Exception as exc:
        return {"error": "La consulta falló al correrla: " + pi.explicar_error_bigquery(str(exc), sql)["texto"]}
    log_activity(f"🔎 Validador del puente: corrió una consulta generadora de prueba ({gb:.2f} GB, sin enviar).")
    segundos = round(_time.monotonic() - inicio, 1)
    salida = {"segundos": segundos, "filas": (v or {}).get("total_consulta", 0)}
    if not v:
        return {**salida, "marcables": 0, "nuevos": 0, "nota": "La consulta no trae filas ahora."}
    if sin_esquema and v.get("rows"):
        salida["items"] = pi.revisar_columnas([(k, "") for k in v["rows"][0].keys()], con_rutas=bool(rutas))
    salida["filtros"] = {"cartera": v.get("filtro_cartera", 0), "cartera_motivos": v.get("filtro_cartera_motivos") or {},
                         "invalidos": v.get("invalidos", 0), "lista_negra": v.get("lista_negra", 0),
                         "duplicados": v.get("duplicados_consulta", 0)}
    salida["marcables"] = len(v.get("registros") or [])
    if not salida["marcables"]:
        return {**salida, "nuevos": 0, "nota": "Ninguna fila pasa los filtros de Enviar."}

    leer_destino = estaq_api.configurada() and not es_copia_prueba()
    pid = str(d.get("id") or "").strip()
    puente_id = int(pid) if pid.isdigit() and not d.get("copia") else None   # de otro PC: su app.db no está aquí
    hoy = _ahora().date()
    try:
        c = _calcular_consulta(v, puente_id, campana, rutas, hoy, leer_destino=leer_destino)
    except _SinEnvio as exc:
        return {**salida, "error": f"{exc} En una vuelta el puente no enviaría nada."}
    por, muestra = {}, []
    for x, camp in c["asignados"]:
        operador = c["operadores"].get(x["contacto"]) or x.get("operador") or ""
        razon = pi.destino_de(operador, rutas, campana, im.operacion)[1] if rutas else ""
        por[(camp, razon)] = por.get((camp, razon), 0) + 1
        if len(muestra) < 10:
            muestra.append({"contacto": x["contacto"], "telefono": x["telefono"], "nombre": x.get("nombre") or "",
                            "operador": operador, "campana": camp, "razon": razon})
    con_campana = {x["clave"] for x, _ in c["asignados"]}
    sin_por = {}
    for x in c["nuevos"]:
        if x["clave"] not in con_campana:
            op = c["operadores"].get(x["contacto"]) or "sin operador"
            sin_por[op] = sin_por.get(op, 0) + 1
    try:
        maximo = max(1, min(5000, int(d.get("max_por_vuelta") or pi.MAX_POR_VUELTA_DEFECTO)))
    except (TypeError, ValueError):
        maximo = pi.MAX_POR_VUELTA_DEFECTO
    return {**salida, "en_campana": c["en_campana"], "ya_hoy": c["ya"], "nuevos": len(c["asignados"]),
            "sin_campana": c["sin_campana"], "sin_campana_por": dict(sorted(sin_por.items(), key=lambda kv: -kv[1])[:8]),
            "por_destino": [{"campana": k[0], "razon": k[1], "n": n} for k, n in sorted(por.items(), key=lambda kv: -kv[1])],
            "primera_vuelta": min(len(c["asignados"]), maximo), "max_por_vuelta": maximo, "muestra": muestra,
            "leyo_destino": leer_destino, "con_enviados_hoy": puente_id is not None}


# ─── puentes de los otros PCs (puentes_bq.py + órdenes de programaciones_remoto.py) ───

def sincronizar_bq(client, copia, ahora=None) -> int:
    """Sube a BigQuery los puentes de este PC que cambiaron (lo llama programaciones_bq_sync de app.py)."""
    import puentes_bq
    with _app.app_context():
        puentes = [_a_dict(p) for p in PuenteIvr.query.order_by(PuenteIvr.id).all()]
    return puentes_bq.sincronizar(client, copia, puentes, ahora or _ahora())


def _puente_remoto(copia, puente_id):
    """(tarjeta del puente de otro PC, motivo si no se puede pedirle cambios, lo leído de BigQuery)."""
    import puentes_bq
    if not _copia or not _bq:
        return None, "Esta copia de Omnic no puede pedir cambios a otros PCs.", None
    if not copia or copia == _copia():
        return None, "Ese puente es de este PC: cámbialo aquí mismo.", None
    client = _bq()
    if client is None:
        return None, "No se pudo conectar a BigQuery.", None
    otros = puentes_bq.leer_otros(client, _copia(), _ahora())
    p = next((x for x in otros["puentes"] if x["copia"] == copia and str(x["id"]) == str(puente_id)), None)
    if p is None:
        return None, f"El puente #{puente_id} ya no está en {copia} (¿lo eliminaron?): actualiza la página.", otros
    if not p.get("remota"):
        return None, (f"{copia} tiene una versión de Omnic que todavía no recibe cambios desde otro PC: que "
                      "actualice (git pull de develop) y reinicie Omnic, o cámbialo en ese PC."), otros
    return p, None, otros


def _pedir(p, otros, accion, ruta, cuerpo, nota=""):
    """Deja la orden en BigQuery para el PC del puente y responde a la página."""
    import programaciones_remoto as pr
    import puentes_bq
    from flask import g
    ahora = _ahora()
    copia = p["copia"]
    g.registro_accion = f"Pedir «{accion}» a {copia}: puente en vivo #{p['id']}"
    try:
        pr.pedir(_bq(), copia=copia, canal="puente", prog_id=p["id"], accion=accion, metodo="POST", ruta=ruta,
                 cuerpo=cuerpo, tipo="json", nombre=p.get("nombre") or "",
                 pedido_por=registro_logs.usuario_sesion() or "", desde_copia=_copia(), ahora=ahora)
    except ValueError as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400
    except Exception as exc:
        logger.exception("Puente en vivo: no se pudo dejar el pedido para otro PC")
        return jsonify({"ok": False, "message": f"No se pudo dejar el pedido en BigQuery: {exc}"}), 500
    latido = (otros or {}).get("copias", {}).get(copia)
    if puentes_bq.sin_reportar(latido, ahora):
        cuando = (f"{copia} no reporta desde el {latido:%d/%m a las %H:%M} (¿Omnic apagado?): lo aplica cuando "
                  f"vuelva a abrir Omnic, si es antes de {pr.HORAS_VIGENCIA} horas.")
    else:
        cuando = f"{copia} lo aplica en menos de un minuto; cómo quedó se ve en su tarjeta."
    return jsonify({"ok": True, "message": f"Pedido enviado. {cuando}{nota}"})


def _ordenes_de(ordenes, copia, puente_id) -> list:
    return [{k: o.get(k) or "" for k in ("accion", "estado", "mensaje", "pedido_por", "desde_copia", "pedido_en",
                                         "aplicada_en")}
            for o in ordenes.get((copia, "puente", str(puente_id)), [])[:5]]


# ─── rutas ────────────────────────────────────────────────────────────────────

def _datos_formulario(d: dict) -> dict:
    fuente = pi.fuente_de(d.get("fuente"))
    return {
        "nombre": str(d.get("nombre") or "").strip()[:120],
        "fuente": fuente,
        "consulta_sql": str(d.get("consulta_sql") or "").strip() if fuente == pi.FUENTE_CONSULTA else "",
        "origen_ids": ", ".join(pi.ids_de_texto(d.get("origen_ids"))),
        "origen_nombre": str(d.get("origen_nombre") or "").strip()[:120],
        "campana_destino": (pi.ids_de_texto(d.get("campana_destino")) or [""])[0],
        # Destino por operación en las dos fuentes (jtortiz 16/12/2026: también la consulta generadora).
        "rutas": pi.leer_rutas(d.get("rutas") if isinstance(d.get("rutas"), list) else []),
        "resultados": [str(r).strip() for r in (d.get("resultados") or []) if str(r).strip()],
        "cada_minutos": d.get("cada_minutos"),
        "hora_inicio": str(d.get("hora_inicio") or "").strip(),
        "hora_fin": str(d.get("hora_fin") or "").strip(),
        "max_por_vuelta": d.get("max_por_vuelta") or pi.MAX_POR_VUELTA_DEFECTO,
    }


def _guardar_puente(d: dict, puente_id=None):
    """Crear (sin puente_id) o editar un puente de este PC con lo del formulario. Respuesta Flask."""
    datos = _datos_formulario(d)
    faltan = pi.validar_puente(datos)
    if faltan:
        return jsonify({"ok": False, "message": "Falta " + "; ".join(faltan) + "."}), 400
    nota_gb = ""
    if datos["fuente"] == pi.FUENTE_CONSULTA:
        # Solo lectura y cuánto cuesta cada vuelta (dry run, no lee datos).
        if not _estimar_consulta:
            return jsonify({"ok": False, "message": "Esta copia de Omnic no puede revisar consultas."}), 500
        try:
            gb = float(_estimar_consulta(datos["consulta_sql"]))
        except Exception as exc:
            return jsonify({"ok": False, "message": "La consulta no sirve: " + pi.explicar_error_bigquery(str(exc), datos["consulta_sql"])["texto"] + " Usa «Revisar consulta» para ver dónde."}), 400
        vueltas = 11 * 60 // int(datos["cada_minutos"])   # ~11 h de horario de contacto
        nota_gb = (f" Cada vuelta lee {gb:.2f} GB de BigQuery (unos {gb * vueltas:.0f} GB al día "
                   f"con {vueltas} vueltas).")
    p = db.session.get(PuenteIvr, puente_id) if puente_id else PuenteIvr(usuario=registro_logs.usuario_sesion())
    if puente_id and not p:
        return jsonify({"ok": False, "message": "Ese puente ya no existe."}), 404
    p.fuente = datos["fuente"]
    p.consulta_sql = datos["consulta_sql"] or None
    for campo in ("nombre", "origen_ids", "origen_nombre", "campana_destino", "hora_inicio", "hora_fin"):
        setattr(p, campo, datos[campo] or None if campo not in ("nombre", "campana_destino") else datos[campo])
    p.rutas = json.dumps(datos["rutas"], ensure_ascii=False)
    p.resultados = json.dumps(datos["resultados"], ensure_ascii=False)
    p.cada_minutos = int(datos["cada_minutos"])
    p.max_por_vuelta = max(1, min(5000, int(datos["max_por_vuelta"])))
    if not puente_id:
        db.session.add(p)
    db.session.commit()
    agendar(p)
    return jsonify({"ok": True, "message": f"Puente «{p.nombre}» guardado.{nota_gb}", "puente": _a_dict(p)})


def instalar(app, otro_pc=None, leer_consulta=None, estimar_consulta=None, copia=None, bq=None,
             revisar_consulta=None):
    global _app, _otro_pc, _leer_consulta, _estimar_consulta, _revisar_consulta, _copia, _bq
    _app, _otro_pc = app, otro_pc
    _leer_consulta, _estimar_consulta, _revisar_consulta = leer_consulta, estimar_consulta, revisar_consulta
    _copia, _bq = copia, bq

    @app.route("/ivr/puente")
    def ivr_puente_pagina():
        from services import estaq_api
        import informe_marcador as im
        # Sugerencias del destino por operación: las operaciones de En vivo y los satélites
        # (se puede escribir cualquier otro operador, como sale en Operado_Por__c).
        claves = pi.OPERACIONES + sorted(im.SATELITES)
        return render_template("ivr/puente.html", resultados_opciones=pi.RESULTADOS_OPCIONES,
                               resultados_al_terminar=pi.RESULTADOS_AL_TERMINAR,
                               resultados_defecto=pi.RESULTADOS_DEFECTO, cada_opciones=pi.CADA_MINUTOS_OPCIONES,
                               cada_consulta_opciones=pi.CADA_MINUTOS_CONSULTA_OPCIONES,
                               cada_consulta_defecto=pi.CADA_MINUTOS_CONSULTA_DEFECTO,
                               claves_ruta=claves, operaciones=pi.OPERACIONES,
                               api_configurada=estaq_api.configurada(), copia_prueba=es_copia_prueba())

    @app.route("/api/ivr/puente/consulta-de/<campana_id>")
    def ivr_puente_consulta_de(campana_id):
        """La consulta con la que Omnic cargó la campaña (último cargue con consulta): la generadora."""
        from database import IvrCargue
        cid = (pi.ids_de_texto(campana_id) or [""])[0]
        c = (IvrCargue.query.filter(IvrCargue.campana_id == cid, IvrCargue.consulta_sql.isnot(None),
                                    IvrCargue.consulta_sql != "")
             .order_by(IvrCargue.fecha.desc()).first()) if cid else None
        if not c:
            return jsonify({"ok": False, "message": f"No hay un cargue de Omnic con consulta para la campaña {cid or '?'} "
                                                    f"(si se cargó con Excel o fuera de Omnic, pega la consulta)."}), 404
        return jsonify({"ok": True, "consulta_sql": c.consulta_sql, "campana_nombre": c.campana_nombre or "",
                        "message": f"Consulta del cargue del {c.fecha:%d/%m %H:%M} ({c.enviados} registros, "
                                   f"{c.usuario or 'sin usuario'})."})

    @app.route("/api/ivr/puente/validar-consulta", methods=["POST"])
    def ivr_puente_validar_consulta():
        """
        Validador de la consulta generadora (jtortiz 16/12/2026). Paso 1, siempre y gratis (dry run):
        el error de BigQuery en palabras y la línea donde está, las columnas que necesita el puente,
        avisos del texto y cuántos GB lee. Paso 2 (probar=true, se cobra una corrida): la corre con los
        filtros de Enviar y cuenta a quién agregaría ahora y a qué campaña, sin enviar nada.
        """
        d = request.get_json(silent=True) or {}
        sql = str(d.get("consulta_sql") or "").strip()
        if not sql:
            return jsonify({"ok": False, "message": "Escribe la consulta o tráela de la campaña destino."}), 400
        if not _revisar_consulta:
            return jsonify({"ok": False, "message": "Esta copia de Omnic no puede revisar consultas."}), 500
        rutas = [r for r in pi.leer_rutas(d.get("rutas") if isinstance(d.get("rutas"), list) else [])
                 if r["clave"] and r["campana"]]
        campana = (pi.ids_de_texto(d.get("campana_destino")) or [""])[0]
        vueltas = pi.vueltas_al_dia(d.get("cada_minutos"))
        try:
            r = _revisar_consulta(sql)
        except Exception as exc:
            error = pi.explicar_error_bigquery(str(exc), sql)
            return jsonify({"ok": True, "valida": False, "error": error, "message": error["texto"], "items": []})
        gb = float(r.get("gb") or 0)
        columnas = list(r.get("columnas") or [])
        alto = gb > pi.GB_AVISO_POR_VUELTA
        items = [{"nivel": "aviso" if alto else "ok",
                  "texto": f"Cada vuelta lee {gb:.2f} GB de BigQuery (unos {gb * vueltas:.0f} GB al día con {vueltas} "
                           f"vueltas)." + (" Es bastante: filtra antes o pide menos columnas." if alto else "")}]
        if columnas:
            items += pi.revisar_columnas(columnas, con_rutas=bool(rutas))
        else:
            items.append({"nivel": "aviso", "texto": "BigQuery no dijo qué columnas trae: se revisan con «Probar con datos»."})
        items += pi.revisar_texto_consulta(sql)
        if not campana and not rutas:
            items.append({"nivel": "aviso", "texto": "Falta la campaña destino (o un destino por operación) para "
                                                     "saber quién ya está en ella."})
        salida = {"ok": True, "valida": not any(i["nivel"] == "error" for i in items), "gb": round(gb, 3),
                  "vueltas": vueltas, "items": items, "columnas": [n for n, _ in columnas]}
        if d.get("probar") and salida["valida"]:
            salida["prueba"] = _probar_consulta(sql, d, rutas, campana, gb, sin_esquema=not columnas)
        return jsonify(salida)

    @app.route("/api/ivr/puente")
    def ivr_puente_lista():
        """
        Los puentes de este PC (app.db, al instante) y los de los otros PCs (BigQuery, puentes_bq.py,
        con hasta un minuto de retraso), cada uno con su copia y los cambios pedidos entre PCs de los
        últimos días. Si BigQuery falla, la página sigue con los de este PC.
        """
        import programaciones_remoto as pr
        import puentes_bq
        ahora = _ahora()
        copia = _copia() if _copia else ""
        puentes = [_a_dict(p) for p in PuenteIvr.query.order_by(PuenteIvr.id).all()]
        for p in puentes:
            p.update(copia=copia, propia=True, remota=False, reportado="")
        pcs, avisos, ordenes = [], [], {}
        client = None
        if _copia and _bq:
            try:
                client = _bq()
                otros = puentes_bq.leer_otros(client, copia, ahora) if client is not None else None
            except Exception as exc:
                logger.warning(f"Puente en vivo: no se pudieron leer los puentes de los otros PCs ({exc})")
                avisos.append(f"No se pudieron leer los puentes de los otros PCs: {exc}")
                otros = None
            if otros:
                for p in otros["puentes"]:
                    puentes.append(dict(p))
                for nombre in sorted({p["copia"] for p in otros["puentes"]}):
                    latido = otros["copias"].get(nombre)
                    pcs.append({"copia": nombre, "latido": puentes_bq.latido_texto(latido),
                                "sin_reportar": puentes_bq.sin_reportar(latido, ahora)})
            try:
                ordenes = pr.leer_recientes(client, ahora) if client is not None else {}
            except Exception as exc:
                logger.warning(f"Puente en vivo: no se pudieron leer los cambios pedidos entre PCs ({exc})")
        for p in puentes:
            p["ordenes"] = _ordenes_de(ordenes, p["copia"], p["id"])
        return jsonify({"puentes": puentes, "copia": copia, "pcs": pcs, "avisos": avisos,
                        "ahora": ahora.strftime("%H:%M:%S")})

    @app.route("/api/ivr/puente", methods=["POST"])
    def ivr_puente_guardar():
        d = request.get_json(silent=True) or {}
        pid = str(d.get("id") or "").strip()
        if pid and not pid.isdigit():
            return jsonify({"ok": False, "message": "Ese puente no existe."}), 404
        return _guardar_puente(d, int(pid) if pid else None)

    @app.route("/api/ivr/puente/<int:puente_id>/editar", methods=["POST"])
    def ivr_puente_editar(puente_id):
        """Editar con el id en la ruta: lo que aplica una orden pedida desde otro PC."""
        return _guardar_puente(request.get_json(silent=True) or {}, puente_id)

    @app.route("/api/ivr/puente/remoto/accion", methods=["POST"])
    def ivr_puente_remoto_accion():
        """Pausar/Activar, Correr ahora o Eliminar un puente de otro PC (orden que ese PC aplica)."""
        d = request.get_json(silent=True) or {}
        accion = str(d.get("accion") or "")
        if accion not in ACCIONES_REMOTAS:
            return jsonify({"ok": False, "message": "Acción inválida."}), 400
        try:
            p, motivo, otros = _puente_remoto(str(d.get("copia") or ""), d.get("id"))
        except Exception as exc:
            return jsonify({"ok": False, "message": f"No se pudo leer de BigQuery: {exc}"}), 500
        if motivo:
            return jsonify({"ok": False, "message": motivo}), 409
        texto = ACCIONES_REMOTAS[accion]
        if accion == "activo":
            cuerpo = {"activo": bool(d.get("activo"))}
            texto = "Activar" if cuerpo["activo"] else "Pausar"
        else:   # correr: en segundo plano, para no frenar las demás órdenes de ese PC
            cuerpo = {"fondo": True} if accion == "correr" else {}
        return _pedir(p, otros, texto, f"/api/ivr/puente/{p['id']}/{accion}", cuerpo)

    @app.route("/api/ivr/puente/remoto/editar", methods=["POST"])
    def ivr_puente_remoto_editar():
        """Guardar del formulario para un puente de otro PC: se revisa aquí y ese PC lo aplica (orden)."""
        d = request.get_json(silent=True) or {}
        cuerpo = d.get("cuerpo")
        if not isinstance(cuerpo, dict):
            return jsonify({"ok": False, "message": "Pedido de edición inválido."}), 400
        if len(json.dumps(cuerpo, ensure_ascii=False)) > 200_000:
            return jsonify({"ok": False, "message": "El cambio es demasiado grande para enviarlo a otro PC."}), 400
        try:
            p, motivo, otros = _puente_remoto(str(d.get("copia") or ""), d.get("id"))
        except Exception as exc:
            return jsonify({"ok": False, "message": f"No se pudo leer de BigQuery: {exc}"}), 500
        if motivo:
            return jsonify({"ok": False, "message": motivo}), 409
        # Lo mismo que revisará ese PC, para avisar ya y no un minuto después.
        datos = _datos_formulario(cuerpo)
        faltan = pi.validar_puente(datos)
        if faltan:
            return jsonify({"ok": False, "message": "Falta " + "; ".join(faltan) + "."}), 400
        nota = ""
        if datos["fuente"] == pi.FUENTE_CONSULTA and _estimar_consulta:
            try:
                gb = float(_estimar_consulta(datos["consulta_sql"]))
            except Exception as exc:
                return jsonify({"ok": False, "message": "La consulta no sirve: " + pi.explicar_error_bigquery(str(exc), datos["consulta_sql"])["texto"] + " Usa «Revisar consulta» para ver dónde."}), 400
            nota = f" Cada vuelta leerá {gb:.2f} GB de BigQuery."
        cuerpo = {**cuerpo, "id": p["id"]}
        return _pedir(p, otros, "Editar", f"/api/ivr/puente/{p['id']}/editar", cuerpo, nota)

    @app.route("/api/ivr/puente/<int:puente_id>/activo", methods=["POST"])
    def ivr_puente_activo(puente_id):
        p = db.session.get(PuenteIvr, puente_id)
        if not p:
            return jsonify({"ok": False, "message": "Ese puente ya no existe."}), 404
        p.activo = bool((request.get_json(silent=True) or {}).get("activo"))
        db.session.commit()
        agendar(p)
        if p.activo:   # primera vuelta enseguida, sin esperar los N minutos
            scheduler.add_job(correr_vuelta, trigger=DateTrigger(run_date=datetime.now(TZ)), args=[p.id],
                              id=f"{_job_id(p.id)}_ya", replace_existing=True)
        return jsonify({"ok": True, "message": f"Puente «{p.nombre}» " + ("activado: la primera vuelta corre ya."
                                                                           if p.activo else "en pausa."),
                        "puente": _a_dict(p)})

    @app.route("/api/ivr/puente/<int:puente_id>/correr", methods=["POST"])
    def ivr_puente_correr(puente_id):
        p = db.session.get(PuenteIvr, puente_id)
        if not p:
            return jsonify({"ok": False, "message": "Ese puente ya no existe."}), 404
        if (request.get_json(silent=True) or {}).get("fondo"):
            # Pedido desde otro PC: la vuelta arranca ya en segundo plano (puede tardar un minuto
            # leyendo EstaQ) y su resultado queda en la tarjeta.
            if puente_id in _corriendo:
                return jsonify({"ok": False, "message": "Ya hay una vuelta de este puente en curso."}), 409
            scheduler.add_job(correr_vuelta, trigger=DateTrigger(run_date=datetime.now(TZ)), args=[p.id],
                              kwargs={"manual": True}, id=f"{_job_id(p.id)}_ya", replace_existing=True)
            return jsonify({"ok": True, "message": f"La vuelta del puente «{p.nombre}» arrancó: su resultado "
                                                   "queda en la tarjeta en un minuto."})
        resultado = correr_vuelta(puente_id, manual=True)
        p = db.session.get(PuenteIvr, puente_id)
        db.session.refresh(p)
        return jsonify({"ok": not (p.ultimo_error or "").strip(), "message": resultado, "puente": _a_dict(p)})

    @app.route("/api/ivr/puente/<int:puente_id>/eliminar", methods=["POST"])
    def ivr_puente_eliminar(puente_id):
        p = db.session.get(PuenteIvr, puente_id)
        if not p:
            return jsonify({"ok": False, "message": "Ese puente ya no existe."}), 404
        p.activo = False
        agendar(p)
        _reanudar_pendiente.pop(p.id, None)
        nombre = p.nombre
        # Sin sus enviados: SQLite puede reusar el id y otro puente heredaría el "ya enviado hoy".
        PuenteIvrEnviado.query.filter_by(puente_id=p.id).delete()
        db.session.delete(p)
        db.session.commit()
        return jsonify({"ok": True, "message": f"Puente «{nombre}» eliminado."})

    @app.route("/api/ivr/puente/prueba-api", methods=["POST"])
    def ivr_puente_prueba_api():
        """Una tarea REAL al teléfono que escribe quien prueba (el suyo), para ver la respuesta de la API."""
        from services import estaq_api
        d = request.get_json(silent=True) or {}
        tel = pi.tel10(d.get("telefono"))
        destino = (pi.ids_de_texto(d.get("campana_destino")) or [""])[0]
        if not tel or not destino:
            return jsonify({"ok": False, "message": "Escribe tu celular (10 dígitos) y la campaña destino."}), 400
        if es_copia_prueba():
            return jsonify({"ok": False, "message": "Copia de prueba: no se llama la API."}), 409
        try:
            r = estaq_api.agregar_registros(destino, pi.armar_data(
                [{"contacto": "PRUEBA_OMNIC", "telefono": tel, "nombre": "PRUEBA OMNIC"}],
                int(_ahora().strftime("%H%M%S")), oblig="OMNIC_PRUEBA"))
        except estaq_api.EstaqApiError as exc:
            return jsonify({"ok": False, "message": str(exc)}), 502
        ok = pi.respuesta_ok(r["status"], r["texto"])
        registro_logs.registrar_envio("IVR", "ENVIADO" if ok else "ERROR", campana=f"Prueba API EstaQ → campaña {destino}",
                                      clientes={"enviados": 1 if ok else 0},
                                      datos={"Respuesta": f"HTTP {r['status']}"})
        return jsonify({"ok": ok, "message": f"HTTP {r['status']}: {r['texto'] or '(sin texto)'}"})

    scheduler.add_job(_recargar, trigger=DateTrigger(run_date=datetime.now(TZ)), id="puente_ivr_recargar",
                      replace_existing=True)
