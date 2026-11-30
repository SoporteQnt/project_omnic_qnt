"""
puente_ivr_web.py — Marcador › Puente en vivo: pantalla, rutas y job de cada puente (bcrodriguez 22/11/2026).

Reglas en puente_ivr.py (puras). Aquí:
  - Job puente_ivr_<id> (IntervalTrigger cada_minutos) para cada puente activo; al arrancar se
    vuelven a agendar los activos. Pausar o eliminar quita el job.
  - Cada vuelta: horario de contacto (horario_contacto) y franja propia → un solo PC por puente
    (programaciones_dueno, como las programaciones) → sesión de EstaQ sin esperar
    (SESION_UNICA: si está ocupada con un cargue, la vuelta se salta y corre en la siguiente) →
    registros de las campañas de origen → positivos nuevos del día → API Solati_MarcadorAdd en
    lotes → PuenteIvrEnviado + logs/envios → si la campaña destino está pausada (así amanece),
    se reanuda con el enlace de EstaQ (_reanudar_destino).
  - Fuente «consulta generadora» (jtortiz 30/11/2026): la vuelta corre la consulta en BigQuery
    (leer_consulta = mismos filtros de Enviar), lee «Ver Teléfonos» de la campaña destino y envía
    solo a quien no está en ella (ni en su cargue de Omnic, ni enviado hoy por el puente). El envío
    y la reanudación de la destino son los mismos de la fuente IVR (_enviar_y_cerrar).
  - Copia de prueba: no lee EstaQ ni llama la API (registra BLOQUEADO).
  - Nunca dos vueltas del mismo puente a la vez.

Se instala desde app.py con puente_ivr_web.instalar(app, otro_pc=_otro_pc_la_corre,
leer_consulta=…, estimar_consulta=…).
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
# Puentes que enviaron registros pero no se pudo revisar si su campaña destino estaba pausada
# (EstaQ ocupado o un error): la siguiente vuelta lo revisa aunque no traiga positivos nuevos.
_reanudar_pendiente = set()
_candado = threading.Lock()
_app = None
_otro_pc = None
_leer_consulta = None      # sql → resultado de validar_registros_ivr (o None si no trajo filas)
_estimar_consulta = None   # sql → GB que lee (dry run; lanza si no es una consulta de lectura)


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


def _a_dict(p) -> dict:
    hoy = _ahora().date()
    enviados = PuenteIvrEnviado.query.filter_by(puente_id=p.id, dia=hoy).count()
    job = scheduler.get_job(_job_id(p.id))
    return {
        "id": p.id, "nombre": p.nombre, "fuente": pi.fuente_de(p.fuente), "consulta_sql": p.consulta_sql or "",
        "origen_ids": p.origen_ids or "", "origen_nombre": p.origen_nombre or "",
        "campana_destino": p.campana_destino, "resultados": _resultados(p), "cada_minutos": p.cada_minutos,
        "hora_inicio": p.hora_inicio or "", "hora_fin": p.hora_fin or "", "max_por_vuelta": p.max_por_vuelta,
        "activo": bool(p.activo), "enviados_hoy": enviados,
        "ultima_vuelta": p.ultima_vuelta.strftime("%Y-%m-%d %H:%M:%S") if p.ultima_vuelta else "",
        "resumen_vuelta": p.resumen_vuelta or "", "ultimo_error": p.ultimo_error or "",
        "ultima_respuesta": p.ultima_respuesta or "",
        "proxima": job.next_run_time.astimezone(TZ).strftime("%H:%M:%S") if job and job.next_run_time else "",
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


def _reanudar_destino(p) -> tuple:
    """
    La campaña destino amanece pausada y lo que agrega la API no se marca hasta que alguien la
    reanude. Después de enviarle registros: si está «Pausada», se reanuda con el mismo enlace del
    listado de EstaQ (Pausa=N lleva el estado final: repetirlo no la vuelve a pausar) y se lee el
    listado otra vez para confirmarlo. Programada o Terminada no se tocan.
    Devuelve (nota para el resumen, error o None).
    """
    from services.estaq_service import EstaqClient, SESION_UNICA
    _reanudar_pendiente.add(p.id)
    if not SESION_UNICA.acquire(timeout=20):
        return "campaña destino sin revisar (EstaQ ocupado): se revisa en la siguiente vuelta", None
    try:
        cliente = EstaqClient()
        cliente.login()
        estado, campana = pi.estado_destino(cliente.campanas_detalle(), p.campana_destino)
        if estado == "reanudar":
            mensaje = cliente.accion_campana(campana, "pausa")
            estado, campana = pi.estado_destino(cliente.campanas_detalle(), p.campana_destino)
            _reanudar_pendiente.discard(p.id)
            if estado != "marcando":
                return "", (f"EstaQ no reanudó la campaña destino #{p.campana_destino}"
                            + (f" (sigue «{campana['estado']}»)" if campana else "")
                            + (f": {mensaje}" if mensaje else "."))
            log_activity(f"▶️ Puente en vivo #{p.id} '{p.nombre}': campaña destino #{p.campana_destino} "
                         f"estaba pausada y se reanudó.")
            return "campaña destino reanudada (estaba pausada)", None
        _reanudar_pendiente.discard(p.id)
        if estado == "no_esta":
            return f"la campaña destino #{p.campana_destino} no aparece en el listado de EstaQ de hoy", None
        if estado == "otro":
            return f"la campaña destino está «{campana['estado']}» (no se toca)", None
        return "", None
    except Exception as exc:
        logger.exception(f"Puente IVR #{p.id}: error revisando la campaña destino")
        return "", f"No se pudo revisar si la campaña destino está pausada: {exc}"
    finally:
        SESION_UNICA.release()


def _vuelta(puente_id, manual):
    from horario_contacto import motivo_fuera_de_horario
    from services.estaq_service import EstaqClient, SESION_UNICA
    from services import estaq_api

    p = db.session.get(PuenteIvr, puente_id)
    if not p or (not p.activo and not manual):
        return "El puente no está activo."
    ahora = _ahora()
    etiqueta = f"Puente en vivo #{p.id} '{p.nombre}' → campaña {p.campana_destino}"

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

    # Sesión de EstaQ: si está ocupada (un cargue o el En vivo), se salta esta vuelta.
    if not SESION_UNICA.acquire(timeout=20):
        _guardar(p, resumen="EstaQ ocupado con otra tarea: esta vuelta se saltó, corre en la siguiente.")
        return p.resumen_vuelta
    inicio = _ahora()
    try:
        cliente = EstaqClient()
        cliente.login()
        listado = cliente.listado_campanas() if (p.origen_nombre or "").strip() else []
        origenes = pi.campanas_origen(p.origen_ids, p.origen_nombre, listado, p.campana_destino)
        if not origenes:
            _guardar(p, resumen="No hay campañas de origen hoy (revisa los IDs o el texto del nombre).")
            return p.resumen_vuelta
        positivos, leidos = [], 0
        resultados = _resultados(p)
        for cid in origenes:
            registros = cliente.registros_campana(cid)
            leidos += len(registros)
            positivos += pi.positivos_de_registros(registros, resultados, cid)
    finally:
        SESION_UNICA.release()

    # Un cliente en dos campañas de origen: una vez.
    unicos, vistos = [], set()
    for x in positivos:
        if x["clave"] not in vistos:
            vistos.add(x["clave"])
            unicos.append(x)
    hoy = ahora.date()
    nuevos, ya = pi.quitar_enviados(unicos, _enviados_hoy(p.id, hoy))
    nuevos = nuevos[:max(1, int(p.max_por_vuelta or pi.MAX_POR_VUELTA_DEFECTO))]
    if not nuevos:
        resumen = pi.resumen_vuelta(len(origenes), leidos, len(unicos), ya, 0, 0)
        error = None
        if p.id in _reanudar_pendiente:   # la vuelta anterior no pudo revisar la destino
            nota, error = _reanudar_destino(p)
            resumen += f"; {nota}" if nota else ""
        _guardar(p, resumen=resumen, error=error)
        if error:
            log_activity(f"❌ {etiqueta}: {error}", "ERROR")
        return resumen

    return _enviar_y_cerrar(
        p, nuevos, hoy, ahora, inicio, etiqueta,
        lambda env, err: pi.resumen_vuelta(len(origenes), leidos, len(unicos), ya, env, err),
        clientes={"positivos": len(unicos), "ya enviados hoy": ya},
        datos_log={"Campañas origen": ", ".join(origenes)}, que="positivo(s)")


def _enviar_y_cerrar(p, nuevos, hoy, ahora, inicio, etiqueta, armar_resumen, clientes, datos_log, que):
    """
    Envía «nuevos» a la campaña destino con Solati_MarcadorAdd en lotes, los anota en
    PuenteIvrEnviado, reanuda la destino si está pausada y deja el resumen, el log de envíos y la
    actividad. Igual para las dos fuentes. El POST nunca se repite: un POST repetido duplica tareas.
    """
    from services import estaq_api
    enviados, errores, respuesta, error = 0, 0, "", None
    consecutivo = int(_ahora().strftime("%H%M%S")) * 1000
    for lote in pi.lotes(nuevos):
        try:
            r = estaq_api.agregar_registros(p.campana_destino, pi.armar_data(lote, consecutivo + enviados + errores))
        except estaq_api.EstaqApiError as exc:
            errores += len(lote)
            error = str(exc)
            break   # sin la API no tiene sentido seguir con los demás lotes
        respuesta = f"HTTP {r['status']}: {r['texto']}"
        if not pi.respuesta_ok(r["status"], r["texto"]):
            errores += len(lote)
            error = f"La API respondió {respuesta[:300]}"
            break
        for x in lote:
            db.session.add(PuenteIvrEnviado(puente_id=p.id, dia=hoy, clave=x["clave"],
                                            campana_origen=x["campana"], estado=x["estado"][:60]))
        db.session.commit()
        enviados += len(lote)

    # Lo enviado no se marca si la destino está pausada (así amanece): se reanuda.
    nota, error_destino = _reanudar_destino(p) if enviados or p.id in _reanudar_pendiente else ("", None)
    resumen = armar_resumen(enviados, errores)
    resumen += f"; {nota}" if nota else ""
    errores_texto = " | ".join(e for e in (error, error_destino) if e) or None
    _guardar(p, resumen=resumen, error=errores_texto, respuesta=respuesta or None)
    datos_log = {**datos_log, "Vuelta": ahora.strftime("%H:%M")}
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


def _vuelta_consulta(p, ahora, etiqueta):
    """
    Fuente «consulta generadora»: corre la consulta (BigQuery, filtros de Enviar), lee quiénes ya
    están en la campaña destino («Ver Teléfonos» de EstaQ + el cargue de Omnic) y envía el resto.
    Si no se puede leer la destino, no se envía nada (se duplicarían tareas).
    """
    from services.estaq_service import EstaqClient, SESION_UNICA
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

    if not SESION_UNICA.acquire(timeout=20):
        _guardar(p, resumen="EstaQ ocupado con otra tarea: esta vuelta se saltó, corre en la siguiente.")
        return p.resumen_vuelta
    try:
        cliente = EstaqClient()
        cliente.login()
        registros_destino = cliente.registros_campana(p.campana_destino)
    except Exception as exc:
        logger.exception(f"Puente IVR #{p.id}: no se pudo leer la campaña destino")
        _guardar(p, error=f"No se pudo leer la campaña destino #{p.campana_destino} en EstaQ: {exc}. "
                          f"No se envió nada.")
        return p.ultimo_error
    finally:
        SESION_UNICA.release()

    destino = pi.en_destino(registros_destino, _cargados_en_destino(p.campana_destino))
    candidatos, en_campana = pi.nuevos_de_consulta(v["registros"], v["telefono_col"], destino)
    hoy = ahora.date()
    nuevos, ya = pi.quitar_enviados(candidatos, _enviados_hoy(p.id, hoy))
    nuevos = nuevos[:max(1, int(p.max_por_vuelta or pi.MAX_POR_VUELTA_DEFECTO))]
    filas, validos = v.get("total_consulta", 0), len(v["registros"])
    if not nuevos:
        resumen = pi.resumen_vuelta_consulta(filas, validos, en_campana, ya, 0, 0)
        error = None
        if p.id in _reanudar_pendiente:
            nota, error = _reanudar_destino(p)
            resumen += f"; {nota}" if nota else ""
        _guardar(p, resumen=resumen, error=error)
        return resumen
    return _enviar_y_cerrar(
        p, nuevos, hoy, ahora, inicio, etiqueta,
        lambda env, err: pi.resumen_vuelta_consulta(filas, validos, en_campana, ya, env, err),
        clientes={"filas consulta": filas, "marcables": validos, "ya en la campaña": en_campana,
                  "ya enviados hoy": ya},
        datos_log={"Fuente": "consulta generadora"}, que="cliente(s) nuevo(s)")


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
        "resultados": [str(r).strip() for r in (d.get("resultados") or []) if str(r).strip()],
        "cada_minutos": d.get("cada_minutos"),
        "hora_inicio": str(d.get("hora_inicio") or "").strip(),
        "hora_fin": str(d.get("hora_fin") or "").strip(),
        "max_por_vuelta": d.get("max_por_vuelta") or pi.MAX_POR_VUELTA_DEFECTO,
    }


def instalar(app, otro_pc=None, leer_consulta=None, estimar_consulta=None):
    global _app, _otro_pc, _leer_consulta, _estimar_consulta
    _app, _otro_pc = app, otro_pc
    _leer_consulta, _estimar_consulta = leer_consulta, estimar_consulta

    @app.route("/ivr/puente")
    def ivr_puente_pagina():
        from services import estaq_api
        return render_template("ivr/puente.html", resultados_opciones=pi.RESULTADOS_OPCIONES,
                               resultados_defecto=pi.RESULTADOS_DEFECTO, cada_opciones=pi.CADA_MINUTOS_OPCIONES,
                               cada_consulta_opciones=pi.CADA_MINUTOS_CONSULTA_OPCIONES,
                               cada_consulta_defecto=pi.CADA_MINUTOS_CONSULTA_DEFECTO,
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

    @app.route("/api/ivr/puente")
    def ivr_puente_lista():
        return jsonify({"puentes": [_a_dict(p) for p in PuenteIvr.query.order_by(PuenteIvr.id).all()],
                        "ahora": _ahora().strftime("%H:%M:%S")})

    @app.route("/api/ivr/puente", methods=["POST"])
    def ivr_puente_guardar():
        d = request.get_json(silent=True) or {}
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
                return jsonify({"ok": False, "message": f"La consulta no sirve: {exc}"}), 400
            vueltas = 11 * 60 // int(datos["cada_minutos"])   # ~11 h de horario de contacto
            nota_gb = (f" Cada vuelta lee {gb:.2f} GB de BigQuery (unos {gb * vueltas:.0f} GB al día "
                       f"con {vueltas} vueltas).")
        p = db.session.get(PuenteIvr, int(d["id"])) if d.get("id") else PuenteIvr(usuario=registro_logs.usuario_sesion())
        if d.get("id") and not p:
            return jsonify({"ok": False, "message": "Ese puente ya no existe."}), 404
        p.fuente = datos["fuente"]
        p.consulta_sql = datos["consulta_sql"] or None
        for campo in ("nombre", "origen_ids", "origen_nombre", "campana_destino", "hora_inicio", "hora_fin"):
            setattr(p, campo, datos[campo] or None if campo not in ("nombre", "campana_destino") else datos[campo])
        p.resultados = json.dumps(datos["resultados"], ensure_ascii=False)
        p.cada_minutos = int(datos["cada_minutos"])
        p.max_por_vuelta = max(1, min(5000, int(datos["max_por_vuelta"])))
        if not d.get("id"):
            db.session.add(p)
        db.session.commit()
        agendar(p)
        return jsonify({"ok": True, "message": f"Puente «{p.nombre}» guardado.{nota_gb}", "puente": _a_dict(p)})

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
        if not db.session.get(PuenteIvr, puente_id):
            return jsonify({"ok": False, "message": "Ese puente ya no existe."}), 404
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
