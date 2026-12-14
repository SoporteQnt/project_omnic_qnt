from datetime import datetime, date, timezone,timedelta
from flask import jsonify, render_template, request, send_from_directory, send_file
from uuid import uuid4
import io

# Carpeta logs/ (registro_logs.py): copia la consola y los errores a .txt desde
# la primera línea, para que el archivo muestre lo mismo que la consola.
import registro_logs
registro_logs.instalar()

# Copia de prueba (WOLKVOX_COPIA_PRUEBA=1): revisa carpeta y puerto ANTES de
# importar backend, que arranca el scheduler, la base de datos y BigQuery. Si
# la carpeta no es la de esta copia o el puerto es 5000, termina aquí.
from modo_prueba import proteger_arranque_copia_prueba
proteger_arranque_copia_prueba(__file__)

from excel_report_builder import build_wolkvox_excel, _safe_filename
from wolkvox_filtros import (
    filtrar_duplicados, normalizar_telefono, cargar_blacklist_tutelas,
    ErrorTutelas, aplicar_tutelas_a_registro, telefono_bloqueado, digitos_telefono,
    telefono_sin_prefijo, REGEX_SIN_PREFIJO_BQ,
)
from wolkvox_programaciones import (
    motivo_para_no_intentar, registrar_intento, registrar_exito, registrar_fallo,
    mensaje_de_resultado_fallido, estado_al_cerrar_simple, reiniciar_intentos,
    intentos_de_hoy, normalizar_tipo_campana, llego_a_cargar, estado_para_mostrar,
)
import json
import requests
import re
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
import pandas as pd

import pytz
COLOMBIA_TZ = pytz.timezone("America/Bogota")

from datetime import datetime, timedelta
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger
from backend import (
    _obtener_token_servidor, app, db, scheduler, execute_pending_tasks, LOG_FILE,
    get_authorization_headers, load_config, CONFIG, logger,
    log_task, log_gui_action, read_recent_log_lines,
    cleanup_old_log_files, reschedule_campaign_check_job,
    reschedule_console_message_job, DOWNLOAD_FOLDER,
    log_activity,
)
# Login, perfiles (Admin / Analítica / Comercial) y registro de acciones: protege
# todas las rutas desde un solo lugar (ver usuarios.py).
import usuarios
usuarios.instalar(app)


@app.route("/api/registro/aviso-pantalla", methods=["POST"])
def registro_aviso_pantalla():
    """Avisos de advertencia o error que una pantalla le mostró a la persona (showToast):
    quedan en logs/ con quién y en qué página, aunque la pantalla no haya llamado al servidor."""
    datos = request.get_json(silent=True) or {}
    registro_logs.registrar_aviso_pantalla(
        usuario=registro_logs.usuario_sesion(), pagina=str(datos.get("pagina") or ""),
        mensaje=str(datos.get("mensaje") or ""), tipo=str(datos.get("tipo") or "warning")[:10])
    return ("", 204)
# Usuarios compartidos entre PC (tabla Temporal.Omnic_Usuarios): al arrancar y cada minuto.
import usuarios_bq
from apscheduler.triggers.date import DateTrigger as _DateTriggerUsuarios
from datetime import datetime as _dt_usuarios, timedelta as _td_usuarios
scheduler.add_job(usuarios_bq.sincronizar, trigger=_DateTriggerUsuarios(run_date=_dt_usuarios.now() + _td_usuarios(seconds=3)),
                  args=[app, "arranque"], id="usuarios_sync_arranque", replace_existing=True)
scheduler.add_job(usuarios_bq.sincronizar, "interval", seconds=60, args=[app], id="usuarios_sync",
                  replace_existing=True, max_instances=1, coalesce=True)

from general_params import load_general_parameters, save_general_parameters
from conexion_bigquery import get_bigquery_client
from bigquery import (
    escribir_resultados_campana, count_query_results,
    fetch_sms_query_rows, sync_campaigns_to_bigquery, validate_query_columns
)
from consulta_segura import ConsultaNoPermitida, validar_consulta_lectura, verificar_consulta_lectura
from services.sms_service import (
    SCHEDULE_TABLE, SMS_LOG_TABLE, SmsServiceError, aplicar_validaciones,
    enviar_sms_desde_filas, guardar_programacion, leer_bulkids_guardados, preview_sms,
    verificar_lista_negra, limpiar_numero, obtener_lista_negra,
)

from campaigns import (
    list_campaigns, get_campaign, get_all_campaigns, create_campaign,
    update_campaign, delete_campaign, has_pending_campaigns_for_server,
    TIPO_CAMPANA_OPTIONS, TIPO_CAMPANA_CON_FLUJO, validate_tipo_campana,
)
from servers import (
    load_servers, save_server, get_server, delete_server,
    get_server_url_prefix, get_config_servidor_default,
)
from flujos_proceso import (
    load_flujos_proceso, get_flujo, save_flujo, delete_flujo,
    list_flujos_by_server, validate_flujo_for_campaign,
)
from apis import (
    load_apis, save_api, get_api, delete_api, ensure_demo_api,
    is_system_api, HTTP_METHODS, validate_http_metodo, normalize_http_metodo,
)
from api_runner import (
    list_handler_files, invoke_handler, extract_url_placeholders,
    build_request_body_preview, build_request_headers_preview,
    build_request_url_preview,
)
from server_apis import load_assignment_matrix, set_server_api_active
from dashboard import get_dashboard_data, refresh_dashboard_from_wolkvox
from auto_campaign_executor import (
    is_auto_campaign_running,
    request_stop_auto_campaign,
    start_auto_campaign_async,
    fetch_data_from_bigquery,
    _get_token,
    _get_base_url_wolkvox,
)
from database import db, ProgramacionSms, init_db
from auto_campaigns import (
    create_auto_campaign,
    delete_auto_campaign,
    get_auto_campaign,
    list_auto_campaigns,
    list_execution_logs,
    parse_auto_campaign_id,
    update_auto_campaign,
)
from services.email_client import EmailClient, EmailClientError
from services.email_service import (
    EMAIL_LOG_TABLE, EmailServiceError, detectar_columna_email,
    construir_contenido, preview_email, guardar_email_log, extraer_variables,
    filtrar_destinatarios, enviar_campana_email,
)
import logging
from database import db, ProgramacionSms
# ==================== CONFIGURACIÓN GLOBAL ====================
PROJECT_ID = "capable-arbor-209819"
bq_client = None
import os




_EXCEL_CACHE = {} 



OPERADORES_SMS = [
    "HELLO_BPO",
    "QNT_RBK_2",
    "MORACERO_CD2",
    "QNT_RBK_1.2",
    "AVALOGIC",
    "DIGITAL_MONTOS_BAJOS",
    "DIGITAL_ESPECIAL",
    "PAZ_SALVO",
    "MANTENIMIENTO_DIGITAL",
    "DIGITAL_1",
    "QNT_PERSONA_JURIDICA",
    "QNT_JUD",
    "MANTENIMIENTO-QNT",
    "DIGITAL_2",
    "GRADUADOS",
    "QNT_OPERADOR_ESPECIAL",
    "GENNIALS_BPO_CD",
    "QNT_COBRO",
    "QNT_COBRO_2",
    "CyC",
    "AyS",
    "VICBRA",
    "MORACERO_CD",
    "QNT_FALLECIDOS",
    "QNT_RECAUDO",
    "QNT_RBK_1.1",
    "SATELITE_1",
    "MANTENIMIENTO-QNT-MORAS-ALTAS",
    "MANTENIMIENTO-ESP-QNT",
    "VENTAS_TERCEROSJUD"
]


#==================== CONFIGURACIÓN DE LOGS ====================
# =============== Logger De Programcion Robots 
ruta_log = os.path.abspath("Programacion_Robot_simple.log")

logger_programacion = logging.getLogger("Programacion_Robot_simple")

logger_programacion.setLevel(logging.INFO)

handler_programacion = logging.FileHandler(
    ruta_log,
    encoding="utf-8"
)

formatter_programacion = logging.Formatter(
    '%(asctime)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)

handler_programacion.setFormatter(formatter_programacion)

logger_programacion.addHandler(handler_programacion)

logger_programacion.propagate = False


#================ Logger De Programcion SMS ========================
ruta_log = os.path.abspath("Programacion_sms.log")

logger_sms = logging.getLogger("Programacion_sms")

logger_sms.setLevel(logging.INFO)

handler_sms = logging.FileHandler(
    ruta_log,
    encoding="utf-8"
)

formatter_sms = logging.Formatter(
    '%(asctime)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)

handler_sms.setFormatter(formatter_sms)

logger_sms.addHandler(handler_sms)

logger_sms.propagate = False


 #==================== PÁGINAS PRINCIPALES ====================

@app.context_processor
def _endpoint_actual():
    """Página actual para marcar el enlace activo de la barra lateral."""
    from flask import has_request_context
    # Los jobs del scheduler también renderizan plantillas, sin petición web.
    return {"current_endpoint": (request.endpoint or "") if has_request_context() else ""}


@app.context_processor
def _tema_temporada():
    """Tema de temporada (Halloween) para los logos; ver temporada.py."""
    import backend
    import temporada
    hoy = datetime.now(pytz.timezone("America/Bogota")).date()
    return {"tema_temporada": temporada.tema_activo(hoy, backend.CONFIG.get("tema_temporada"))}


@app.route("/")
def index():
    """Inicio: resumen del día por canal. Los datos los trae la página desde las
    APIs de cada tablero (no consulta nada aquí)."""
    return render_template("inicio.html")


@app.route("/campanas-en-vivo")
def campanas_en_vivo_pagina():
    """Antes era el inicio: campañas de Wolkvox de hoy, servidores y llamadas por minuto."""
    stats = get_dashboard_data()
    return render_template("index.html", **stats)


@app.route('/reports')
def reports_index():
    default_server = get_config_servidor_default() or ""
    today = date.today()
    return render_template(
        "report_download.html",
        default_server=default_server,
        default_start=today.strftime("%Y-%m-%d"),
        default_end=today.strftime("%Y-%m-%d")
    )


@app.route('/reports/download', methods=['POST'])
def reports_download():
    data = request.form or request.get_json() or {}
    server = (data.get('server') or '').strip()
    date_ini = (data.get('date_ini') or '').strip()
    date_end = (data.get('date_end') or '').strip()

    date_ini_ts = _to_wolkvox_ts(date_ini, is_end=False)
    date_end_ts = _to_wolkvox_ts(date_end, is_end=True)

    if not date_ini or not date_end:
        return jsonify({'success': False, 'message': 'Se requieren date_ini y date_end.'}), 400
    if not server:
        return jsonify({'success': False, 'message': 'El parámetro server es obligatorio.'}), 400

    # Copia de prueba: el reporte CDR es de toda la instancia (todas sus
    # campañas), no de una campaña concreta → bloqueado.
    from modo_prueba import motivo_bloqueo_solo_lectura_global
    motivo_copia = motivo_bloqueo_solo_lectura_global("el reporte CDR de toda la instancia")
    if motivo_copia:
        logger.warning(f"🧪 {motivo_copia} (reporte CDR)")
        return jsonify({'success': False, 'message': motivo_copia}), 403

    try:
        srv = get_server(server)
    except Exception:
        srv = None

    if srv:
        prefix = (srv.get('url') or '').strip().rstrip('/')
        base_url = prefix if prefix.lower().startswith('http') else f"https://wv{prefix}.wolkvox.com"
        url = f"{base_url}/api/v2/reports_manager.php?api=cdr_1&date_ini={date_ini_ts}&date_end={date_end_ts}"
    else:
        base_url = server.rstrip('/') if server.lower().startswith('http') else f"https://wv{server}.wolkvox.com"
        url = f"{base_url}/api/v2/reports_manager.php?api=cdr_1&date_ini={date_ini_ts}&date_end={date_end_ts}"

    try:
        headers = get_authorization_headers(server) or {}
        resp = requests.get(url, headers=headers, timeout=60)
    except Exception as e:
        return jsonify({'success': False, 'message': f'Error al conectar con Wolkvox: {e}'}), 500

    if resp.status_code != 200:
        return jsonify({'success': False, 'message': f'Wolkvox devolvió {resp.status_code}', 'text': resp.text[:500]}), 502

    try:
        data_json = resp.json()
        if isinstance(data_json, list):
            rows = data_json
        elif isinstance(data_json, dict):
            rows = data_json.get('data', data_json.get('files', [data_json]))
        else:
            rows = [{'raw': resp.text}]
    except Exception:
        rows = [{'raw': resp.text}]

    today_str = datetime.now(timezone.utc).replace(tzinfo=None).strftime('%Y%m%d')
    safe_server = _safe_filename(server or 'server')
    filename = f"1. Detalle de las llamadas.{today_str}-{safe_server}.xlsx"
    bio, _ = build_wolkvox_excel(rows=rows, filename=filename)

    return send_file(bio, as_attachment=True, download_name=filename,
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


@app.route("/reportes")
def reportes():
    load_config()
    servers_result = load_servers()
    servers = servers_result.get('servers', []) if servers_result.get('success') else []
    today = datetime.now(timezone.utc).replace(tzinfo=None).date()
    return render_template("reportes.html", servidor="", wolkvox_token="",
                          servers=servers, default_start=today.isoformat(), default_end=today.isoformat())


# ==================== POSITIVOS (COD_ACT 102) ====================
# Ver positivos.py: embudo robot cruzado con WolkvoxLog, un XLSX por grupo.

def _parametros_positivos():
    """Filtros de la petición: fechas, horas, operación y cargue (ValueError si no sirven)."""
    import positivos as _positivos
    hoy = datetime.now(COLOMBIA_TZ).date().isoformat()
    desde = (request.args.get("fecha_desde") or "").strip() or hoy
    hasta = (request.args.get("fecha_hasta") or "").strip() or desde
    desde, hasta, h_desde, h_hasta = _positivos.normalizar_filtros(
        desde, hasta,
        (request.args.get("hora_desde") or "").strip(),
        (request.args.get("hora_hasta") or "").strip(),
    )
    cargue_nombre = (request.args.get("cargue_nombre") or "").strip()
    cargue_id = (request.args.get("cargue_id") or "").strip() if cargue_nombre else ""
    return _positivos, {
        "fecha_desde": desde, "fecha_hasta": hasta,
        "hora_desde": h_desde, "hora_hasta": h_hasta,
        "cargue_id": cargue_id, "cargue_nombre": cargue_nombre,
        "operacion": (request.args.get("operacion") or "").strip(),
    }


@app.route("/positivos")
def positivos_pagina():
    from positivos import GRUPOS, MAX_CARGUES_COLOR
    return render_template(
        "positivos.html",
        grupos=GRUPOS,
        max_cargues=MAX_CARGUES_COLOR,
        fecha_hoy=datetime.now(COLOMBIA_TZ).date().isoformat(),
    )


@app.route("/api/positivos/cargues")
def positivos_cargues():
    try:
        _positivos, f = _parametros_positivos()
    except ValueError as e:
        return jsonify({"success": False, "message": str(e)}), 400
    try:
        cargues = _positivos.listar_cargues(get_bigquery_client(), f["fecha_desde"], f["fecha_hasta"])
        return jsonify({"success": True, "cargues": cargues})
    except Exception as e:
        logger.error(f"❌ Positivos: no se pudieron listar los cargues ({f}): {e}")
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/positivos/operaciones")
def positivos_operaciones():
    try:
        _positivos, f = _parametros_positivos()
    except ValueError as e:
        return jsonify({"success": False, "message": str(e)}), 400
    try:
        operaciones = _positivos.listar_operaciones(
            get_bigquery_client(), f["fecha_desde"], f["fecha_hasta"]
        )
        return jsonify({"success": True, "operaciones": operaciones,
                        "sin_operacion": _positivos.SIN_OPERACION})
    except Exception as e:
        logger.error(f"❌ Positivos: no se pudieron listar las operaciones ({f}): {e}")
        return jsonify({"success": False, "message": str(e)}), 500


# Registro de entregas: descargar un XLSX/ZIP marca esos contactos como
# entregados ese día; con "solo_nuevos=1" la consulta los quita.
def _entregados_rango(desde, hasta):
    from database import PositivoEntregado
    filas = (db.session.query(PositivoEntregado.fecha_dia, PositivoEntregado.contacto)
             .filter(PositivoEntregado.fecha_dia.between(desde, hasta)).all())
    return {(f, c) for f, c in filas}


def _ultima_entrega(desde, hasta):
    """Última descarga del rango: hora, cuántos contactos nuevos marcó y total entregado."""
    from database import PositivoEntregado
    from sqlalchemy import func
    q = db.session.query(PositivoEntregado).filter(PositivoEntregado.fecha_dia.between(desde, hasta))
    total = q.count()
    if not total:
        return {"total": 0}
    ultima = q.with_entities(func.max(PositivoEntregado.entregado_en)).scalar()
    return {
        "total": total,
        "hora": ultima.strftime("%Y-%m-%d %H:%M") if ultima else "",
        "positivos": q.filter(PositivoEntregado.entregado_en == ultima).count(),
    }


def _registrar_entrega(filas, archivo):
    """Guarda los contactos entregados; los que ya estaban ese día se ignoran."""
    from database import PositivoEntregado
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert
    if not filas:
        return 0
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None, microsecond=0)
    for fila in filas:
        fila.update(archivo=archivo, entregado_en=ahora)
    nuevos = 0
    # En bloques: SQLite tiene tope de variables por sentencia.
    for i in range(0, len(filas), 500):
        res = db.session.execute(
            sqlite_insert(PositivoEntregado).values(filas[i:i + 500])
            .on_conflict_do_nothing(index_elements=["fecha_dia", "contacto"])
        )
        nuevos += res.rowcount
    db.session.commit()
    return nuevos


def _ultima_llamada_cdr(_positivos, fecha):
    """Última llamada del CDR local; si la carpeta no se puede leer, None y sigue."""
    try:
        from bigquery_processor import BASE_DIR_DRIVE
        return _positivos.ultima_llamada_cdr(BASE_DIR_DRIVE, fecha)
    except Exception as e:
        logger.warning(f"⚠️ Positivos: no se pudo leer el CDR de {fecha}: {e}")
        return None


@app.route("/api/positivos/resumen")
def positivos_resumen():
    try:
        _positivos, f = _parametros_positivos()
    except ValueError as e:
        return jsonify({"success": False, "message": str(e)}), 400
    try:
        client = get_bigquery_client()
        df = _positivos.consultar_positivos(
            client, usar_cache=request.args.get("refrescar") != "1", **f,
        )
        ocultos = 0
        if request.args.get("solo_nuevos") == "1":
            df, ocultos = _positivos.quitar_entregados(
                df, _entregados_rango(f["fecha_desde"], f["fecha_hasta"])
            )
        return jsonify({
            "success": True,
            "total": int(len(df)),
            "ocultos": ocultos,
            "ultima_entrega": _ultima_entrega(f["fecha_desde"], f["fecha_hasta"]),
            "grupos": _positivos.resumen_por_grupo(df),
            "por_cargue": _positivos.resumen_por_cargue(df),
            "ultima_hora": _positivos.ultima_hora_embudo(client, f["fecha_hasta"]),
            "ultima_llamada": _ultima_llamada_cdr(_positivos, f["fecha_hasta"]),
            "fecha_hasta": f["fecha_hasta"],
            "consultado": datetime.now(COLOMBIA_TZ).strftime("%H:%M:%S"),
        })
    except Exception as e:
        logger.error(f"❌ Positivos: error consultando ({f}): {e}")
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/positivos/descargar")
def positivos_descargar():
    try:
        _positivos, f = _parametros_positivos()
    except ValueError as e:
        return jsonify({"success": False, "message": str(e)}), 400
    grupo = (request.args.get("grupo") or "TODOS").strip().upper()
    if grupo != "TODOS" and grupo not in _positivos.GRUPOS:
        return jsonify({"success": False, "message": f"Grupo no válido: {grupo}"}), 400
    solo_nuevos = request.args.get("solo_nuevos") == "1"
    etiqueta = _positivos.etiqueta_archivo(
        f["fecha_desde"], f["fecha_hasta"], f["hora_desde"], f["hora_hasta"], f["cargue_id"],
        f["operacion"],
    ) + ("_nuevos" if solo_nuevos else "")
    archivo = (f"Positivos_{etiqueta}.zip" if grupo == "TODOS"
               else _positivos.nombre_archivo(etiqueta, grupo))
    try:
        df = _positivos.consultar_positivos(get_bigquery_client(), **f)
        if solo_nuevos:
            df, _ = _positivos.quitar_entregados(
                df, _entregados_rango(f["fecha_desde"], f["fecha_hasta"])
            )
        # Descargar es entregar: sin registro no sale el archivo, para no
        # repetir esos contactos en la próxima descarga.
        nuevos = _registrar_entrega(_positivos.filas_entrega(df, grupo), archivo)
        log_task(f"📤 Positivos: descargado {archivo} ({nuevos} contactos marcados como entregados)")
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Positivos: error descargando {grupo} ({f}): {e}")
        return jsonify({"success": False, "message": str(e)}), 500

    if grupo == "TODOS":
        return send_file(_positivos.zip_grupos(df, etiqueta), as_attachment=True,
                         download_name=archivo, mimetype="application/zip")
    return send_file(_positivos.excel_grupo(df, grupo), as_attachment=True,
                     download_name=archivo,
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


# ══════════════════════════════════════════════════════════════════════
# Saludos del robot (issue #30): el texto que va en customer_last_name de
# todos los registros de un cargue. Reglas en saludos_robot.py.
# ══════════════════════════════════════════════════════════════════════

@app.route("/saludos-robot")
def saludos_robot_pagina():
    from saludos_robot import MARCADORES, LARGO_MAXIMO
    return render_template(
        "saludos_robot.html",
        marcadores={m: desc for m, (_, desc) in MARCADORES.items()},
        largo_maximo=LARGO_MAXIMO,
    )


@app.route("/api/saludos-robot")
def saludos_robot_listar():
    from database import SaludoRobot
    consulta = SaludoRobot.query
    if request.args.get("activos") == "1":
        consulta = consulta.filter_by(activo=True)
    saludos = consulta.order_by(SaludoRobot.activo.desc(), SaludoRobot.nombre).all()
    return jsonify({"success": True, "saludos": [s.a_dict() for s in saludos]})


def _leer_saludo_formulario():
    """(nombre, texto, errores) del JSON recibido, ya normalizados."""
    from saludos_robot import errores_saludo, normalizar
    data = request.get_json(silent=True) or {}
    nombre, texto = normalizar(data.get("nombre"), data.get("texto"))
    return nombre, texto, errores_saludo(nombre, texto)


def _nombre_saludo_repetido(nombre, excepto_id=None):
    from database import SaludoRobot
    otro = SaludoRobot.query.filter(db.func.lower(SaludoRobot.nombre) == nombre.lower()).first()
    return otro is not None and otro.id != excepto_id


@app.route("/api/saludos-robot", methods=["POST"])
def saludos_robot_crear():
    from database import SaludoRobot
    nombre, texto, errores = _leer_saludo_formulario()
    if not errores and _nombre_saludo_repetido(nombre):
        errores.append(f"Ya existe un saludo llamado '{nombre}'.")
    if errores:
        return jsonify({"success": False, "message": " ".join(errores)}), 400
    saludo = SaludoRobot(nombre=nombre, texto=texto, activo=True)
    db.session.add(saludo)
    db.session.commit()
    logger.info(f"💬 Saludo creado (id {saludo.id}): {nombre}")
    return jsonify({"success": True, "saludo": saludo.a_dict()})


@app.route("/api/saludos-robot/<int:saludo_id>", methods=["PUT"])
def saludos_robot_editar(saludo_id):
    """Cambia nombre y texto. Un saludo ya usado solo puede cambiar de nombre."""
    from database import SaludoRobot
    saludo = db.session.get(SaludoRobot, saludo_id)
    if not saludo:
        return jsonify({"success": False, "message": "Saludo no encontrado."}), 404
    nombre, texto, errores = _leer_saludo_formulario()
    if saludo.usos and texto != saludo.texto:
        errores.append(
            f"Este saludo ya se usó en {saludo.usos} cargue(s): su texto no se puede cambiar "
            "para no mezclar resultados. Crea un saludo nuevo y desactiva este."
        )
    if not errores and _nombre_saludo_repetido(nombre, excepto_id=saludo.id):
        errores.append(f"Ya existe un saludo llamado '{nombre}'.")
    if errores:
        return jsonify({"success": False, "message": " ".join(errores)}), 400
    saludo.nombre, saludo.texto = nombre, texto
    db.session.commit()
    logger.info(f"💬 Saludo editado (id {saludo.id}): {nombre}")
    return jsonify({"success": True, "saludo": saludo.a_dict()})


@app.route("/api/saludos-robot/<int:saludo_id>/activo", methods=["POST"])
def saludos_robot_activar(saludo_id):
    """Activa o desactiva. No se borran: su nombre queda en WolkvoxLog."""
    from database import SaludoRobot
    saludo = db.session.get(SaludoRobot, saludo_id)
    if not saludo:
        return jsonify({"success": False, "message": "Saludo no encontrado."}), 404
    saludo.activo = bool((request.get_json(silent=True) or {}).get("activo"))
    db.session.commit()
    logger.info(f"💬 Saludo {'activado' if saludo.activo else 'desactivado'} (id {saludo.id}): {saludo.nombre}")
    return jsonify({"success": True, "saludo": saludo.a_dict()})


@app.route("/api/saludos-robot/claude", methods=["POST"])
def saludos_robot_url_claude():
    """Link a claude.ai con el contexto del saludo y el pedido (sin API)."""
    from saludos_robot import url_claude
    pedido = str((request.get_json(silent=True) or {}).get("pedido") or "").strip()
    if not pedido:
        return jsonify({"success": False, "message": "Escribe qué saludo necesitas."}), 400
    return jsonify({"success": True, "url": url_claude(pedido)})


def _nombre_saludo(saludo_id):
    """Nombre del saludo para mostrar en Programaciones ('' si no tiene)."""
    if not saludo_id:
        return ""
    from database import SaludoRobot
    saludo = db.session.get(SaludoRobot, saludo_id)
    return saludo.nombre if saludo else f"(saludo {saludo_id} borrado)"


def _saludo_para_carga(saludo_id):
    """
    (saludo, error) para Cargue_Wolkvox. saludo es un dict {id, nombre, texto}
    o None si no se eligió saludo. Un saludo inactivo o con texto inválido
    no se usa (error).
    """
    from database import SaludoRobot
    from saludos_robot import errores_saludo
    if saludo_id in (None, "", 0, "0"):
        return None, None
    try:
        saludo = db.session.get(SaludoRobot, int(saludo_id))
    except (TypeError, ValueError):
        saludo = None
    if not saludo:
        return None, f"El saludo {saludo_id} no existe."
    if not saludo.activo:
        return None, f"El saludo '{saludo.nombre}' está desactivado."
    errores = errores_saludo(saludo.nombre, saludo.texto)
    if errores:
        return None, f"El saludo '{saludo.nombre}' no es válido: {' '.join(errores)}"
    return {"id": saludo.id, "nombre": saludo.nombre, "texto": saludo.texto}, None


# Actualización manual del embudo del día: descarga el CDR de hoy de todos los
# servidores y lo procesa (download_auto → bigquery_processor, que borra y vuelve
# a subir el día en Embudos_Robot_Advanced). Corre en un hilo; una a la vez.
import threading as _threading
import functools as _functools

# Una sola sesión de EstaQ a la vez: EstaQ deja una sesión por usuario y Omnic entra
# siempre con el mismo (estaq.usuario). Si la revisión de avisos de Analítica inicia
# sesión mientras se carga una campaña, EstaQ corta la carga ("Remote end closed
# connection", 23/10/2026). Cargas, programaciones y acciones de En vivo esperan a que
# termine la revisión; la revisión se salta el minuto si hay una de ellas en curso.
from services.estaq_service import SESION_UNICA as _ESTAQ_EN_USO


def _con_estaq_exclusivo(funcion):
    @_functools.wraps(funcion)
    def envoltura(*args, **kwargs):
        with _ESTAQ_EN_USO:
            return funcion(*args, **kwargs)
    return envoltura


# Programaciones corriendo ahora: (canal, id) → desde cuándo (incluye la espera de la sesión
# de EstaQ). Programaciones › General y el vigía (vigia_programaciones.py) las ven como
# «corriendo» y no como no corridas. Una segunda corrida de la misma programación (p. ej. un
# Reenviar mientras su job revisa) no arranca: saldrían envíos o cargues dobles.
_EN_MARCHA = {}
_EN_MARCHA_LOCK = _threading.Lock()


def _job_programacion(canal):
    """Decorador de los jobs que corren una programación (el primer argumento es su id)."""
    def decorador(funcion):
        @_functools.wraps(funcion)
        def envoltura(prog_id, *args, **kwargs):
            clave = (canal, str(prog_id))
            with _EN_MARCHA_LOCK:
                if clave in _EN_MARCHA:
                    logger.info(f"⏭️ Programación {canal} #{prog_id}: ya está corriendo; esta corrida no arranca.")
                    return None
                _EN_MARCHA[clave] = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
            try:
                return funcion(prog_id, *args, **kwargs)
            finally:
                with _EN_MARCHA_LOCK:
                    _EN_MARCHA.pop(clave, None)
                registro_logs.fijar_turno(None)   # los hilos del scheduler se reusan
        return envoltura
    return decorador


def _otro_pc_la_corre(canal, prog_id, nombre, consulta):
    """
    Un solo PC por programación (programaciones_dueno.py): el nombre del OTRO PC que hoy corre
    esta misma programación (mismo canal, nombre y consulta), o None si la corre este. Si
    BigQuery falla, corre aquí (sus clientes también salen de BigQuery: sin él falla igual).
    """
    import programaciones_dueno
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return None   # la copia de prueba no envía ni carga
    try:
        client = bq_client or get_bigquery_client()
        if client is None:
            raise RuntimeError("sin conexión a BigQuery")
        copia = _copia_nombre()
        dueno = programaciones_dueno.dueno_del_dia(client, copia, canal, prog_id, nombre, consulta,
                                                    datetime.now(COLOMBIA_TZ).date())
    except Exception as exc:
        logger.warning(f"Programación {canal} #{prog_id}: no se pudo revisar si otro PC la corre ({exc}); corre aquí.")
        return None
    return None if dueno == copia else dueno


def _motivo_otro_pc(otro):
    return (f"Esta misma programación (mismo nombre y consulta) también está en el PC «{otro}», que es el que la "
            "corre hoy: aquí no se envía ni se carga, para no llamar dos veces a los mismos clientes. "
            "Déjala en un solo PC.")

_embudo_lock = _threading.Lock()
_embudo_estado = {"corriendo": False, "inicio": None, "fin": None, "ok": None, "mensaje": ""}


def _actualizar_embudo_hilo(fecha):
    import positivos as _positivos
    try:
        from download_auto import descargar_todos_los_reportes
        log_task(f"🔄 Positivos: actualización manual del embudo robot para {fecha}")
        ok = bool(descargar_todos_los_reportes(fecha))
        _embudo_estado.update(
            ok=ok,
            mensaje="Embudo actualizado." if ok else
                    "No se descargó CDR de ningún servidor; el embudo quedó igual.",
        )
        log_task(f"{'✅' if ok else '⚠️'} Positivos: {_embudo_estado['mensaje']}",
                 level="INFO" if ok else "WARNING")
    except Exception as e:
        _embudo_estado.update(ok=False, mensaje=f"Error: {e}")
        log_task(f"❌ Positivos: error actualizando el embudo: {e}", level="ERROR")
    finally:
        _positivos.limpiar_cache()
        _embudo_estado.update(corriendo=False, fin=datetime.now(COLOMBIA_TZ).strftime("%H:%M:%S"))
        _embudo_lock.release()


@app.route("/api/positivos/actualizar_embudo", methods=["POST"])
def positivos_actualizar_embudo():
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return jsonify({"success": False,
                        "message": "Copia de prueba: no se descarga CDR ni se escribe en BigQuery."}), 403
    if not _embudo_lock.acquire(blocking=False):
        return jsonify({"success": False, "message": "Ya hay una actualización en curso.",
                        "estado": _embudo_estado}), 409
    fecha = datetime.now(COLOMBIA_TZ).date().isoformat()
    _embudo_estado.update(corriendo=True, inicio=datetime.now(COLOMBIA_TZ).strftime("%H:%M:%S"),
                          fin=None, ok=None, mensaje=f"Descargando y procesando el CDR de {fecha}…")
    _threading.Thread(target=_actualizar_embudo_hilo, args=(fecha,), daemon=True).start()
    return jsonify({"success": True, "estado": _embudo_estado})


@app.route("/api/positivos/estado_embudo")
def positivos_estado_embudo():
    return jsonify({"success": True, "estado": _embudo_estado})


@app.route("/api/invoke", methods=["POST"])
def invoke_api():
    data = request.get_json()
    url = data.get("url")
    if not url:
        return jsonify({"error": "Se requiere 'url'"}), 400

    # Copia de prueba: GET a una URL libre, no limitado a una campaña → bloqueado.
    from modo_prueba import motivo_bloqueo_solo_lectura_global
    motivo_copia = motivo_bloqueo_solo_lectura_global("/api/invoke (URL libre)")
    if motivo_copia:
        logger.warning(f"🧪 {motivo_copia} (/api/invoke)")
        return jsonify({"success": False, "message": motivo_copia}), 403

    try:
        log_gui_action("API INVOKE", url=url)
        headers = get_authorization_headers()
        response = requests.get(url, headers=headers, timeout=10)
        result = {
            "success": response.status_code == 200,
            "status": response.status_code,
            "url": url,
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "message": "exito" if response.status_code == 200 else f"Error {response.status_code}",
            "data": response.text[:500]
        }
        log_gui_action("API INVOKE OK" if response.status_code == 200 else "API INVOKE fallo", status=response.status_code)
        return jsonify(result), 200
    except requests.Timeout:
        return jsonify({"success": False, "message": "Timeout"}), 500
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


# ==================== CONFIGURACIÓN GENERAL ====================

@app.route('/config-general')
def config_general():
    result = load_general_parameters()
    parameters = result.get("parameters", {})
    limits = result.get("limits", {})
    error = None if result.get("success") else result.get("message")
    return render_template("config_general.html", parameters=parameters, limits=limits, error=error)


@app.route('/config-general/save', methods=['POST'])
def config_general_save():
    data = request.get_json() or {}
    result = save_general_parameters(data)
    if not result.get("success"):
        return jsonify(result), 400
    load_config()
    interval = reschedule_campaign_check_job(result["parameters"]["campaign_check_interval_seconds"])
    console_interval = reschedule_console_message_job(result["parameters"]["console_message_interval_seconds"])
    result["scheduler_interval_seconds"] = interval
    result["console_message_interval_seconds"] = console_interval
    result["logs_deleted"] = cleanup_old_log_files()
    return jsonify(result)


# ==================== SERVIDORES ====================

@app.route('/config-servers')
def config_servers():
    result = load_servers()
    servers = result.get('servers', []) if result.get('success') else []
    error = None if result.get('success') else result.get('message')
    return render_template('config_servers.html', servers=servers, error=error)


@app.route('/config-servers/get', methods=['POST'])
def config_servers_get():
    data = request.get_json() or {}
    name = (data.get('name') or '').strip()
    if not name:
        return jsonify({'success': False, 'message': 'El nombre es obligatorio.'}), 400
    server = get_server(name)
    if not server:
        return jsonify({'success': False, 'message': 'No se encontró el servidor.'}), 404
    server['deletable'] = not has_pending_campaigns_for_server(name)
    return jsonify({'success': True, 'server': server})


@app.route('/config-servers/save', methods=['POST'])
def config_servers_save():
    data = request.get_json() or {}
    name = (data.get('name') or '').strip()
    url = (data.get('url') or '').strip()
    token = (data.get('token') or '').strip()
    original_name = (data.get('original_name') or '').strip()
    if not name or not url:
        return jsonify({'success': False, 'message': 'Nombre y URL son obligatorios.'}), 400
    result = save_server(name, url, token, original_name=original_name or None)
    if result.get('success'):
        log_gui_action("Guardar servidor", nombre=name)
        return jsonify(result)
    return jsonify(result), 500


@app.route('/config-servers/delete', methods=['POST'])
def config_servers_delete():
    data = request.get_json() or {}
    name = (data.get('name') or '').strip()
    if not name:
        return jsonify({'success': False, 'message': 'El nombre es obligatorio.'}), 400
    result = delete_server(name)
    if result.get('success'):
        log_gui_action("Eliminar servidor", nombre=name)
        return jsonify(result)
    return jsonify(result), 400


# ==================== APIs ====================

@app.route('/config-apis')
def config_apis():
    ensure_demo_api()
    result = load_apis()
    apis = result.get('apis', []) if result.get('success') else []
    error = None if result.get('success') else result.get('message')
    return render_template('config_apis.html', apis=apis, error=error,
                          handler_files=list_handler_files(), http_methods=HTTP_METHODS)


@app.route('/config-apis/get', methods=['POST'])
def config_apis_get():
    data = request.get_json() or {}
    name = (data.get('name') or '').strip()
    if not name:
        return jsonify({'success': False, 'message': 'El nombre es obligatorio.'}), 400
    if is_system_api(name):
        return jsonify({'success': False, 'message': 'La API DEMO no se puede modificar.'}), 403
    api = get_api(name)
    if not api:
        return jsonify({'success': False, 'message': 'No se encontró la API.'}), 404
    return jsonify({'success': True, 'api': api})


@app.route('/config-apis/save', methods=['POST'])
def config_apis_save():
    data = request.get_json() or {}
    name = (data.get('name') or '').strip()
    url = (data.get('url') or '').strip()
    descripcion = (data.get('descripcion') or '').strip()
    original_name = (data.get('original_name') or '').strip()
    frecuencia = data.get('frecuencia_ejecucion')
    if frecuencia is None or frecuencia == '':
        return jsonify({'success': False, 'message': 'La frecuencia es obligatoria.'}), 400
    try:
        frecuencia = int(frecuencia)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'message': 'La frecuencia debe ser un número entero.'}), 400
    archivo = (data.get('archivo') or '').strip()
    metodo_raw = (data.get('metodo') or '').strip()
    if not name or not url or not archivo or not metodo_raw:
        return jsonify({'success': False, 'message': 'Nombre, URL, archivo y método son obligatorios.'}), 400
    metodo_check = validate_http_metodo(metodo_raw)
    if not metodo_check.get('success'):
        return jsonify(metodo_check), 400
    metodo = normalize_http_metodo(metodo_raw)
    result = save_api(name, url, descripcion, frecuencia, archivo, metodo, original_name=original_name or None)
    if result.get('success'):
        log_gui_action("Guardar API", nombre=name)
        return jsonify(result)
    return jsonify(result), 400


@app.route('/config-apis/test-template', methods=['POST'])
def config_apis_test_template():
    data = request.get_json() or {}
    api, error = _resolve_api_for_test(data)
    if error:
        return jsonify({"success": False, "message": error}), 400
    template = _default_api_test_payload(api)
    return jsonify({"success": True, "api": api, "url_placeholders": extract_url_placeholders(api.get("url") or ""), "template": template})


@app.route('/config-apis/preview-body', methods=['POST'])
def config_apis_preview_body():
    data = request.get_json() or {}
    payload, error = _parse_api_test_payload(data.get("payload"))
    if error:
        return jsonify({"success": False, "message": error}), 400
    api, error = _resolve_api_for_test(data)
    if error:
        return jsonify({"success": False, "message": error}), 400
    try:
        body = build_request_body_preview(api.get("archivo") or "", payload or {}, api.get("url") or "", api)
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    request_headers = build_request_headers_preview(api.get("archivo") or "", payload or {}, api)
    try:
        request_url = build_request_url_preview(api.get("url") or "", payload or {}, api)
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    return jsonify({"success": True, "request_body": body, "request_headers": request_headers, "request_url": request_url})


@app.route('/config-apis/test', methods=['POST'])
def config_apis_test():
    data = request.get_json() or {}
    payload, error = _parse_api_test_payload(data.get("payload"))
    if error:
        return jsonify({"success": False, "message": error}), 400
    api, error = _resolve_api_for_test(data)
    if error:
        return jsonify({"success": False, "message": error}), 400
    archivo = (api.get("archivo") or "").strip()
    metodo = (api.get("metodo") or "").strip()
    if not archivo or not metodo:
        return jsonify({"success": False, "message": "La API no tiene archivo o método configurado."}), 400
    request_body = build_request_body_preview(archivo, payload or {}, api.get("url") or "", api)
    request_headers = build_request_headers_preview(archivo, payload or {}, api)
    try:
        preview_url = build_request_url_preview(api.get("url") or "", payload or {}, api)
    except ValueError:
        preview_url = ""
    result = invoke_handler(archivo, metodo, api, payload or {})
    return jsonify({
        "success": bool(result.get("success")),
        "message": result.get("message", ""),
        "request_body": request_body,
        "request_headers": request_headers,
        "request_url": result.get("url") or preview_url,
        "result": result
    })


@app.route('/config-apis/delete', methods=['POST'])
def config_apis_delete():
    data = request.get_json() or {}
    name = (data.get('name') or '').strip()
    if not name:
        return jsonify({'success': False, 'message': 'El nombre es obligatorio.'}), 400
    result = delete_api(name)
    if result.get('success'):
        log_gui_action("Eliminar API", nombre=name)
        return jsonify(result)
    return jsonify(result), 400


@app.route('/config-server-apis')
def config_server_apis():
    ensure_demo_api()
    result = load_assignment_matrix()
    return render_template('config_server_apis.html', **result)


@app.route('/config-server-apis/toggle', methods=['POST'])
def config_server_apis_toggle():
    data = request.get_json() or {}
    server = (data.get('server') or '').strip()
    api = (data.get('api') or '').strip()
    active = data.get('active')
    if active is None:
        return jsonify({'success': False, 'message': 'El estado activo es obligatorio.'}), 400
    if isinstance(active, str):
        active = active.strip().lower() in ('1', 'true', 'yes', 'on')
    else:
        active = bool(active)
    if not server or not api:
        return jsonify({'success': False, 'message': 'Servidor y API son obligatorios.'}), 400
    result = set_server_api_active(server, api, active)
    if result.get('success'):
        return jsonify(result)
    return jsonify(result), 400


# ==================== FLUJOS DE PROCESO ====================

@app.route("/config-flujos-proceso")
def config_flujos_proceso():
    result = load_flujos_proceso()
    servers_result = load_servers()
    servers = servers_result.get("servers", []) if servers_result.get("success") else []
    return render_template("config_flujos_proceso.html",
                          flujos=result.get("flujos", []), servers=servers,
                          error=None if result.get("success") else result.get("message"))


@app.route("/config-flujos-proceso/save", methods=["POST"])
def config_flujos_proceso_save():
    data = request.get_json() or {}
    flujo_id = (data.get("id") or "").strip()
    nombre = (data.get("nombre") or "").strip()
    servidor = (data.get("servidor") or "").strip()
    original_id = (data.get("original_id") or "").strip()
    if not flujo_id or not nombre or not servidor:
        return jsonify({"success": False, "message": "Id, nombre y servidor son obligatorios."}), 400
    result = save_flujo(flujo_id, nombre, servidor, original_id=original_id or None)
    if result.get("success"):
        return jsonify(result)
    return jsonify(result), 400


@app.route("/config-flujos-proceso/delete", methods=["POST"])
def config_flujos_proceso_delete():
    data = request.get_json() or {}
    flujo_id = (data.get("id") or "").strip()
    if not flujo_id:
        return jsonify({"success": False, "message": "El id es obligatorio."}), 400
    result = delete_flujo(flujo_id)
    if result.get("success"):
        return jsonify(result)
    return jsonify(result), 400


@app.route("/config-bigquery/flujos-proceso", methods=["GET"])
def config_bigquery_flujos_proceso():
    server = (request.args.get("server") or "").strip()
    flujos = list_flujos_by_server(server)
    return jsonify({"success": True, "flujos": flujos})


# ==================== CAMPAÑAS BIGQUERY ====================

@app.route("/config-bigquery")
def config_bigquery():
    campaigns = []
    error = None
    today = date.today()
    servers_result = load_servers()
    servers = servers_result.get('servers', []) if servers_result.get('success') else []
    options = servers_result.get('options', {}) if servers_result.get('success') else {}
    result = list_campaigns(
        start_date=request.args.get("start_date", today.strftime("%Y-%m-%d")),
        end_date=request.args.get("end_date", today.strftime("%Y-%m-%d")),
        search=request.args.get("search", "").strip(),
        server=request.args.get('server', '').strip() or None,
        operacion=request.args.get('operacion', '').strip() or None,
        tipo=request.args.get('tipo', '').strip() or None,
        usuario=request.args.get('usuario', '').strip() or None,
        page=max(1, int(request.args.get("page", 1))),
        page_size=min(max(int(request.args.get("page_size", 10)), 5), 50),
    )
    if result.get("success"):
        campaigns = result.get("campaigns", [])
    else:
        error = result.get("message")
    return render_template("config_bigquery.html", campaigns=campaigns, error=error,
                          servers=servers, operaciones=options.get('operaciones', []),
                          tipos=options.get('tipos', []), usuarios=options.get('usuarios', []),
                          tipos_campana=TIPO_CAMPANA_OPTIONS,
                          tipos_campana_con_flujo=TIPO_CAMPANA_CON_FLUJO,
                          total=result.get("total", 0), total_pages=result.get("total_pages", 1))


@app.route("/config-bigquery/save", methods=["POST"])
def save_bigquery_campaign():
    data = request.get_json() or {}
    payload, error = _parse_campaign_payload(data)
    if error:
        return jsonify({"success": False, "message": error[0]}), error[1]
    save_result = create_campaign(payload)
    if not save_result.get("success"):
        return jsonify({"success": False, "message": save_result.get("message", "Error guardando campaña.")}), 500
    return jsonify({"success": True, "message": save_result.get("message"), "campaign": save_result.get("campaign")})


@app.route("/config-bigquery/update", methods=["POST"])
def update_bigquery_campaign():
    data = request.get_json() or {}
    campaign_id = parse_campaign_id(data.get("id"))
    if campaign_id is None:
        return jsonify({"success": False, "message": "ID obligatorio."}), 400
    payload, error = _parse_campaign_payload(data)
    if error:
        return jsonify({"success": False, "message": error[0]}), error[1]
    existing = get_campaign(campaign_id)
    if not existing:
        return jsonify({"success": False, "message": "No se encontró la campaña."}), 404
    update_result = update_campaign(campaign_id, payload)
    if not update_result.get("success"):
        return jsonify({"success": False, "message": update_result.get("message", "Error actualizando.")}), 500
    return jsonify({"success": True, "message": update_result.get("message"), "campaign": update_result.get("campaign")})


@app.route("/config-bigquery/delete", methods=["POST"])
def delete_bigquery_campaign():
    data = request.get_json() or {}
    campaign_id = parse_campaign_id(data.get("id"))
    if campaign_id is None:
        return jsonify({"success": False, "message": "ID obligatorio."}), 400
    delete_result = delete_campaign(campaign_id)
    if not delete_result.get("success"):
        return jsonify({"success": False, "message": delete_result.get("message")}), 500
    return jsonify({"success": True, "message": delete_result.get("message")})


@app.route("/config-bigquery/sync", methods=["POST"])
def sync_bigquery_campaigns():
    global bq_client
    from modo_prueba import es_copia_prueba

    # En una copia de prueba no se sincroniza: vaciaría la tabla de producción
    # parametrizacion_campanas y la llenaría con las campañas de la copia.
    if es_copia_prueba():
        logger.warning("🧪 WOLKVOX_COPIA_PRUEBA=1: sincronización de campañas a BigQuery omitida")
        return jsonify({
            "success": False,
            "message": "Desactivado en copia de prueba (WOLKVOX_COPIA_PRUEBA=1): no se escribió nada en BigQuery.",
        }), 403

    if bq_client is None:
        init_bigquery()
    if bq_client is None:
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    sync_result = sync_campaigns_to_bigquery(bq_client, get_all_campaigns())
    if not sync_result.get("success"):
        return jsonify({"success": False, "message": sync_result.get("message")}), 500
    return jsonify({"success": True, "message": sync_result.get("message"), "rows_written": sync_result.get("rows_written", 0)})


@app.route("/config-bigquery/test-count", methods=["POST"])
def test_bigquery_query():
    data = request.get_json() or {}
    query = (data.get("query") or "").strip()
    if not query:
        return jsonify({"success": False, "message": "La consulta SQL es obligatoria."}), 400
    if bq_client is None:
        init_bigquery()
    if bq_client is None:
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    result = count_query_results(bq_client, query)
    if not result.get("success"):
        return jsonify(result), 400
    campaign_id = parse_campaign_id(data.get("campaign_id") or data.get("id"))
    if campaign_id is not None:
        from database import Campaign
        campaign = Campaign.query.get(campaign_id)
        if campaign:
            campaign.total_clientes = int(result.get("total") or 0)
            db.session.commit()
    return jsonify(result)
# ==================== FUNCIONES AUXILIARES GENERALES ====================

def _to_wolkvox_ts(s: str, is_end: bool = False) -> str:
    """Convierte fecha a timestamp Wolkvox."""
    if not s:
        return ''
    try:
        if 'T' in s or len(s) > 10:
            dt = datetime.fromisoformat(s)
        else:
            d = date.fromisoformat(s)
            dt = datetime(d.year, d.month, d.day, 23, 59, 59) if is_end else datetime(d.year, d.month, d.day, 0, 0, 0)
        return dt.strftime('%Y%m%d%H%M%S')
    except Exception:
        return s


def _limpiar_nat(df):
    """Convierte columnas datetime a string y reemplaza NaT/NaN por None."""
    for col in df.select_dtypes(include=['datetime64[ns]', 'datetime64[ns, UTC]', 'datetimetz']).columns:
        df[col] = df[col].apply(lambda x: x.isoformat() if pd.notnull(x) else None)
    df = df.where(pd.notnull(df), None)
    return df


def _get_sms_rows(query):
    """Ejecuta consulta BigQuery y devuelve filas."""
    global bq_client
    if bq_client is None:
        init_bigquery()
    if bq_client is None:
        return None, (jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500)
    result = fetch_sms_query_rows(bq_client, query)
    if not result.get("success"):
        return None, (jsonify(result), 400)
    return result["rows"], None


# Bases SMS subidas desde Excel (issue #39): excel_id → filas, 2 horas.
_SMS_EXCEL_CACHE = {}


def _sms_excel_del_cache(excel_id):
    """Entrada del cache del Excel SMS o None si no existe o expiró."""
    ahora = datetime.now(COLOMBIA_TZ)
    for clave in [k for k, v in _SMS_EXCEL_CACHE.items() if v["expires"] < ahora]:
        _SMS_EXCEL_CACHE.pop(clave, None)
    return _SMS_EXCEL_CACHE.get(excel_id)


def _sms_filas_de_peticion(data):
    """
    Filas de la base SMS según el origen elegido en pantalla: el Excel
    subido (excel_id) o la consulta. Devuelve (filas, origen, error_response);
    origen es la consulta o "Excel: <archivo>" (queda en SmsLog y en la
    programación). El link de WhatsApp de pantalla (cambia cada día) va en
    las filas con Id Mensaje WS que no traen Link. Con Excel, además, el Id
    Mensaje del mensaje elegido va en las filas que no lo traen, con su link
    (PBX, PAG, LAND), y Contacto__c = Id Cliente para el filtro de cartera.
    """
    from services.sms_excel import (aplicar_link_whatsapp, aplicar_link_mensaje, completar_desde_pantalla,
                                    con_contacto)

    link_whatsapp = (data.get("link_whatsapp") or "").strip()
    id_mensaje = (data.get("id_mensaje") or "").strip()
    excel_id = (data.get("excel_id") or "").strip()
    if excel_id:
        cache = _sms_excel_del_cache(excel_id)
        if not cache:
            return None, "", (jsonify({"success": False,
                                       "message": "El Excel no está cargado o expiró. Vuelve a subirlo."}), 400)
        campana = (data.get("campana") or "").strip()
        filas = []
        for fila in cache["filas"]:
            fila = dict(fila)
            # Nombre Campaña es obligatorio: si el Excel no lo trae, el de pantalla.
            if campana and not fila.get("Nombre Campaña"):
                fila["Nombre Campaña"] = campana
            filas.append(fila)
        try:   # filtro de cartera también con Excel (la consulta lo trae de fetch_sms_query_rows)
            filas = _filtro_cartera_filas(con_contacto(filas))["filas"]
        except ErrorTutelas as exc:
            return None, "", (jsonify({"success": False, "message": str(exc)}), 500)
        if not filas:
            return None, "", (jsonify({"success": False, "message": "El filtro de cartera quitó a todos los clientes "
                                       "del Excel (etapa judicial cerrada, asesor de confirmación, mora -99 o recaudo "
                                       "este mes)."}), 400)
        completar_desde_pantalla(filas, link_whatsapp, id_mensaje)
        aplicar_link_mensaje(filas, data.get("link"))
        return filas, f"Excel: {cache['archivo']}", None

    query = (data.get("query") or "").strip()
    rows, error_response = _get_sms_rows(query)
    if rows:
        aplicar_link_whatsapp(rows, link_whatsapp, id_mensaje)
        aplicar_link_mensaje(rows, data.get("link"))
    return rows, query, error_response


def _sms_ids_de_peticion(data):
    """ID del mensaje e ID de la campaña del constructor (van a Infobip en callbackData y campaignReferenceId)."""
    return {"id_mensaje": (data.get("id_mensaje") or "").strip(),
            "id_campana": (data.get("id_campana") or "").strip()}


def _sms_guardar_ids(prog, data):
    """Guarda en la programación los IDs y el link del constructor (se usan al ejecutarla)."""
    ids = _sms_ids_de_peticion(data)
    prog.id_mensaje = ids["id_mensaje"] or None
    prog.id_campana = ids["id_campana"] or None
    prog.link_mensaje = (data.get("link") or "").strip() or None
    db.session.commit()


def _sms_ids_de_programacion(prog):
    return {"id_mensaje": prog.id_mensaje or "", "id_campana": prog.id_campana or ""}


@app.route("/api/sms/excel", methods=["POST"])
def sms_subir_excel():
    """Sube el Excel de la base SMS, completa desde el intradía y lo deja en cache."""
    from services.sms_excel import excel_a_filas_sms, info_para_pantalla
    import uuid

    archivo = request.files.get("file")
    if not archivo or not archivo.filename:
        return jsonify({"success": False, "message": "No se envió archivo."}), 400
    if not archivo.filename.lower().endswith((".xlsx", ".xls")):
        return jsonify({"success": False, "message": "Debe ser .xlsx o .xls"}), 400

    if bq_client is None:
        init_bigquery()

    try:
        filas, resumen = excel_a_filas_sms(archivo, bq_client)
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        logger_sms.exception("Error procesando Excel SMS")
        return jsonify({"success": False, "message": f"Error: {exc}"}), 500

    excel_id = str(uuid.uuid4())
    _SMS_EXCEL_CACHE[excel_id] = {
        "filas": filas,
        "archivo": archivo.filename,
        "expires": datetime.now(COLOMBIA_TZ) + timedelta(hours=2),
    }
    logger_sms.info(f"📄 Excel SMS '{archivo.filename}': {resumen}")
    return jsonify({
        "success": True,
        "excel_id": excel_id,
        "archivo": archivo.filename,
        "columnas": list(filas[0].keys()) if filas else [],
        **resumen,
        **info_para_pantalla(filas),
    })


@app.route("/api/sms/excel/plantilla", methods=["GET"])
def sms_plantilla_excel():
    """Excel vacío con las columnas de la base SMS."""
    from services.sms_excel import plantilla_excel_sms

    return send_file(io.BytesIO(plantilla_excel_sms()), as_attachment=True,
                     download_name="plantilla_base_sms.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


#------------------------ Listas Negras --------------------------------------------#
# normalizar_telefono y la construcción de la lista viven en wolkvox_filtros.


def get_blacklist_phones():
    """
    Obtiene los teléfonos en lista negra desde la tabla Telefonos_Tutela
    Retorna: set con teléfonos normalizados (múltiples variantes)
    Lanza ErrorTutelas si no se puede consultar: la carga debe cancelarse.
    """
    try:
        blacklist = cargar_blacklist_tutelas(bq_client)
    except ErrorTutelas as e:
        print(f"❌ Error cargando lista negra: {e}")
        raise

    print(f"📋 Lista negra cargada: {len(blacklist)} teléfonos")

    # Mostrar ejemplos para depuración
    ejemplo = list(blacklist)[:5]
    print(f"📋 Ejemplo de teléfonos en lista negra: {ejemplo}")

    return blacklist


def _filtro_cartera_excluidos(rows):
    """
    {Contacto__c: motivo} del filtro de cartera (filtro_cartera.py: etapas judiciales cerradas de
    Mantenimiento/Jurídico, asesor de confirmación y mora -99 de Mantenimiento, recaudo del mes).
    Una base vacía o sin Contacto__c no lee BigQuery ({}). Si no se puede leer lanza
    ErrorFiltroCartera (hereda de ErrorTutelas): la carga se cancela.
    """
    import filtro_cartera
    if not rows or not filtro_cartera.columna_contacto(rows[0].keys()):
        return {}
    if bq_client is None:
        init_bigquery()
    excluidos = filtro_cartera.cargar_excluidos(bq_client)
    print(f"🧹 Filtro de cartera: {len(excluidos)} clientes que no se cargan (etapa judicial, asesor, mora -99, recaudo del mes)")
    return excluidos


def _filtro_cartera_texto(resultado):
    """Texto del filtro de cartera de una validación IVR (filtro_cartera_motivos / _aplicado)."""
    import filtro_cartera
    return filtro_cartera.texto({"quitados": resultado.get("filtro_cartera", 0),
                                 "por_motivo": resultado.get("filtro_cartera_motivos") or {},
                                 "aplicado": resultado.get("filtro_cartera_aplicado", True)})


def _filtro_cartera_filas(rows):
    """filtro_cartera.filtrar sobre filas ya leídas (Robot, SMS, Email). Lanza ErrorFiltroCartera."""
    import filtro_cartera
    if bq_client is None:
        init_bigquery()
    r = filtro_cartera.filtrar(bq_client, rows)
    if r["quitados"] or not r["aplicado"]:
        print(f"🧹 Filtro de cartera: {filtro_cartera.texto(r)}")
    return r


def init_bigquery():
    """Inicializar conexión BigQuery."""
    global bq_client
    try:
        bq_client = get_bigquery_client()
        logger.info("Conexion a BigQuery establecida exitosamente")
    except Exception as e:
        logger.error(f"Error al conectar con BigQuery: {e}")
        bq_client = None


def _auto_campaign_form_context(campaign=None, logs=None):
    servers_result = load_servers()
    servers = servers_result.get("servers", []) if servers_result.get("success") else []
    options = servers_result.get("options", {}) if servers_result.get("success") else {}
    return {
        "campaign": campaign,
        "logs": logs or [],
        "servers": servers,
        "operaciones": options.get("operaciones", []),
        "tipos": options.get("tipos", []),
        "usuarios": options.get("usuarios", []),
        "tipos_campana": TIPO_CAMPANA_OPTIONS,
        "tipos_campana_con_flujo": TIPO_CAMPANA_CON_FLUJO,
    }

#================= SMS - PÁGINA ====================




@app.route("/config-sms")
def config_sms():
    return render_template("config_sms.html")



@app.route("/api/sms/preview", methods=["POST"])
def sms_preview():
    data = request.get_json(silent=True) or {}
    query = (data.get("query") or "").strip()
    plantilla = (data.get("plantilla") or "").strip()

    if not (query or data.get("excel_id")) or not plantilla:
        return jsonify({"success": False, "message": "La consulta SQL (o el Excel) y la plantilla son obligatorias."}), 400

    try:
        rows, _, error_response = _sms_filas_de_peticion(data)
        if error_response:
            return error_response
        result = preview_sms(rows, plantilla)
        if not result.get("success"):
            return jsonify(result), 400
        return jsonify({"success": True, **result})
    except Exception as exc:
        logger.exception("Error en vista previa SMS")
        return jsonify({"success": False, "message": str(exc)}), 500


def _enviar_sms_con_log(rows, plantilla, config, programacion=None, **kwargs):
    """enviar_sms_desde_filas + el envío en logs/envios y en la carpeta de quien lo envió."""
    reloj = registro_logs.Cronometro()
    comun = dict(usuario=kwargs.get("usuario"), campana=kwargs.get("campaign") or "",
                 consulta=kwargs.get("query_sql") or "", programacion=programacion)
    datos = {"Plantilla": " ".join(str(plantilla or "").split())[:500],
             "Reenvío": "sí (confirmó reenviar a quienes ya recibieron hoy)" if kwargs.get("allow_resend") else None,
             "Tipo": "FLASH" if kwargs.get("flash") else None}
    try:
        r = enviar_sms_desde_filas(rows, plantilla, config, **kwargs)
    except Exception as exc:
        from services.sms_service import SinDestinatariosSms
        if isinstance(exc, SinDestinatariosSms):  # lista negra y duplicados quitaron a todos: no es un error
            datos["Motivo"] = str(exc)
            registro_logs.registrar_envio("SMS", "SIN CLIENTES", clientes={"filas": len(rows or [])}, datos=datos,
                                          duracion=reloj.segundos(), **comun)
        else:
            registro_logs.registrar_envio("SMS", "ERROR", clientes={"filas": len(rows or [])}, datos=datos,
                                          error=f"{type(exc).__name__}: {exc}", duracion=reloj.segundos(), **comun)
        exc.envio_registrado = True
        raise
    datos["Infobip"] = (f"{r.get('lotes_enviados', 0)} lotes enviados, {r.get('lotes_fallidos', 0)} fallidos · "
                        f"bulk_ids: {', '.join(str(b) for b in r.get('bulk_ids') or []) or '-'}")
    errores = r.get("errores") or []
    registro_logs.registrar_envio(
        "SMS", "ENVIADO" if not r.get("fallidos") else ("PARCIAL" if r.get("enviados") else "ERROR"),
        clientes={"filas": len(rows or []), "preparados": r.get("total_preparados"),
                  "enviados": r.get("enviados"), "fallidos": r.get("fallidos")},
        datos=datos, error="; ".join(str(e) for e in errores[:5]) if errores else None,
        duracion=reloj.segundos(), **comun)
    return r


def _progreso_email(campana):
    """Avance de la carga de contactos en la actividad en vivo (cada 100 contactos)."""
    def progreso(hechos, total, con_error):
        log_activity(f"📧 '{campana}': {hechos}/{total} contactos cargados"
                     + (f", {con_error} con error" if con_error else ""))
    return progreso


def _aviso_fallidos_email(resultado):
    """Texto para el resultado cuando algunos contactos no se pudieron cargar (no les llegó)."""
    if not resultado.get("fallidos"):
        return ""
    return (f". {resultado['fallidos']} no se pudieron cargar en la plataforma de email y no les llegó: "
            "vuelve a enviar y saldrá solo a ellos (los que ya recibieron hoy se excluyen solos).")


def _enviar_email_con_log(client_bq, rows, plantilla, asunto, campana, usuario, reply_email, confirmar_reenvio,
                          email_config, programacion=None, consulta=""):
    """enviar_campana_email + el envío en logs/envios y en la carpeta de quien lo envió."""
    reloj = registro_logs.Cronometro()
    comun = dict(usuario=usuario, campana=campana or "", consulta=consulta, programacion=programacion)
    datos = {"Asunto": asunto, "Reenvío": "sí" if confirmar_reenvio else None}
    try:
        log_activity(f"📧 Email '{campana}': {len(rows or [])} filas, cargando contactos...")
        r = enviar_campana_email(client_bq, rows, plantilla, asunto, campana, usuario, reply_email,
                                 confirmar_reenvio, email_config, progreso=_progreso_email(campana))
    except Exception as exc:
        from services.email_service import SinDestinatariosEmail
        if isinstance(exc, SinDestinatariosEmail):  # lista negra, duplicados o inválidos quitaron a todos
            datos["Motivo"] = str(exc)
            registro_logs.registrar_envio("EMAIL", "SIN CLIENTES", clientes={"filas": len(rows or [])}, datos=datos,
                                          duracion=reloj.segundos(), **comun)
        else:
            registro_logs.registrar_envio("EMAIL", "ERROR", clientes={"filas": len(rows or [])}, datos=datos,
                                          error=f"{type(exc).__name__}: {exc}", duracion=reloj.segundos(), **comun)
        exc.envio_registrado = True
        raise
    datos["EnvíaloSimple"] = (f"campaña {r.get('campana_id')} · {r.get('estado_campana')} · "
                              f"{r.get('destinatarios_campana')} destinatarios")
    errores = r.get("errores") or []
    registro_logs.registrar_envio(
        "EMAIL", "ENVIADO" if not r.get("fallidos") else ("PARCIAL" if r.get("enviados") else "ERROR"),
        clientes={"filas": len(rows or []), "enviados": r.get("enviados"), "fallidos": r.get("fallidos"),
                  "lista negra": r.get("blacklist_excluidos"), "duplicados": r.get("duplicados_excluidos"),
                  "inválidos": r.get("invalidos"), "señuelos": r.get("senuelos") or None},
        datos=datos, error="; ".join(str(e) for e in errores[:5]) if errores else None,
        duracion=reloj.segundos(), **comun)
    return r


# ==================== SMS - ENVIAR ====================

@app.route("/api/sms/enviar", methods=["POST"])
def sms_send():
    data = request.get_json(silent=True) or {}
    query = (data.get("query") or "").strip()
    plantilla = (data.get("plantilla") or "").strip()
    campaign = (data.get("campana") or "").strip()
    # Quien envía/programa = el usuario con sesión (logs/ y registros); el campo del formulario queda de respaldo.
    usuario = registro_logs.usuario_sesion() or (data.get("usuario") or "").strip()
    allow_resend = bool(data.get("confirmar_reenvio", False))

    if not (query or data.get("excel_id")) or not plantilla:
        return jsonify({"success": False, "message": "La consulta SQL (o el Excel) y la plantilla son obligatorias."}), 400

    try:
        rows, origen, error_response = _sms_filas_de_peticion(data)
        if error_response:
            return error_response
        if (data.get("proveedor") or "cocom").strip().lower() == "raptor":
            return _sms_enviar_raptor(rows, plantilla, campaign, usuario, origen, allow_resend,
                                      flash=_sms_flash(data, "raptor"))
        infobip_config = (CONFIG or load_config()).get("infobip", {})
        result = _enviar_sms_con_log(
            rows, plantilla, infobip_config,
            client=bq_client, campaign=campaign, usuario=usuario,
            query_sql=origen, allow_resend=allow_resend, flash=_sms_flash(data, "cocom"),
            **_sms_ids_de_peticion(data)
        )
        registrar_resumen_sms(campaign, usuario, origen, plantilla,
                             result["total_preparados"], result["enviados"],
                             result["fallidos"], "exitoso" if result["fallidos"] == 0 else "parcial")
        return jsonify({"success": result["fallidos"] == 0, **result})
    except SmsServiceError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        logger.exception("Error enviando SMS")
        return jsonify({"success": False, "message": str(exc)}), 500


# ==================== SMS - ENVÍO POR RAPTOR ====================
# SMS › Enviar deja elegir por dónde sale: COCOM (Infobip, arriba) o Raptor (services/raptor_sms.py).
# Raptor envía en segundo plano (máx. 8.000 SMS cada 5 min); la página consulta el avance.

def _sms_raptor_datos(plantilla, allow_resend, flash=False):
    return {"Plataforma": "Raptor (API)" + (" · FLASH" if flash else ""),
            "Plantilla": " ".join(str(plantilla or "").split())[:500],
            "Reenvío": "sí (confirmó reenviar a quienes ya recibieron hoy)" if allow_resend else None}


def _sms_raptor_registrar_final(t, *, rows, plantilla, campaign, usuario, origen, datos, reloj, origen_log,
                                programacion=None):
    """Al terminar un envío por Raptor (en segundo plano): logs/envios, resumen SMS y log del tablero."""
    estado_log = {"terminado": "ENVIADO" if not t["fallidos"] else ("PARCIAL" if t["enviados"] else "ERROR"),
                  "detenido": "PARCIAL", "error": "ERROR"}.get(t["estado"], "ERROR")
    reg = t.get("registro") or {}
    registro_logs.registrar_envio(
        "SMS", estado_log,
        clientes={"filas": len(rows or []), "preparados": t["total"] - t["control"],
                  "enviados": t["enviados"], "fallidos": t["fallidos"], "inciertos": t["inciertos"]},
        datos={**datos, "Raptor": f"trabajo {t['id']} · {t['estado']} · {reg.get('envios', 0)} en "
                                  f"Omnic_SMS_Raptor_Envios, {reg.get('smslog', 0)} en SmsLog"},
        error="; ".join((t.get("errores_ejemplo") or []) + (reg.get("errores") or []) +
                        ([t["error"]] if t.get("error") else []))[:900] or None,
        duracion=reloj.segundos(), origen=origen_log, usuario=usuario, campana=campaign or "",
        consulta=origen or "", **({"programacion": programacion} if programacion else {}))
    registrar_resumen_sms(campaign, usuario, origen, plantilla, t["total"] - t["control"], t["enviados"],
                          t["fallidos"], "exitoso" if t["estado"] == "terminado" and not t["fallidos"] else "parcial")
    log_task(f"📨 Raptor: '{campaign}' {t['estado']} · {t['enviados']} enviados, {t['fallidos']} fallidos, "
             f"{t['inciertos']} inciertos")


def _sms_enviar_raptor(rows, plantilla, campaign, usuario, origen, allow_resend, flash=False):
    import services.raptor_sms as raptor_sms
    reloj = registro_logs.Cronometro()
    comun = dict(usuario=usuario, campana=campaign or "", consulta=origen or "")
    datos = _sms_raptor_datos(plantilla, allow_resend, flash)

    def al_terminar(t):
        _sms_raptor_registrar_final(t, rows=rows, plantilla=plantilla, campaign=campaign, usuario=usuario,
                                    origen=origen, datos=datos, reloj=reloj,
                                    origen_log="desde la pantalla, terminó en segundo plano")

    try:
        r = raptor_sms.iniciar_envio(rows, plantilla, client=bq_client, config_general=(CONFIG or load_config()),
                                     campaign=campaign, usuario=usuario, query_sql=origen,
                                     allow_resend=allow_resend, al_terminar=al_terminar, flash=flash)
    except Exception as exc:
        registro_logs.registrar_envio("SMS", "ERROR", clientes={"filas": len(rows or [])}, datos=datos,
                                      error=f"{type(exc).__name__}: {exc}", duracion=reloj.segundos(), **comun)
        raise
    log_task(f"📨 Raptor{' FLASH' if flash else ''}: '{campaign}' empezó, {r['a_enviar']} SMS "
             f"(+{r['control']} de control)")
    return jsonify({"success": True, "en_curso": True, "proveedor": "raptor", **r})


@app.route("/api/sms/raptor/estado/<trabajo_id>")
def sms_raptor_estado(trabajo_id):
    import services.raptor_sms as raptor_sms
    t = raptor_sms.estado(trabajo_id)
    if not t:
        return jsonify({"success": False, "message": "Ese envío no existe (¿se reinició Omnic?)."}), 404
    t.pop("detener", None)
    return jsonify({"success": True, **t})


@app.route("/api/sms/raptor/detener/<trabajo_id>", methods=["POST"])
def sms_raptor_detener(trabajo_id):
    import services.raptor_sms as raptor_sms
    if not raptor_sms.detener(trabajo_id):
        return jsonify({"success": False, "message": "Ese envío ya terminó o no existe."}), 400
    return jsonify({"success": True, "message": "Se detiene después de los SMS que ya están saliendo."})


# ==================== SMS - VALIDAR ====================

@app.route("/api/sms/validar", methods=["POST"])
def sms_validar():
    data = request.get_json(silent=True) or {}
    query = (data.get("query") or "").strip()
    plantilla = (data.get("plantilla") or "").strip()
    allow_resend = bool(data.get("confirmar_reenvio", False))

    if not (query or data.get("excel_id")) or not plantilla:
        return jsonify({"success": False, "message": "La consulta SQL (o el Excel) y la plantilla son obligatorias."}), 400

    try:
        rows, _, error_response = _sms_filas_de_peticion(data)
        if error_response:
            return error_response
        preview = preview_sms(rows, plantilla)
        if not preview.get("success"):
            return jsonify(preview), 400

        from services.sms_service import preparar_sms, verificar_lista_negra, verificar_duplicados
        prepared, details = preparar_sms(rows, plantilla)
        phones = [item["phone"] for item in prepared]
        blocked = verificar_lista_negra(bq_client, phones)
        duplicates = verificar_duplicados(bq_client, phones)

        allowed = [item for item in prepared if item["phone"] not in blocked]
        if not allow_resend:
            allowed = [item for item in allowed if item["phone"] not in duplicates]

        preview_mensajes = [{"telefono": item["phone"], "mensaje": item["text"], "longitud": len(item["text"])} for item in allowed[:3]]

        return jsonify({
            "success": True,
            "total_consulta": len(rows),
            "total_validos": details.get("total_validos", 0),
            "invalidos": details.get("invalid_numbers", 0),
            "duplicados": len(duplicates),
            "blacklist": len(blocked),
            "excluidos_reglas": details.get("excluidos_reglas", {}),
            "variables_vacias": details.get("empty_variables", {}),
            "a_enviar": len(allowed),
            "preview": preview_mensajes
        })
    except Exception as exc:
        logger.exception("Error en validación SMS")
        return jsonify({"success": False, "message": str(exc)}), 500
    

def registrar_resumen_sms(campaign, usuario, query, plantilla, total, enviados, fallidos, estado):
    """Registra un resumen del envío en el log (no interrumpe el flujo)."""
    try:
        log_task(
            f"[SMS] Campaña='{campaign}' Usuario='{usuario}' "
            f"Total={total} Enviados={enviados} Fallidos={fallidos} Estado={estado}"
        )
    except Exception:
        pass


# ==================== VUELTAS (recurrentes cada N minutos) ====================
# Las reglas (horas de las vueltas, descanso, horario de contacto) están en
# programaciones_intervalo.py. Aquí va lo que toca app.db: los clientes que ya
# recibieron hoy en una vuelta de cada programación (solo un hash, nunca el dato).
# Los clientes de una vuelta se guardan ANTES de enviar y se quitan si el envío
# falla antes de salir: si la app se cae a mitad, la siguiente vuelta no repite.

class SinClientesNuevos(ValueError):
    """Vuelta sin clientes nuevos (ya recibieron hoy por esta programación): no se envía nada y no es un error."""


def _registrar_sin_clientes(canal, prog, campana, motivo, clientes=None, vuelta=None):
    """
    Una ejecución de una programación que corrió pero no tenía a quién enviar o cargar
    (consulta vacía, todos ya recibieron hoy, lista negra...): no es un error, pero queda
    en logs/envios como «SIN CLIENTES» para que Programaciones › General diga por qué no
    salió nada (antes esas vueltas no dejaban rastro y parecían no corridas). Sin la
    consulta: la tiene la programación y se repetiría en cada vuelta.
    """
    turno = registro_logs.turno_actual()   # un reenvío puede cubrir varios turnos
    registro_logs.registrar_envio(canal, "SIN CLIENTES", usuario=getattr(prog, "usuario", None),
                                  campana=campana or "", programacion=prog.id, clientes=clientes,
                                  datos={"Turno": turno if turno and turno != vuelta else None, "Vuelta": vuelta,
                                         "Motivo": " ".join(str(motivo or "").split())[:500]})


def _vuelta_ya_enviados(canal, programacion_id, dia):
    from database import ClienteEnviadoVuelta
    filas = db.session.query(ClienteEnviadoVuelta.clave).filter_by(
        canal=canal, programacion_id=str(programacion_id), fecha=dia.isoformat()).all()
    return {fila[0] for fila in filas}


def _vuelta_filtrar(canal, prog, filas, dato_de_fila, dia):
    """(filas a enviar, claves de esas filas, repetidas): sin los que ya recibieron hoy por esta programación."""
    from programaciones_intervalo import separar_nuevos
    return separar_nuevos(filas, dato_de_fila, _vuelta_ya_enviados(canal, prog.id, dia))


def _vuelta_guardar_enviados(canal, prog, dia, claves):
    """Guarda los clientes de la vuelta. Devuelve las claves guardadas."""
    from database import ClienteEnviadoVuelta
    if not claves:
        return set()
    nuevas = set(claves) - _vuelta_ya_enviados(canal, prog.id, dia)
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    db.session.bulk_insert_mappings(ClienteEnviadoVuelta, [
        {"canal": canal, "programacion_id": str(prog.id), "fecha": dia.isoformat(), "clave": clave, "creado_en": ahora}
        for clave in nuevas])
    db.session.commit()
    return nuevas


def _vuelta_quitar_enviados(canal, prog_id, dia, claves):
    """El envío falló antes de salir: esos clientes vuelven a quedar pendientes para la próxima vuelta."""
    from database import ClienteEnviadoVuelta
    if not claves:
        return
    try:
        ClienteEnviadoVuelta.query.filter(
            ClienteEnviadoVuelta.canal == canal, ClienteEnviadoVuelta.programacion_id == str(prog_id),
            ClienteEnviadoVuelta.fecha == dia.isoformat(), ClienteEnviadoVuelta.clave.in_(list(claves)),
        ).delete(synchronize_session=False)
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.exception(f"No se pudieron liberar los clientes de la vuelta ({canal} #{prog_id})")


def _vuelta_olvidar_programacion(canal, prog_id):
    """
    Al eliminar una programación: borra sus clientes ya enviados en vueltas. SQLite puede
    volver a dar su id a la próxima que se cree, y esa no debe heredarlos. Sin commit.
    """
    from database import ClienteEnviadoVuelta
    ClienteEnviadoVuelta.query.filter_by(canal=canal, programacion_id=str(prog_id)).delete(
        synchronize_session=False)


def limpiar_clientes_enviados_viejos():
    """Al arrancar: borra de ClienteEnviadoVuelta lo de más de DIAS_GUARDAR_ENVIADOS días."""
    from database import ClienteEnviadoVuelta
    from programaciones_intervalo import DIAS_GUARDAR_ENVIADOS
    with app.app_context():
        try:
            corte = (datetime.now(COLOMBIA_TZ).date() - timedelta(days=DIAS_GUARDAR_ENVIADOS)).isoformat()
            borrados = ClienteEnviadoVuelta.query.filter(ClienteEnviadoVuelta.fecha < corte).delete(
                synchronize_session=False)
            db.session.commit()
            if borrados:
                logger.info(f"🧹 Vueltas: {borrados} clientes enviados de hace más de {DIAS_GUARDAR_ENVIADOS} días borrados")
        except Exception:
            db.session.rollback()
            logger.exception("Error limpiando los clientes enviados de las vueltas")


scheduler.add_job(limpiar_clientes_enviados_viejos, trigger=DateTrigger(
    run_date=datetime.now(COLOMBIA_TZ) + timedelta(seconds=25)), id="vueltas_limpiar_enviados",
    replace_existing=True)


# ==================== SCHEDULER SMS ====================

def _sms_job_id(prog):
    """ID único del job para una programación."""
    return f"sms_{prog.tipo_programacion}_{prog.id}"


def _sms_now():
    return datetime.now(COLOMBIA_TZ)


def _sms_simple_fuera_de_horario(prog, ahora):
    """
    SMS de una vez fuera del horario de contacto: si hoy aún no abre, se re-agenda a
    la hora en que abre; si ya cerró (u hoy no se envía), queda fallida sin enviar.
    True = no se envía ahora.
    """
    from horario_contacto import hora_de_carga_efectiva, motivo_fuera_de_horario
    motivo = motivo_fuera_de_horario(ahora)
    if not motivo:
        return False
    hora = ahora.strftime("%H:%M")
    efectiva = hora_de_carga_efectiva(ahora.date(), hora)
    if efectiva and efectiva > hora:
        abre = COLOMBIA_TZ.localize(datetime.combine(ahora.date(), datetime.strptime(efectiva, "%H:%M").time()))
        scheduler.add_job(execute_sms_schedule, trigger=DateTrigger(run_date=abre), args=[str(prog.id)],
                          id=_sms_job_id(prog), replace_existing=True, misfire_grace_time=3600)
        logger_sms.info(f"🕐 SMS #{prog.id}: el horario de contacto abre a las {efectiva}; se envía a esa hora.")
        return True
    prog.estado = 'fallido'
    prog.ultimo_error = f"No se envió: {motivo}"
    prog.fecha_actualizacion = datetime.utcnow()
    db.session.commit()
    registro_logs.registrar_envio("SMS", "NO CORRIÓ", usuario=prog.usuario, campana=prog.campana or "",
                                  consulta=prog.consulta_sql or "", programacion=prog.id, error=motivo)
    log_activity(f"⚠️ SMS programado #{prog.id} '{prog.campana}' no se envió: {motivo}", "WARNING")
    return True


@_job_programacion("sms")
def execute_sms_schedule(schedule_id: str, reenvio=None):
    """
    Ejecuta UNA programación SMS específica.
    - Simple: se ejecuta una vez y queda como 'enviado'.
    - Recurrente: valida hora/fecha_fin/ya-ejecutado-hoy antes de enviar.
    reenvio: turnos 'HH:MM' de hoy que no salieron (Reenviar en Programaciones › General):
    en una cada N minutos corre ya una vuelta con esos turnos.
    """
    with app.app_context():
        from database import db, ProgramacionSms

        prog = ProgramacionSms.query.get(int(schedule_id))
        if not prog:
            logger_sms.warning(f"⚠️ Programación SMS {schedule_id} no existe")
            return

        if prog.estado != 'pendiente':
            logger_sms.info(f"⏭️ SMS #{prog.id}: estado={prog.estado}, se omite")
            return

        tipo = (prog.tipo_programacion or 'simple').lower()
        ahora = _sms_now()
        hoy = ahora.date()

        # Recurrente cada N minutos: va por vueltas (programaciones_intervalo.py).
        from programaciones_intervalo import tiene_intervalo
        if tipo == 'recurrente' and tiene_intervalo(prog):
            _sms_ejecutar_vuelta(prog, reenvio)
            return

        # ---------- VALIDACIONES SOLO PARA RECURRENTE ----------
        if tipo == 'recurrente':
            hora_str = (prog.hora_inicio or '08:00').strip()
            try:
                hh, mm = map(int, hora_str.split(':'))
            except Exception:
                hh, mm = 8, 0

            # 1) ¿Ya se ejecutó hoy?
            if prog.fecha_ejecucion:
                fe = prog.fecha_ejecucion
                if fe.tzinfo is None:
                    fe = pytz.utc.localize(fe).astimezone(COLOMBIA_TZ)
                if fe.date() == hoy:
                    logger_sms.info(f"✅ Recurrente SMS #{prog.id}: ya se ejecutó hoy")
                    return

            # 2) ¿Ya llegó la hora? Con el horario de contacto: si abre después de la hora,
            #    a la hora en que abre; si hoy no hay horario o ya cerró, hoy no se envía.
            from horario_contacto import hora_de_carga_efectiva, motivo_fuera_de_horario
            efectiva = hora_de_carga_efectiva(hoy, f"{hh:02d}:{mm:02d}")
            if efectiva is None:
                logger_sms.info(f"🌙 Recurrente SMS #{prog.id}: hoy no se envía (domingo, festivo o fuera del horario de contacto)")
                return
            hh, mm = map(int, efectiva.split(":"))
            objetivo = COLOMBIA_TZ.localize(
                datetime.combine(hoy, datetime.min.time())
            ).replace(hour=hh, minute=mm, second=0, microsecond=0)

            if ahora < objetivo:
                logger_sms.info(f"⏰ Recurrente SMS #{prog.id}: aún no es la hora")
                return
            motivo_horario = motivo_fuera_de_horario(ahora)
            if motivo_horario:
                logger_sms.info(f"🌙 Recurrente SMS #{prog.id}: {motivo_horario}")
                return

            # 3) ¿Ya pasó fecha_fin?
            if prog.fecha_fin:
                try:
                    ffin = datetime.strptime(prog.fecha_fin, "%Y-%m-%d").date()
                    if hoy > ffin:
                        logger_sms.info(f"🛑 Recurrente SMS #{prog.id}: pasó fecha_fin, completando")
                        prog.estado = 'completado'
                        prog.fecha_actualizacion = datetime.utcnow()
                        db.session.commit()
                        _sms_desagendar(prog)
                        return
                except Exception:
                    pass

            # 4) Reintentos: máximo 2 por día, 10 minutos entre uno y otro (#44).
            from wolkvox_programaciones import motivo_para_no_intentar
            motivo = motivo_para_no_intentar(prog, ahora)
            if motivo:
                logger_sms.info(f"⏸️ Recurrente SMS #{prog.id}: {motivo}")
                return
        elif _sms_simple_fuera_de_horario(prog, ahora):
            return

        # ---------- EJECUTAR ----------
        from wolkvox_programaciones import registrar_intento, registrar_fallo, MAX_INTENTOS_POR_DIA
        otro = _otro_pc_la_corre("sms", prog.id, prog.campana, prog.consulta_sql)
        if otro:   # un solo PC: la corre otro; hoy aquí no se intenta más
            motivo = _motivo_otro_pc(otro)
            prog.ultimo_error = motivo
            if tipo == 'simple':
                prog.estado = 'fallido'
            else:
                registrar_intento(prog, ahora)
                prog.intentos_hoy = MAX_INTENTOS_POR_DIA
            prog.fecha_actualizacion = datetime.utcnow()
            db.session.commit()
            registro_logs.registrar_envio("SMS", "NO CORRIÓ", usuario=prog.usuario, campana=prog.campana or "",
                                          programacion=prog.id, error=motivo)
            log_activity(f"⚠️ SMS programado #{prog.id} '{prog.campana}': lo corre el PC «{otro}», aquí no.", "WARNING")
            return
        registrar_intento(prog, ahora)
        db.session.commit()
        try:
            logger_sms.info(f"📤 Ejecutando SMS {tipo.upper()} #{prog.id} - {prog.campana}")

            global bq_client
            if bq_client is None:
                init_bigquery()

            config = (CONFIG or load_config())
            infobip_config = config.get("infobip", {})

            if prog.filas_excel:
                # Filtro de cartera otra vez al enviar: el recaudo del mes cambia desde que se programó.
                # con_contacto: las guardadas antes traían el cliente solo en Id Cliente.
                from services.sms_excel import con_contacto
                filas = _filtro_cartera_filas(con_contacto(json.loads(prog.filas_excel)))["filas"]
            else:
                fetched = fetch_sms_query_rows(bq_client, prog.consulta_sql)
                if not fetched.get("success"):
                    raise SmsServiceError(fetched.get("message", "Error en consulta"))
                filas = fetched["rows"]
                if prog.link_whatsapp:
                    from services.sms_excel import aplicar_link_whatsapp
                    aplicar_link_whatsapp(filas, prog.link_whatsapp, prog.id_mensaje or "")
            if prog.link_mensaje:
                from services.sms_excel import aplicar_link_mensaje
                aplicar_link_mensaje(filas, prog.link_mensaje)

            if (prog.proveedor or 'cocom') == 'raptor':
                # Igual que COCOM: lo que lanza excepción pasa antes de llamar a Raptor (se reintenta
                # con las mismas reglas); el envío sigue en segundo plano y termina en al_terminar.
                _sms_programado_raptor(prog, filas, tipo, config)
                return

            # Todo lo que lanza una excepción pasa antes de llamar a Infobip
            # (consulta, lista negra, base vacía): reintentar no repite SMS.
            resultado = _enviar_sms_con_log(
                filas,
                prog.plantilla,
                infobip_config,
                programacion=prog.id,
                client=bq_client,
                campaign=prog.campana or "",
                usuario=prog.usuario or "sistema",
                query_sql=prog.consulta_sql,
                allow_resend=bool(prog.confirmar_reenvio),
                flash=bool(prog.flash), **_sms_ids_de_programacion(prog),
            )

            if tipo == 'simple':
                prog.estado = 'enviado'

            prog.fecha_ejecucion = datetime.utcnow()
            prog.total_destinatarios = resultado.get("total_preparados", 0)
            # Lotes que Infobip rechazó: se avisa, pero no se reintenta (los
            # demás lotes ya salieron y se repetirían).
            lotes_fallidos = resultado.get("lotes_fallidos", 0)
            prog.ultimo_error = (f"{lotes_fallidos} de {lotes_fallidos + resultado.get('lotes_enviados', 0)} "
                                 f"lotes no los recibió Infobip") if lotes_fallidos else None
            prog.fecha_actualizacion = datetime.utcnow()
            db.session.commit()

            logger_sms.info(f"✅ SMS {tipo.capitalize()} enviado: #{prog.id}")
            if lotes_fallidos:
                log_activity(f"⚠️ SMS programado #{prog.id} '{prog.campana}': {prog.ultimo_error}", "WARNING")
            registro = resultado.get("registro_smslog") or {}
            if registro.get("errores"):
                log_activity(f"⚠️ SMS programado #{prog.id}: solo {registro.get('guardados', 0)} de "
                             f"{registro.get('total', 0)} SMS quedaron en SmsLog ({registro['errores'][0]})", "WARNING")
            log_gui_action("SMS programado ejecutado", programacion=str(prog.id))

        except Exception as exc:
            logger_sms.exception(f"❌ Error ejecutando SMS #{prog.id}")
            if not getattr(exc, "envio_registrado", False):  # falló antes de llamar a Infobip
                registro_logs.registrar_envio("SMS", "ERROR", usuario=prog.usuario, campana=prog.campana or "",
                                              consulta=prog.consulta_sql or "", programacion=prog.id,
                                              error=f"{type(exc).__name__}: {exc}")
            # Solo el mensaje de SmsServiceError es seguro de mostrar; los demás
            # pueden traer datos de la consulta.
            mensaje = str(exc) if isinstance(exc, SmsServiceError) else f"Error inesperado ({type(exc).__name__})"
            try:
                db.session.rollback()
                if tipo == 'recurrente':
                    registrar_fallo(prog, ahora, mensaje)  # sigue 'pendiente'
                    quedan = MAX_INTENTOS_POR_DIA - (prog.intentos_hoy or 0)
                    siguiente = "reintenta en 10 min" if quedan > 0 else "vuelve a intentar mañana"
                else:
                    prog.estado = 'fallido'
                    prog.ultimo_error = mensaje
                    prog.fecha_actualizacion = datetime.utcnow()
                    siguiente = "queda fallida"
                db.session.commit()
                log_activity(f"⚠️ SMS programado #{prog.id} '{prog.campana}' falló: {mensaje} ({siguiente})", "WARNING")
            except Exception:
                logger_sms.exception(f"No se pudo guardar el error de la programación SMS #{prog.id}")


def _sms_programado_raptor(prog, filas, tipo, config):
    """
    Programación SMS por Raptor (una vez o todos los días; cada N minutos sigue solo COCOM).
    Corre con las mismas reglas que COCOM (horario de contacto, intentos del día, un solo PC):
    execute_sms_schedule ya las revisó. Valida y prepara aquí (un error sale como excepción y
    se reintenta como en COCOM, sin haber enviado nada) y envía en segundo plano
    (services/raptor_sms.py, máx. 8.000 cada 5 min). Mientras envía queda 'enviando' (el revisor
    de la recurrente la salta); al terminar: la simple 'enviado' (o 'fallido' si no salió
    ninguno) y la recurrente vuelve a 'pendiente' con fecha_ejecucion de hoy (no repite hoy).
    Un fallo a mitad del envío NO se reintenta: repetiría SMS.
    """
    import services.raptor_sms as raptor_sms
    from database import ProgramacionSms
    prog_id, campana, usuario = prog.id, prog.campana or "", prog.usuario or "sistema"
    plantilla, consulta = prog.plantilla, prog.consulta_sql
    reloj = registro_logs.Cronometro()
    flash = bool(getattr(prog, "flash", False))
    datos = _sms_raptor_datos(plantilla, bool(prog.confirmar_reenvio), flash)

    def al_terminar(t):
        try:   # el log no puede dejar la programación pegada en 'enviando'
            _sms_raptor_registrar_final(t, rows=filas, plantilla=plantilla, campaign=campana, usuario=usuario,
                                        origen=consulta, datos=datos, reloj=reloj,
                                        origen_log=f"programación automática #{prog_id}", programacion=prog_id)
        except Exception:
            logger_sms.exception(f"SMS #{prog_id} (Raptor): no se pudo registrar el final del envío")
        from wolkvox_programaciones import registrar_fallo, MAX_INTENTOS_POR_DIA
        with app.app_context():
            p = db.session.get(ProgramacionSms, prog_id)
            if not p or p.estado != 'enviando':  # cancelada mientras enviaba
                return
            ok = t["estado"] == "terminado" and not t["fallidos"] and not t["inciertos"]
            mensaje = None if ok else (
                f"Raptor {t['estado']}: {t['enviados']} enviados, {t['fallidos']} fallidos, "
                f"{t['inciertos']} inciertos" + (f" ({t['error']})" if t.get("error") else ""))[:1000]
            # No salió ninguno (ni enviado ni incierto) y nadie lo detuvo: reintentar no repite SMS,
            # así que la recurrente sigue las reglas de intentos (10 min, máx. 2 por día), como COCOM.
            nada_salio = not t["enviados"] and not t["inciertos"] and t["estado"] != "detenido"
            if tipo == 'recurrente' and nada_salio:
                registrar_fallo(p, _sms_now(), mensaje)   # 'pendiente', sin fecha_ejecucion de hoy
                quedan = MAX_INTENTOS_POR_DIA - (p.intentos_hoy or 0)
                siguiente = "reintenta en 10 min" if quedan > 0 else "vuelve a intentar mañana"
            else:
                p.fecha_ejecucion = datetime.utcnow()
                p.total_destinatarios = t["total"] - t["control"]
                p.ultimo_error = mensaje
                p.estado = ('enviado' if t["enviados"] else 'fallido') if tipo == 'simple' else 'pendiente'
                p.fecha_actualizacion = datetime.utcnow()
                siguiente = "no se reintenta (repetiría SMS)" if tipo == 'recurrente' else ""
            db.session.commit()
            logger_sms.info(f"✅ SMS {tipo.capitalize()} por Raptor #{prog_id}: {t['estado']}, "
                            f"{t['enviados']} enviados, {t['fallidos']} fallidos, {t['inciertos']} inciertos")
            if not ok:
                log_activity(f"⚠️ SMS programado #{prog_id} '{campana}' (Raptor): {mensaje}"
                             + (f" ({siguiente})" if siguiente else ""), "WARNING")

    # 'enviando' antes de lanzar el hilo: un envío corto podría terminar antes del commit.
    prog.estado = 'enviando'
    db.session.commit()
    try:
        r = raptor_sms.iniciar_envio(filas, plantilla, client=bq_client, config_general=config,
                                     campaign=campana, usuario=usuario, query_sql=consulta,
                                     allow_resend=bool(prog.confirmar_reenvio), al_terminar=al_terminar,
                                     flash=flash)
    except Exception as exc:
        from services.sms_service import SinDestinatariosSms
        if isinstance(exc, SinDestinatariosSms):
            datos["Motivo"] = str(exc)
        registro_logs.registrar_envio("SMS", "SIN CLIENTES" if isinstance(exc, SinDestinatariosSms) else "ERROR",
                                      clientes={"filas": len(filas or [])}, datos=datos,
                                      error=None if isinstance(exc, SinDestinatariosSms) else f"{type(exc).__name__}: {exc}",
                                      duracion=reloj.segundos(), usuario=usuario, campana=campana,
                                      consulta=consulta or "", programacion=prog_id)
        exc.envio_registrado = True
        raise   # execute_sms_schedule la deja reintentable (recurrente) o fallida (simple), como en COCOM
    logger_sms.info(f"📤 SMS {tipo.capitalize()} por Raptor #{prog_id}: empezó, {r['a_enviar']} SMS "
                    f"(+{r['control']} de control), trabajo {r['trabajo_id']}")
    log_task(f"📨 Raptor (programación #{prog_id}): '{campana}' empezó, {r['a_enviar']} SMS")


def _sms_ejecutar_vuelta(prog, reenvio=None):
    """
    Recurrente SMS cada N minutos: si toca una vuelta (programaciones_intervalo),
    vuelve a correr la consulta y envía solo a los clientes que hoy no han
    recibido por esta programación. Cada vuelta tiene un
    intento: si falla queda el error y la siguiente vuelta lo vuelve a intentar.
    reenvio: turnos que no salieron (Reenviar): la vuelta corre ya, como el último de ellos.
    """
    from database import db
    from programaciones_intervalo import vuelta_pendiente, empezar_vuelta, terminar_vuelta
    from services.sms_service import SinDestinatariosSms, detectar_columna_telefono

    ahora = _sms_now()
    hoy = ahora.date()
    if prog.fecha_fin and hoy.isoformat() > prog.fecha_fin:
        logger_sms.info(f"🛑 SMS recurrente #{prog.id}: pasó fecha_fin, completando")
        prog.estado = 'completado'
        prog.fecha_actualizacion = datetime.utcnow()
        db.session.commit()
        _sms_desagendar(prog)
        return
    vuelta = reenvio[-1] if reenvio else vuelta_pendiente(prog, ahora)
    if not vuelta:
        return
    registro_logs.fijar_turno(", ".join(reenvio) if reenvio else vuelta)
    empezar_vuelta(prog, vuelta, ahora)
    otro = _otro_pc_la_corre("sms", prog.id, prog.campana, prog.consulta_sql)
    if otro:   # un solo PC: la corre otro (la vuelta queda hecha para no repetir cada minuto)
        prog.ultimo_error = _motivo_otro_pc(otro)
        prog.resumen_vuelta = f"{vuelta}: la corre el PC {otro}"[:250]
        db.session.commit()
        registro_logs.registrar_envio("SMS", "NO CORRIÓ", usuario=prog.usuario, campana=prog.campana or "",
                                      programacion=prog.id, error=prog.ultimo_error)
        return
    db.session.commit()
    etiqueta = f"SMS recurrente #{prog.id} '{prog.campana}' (vuelta {vuelta}" + (", reenvío" if reenvio else "") + ")"
    logger_sms.info(f"📤 {etiqueta}")
    claves, salio = set(), False
    try:
        global bq_client
        if bq_client is None:
            init_bigquery()
        fetched = fetch_sms_query_rows(bq_client, prog.consulta_sql)
        if not fetched.get("success"):
            raise SmsServiceError(fetched.get("message", "Error en consulta"))
        filas = fetched["rows"]
        if prog.link_mensaje:
            from services.sms_excel import aplicar_link_mensaje
            aplicar_link_mensaje(filas, prog.link_mensaje)
        columna = detectar_columna_telefono(filas) if filas else None
        nuevas, claves_nuevas, repetidas = _vuelta_filtrar("sms", prog, filas, lambda f: f.get(columna), hoy)
        claves = _vuelta_guardar_enviados("sms", prog, hoy, claves_nuevas)
        enviados, lotes_fallidos, lotes_enviados = 0, 0, 0
        if nuevas:
            try:
                # Todo lo que lanza una excepción pasa antes de llamar a Infobip.
                resultado = _enviar_sms_con_log(
                    nuevas, prog.plantilla, (CONFIG or load_config()).get("infobip", {}),
                    programacion=prog.id, client=bq_client, campaign=prog.campana or "",
                    usuario=prog.usuario or "sistema", query_sql=prog.consulta_sql,
                    allow_resend=bool(prog.confirmar_reenvio), flash=bool(prog.flash), **_sms_ids_de_programacion(prog),
                )
                salio = True
                enviados = resultado.get("total_preparados", 0)
                lotes_fallidos, lotes_enviados = resultado.get("lotes_fallidos", 0), resultado.get("lotes_enviados", 0)
            except SinDestinatariosSms:
                pass  # lista negra o duplicados del día: en esta vuelta no hay a quién enviar (ya quedó en logs/envios)
        else:
            _registrar_sin_clientes("SMS", prog, prog.campana, (
                f"Ya recibieron hoy por esta programación ({repetidas})." if filas
                else "La consulta no trajo registros."), clientes={"consultados": len(filas), "ya recibieron hoy": repetidas},
                vuelta=vuelta)
        terminar_vuelta(prog, vuelta, enviados, len(nuevas), repetidas)
        prog.ultimo_error = (f"{lotes_fallidos} de {lotes_fallidos + lotes_enviados} lotes de la vuelta {vuelta} "
                             f"no los recibió Infobip") if lotes_fallidos else None
        if enviados:
            prog.fecha_ejecucion = datetime.utcnow()
        prog.total_destinatarios = prog.enviados_hoy or 0
        prog.fecha_actualizacion = datetime.utcnow()
        db.session.commit()
        logger_sms.info(f"✅ {etiqueta}: {prog.resumen_vuelta}")
        if enviados:
            log_activity(f"📤 {etiqueta}: {enviados} SMS a clientes nuevos (hoy {prog.enviados_hoy}).")
        if lotes_fallidos:
            log_activity(f"⚠️ {etiqueta}: {prog.ultimo_error}", "WARNING")
    except Exception as exc:
        logger_sms.exception(f"❌ Error en {etiqueta}")
        db.session.rollback()
        if not salio:
            _vuelta_quitar_enviados("sms", prog.id, hoy, claves)
        if not getattr(exc, "envio_registrado", False):  # falló antes de llamar a Infobip
            registro_logs.registrar_envio("SMS", "ERROR", usuario=prog.usuario, campana=prog.campana or "",
                                          consulta=prog.consulta_sql or "", programacion=prog.id,
                                          error=f"{type(exc).__name__}: {exc}")
        # Solo el mensaje de SmsServiceError es seguro de mostrar.
        mensaje = str(exc) if isinstance(exc, SmsServiceError) else f"Error inesperado ({type(exc).__name__})"
        try:
            terminar_vuelta(prog, vuelta, error=mensaje)
            prog.ultimo_error = f"Vuelta {vuelta}: {mensaje}"[:1000]
            prog.fecha_actualizacion = datetime.utcnow()
            db.session.commit()
            log_activity(f"⚠️ {etiqueta} falló: {mensaje} (sigue en la próxima vuelta)", "WARNING")
        except Exception:
            logger_sms.exception(f"No se pudo guardar el error de la vuelta SMS #{prog.id}")


def agendar_programacion_sms(prog):
    """Registra el job correcto en el scheduler según el tipo."""
    job_id = _sms_job_id(prog)

    try:
        scheduler.remove_job(job_id)
    except Exception:
        pass

    if prog.estado != 'pendiente':
        return

    # En la copia de prueba no se envían SMS (#45): la programación queda
    # guardada, pero sin job.
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        logger_sms.warning(f"🧪 Copia de prueba: SMS #{prog.id} no se agenda (aquí no se envían SMS).")
        return

    tipo = (prog.tipo_programacion or 'simple').lower()

    # ---------- SIMPLE: DateTrigger a la hora exacta ----------
    if tipo == 'simple':
        if not prog.fecha_programada:
            logger_sms.warning(f"⚠️ SMS simple #{prog.id}: sin fecha_programada")
            return

        fecha = prog.fecha_programada
        if fecha.tzinfo is None:
            fecha = COLOMBIA_TZ.localize(fecha)
        else:
            fecha = fecha.astimezone(COLOMBIA_TZ)

        ahora = _sms_now()
        run_date = fecha if fecha > ahora else ahora + timedelta(seconds=5)

        scheduler.add_job(
            execute_sms_schedule,
            trigger=DateTrigger(run_date=run_date),
            args=[str(prog.id)],
            id=job_id,
            replace_existing=True,
            misfire_grace_time=3600,
        )
        logger_sms.info(f"🗓️ SMS simple #{prog.id} agendado para {run_date}")

    # ---------- RECURRENTE: IntervalTrigger cada 10 min (cada 1 min si va por vueltas) ----------
    elif tipo == 'recurrente':
        from programaciones_intervalo import tiene_intervalo
        revisar_cada = 1 if tiene_intervalo(prog) else 10
        scheduler.add_job(
            execute_sms_schedule,
            trigger=IntervalTrigger(minutes=revisar_cada),
            args=[str(prog.id)],
            id=job_id,
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        logger_sms.info(f"🔄 SMS recurrente #{prog.id} agendado (revisa cada {revisar_cada} min)")


def _sms_desagendar(prog):
    """Quita el job del scheduler (y el de un Reenviar que estuviera por salir)."""
    try:
        scheduler.remove_job(_sms_job_id(prog))
        logger_sms.info(f"🗑️ Job SMS removido: {_sms_job_id(prog)}")
    except Exception:
        pass
    try:
        scheduler.remove_job(f"sms_reenvio_{prog.id}")
    except Exception:
        pass


def cargar_programaciones_sms_al_iniciar():
    """
    Al arrancar, re-agenda las programaciones SMS pendientes (los jobs se
    pierden al reiniciar). Una simple cuya hora pasó hace más de 1 hora queda
    fallida, como en email: no se envía tarde sin que nadie lo sepa.
    """
    from database import db, ProgramacionSms
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        logger_sms.warning("🧪 Copia de prueba: no se recargan las programaciones SMS.")
        return
    try:
        with app.app_context():
            # Raptor envía en segundo plano: si Omnic se reinició a mitad, el resto se perdió.
            # No se reintenta (repetiría los que ya salieron): la simple queda fallida y la
            # recurrente sigue el siguiente día (fecha_ejecucion de hoy).
            for prog in ProgramacionSms.query.filter_by(estado='enviando').all():
                prog.ultimo_error = ("Omnic se reinició mientras Raptor enviaba: el resto no salió. "
                                     "Revise en Historial de envíos cuántos salieron.")
                prog.fecha_ejecucion = datetime.utcnow()
                prog.estado = 'fallido' if (prog.tipo_programacion or 'simple').lower() == 'simple' else 'pendiente'
                prog.fecha_actualizacion = datetime.utcnow()
                db.session.commit()
                log_activity(f"⚠️ SMS programado #{prog.id} '{prog.campana}' (Raptor): {prog.ultimo_error}", "WARNING")
            pendientes = ProgramacionSms.query.filter_by(estado='pendiente').all()
            logger_sms.info(f"🔁 Re-agendando {len(pendientes)} programaciones SMS pendientes")
            ahora = _sms_now()
            for prog in pendientes:
                try:
                    if (prog.tipo_programacion or 'simple').lower() == 'simple' and prog.fecha_programada:
                        fecha = prog.fecha_programada
                        fecha = COLOMBIA_TZ.localize(fecha) if fecha.tzinfo is None else fecha.astimezone(COLOMBIA_TZ)
                        if ahora - fecha > timedelta(hours=1):
                            prog.estado = 'fallido'
                            prog.ultimo_error = "No se envió: la app estaba apagada a la hora programada."
                            prog.fecha_actualizacion = datetime.utcnow()
                            db.session.commit()
                            log_activity(f"⚠️ SMS programado #{prog.id} '{prog.campana}' para "
                                         f"{fecha:%Y-%m-%d %H:%M} no se envió (pasó más de 1 hora con la "
                                         f"app apagada): queda fallido.", "WARNING")
                            continue
                    agendar_programacion_sms(prog)
                except Exception as e:
                    logger_sms.exception(f"Error agendando SMS #{prog.id}: {e}")
    except Exception as e:
        logger_sms.exception(f"Error cargando programaciones SMS: {e}")


# Al arrancar (unos segundos después, como las de email). Antes no se llamaba:
# tras cada reinicio las programaciones SMS dejaban de ejecutarse.
scheduler.add_job(cargar_programaciones_sms_al_iniciar, trigger=DateTrigger(
    run_date=datetime.now(COLOMBIA_TZ) + timedelta(seconds=20)), id="sms_recargar_programaciones",
    replace_existing=True)


# ==================== API SMS - PROGRAMAR ====================

def _sms_proveedor(data):
    """'cocom' (Infobip, por defecto) o 'raptor'. Otro valor → ValueError."""
    proveedor = (data.get("proveedor") or "cocom").strip().lower()
    if proveedor not in ("cocom", "raptor"):
        raise ValueError(f"Proveedor de SMS no válido: {proveedor}.")
    return proveedor


def _sms_flash(data, proveedor):
    """SMS flash: Raptor (is_flash = 1) y COCOM ("flash": true de Infobip). Solo true / 1 / "true"
    / "1" / "si" cuentan como flash (el texto "false" no)."""
    valor = data.get("flash")
    si = valor is True or valor == 1 or str(valor).strip().lower() in ("true", "1", "si", "sí")
    return si and proveedor in ("cocom", "raptor")


SMS_RAPTOR_ENVIANDO = ("Raptor todavía está enviando esta programación: espera a que termine "
                       "(en SMS › Programaciones sale «Enviando (Raptor)»).")
SMS_RAPTOR_SIN_INTERVALO = ("Cada N minutos por Raptor no está disponible (Raptor envía máx. 8.000 cada 5 min: "
                            "una vuelta podría arrancar con la anterior enviando). Use una vez o todos los días, "
                            "o envíe por COCOM.")

@app.route("/api/sms/programar", methods=["POST"])
def sms_programar_simple():
    """Programa un envío SMS UNA sola vez a una fecha/hora específica."""
    from services.sms_service import (
        guardar_programacion, aplicar_validaciones, SmsServiceError
    )

    global bq_client
    if bq_client is None:
        init_bigquery()

    data = request.get_json(silent=True) or {}
    query = (data.get("query") or "").strip()
    plantilla = (data.get("plantilla") or "").strip()
    campana = (data.get("campana") or "").strip()
    # Quien envía/programa = el usuario con sesión (logs/ y registros); el campo del formulario queda de respaldo.
    usuario = registro_logs.usuario_sesion() or (data.get("usuario") or "").strip()
    allow_resend = bool(data.get("confirmar_reenvio", False))
    fecha_programada = (data.get("fecha_programada") or "").strip()

    if not (query or data.get("excel_id")) or not plantilla or not fecha_programada:
        return jsonify({
            "success": False,
            "message": "Consulta (o Excel), plantilla y fecha programada son obligatorias."
        }), 400

    try:
        run_date = datetime.fromisoformat(fecha_programada)
        if run_date.tzinfo is None:
            run_date = COLOMBIA_TZ.localize(run_date)
        else:
            run_date = run_date.astimezone(COLOMBIA_TZ)

        if run_date <= datetime.now(COLOMBIA_TZ):
            raise SmsServiceError("La fecha programada debe ser futura.")

        rows, origen, error_response = _sms_filas_de_peticion(data)
        if error_response:
            return error_response
        # Con Excel la base se guarda en la programación (la consulta queda
        # como "Excel: <archivo>" para verla en el listado).
        filas_excel = json.dumps(rows, ensure_ascii=False) if data.get("excel_id") else None

        mensajes_validos, _ = aplicar_validaciones(
            rows, plantilla, bq_client, allow_resend=allow_resend
        )
        if not mensajes_validos:
            raise SmsServiceError("La programación no tiene destinatarios válidos.")

        schedule_id = guardar_programacion(
            query=origen,
            plantilla=plantilla,
            campaign=campana,
            usuario=usuario,
            allow_resend=allow_resend,
            total_dest=len(mensajes_validos),
            tipo_programacion="simple",
            fecha_programada=run_date.isoformat(),
            hora_inicio=run_date.strftime("%H:%M"),
            filas_excel=filas_excel,
            proveedor=_sms_proveedor(data),
            flash=_sms_flash(data, _sms_proveedor(data)),
            # Con Excel el link ya va en las filas; con consulta se aplica al ejecutar.
            link_whatsapp=None if filas_excel else ((data.get("link_whatsapp") or "").strip() or None),
        )

        from database import ProgramacionSms
        prog = ProgramacionSms.query.get(schedule_id)
        _sms_guardar_ids(prog, data)
        agendar_programacion_sms(prog)

        log_gui_action(
            "SMS programado (simple)",
            programacion=schedule_id,
            fecha=run_date.isoformat(),
        )

        return jsonify({
            "success": True,
            "id": schedule_id,
            "tipo_programacion": "simple",
            "fecha_programada": run_date.isoformat(),
            "total_destinatarios": len(mensajes_validos),
            "message": "SMS programado correctamente.",
        })

    except (ValueError, SmsServiceError) as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        logger_sms.exception("Error programando SMS simple")
        return jsonify({"success": False, "message": str(exc)}), 500


@app.route("/api/sms/programar-recurrente", methods=["POST"])
def sms_programar_recurrente():
    """Programa un envío SMS recurrente diario a una hora hasta fecha_fin."""
    from services.sms_service import (
        guardar_programacion, aplicar_validaciones, SmsServiceError
    )

    global bq_client
    if bq_client is None:
        init_bigquery()

    data = request.get_json(silent=True) or {}
    query = (data.get("query") or "").strip()
    plantilla = (data.get("plantilla") or "").strip()
    campana = (data.get("campana") or "").strip()
    # Quien envía/programa = el usuario con sesión (logs/ y registros); el campo del formulario queda de respaldo.
    usuario = registro_logs.usuario_sesion() or (data.get("usuario") or "").strip()
    allow_resend = bool(data.get("confirmar_reenvio", False))
    hora_inicio = (data.get("hora_inicio") or "").strip()
    fecha_fin = (data.get("fecha_fin") or "").strip() or None

    if data.get("excel_id"):
        # La base de un Excel no cambia: repetirla cada día enviaría lo mismo.
        return jsonify({
            "success": False,
            "message": "Con Excel solo se puede programar un envío (no recurrente). "
                       "Para recurrentes use una consulta."
        }), 400

    if not query or not plantilla or not hora_inicio:
        return jsonify({
            "success": False,
            "message": "Consulta, plantilla y hora son obligatorias."
        }), 400

    if not re.match(r'^\d{2}:\d{2}$', hora_inicio):
        return jsonify({
            "success": False,
            "message": "Formato de hora inválido. Use HH:MM."
        }), 400

    # Cada N minutos (opcional): hora fin y descanso; cada vuelta va solo a los clientes nuevos.
    from programaciones_intervalo import leer_formulario, descripcion as descripcion_intervalo
    intervalo, error_intervalo = leer_formulario(data)
    if error_intervalo:
        return jsonify({"success": False, "message": error_intervalo}), 400
    try:
        proveedor = _sms_proveedor(data)
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    if intervalo and proveedor == "raptor":
        return jsonify({"success": False, "message": SMS_RAPTOR_SIN_INTERVALO}), 400

    try:
        rows, error_response = _get_sms_rows(query)
        if error_response:
            return error_response

        mensajes_validos, _ = aplicar_validaciones(
            rows, plantilla, bq_client, allow_resend=allow_resend
        )
        # Por vueltas la consulta puede venir vacía al programar: los clientes llegan durante el día.
        if not mensajes_validos and not intervalo:
            raise SmsServiceError("La programación no tiene destinatarios válidos.")

        schedule_id = guardar_programacion(
            query=query,
            plantilla=plantilla,
            campaign=campana,
            usuario=usuario,
            allow_resend=allow_resend,
            total_dest=len(mensajes_validos),
            tipo_programacion="recurrente",
            hora_inicio=hora_inicio,
            fecha_fin=fecha_fin,
            intervalo=intervalo,
            proveedor=proveedor,
            flash=_sms_flash(data, proveedor),
        )

        from database import ProgramacionSms
        prog = ProgramacionSms.query.get(schedule_id)
        _sms_guardar_ids(prog, data)
        agendar_programacion_sms(prog)

        cuando = descripcion_intervalo(prog) or f"todos los días a las {hora_inicio}"
        logger_sms.info(f"✅ SMS recurrente creado: #{schedule_id} ({cuando}, fecha_fin={fecha_fin})")

        return jsonify({
            "success": True,
            "id": schedule_id,
            "tipo_programacion": "recurrente",
            "hora_inicio": hora_inicio,
            "fecha_fin": fecha_fin,
            "intervalo": descripcion_intervalo(prog),
            "total_destinatarios": len(mensajes_validos),
            "message": f"SMS recurrente: {cuando}.",
        })

    except (ValueError, SmsServiceError) as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        logger_sms.exception("Error programando SMS recurrente")
        return jsonify({"success": False, "message": str(exc)}), 500


# ==================== ARRANQUE SCHEDULER SMS ====================


@app.route("/api/sms/operadores", methods=["GET"])
def sms_operadores():
    try:
        return jsonify({
            "success": True, "items": OPERADORES_SMS,
            "message": "Lista de operadores obtenida correctamente"
            })
        
    except Exception as exc:
        return jsonify({
            "success": False, "message": str(exc)
            }), 500


@app.route("/api/sms/tipos-por-operador", methods=["GET"])
def sms_tipos_por_operador():
    try:
        from database import MensajeOperacion
        operador = (request.args.get("operador") or "").strip()
        if not operador:
            return jsonify({"success": False, "message": "Se requiere operador"}), 400
        tipos = MensajeOperacion.query.filter(
            MensajeOperacion.Estado == 1,
            (MensajeOperacion.Operador == operador) | (MensajeOperacion.Operadores.contains(operador))
        ).with_entities(MensajeOperacion.Tipo).distinct().order_by(MensajeOperacion.Tipo).all()
        items = [t[0] for t in tipos if t[0]]
        return jsonify({"success": True, "items": items})
    except Exception as exc:
        return jsonify({"success": False, "message": str(exc)}), 500


@app.route("/api/sms/tipos-por-categoria", methods=["GET"])
def sms_tipos_por_categoria():
    try:
        from database import MensajeOperacion
        categoria = (request.args.get("categoria") or "").strip()
        if not categoria:
            return jsonify({"success": False, "message": "Se requiere categoría"}), 400
        tipos = MensajeOperacion.query.filter(
            MensajeOperacion.Estado == 1, MensajeOperacion.Categoria == categoria
        ).filter(MensajeOperacion.Tipo.isnot(None), MensajeOperacion.Tipo != '') \
            .with_entities(MensajeOperacion.Tipo).distinct().order_by(MensajeOperacion.Tipo).all()
        items = [t[0] for t in tipos if t[0]]
        return jsonify({"success": True, "items": items})
    except Exception as exc:
        return jsonify({"success": False, "message": str(exc)}), 500


@app.route("/api/sms/categorias", methods=["GET"])
def sms_categorias():
    try:
        from database import MensajeOperacion
        categorias = MensajeOperacion.query.filter(
            MensajeOperacion.Estado == 1,
            MensajeOperacion.Categoria.isnot(None), MensajeOperacion.Categoria != ''
        ).with_entities(MensajeOperacion.Categoria).distinct().order_by(MensajeOperacion.Categoria).all()
        items = [c[0] for c in categorias if c[0]]
        return jsonify({"success": True, "items": items})
    except Exception as exc:
        return jsonify({"success": False, "message": str(exc)}), 500


@app.route("/api/sms/categorias-por-operador", methods=["GET"])
def sms_categorias_por_operador():
    try:
        from database import MensajeOperacion
        operador = (request.args.get("operador") or "").strip()
        if not operador:
            return jsonify({"success": False, "message": "Se requiere operador"}), 400
        categorias = MensajeOperacion.query.filter(
            MensajeOperacion.Estado == 1,
            (MensajeOperacion.Operador == operador) | (MensajeOperacion.Operadores.contains(operador)),
            MensajeOperacion.Categoria.isnot(None), MensajeOperacion.Categoria != ''
        ).with_entities(MensajeOperacion.Categoria).distinct().order_by(MensajeOperacion.Categoria).all()
        items = [c[0] for c in categorias if c[0]]
        return jsonify({"success": True, "items": items})
    except Exception as exc:
        return jsonify({"success": False, "message": str(exc)}), 500


@app.route("/api/sms/tipos", methods=["GET"])
def sms_tipos_flexibles():
    try:
        from database import MensajeOperacion
        operador = (request.args.get("operador") or "").strip()
        categoria = (request.args.get("categoria") or "").strip()
        query = MensajeOperacion.query.filter(MensajeOperacion.Estado == 1)
        if operador:
            query = query.filter((MensajeOperacion.Operador == operador) | (MensajeOperacion.Operadores.contains(operador)))
        if categoria:
            query = query.filter(MensajeOperacion.Categoria == categoria)
        tipos = query.filter(MensajeOperacion.Tipo.isnot(None), MensajeOperacion.Tipo != '') \
            .with_entities(MensajeOperacion.Tipo).distinct().order_by(MensajeOperacion.Tipo).all()
        items = [t[0] for t in tipos if t[0]]
        return jsonify({"success": True, "items": items})
    except Exception as exc:
        return jsonify({"success": False, "message": str(exc)}), 500


@app.route("/api/sms/mensajes-operacion", methods=["GET"])
def sms_mensajes_operacion_flexible():
    try:
        from database import MensajeOperacion
        operador = (request.args.get("operador") or "").strip()
        tipo = (request.args.get("tipo") or "").strip()
        categoria = (request.args.get("categoria") or "").strip()
        query = MensajeOperacion.query.filter(MensajeOperacion.Estado == 1)
        if operador:
            query = query.filter((MensajeOperacion.Operador == operador) | (MensajeOperacion.Operadores.contains(operador)))
        if tipo:
            query = query.filter(MensajeOperacion.Tipo == tipo)
        if categoria:
            query = query.filter(MensajeOperacion.Categoria == categoria)
        mensajes = query.order_by(MensajeOperacion.Operador, MensajeOperacion.Tipo, MensajeOperacion.id.desc()).all()
        items = [m.to_dict() for m in mensajes]
        return jsonify({"success": True, "items": items})
    except Exception as exc:
        return jsonify({"success": False, "message": str(exc)}), 500


# ==================== SMS - CRUD MENSAJES (SQLite) ====================
# Constructor de mensajes igual a Valoro: plantilla por momento del cliente y etapa (1 a 4), con el
# ID del mensaje, el ID de la campaña y el link que van en el envío a Infobip.

MOMENTOS_SUGERIDOS = ["Mora corta", "Mora larga", "Cliente al día", "Acuerdo de pago",
                      "Recordatorio de pago", "Paz y salvo"]
ETAPAS_SMS = (1, 2, 3, 4)


def _momentos_sms():
    """Momentos sugeridos más los guardados en las plantillas SMS, sin repetir."""
    from database import MensajeOperacion
    guardados = [m for (m,) in db.session.query(MensajeOperacion.Momento).distinct()]
    vistos, lista = set(), []
    for momento in MOMENTOS_SUGERIDOS + sorted(m.strip() for m in guardados if m and m.strip()):
        if momento.lower() not in vistos:
            vistos.add(momento.lower())
            lista.append(momento)
    return lista


def _leer_etapa(valor):
    """Etapa 1 a 4, o None si viene vacía. ValueError si no es válida."""
    if valor in (None, ""):
        return None
    etapa = int(valor)
    if etapa not in ETAPAS_SMS:
        raise ValueError("La etapa debe ser 1, 2, 3 o 4")
    return etapa


def _texto_o_none(valor):
    return (str(valor or "")).strip() or None


@app.route("/config-mensajes")
def config_mensajes():
    return render_template("config_mensajes.html", momentos=_momentos_sms())


@app.route("/api/sms/mensajes", methods=["GET"])
def api_mensajes_list():
    """Plantillas SMS. ?momento=X y ?etapa=N filtran; ?activos=1 solo las activas (constructor)."""
    try:
        from database import MensajeOperacion
        query = MensajeOperacion.query
        momento = (request.args.get("momento") or "").strip()
        if momento:
            query = query.filter(MensajeOperacion.Momento == momento)
        etapa = (request.args.get("etapa") or "").strip()
        if etapa:
            query = query.filter(MensajeOperacion.Etapa == int(etapa))
        if request.args.get("activos") == "1":
            query = query.filter(MensajeOperacion.Estado == 1)
        mensajes = query.order_by(MensajeOperacion.Momento, MensajeOperacion.Etapa,
                                  MensajeOperacion.id.desc()).all()
        return jsonify({"success": True, "items": [m.to_dict() for m in mensajes]})
    except Exception as exc:
        return jsonify({"success": False, "message": str(exc)}), 500


@app.route("/api/sms/mensajes", methods=["POST"])
def api_mensajes_create():
    try:
        from database import MensajeOperacion, db
        data = request.get_json() or {}
        momento = (data.get("momento") or "").strip()
        mensaje_texto = (data.get("mensaje") or "").strip()
        if not momento or not mensaje_texto:
            return jsonify({"success": False, "message": "Momento y mensaje son obligatorios"}), 400
        try:
            etapa = _leer_etapa(data.get("etapa"))
        except ValueError:
            return jsonify({"success": False, "message": "La etapa debe ser 1, 2, 3 o 4"}), 400
        nuevo = MensajeOperacion(Momento=momento, Etapa=etapa, Mensaje=mensaje_texto,
                                 Estado=int(data.get("estado", 1)), Operador="",
                                 IdMensaje=_texto_o_none(data.get("id_mensaje")),
                                 IdCampana=_texto_o_none(data.get("id_campana")),
                                 Link=_texto_o_none(data.get("link")))
        db.session.add(nuevo)
        db.session.commit()
        return jsonify({"success": True, "message": "Mensaje creado", "item": nuevo.to_dict()})
    except Exception as exc:
        return jsonify({"success": False, "message": str(exc)}), 500


@app.route("/api/sms/mensajes/<int:mensaje_id>", methods=["PUT"])
def api_mensajes_update(mensaje_id):
    try:
        from database import MensajeOperacion, db
        mensaje = db.session.get(MensajeOperacion, mensaje_id)
        if not mensaje:
            return jsonify({"success": False, "message": "Mensaje no encontrado"}), 404
        data = request.get_json() or {}
        if "momento" in data: mensaje.Momento = (data["momento"] or "").strip()
        if "etapa" in data:
            try:
                mensaje.Etapa = _leer_etapa(data["etapa"])
            except ValueError:
                db.session.rollback()
                return jsonify({"success": False, "message": "La etapa debe ser 1, 2, 3 o 4"}), 400
        if "mensaje" in data: mensaje.Mensaje = (data["mensaje"] or "").strip()
        if "id_mensaje" in data: mensaje.IdMensaje = _texto_o_none(data["id_mensaje"])
        if "id_campana" in data: mensaje.IdCampana = _texto_o_none(data["id_campana"])
        if "link" in data: mensaje.Link = _texto_o_none(data["link"])
        if "estado" in data: mensaje.Estado = int(data["estado"])
        if not mensaje.Momento or not mensaje.Mensaje:
            db.session.rollback()
            return jsonify({"success": False, "message": "Momento y mensaje son obligatorios"}), 400
        db.session.commit()
        return jsonify({"success": True, "message": "Mensaje actualizado", "item": mensaje.to_dict()})
    except Exception as exc:
        return jsonify({"success": False, "message": str(exc)}), 500


@app.route("/api/sms/mensajes/<int:mensaje_id>", methods=["DELETE"])
def api_mensajes_delete(mensaje_id):
    try:
        from database import MensajeOperacion, db
        mensaje = MensajeOperacion.query.get(mensaje_id)
        if not mensaje:
            return jsonify({"success": False, "message": "Mensaje no encontrado"}), 404
        db.session.delete(mensaje)
        db.session.commit()
        return jsonify({"success": True, "message": "Mensaje eliminado"})
    except Exception as exc:
        return jsonify({"success": False, "message": str(exc)}), 500


@app.route("/api/sms/mensajes/<int:mensaje_id>/toggle", methods=["POST"])
def api_mensajes_toggle(mensaje_id):
    try:
        from database import MensajeOperacion, db
        mensaje = MensajeOperacion.query.get(mensaje_id)
        if not mensaje:
            return jsonify({"success": False, "message": "Mensaje no encontrado"}), 404
        mensaje.Estado = 0 if mensaje.Estado == 1 else 1
        db.session.commit()
        return jsonify({"success": True, "message": f"Mensaje {'activado' if mensaje.Estado == 1 else 'desactivado'}", "estado": mensaje.Estado})
    except Exception as exc:
        return jsonify({"success": False, "message": str(exc)}), 500








# ==================== EMAIL - PÁGINA ====================

@app.route("/config-email")
def config_email():
    return render_template("config_email.html")


# ==================== EMAIL - PREVIEW ====================

@app.route("/api/email/preview", methods=["POST"])
def email_preview():
    data = request.get_json(silent=True) or {}
    query = (data.get("query") or "").strip()
    plantilla = (data.get("plantilla") or "").strip()
    asunto = (data.get("asunto") or "").strip()

    if not query or not plantilla:
        return jsonify({"success": False, "message": "La consulta SQL y la plantilla son obligatorias."}), 400

    try:
        rows, error_response = _get_sms_rows(query)
        if error_response:
            return error_response
        from services.email_service import validar_variables_plantilla
        validacion = validar_variables_plantilla(rows, plantilla, asunto)
        if not validacion["valido"]:
            return jsonify({"success": False, "message": validacion["error"], "validacion": validacion}), 400
        result = preview_email(rows, plantilla, asunto)
        if not result.get("success"):
            return jsonify(result), 400
        return jsonify({"success": True, **result})
    except Exception as exc:
        logger.exception("Error en vista previa Email")
        return jsonify({"success": False, "message": str(exc)}), 500


# ==================== EMAIL - VALIDAR ====================

def _variables_sin_campo_email(plantilla, asunto):
    """
    (variables sin campo personalizado en la cuenta de email, aviso). Esas
    variables saldrían como texto en el correo. Si no se pudo revisar la cuenta,
    la lista va vacía y el aviso dice por qué.
    """
    from services.email_service import construir_mapeo_campos, variables_sin_campo
    if not plantilla:
        return [], None
    try:
        email_config = (CONFIG or load_config()).get("email", {})
        if not email_config.get("api_key"):
            return [], "No se revisaron los campos de la cuenta de email: falta email.api_key en config.json."
        campos_api = EmailClient(email_config["api_key"]).obtener_campos_personalizados()
        if not campos_api.get("success"):
            return [], "No se pudieron leer los campos personalizados de la cuenta de email."
        mapeo = construir_mapeo_campos(email_config, campos_api.get("data", []))
        return variables_sin_campo(plantilla, asunto, mapeo), None
    except Exception as exc:
        return [], f"No se pudieron revisar los campos de la cuenta de email: {exc}"


@app.route("/api/email/validar", methods=["POST"])
def email_validar():
    try:
        data = request.get_json(silent=True) or {}
        query = (data.get("query") or "").strip()
        plantilla = (data.get("plantilla") or "").strip()
        asunto = (data.get("asunto") or "").strip()
        confirmar_reenvio = data.get("confirmar_reenvio", False)

        if not query:
            return jsonify({"success": False, "message": "Consulta SQL requerida"}), 400

        rows, error_response = _get_sms_rows(query)
        if error_response:
            return error_response

        try:
            from services.email_service import senuelos_email
            filtro = filtrar_destinatarios(bq_client, rows, confirmar_reenvio,
                                           senuelos_email((CONFIG or load_config()).get("email", {})))
        except EmailServiceError as exc:
            return jsonify({"success": False, "message": str(exc)}), 400
        validacion = {k: v for k, v in filtro.items() if k != "rows"}

        from services.email_service import validar_variables_plantilla, variables_de_plantilla, vista_previa_email
        vars_consulta = validar_variables_plantilla(rows, plantilla, asunto)
        encontradas = {v.strip().lower() for v in vars_consulta["variables_encontradas"]}
        sin_campo, aviso_campos = _variables_sin_campo_email(plantilla, asunto)
        sin_campo = {v.lower() for v in sin_campo}
        variables = [{"nombre": v, "en_consulta": v.lower() in encontradas, "sin_campo": v.lower() in sin_campo}
                     for v in variables_de_plantilla(plantilla, asunto)]

        # Vista previa con los datos de los clientes que sí recibirían el correo
        # (si los filtros los quitan a todos, con las primeras filas de la consulta).
        preview = vista_previa_email(filtro["rows"] or rows, plantilla, asunto, validacion["email_column"])
        validacion["aviso_campos"] = aviso_campos

        return jsonify({"success": True, **validacion, "preview": preview, "variables": variables})
    except Exception as exc:
        logger.exception("Error validando email")
        return jsonify({"success": False, "message": str(exc)}), 500


# ==================== EMAIL - ENVIAR ====================

@app.route("/api/email/enviar", methods=["POST"])
def email_send():
    """Envía emails ya (la lógica vive en services.email_service.enviar_campana_email)."""
    data = request.get_json(silent=True) or {}
    query = (data.get("query") or "").strip()
    plantilla = (data.get("plantilla") or "").strip()
    asunto = (data.get("asunto") or "").strip()
    campana_nombre = (data.get("campana") or "").strip()
    # Quien envía/programa = el usuario con sesión (logs/ y registros); el campo del formulario queda de respaldo.
    usuario = registro_logs.usuario_sesion() or (data.get("usuario") or "").strip()
    reply_email = (data.get("reply_email") or "").strip()
    confirmar_reenvio = data.get("confirmar_reenvio", False)

    if not query or not plantilla:
        return jsonify({"success": False, "message": "La consulta SQL y la plantilla son obligatorias."}), 400

    try:
        rows, error_response = _get_sms_rows(query)
        if error_response:
            return error_response
        plantilla_guardada = _plantilla_email_del_envio(data)
        resultado = _enviar_email_con_log(
            bq_client, rows, plantilla, asunto, _campana_con_plantilla(campana_nombre, plantilla_guardada),
            usuario, reply_email, confirmar_reenvio, (CONFIG or load_config()).get("email", {}),
            consulta=query,
        )
        _registrar_uso_plantilla_email(plantilla_guardada)
        log_gui_action("Envio Email", campana_id=resultado["campana_id"], enviados=resultado["enviados"])
        mensaje = (f"{resultado['enviados']} emails enviados (campaña {resultado['campana_id']}: "
                   f"{resultado['estado_campana']} en la plataforma de email)") + _aviso_fallidos_email(resultado)
        log_activity(f"📧 Envío de email '{campana_nombre}': {mensaje}")
        return jsonify({"success": True, **resultado, "message": mensaje})
    except (EmailServiceError, EmailClientError) as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        logger.exception("Error enviando emails")
        return jsonify({"success": False, "message": str(exc)}), 500

# ==================== EMAIL - HISTORIAL ====================

@app.route("/api/email/historial")
def email_history():
    try:
        from google.cloud import bigquery
        page = max(1, int(request.args.get("page", 1)))
        per_page = min(100, max(1, int(request.args.get("per_page", 25))))
        offset = (page - 1) * per_page

        clauses = []
        parameters = []
        fecha = (request.args.get("fecha") or "").strip()
        if fecha:
            clauses.append("DATE(fecha_envio) = @fecha")
            parameters.append(bigquery.ScalarQueryParameter("fecha", "DATE", fecha))
        campana = (request.args.get("campana") or "").strip()
        if campana:
            clauses.append("LOWER(campana) LIKE LOWER(@campana)")
            parameters.append(bigquery.ScalarQueryParameter("campana", "STRING", f"%{campana}%"))
        email = (request.args.get("email") or "").strip()
        if email:
            clauses.append("email LIKE @email")
            parameters.append(bigquery.ScalarQueryParameter("email", "STRING", f"%{email}%"))

        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        parameters.extend([
            bigquery.ScalarQueryParameter("limit", "INT64", per_page),
            bigquery.ScalarQueryParameter("offset", "INT64", offset)
        ])

        query_sql = f"""
            SELECT * FROM `{EMAIL_LOG_TABLE}` {where}
            ORDER BY fecha_envio DESC LIMIT @limit OFFSET @offset
        """
        job_config = bigquery.QueryJobConfig(query_parameters=parameters)
        df = bq_client.query(query_sql, job_config=job_config).to_dataframe()
        items = df.to_dict('records') if not df.empty else []
        return jsonify({"success": True, "page": page, "items": items})
    except Exception as exc:
        logger.exception("Error en historial Email")
        return jsonify({"success": False, "message": str(exc)}), 500


# ==================== EMAIL - PROGRAMAR ====================

@app.route("/api/email/programar", methods=["POST"])
def email_schedule():
    data = request.get_json(silent=True) or {}
    query = (data.get("query") or "").strip()
    plantilla = (data.get("plantilla") or "").strip()
    asunto = (data.get("asunto") or "").strip()
    campana_nombre = (data.get("campana") or "").strip()
    # Quien envía/programa = el usuario con sesión (logs/ y registros); el campo del formulario queda de respaldo.
    usuario = registro_logs.usuario_sesion() or (data.get("usuario") or "").strip()
    reply_email = (data.get("reply_email") or "").strip()
    fecha_programada = (data.get("fecha_programada") or "").strip()

    if not query or not plantilla or not fecha_programada:
        return jsonify({"success": False, "message": "Consulta, plantilla y fecha son obligatorias."}), 400

    try:
        run_date = datetime.fromisoformat(fecha_programada)
        if run_date.replace(tzinfo=None) <= datetime.now(COLOMBIA_TZ).replace(tzinfo=None):
            raise EmailServiceError("La fecha programada debe ser futura.")

        rows, error_response = _get_sms_rows(query)
        if error_response:
            return error_response

        from services.email_service import validar_variables_plantilla
        validacion = validar_variables_plantilla(rows, plantilla, asunto)
        if not validacion["valido"]:
            return jsonify({"success": False, "message": validacion["error"], "validacion": validacion}), 400
        sin_campo, _ = _variables_sin_campo_email(plantilla, asunto)
        if sin_campo:
            return jsonify({"success": False, "message":
                f"Estas variables no tienen campo personalizado en la cuenta de email y el envío fallaría: "
                f"{', '.join(sin_campo)}. Créalas en la cuenta o quítalas de la plantilla."}), 400

        plantilla_guardada = _plantilla_email_del_envio(data)
        schedule_id = str(uuid4())
        # Hora de Colombia (sin zona), como el resto de programaciones.
        if run_date.tzinfo is not None:
            run_date = run_date.astimezone(COLOMBIA_TZ).replace(tzinfo=None)
        now = datetime.now(timezone.utc).isoformat()

        from google.cloud import bigquery
        job_config = bigquery.QueryJobConfig(query_parameters=[
            bigquery.ScalarQueryParameter("id", "STRING", schedule_id),
            bigquery.ScalarQueryParameter("fecha_prog", "TIMESTAMP", run_date.isoformat()),
            bigquery.ScalarQueryParameter("consulta", "STRING", query),
            bigquery.ScalarQueryParameter("plantilla_param", "STRING", plantilla),
            bigquery.ScalarQueryParameter("asunto_param", "STRING", asunto),
            bigquery.ScalarQueryParameter("campana", "STRING", _campana_con_plantilla(campana_nombre, plantilla_guardada) or ""),
            bigquery.ScalarQueryParameter("usuario", "STRING", usuario or ""),
            bigquery.ScalarQueryParameter("reply", "STRING", reply_email or ""),
            bigquery.ScalarQueryParameter("now", "TIMESTAMP", now),
        ])

        insert_sql = """
            INSERT INTO `capable-arbor-209819.Temporal.ProgramacionEmail`
            (id, fecha_programada, consulta_sql, plantilla, asunto, campana, estado, usuario, reply_email, fecha_creacion, fecha_actualizacion)
            VALUES (@id, @fecha_prog, @consulta, @plantilla_param, @asunto_param, @campana, 'pendiente', @usuario, @reply, @now, @now)
        """
        bq_client.query(insert_sql, job_config=job_config).result()

        scheduler.add_job(
            execute_email_schedule, trigger="date", run_date=run_date,
            args=[schedule_id], id=f"email_programado_{schedule_id}", replace_existing=True,
            misfire_grace_time=3600,
        )

        _registrar_uso_plantilla_email(plantilla_guardada)
        return jsonify({"success": True, "id": schedule_id, "fecha_programada": run_date.isoformat(), "message": "Envío programado."})
    except (ValueError, EmailServiceError) as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        logger.exception("Error programando email")
        return jsonify({"success": False, "message": str(exc)}), 500


PROGRAMACION_EMAIL_TABLE = "capable-arbor-209819.Temporal.ProgramacionEmail"


def _email_programacion_estado(client, schedule_id, nuevo, solo_si=None):
    """
    Cambia el estado de una programación de email. Con solo_si, solo si está en
    ese estado; devuelve cuántas filas cambió (para que una sola app la tome).
    """
    from google.cloud import bigquery
    condicion = " AND estado = @solo_si" if solo_si else ""
    params = [bigquery.ScalarQueryParameter("id", "STRING", schedule_id),
              bigquery.ScalarQueryParameter("estado", "STRING", nuevo)]
    if solo_si:
        params.append(bigquery.ScalarQueryParameter("solo_si", "STRING", solo_si))
    job = client.query(f"""
        UPDATE `{PROGRAMACION_EMAIL_TABLE}`
        SET estado = @estado, fecha_actualizacion = CURRENT_TIMESTAMP()
        WHERE id = @id{condicion}
    """, job_config=bigquery.QueryJobConfig(query_parameters=params))
    job.result()
    return job.num_dml_affected_rows or 0


def execute_email_schedule(schedule_id: str):
    """Job email_programado_<id>: envía una programación de email con los mismos filtros que el envío inmediato."""
    from google.cloud import bigquery
    client = bq_client or get_bigquery_client()
    if client is None:
        logger.error(f"❌ Email programado {schedule_id}: no se pudo conectar a BigQuery")
        return
    # Horario de contacto: si hoy aún no abre, espera a que abra; si ya cerró (u hoy no se
    # envía), queda fallida sin enviar.
    from horario_contacto import hora_de_carga_efectiva, motivo_fuera_de_horario
    ahora = datetime.now(COLOMBIA_TZ)
    motivo_horario = motivo_fuera_de_horario(ahora)
    if motivo_horario:
        hora = ahora.strftime("%H:%M")
        efectiva = hora_de_carga_efectiva(ahora.date(), hora)
        if efectiva and efectiva > hora:
            abre = COLOMBIA_TZ.localize(datetime.combine(ahora.date(), datetime.strptime(efectiva, "%H:%M").time()))
            scheduler.add_job(execute_email_schedule, trigger=DateTrigger(run_date=abre), args=[schedule_id],
                              id=f"email_programado_{schedule_id}", replace_existing=True, misfire_grace_time=3600)
            logger.info(f"🕐 Email programado {schedule_id}: el horario de contacto abre a las {efectiva}; se envía a esa hora.")
            return
        try:
            if _email_programacion_estado(client, schedule_id, "fallido", solo_si="pendiente") == 1:
                registro_logs.registrar_envio("EMAIL", "NO CORRIÓ", programacion=schedule_id, error=motivo_horario)
                log_activity(f"⚠️ Email programado {schedule_id} no se envió: {motivo_horario}", "WARNING")
        except Exception:
            logger.exception(f"No se pudo marcar como fallida la programación Email {schedule_id}")
        return
    try:
        # Reservarla: si otra app ya la tomó (o se canceló), no se envía dos veces.
        if _email_programacion_estado(client, schedule_id, "enviando", solo_si="pendiente") != 1:
            logger.info(f"Email programado {schedule_id}: ya no está pendiente, no se envía")
            return
        prog = dict(next(iter(client.query(
            f"SELECT * FROM `{PROGRAMACION_EMAIL_TABLE}` WHERE id = @id",
            job_config=bigquery.QueryJobConfig(query_parameters=[
                bigquery.ScalarQueryParameter("id", "STRING", schedule_id)])).result())).items())

        fetched = fetch_sms_query_rows(client, prog["consulta_sql"])
        if not fetched.get("success"):
            raise EmailServiceError(fetched.get("message", "Error en la consulta"))
        resultado = _enviar_email_con_log(
            client, fetched["rows"], prog["plantilla"], prog.get("asunto") or "",
            prog.get("campana") or "", prog.get("usuario") or "sistema", prog.get("reply_email") or "",
            False, (CONFIG or load_config()).get("email", {}),
            programacion=schedule_id, consulta=prog["consulta_sql"],
        )
        _email_programacion_estado(client, schedule_id, "enviado")
        log_activity(f"📧 Email programado '{prog.get('campana') or schedule_id}': "
                     f"{resultado['enviados']} enviados (campaña {resultado['campana_id']}).")
    except Exception as exc:
        logger.exception(f"Error en programación Email {schedule_id}")
        if not getattr(exc, "envio_registrado", False):  # falló antes de enviar (consulta, BigQuery...)
            datos_prog = locals().get("prog") or {}
            registro_logs.registrar_envio("EMAIL", "ERROR", usuario=datos_prog.get("usuario"),
                                          campana=datos_prog.get("campana") or "",
                                          consulta=datos_prog.get("consulta_sql") or "", programacion=schedule_id,
                                          error=f"{type(exc).__name__}: {exc}")
        log_activity(f"❌ Email programado {schedule_id} falló: {exc}", "ERROR")
        try:
            _email_programacion_estado(client, schedule_id, "fallido")
        except Exception:
            logger.exception(f"No se pudo marcar como fallida la programación Email {schedule_id}")


def cargar_programaciones_email_al_iniciar():
    """
    Vuelve a agendar las programaciones de email pendientes (los jobs se pierden
    al reiniciar). Si ya pasó la hora: menos de 1 hora, se envía en 5 segundos;
    más de 1 hora, queda fallida. En la copia de prueba no se recargan: la tabla
    es compartida y la app de producción las enviaría dos veces.
    """
    from google.cloud import bigquery
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        logger.warning("🧪 Copia de prueba: no se recargan las programaciones de email (las envía la app de producción).")
        return
    client = bq_client or get_bigquery_client()
    if client is None:
        logger.error("❌ No se pudieron recargar las programaciones de email: sin BigQuery")
        return
    try:
        pendientes = list(client.query(
            f"SELECT id, fecha_programada, campana FROM `{PROGRAMACION_EMAIL_TABLE}` WHERE estado = 'pendiente'"
        ).result())
        ahora = datetime.now(COLOMBIA_TZ)
        for fila in pendientes:
            # Se guardó la hora de Colombia como si fuera UTC: se toma tal cual, como hora de Colombia.
            fecha = COLOMBIA_TZ.localize(fila["fecha_programada"].replace(tzinfo=None))
            if ahora - fecha > timedelta(hours=1):
                _email_programacion_estado(client, fila["id"], "fallido", solo_si="pendiente")
                log_activity(f"⚠️ Email programado '{fila['campana'] or fila['id']}' para {fecha:%Y-%m-%d %H:%M} "
                             f"no se envió (pasó más de 1 hora con la app apagada): queda fallido.", "WARNING")
                continue
            scheduler.add_job(
                execute_email_schedule, trigger=DateTrigger(run_date=max(fecha, ahora + timedelta(seconds=5))),
                args=[fila["id"]], id=f"email_programado_{fila['id']}", replace_existing=True,
                misfire_grace_time=3600,
            )
        logger.info(f"🔁 Programaciones de email pendientes revisadas: {len(pendientes)}")
    except Exception:
        logger.exception("Error recargando programaciones de email")


# Al arrancar (unos segundos después, para no demorar el inicio de la app).
scheduler.add_job(cargar_programaciones_email_al_iniciar, trigger=DateTrigger(
    run_date=datetime.now(COLOMBIA_TZ) + timedelta(seconds=15)), id="email_recargar_programaciones",
    replace_existing=True)


# ==================== EMAIL - PROGRAMACIONES ====================

@app.route("/api/email/programaciones", methods=["GET"])
def email_programaciones():
    try:
        client = bq_client or get_bigquery_client()
        if client is None:
            return jsonify({"success": False, "message": "No se pudo conectar a BigQuery"}), 500

        query = """
            SELECT id, fecha_programada, consulta_sql, plantilla, asunto, campana, usuario, reply_email, estado, fecha_creacion, fecha_actualizacion
            FROM `capable-arbor-209819.Temporal.ProgramacionEmail`
            ORDER BY fecha_programada DESC LIMIT 100
        """
        result = client.query(query).result()
        items = []
        for row in result:
            item = {}
            for key, value in row.items():
                if value is None:
                    item[key] = None
                elif hasattr(value, 'strftime'):
                    item[key] = value.strftime('%Y-%m-%d %H:%M:%S')
                elif hasattr(value, 'isoformat'):
                    item[key] = value.isoformat()
                else:
                    item[key] = value
            items.append(item)
        return jsonify({"success": True, "items": items})
    except Exception as exc:
        return jsonify({"success": False, "message": str(exc)}), 500


@app.route("/api/email/cancelar/<schedule_id>", methods=["POST"])
def email_cancelar_programacion(schedule_id):
    try:
        client = bq_client or get_bigquery_client()
        if client is None:
            return jsonify({"success": False, "message": "No se pudo conectar a BigQuery"}), 500
        # Solo si sigue pendiente: si ya se está enviando o ya salió, no se puede cancelar.
        if _email_programacion_estado(client, schedule_id, "cancelado", solo_si="pendiente") != 1:
            return jsonify({"success": False, "message": "Esta programación ya no está pendiente: no se puede cancelar."}), 409
        try:
            scheduler.remove_job(f"email_programado_{schedule_id}")
        except Exception:
            pass
        log_activity(f"🗑️ Email programado {schedule_id} cancelado")
        return jsonify({"success": True, "message": "Programación cancelada"})
    except Exception as exc:
        logger.exception(f"Error cancelando programación Email {schedule_id}")
        return jsonify({"success": False, "message": str(exc)}), 500


# ==================== EMAIL - RECURRENTES ====================
# ProgramacionEmailRecurrente (app.db, como las de SMS). Job email_recurrente_<id>
# que revisa cada minuto: una vez al día a hora_inicio (máx. 2 intentos, 10 min
# entre ellos) o en vueltas cada N minutos (programaciones_intervalo.py), siempre
# dentro del horario de contacto. En la copia de prueba no se agendan.

def _email_recurrente_job_id(prog_id):
    return f"email_recurrente_{prog_id}"


def agendar_email_recurrente(prog):
    """Registra (o quita) el job de una recurrente de email según su estado."""
    job_id = _email_recurrente_job_id(prog.id)
    try:
        scheduler.remove_job(job_id)
    except Exception:
        pass
    if prog.estado != "pendiente":
        try:
            scheduler.remove_job(f"email_reenvio_{prog.id}")   # un Reenviar que estuviera por salir
        except Exception:
            pass
        return
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        logger.warning(f"🧪 Copia de prueba: el email recurrente #{prog.id} no se agenda (aquí no se envía).")
        return
    scheduler.add_job(execute_email_recurrente, trigger=IntervalTrigger(minutes=1), args=[prog.id],
                      id=job_id, replace_existing=True, max_instances=1, coalesce=True)


@_job_programacion("email")
def execute_email_recurrente(prog_id, reenvio=None):
    """
    Job email_recurrente_<id>: decide si toca enviar ahora (día o vuelta) y envía.
    reenvio: turnos de hoy que no salieron (Reenviar): en una cada N minutos corre ya una vuelta.
    """
    from database import ProgramacionEmailRecurrente
    from horario_contacto import motivo_fuera_de_horario
    from programaciones_intervalo import tiene_intervalo, vuelta_pendiente, empezar_vuelta
    from wolkvox_programaciones import motivo_para_no_intentar, registrar_intento

    with app.app_context():
        prog = db.session.get(ProgramacionEmailRecurrente, prog_id)
        if not prog or prog.estado != "pendiente":
            return
        ahora = datetime.now(COLOMBIA_TZ)
        hoy = ahora.date().isoformat()
        if prog.fecha_fin and hoy > prog.fecha_fin:
            prog.estado = "completado"
            db.session.commit()
            agendar_email_recurrente(prog)
            log_activity(f"🏁 Email recurrente #{prog.id} '{prog.campana}': pasó su fecha fin, queda completado.")
            return
        if prog.fecha_inicio and hoy < prog.fecha_inicio:
            return
        if tiene_intervalo(prog):
            vuelta = reenvio[-1] if reenvio else vuelta_pendiente(prog, ahora)
            if not vuelta:
                return
            registro_logs.fijar_turno(", ".join(reenvio) if reenvio else vuelta)
            empezar_vuelta(prog, vuelta, ahora)
        else:
            if prog.fecha_ejecucion and prog.fecha_ejecucion.date() == ahora.date():
                return  # ya salió hoy
            if ahora.strftime("%H:%M") < (prog.hora_inicio or "08:00") or motivo_fuera_de_horario(ahora):
                return
            if motivo_para_no_intentar(prog, ahora):
                return
            vuelta = None
            registrar_intento(prog, ahora)
        db.session.commit()
        otro = _otro_pc_la_corre("email", prog.id, prog.campana, prog.consulta_sql)
        if otro:   # un solo PC: la corre otro; esta vuelta (o el día) queda sin enviar aquí
            from wolkvox_programaciones import MAX_INTENTOS_POR_DIA
            prog.ultimo_error = _motivo_otro_pc(otro)
            if vuelta:
                prog.resumen_vuelta = f"{vuelta}: la corre el PC {otro}"
            else:
                prog.intentos_hoy = MAX_INTENTOS_POR_DIA
            db.session.commit()
            registro_logs.registrar_envio("EMAIL", "NO CORRIÓ", usuario=prog.usuario, campana=prog.campana or "",
                                          programacion=prog.id, error=prog.ultimo_error)
            return
        _email_recurrente_enviar(prog, ahora, vuelta)


def _email_recurrente_enviar(prog, ahora, vuelta):
    """
    Corre la consulta y envía. En una vuelta, solo a los clientes que hoy no
    han recibido por esta programación. Un fallo de un día
    reintenta a los 10 min (máx. 2); un fallo de una vuelta espera la siguiente.
    """
    from services.email_service import SinDestinatariosEmail
    from programaciones_intervalo import terminar_vuelta
    from wolkvox_programaciones import registrar_fallo

    dia = ahora.date()
    etiqueta = f"Email recurrente #{prog.id} '{prog.campana}'" + (f" (vuelta {vuelta})" if vuelta else "")
    claves, salio = set(), False
    try:
        client = bq_client or get_bigquery_client()
        if client is None:
            raise EmailServiceError("No se pudo conectar a BigQuery.")
        fetched = fetch_sms_query_rows(client, prog.consulta_sql)
        if not fetched.get("success"):
            raise EmailServiceError(fetched.get("message", "Error en la consulta"))
        filas, repetidas = fetched["rows"], 0
        if vuelta:
            columna = detectar_columna_email(filas) if filas else None
            filas, claves_nuevas, repetidas = _vuelta_filtrar("email", prog, filas, lambda f: f.get(columna), dia)
            claves = _vuelta_guardar_enviados("email", prog, dia, claves_nuevas)
        enviados = 0
        if filas:
            try:
                resultado = _enviar_email_con_log(
                    client, filas, prog.plantilla, prog.asunto or "", prog.campana or "",
                    prog.usuario or "sistema", prog.reply_email or "", bool(prog.confirmar_reenvio),
                    (CONFIG or load_config()).get("email", {}), programacion=prog.id, consulta=prog.consulta_sql,
                )
                salio = True
                enviados = resultado.get("enviados", 0)
            except SinDestinatariosEmail:
                pass  # lista negra, duplicados del día o correos inválidos: no hay a quién enviar (ya quedó en logs/envios)
        else:
            _registrar_sin_clientes("EMAIL", prog, prog.campana, (
                f"Ya recibieron hoy por esta programación ({repetidas})." if repetidas
                else "La consulta no trajo registros."), clientes={"consultados": len(fetched["rows"]),
                                                                    "ya recibieron hoy": repetidas or None},
                vuelta=vuelta)
        if vuelta:
            terminar_vuelta(prog, vuelta, enviados, len(filas), repetidas)
            prog.total_destinatarios = prog.enviados_hoy or 0
        else:
            prog.total_destinatarios = enviados
        if enviados or not vuelta:
            prog.fecha_ejecucion = ahora.replace(tzinfo=None)
        prog.ultimo_error = None
        db.session.commit()
        log_activity(f"📧 {etiqueta}: {enviados} correos" + (f" (hoy {prog.enviados_hoy})." if vuelta else "."))
    except Exception as exc:
        logger.exception(f"Error en {etiqueta}")
        db.session.rollback()
        if not salio:
            _vuelta_quitar_enviados("email", prog.id, dia, claves)
        if not getattr(exc, "envio_registrado", False):  # falló antes de enviar (consulta, BigQuery...)
            registro_logs.registrar_envio("EMAIL", "ERROR", usuario=prog.usuario, campana=prog.campana or "",
                                          consulta=prog.consulta_sql or "", programacion=prog.id,
                                          error=f"{type(exc).__name__}: {exc}")
        mensaje = str(exc) if isinstance(exc, (EmailServiceError, EmailClientError)) else f"Error inesperado ({type(exc).__name__})"
        try:
            if vuelta:
                terminar_vuelta(prog, vuelta, error=mensaje)
                prog.ultimo_error = f"Vuelta {vuelta}: {mensaje}"[:1000]
                siguiente = "sigue en la próxima vuelta"
            else:
                registrar_fallo(prog, ahora, mensaje)  # sigue pendiente
                siguiente = "reintenta en 10 min" if (prog.intentos_hoy or 0) < 2 else "vuelve a intentar mañana"
            db.session.commit()
            log_activity(f"⚠️ {etiqueta} falló: {mensaje} ({siguiente})", "WARNING")
        except Exception:
            logger.exception(f"No se pudo guardar el error del email recurrente #{prog.id}")


def cargar_email_recurrentes_al_iniciar():
    """Al arrancar: vuelve a agendar las recurrentes de email pendientes (los jobs se pierden al reiniciar)."""
    from database import ProgramacionEmailRecurrente
    with app.app_context():
        try:
            pendientes = ProgramacionEmailRecurrente.query.filter_by(estado="pendiente").all()
            for prog in pendientes:
                agendar_email_recurrente(prog)
            if pendientes:
                logger.info(f"🔁 Emails recurrentes pendientes agendados: {len(pendientes)}")
        except Exception:
            logger.exception("Error recargando los emails recurrentes")


scheduler.add_job(cargar_email_recurrentes_al_iniciar, trigger=DateTrigger(
    run_date=datetime.now(COLOMBIA_TZ) + timedelta(seconds=18)), id="email_recargar_recurrentes",
    replace_existing=True)


@app.route("/api/email/programar-recurrente", methods=["POST"])
def email_programar_recurrente():
    """
    Email recurrente: una vez al día a hora_inicio, o cada N minutos (cada_minutos,
    hora_fin, descanso_inicio, descanso_fin). fecha_inicio y
    fecha_fin opcionales (AAAA-MM-DD). Mismas validaciones que /api/email/programar.
    """
    from database import ProgramacionEmailRecurrente
    from programaciones_intervalo import leer_formulario, leer_hora, descripcion as descripcion_intervalo

    data = request.get_json(silent=True) or {}
    query = (data.get("query") or "").strip()
    plantilla = (data.get("plantilla") or "").strip()
    asunto = (data.get("asunto") or "").strip()
    hora_inicio = (data.get("hora_inicio") or "").strip()[:5]
    fecha_inicio = (data.get("fecha_inicio") or "").strip()[:10] or None
    fecha_fin = (data.get("fecha_fin") or "").strip()[:10] or None
    if not query or not plantilla:
        return jsonify({"success": False, "message": "Consulta y plantilla son obligatorias."}), 400
    if not leer_hora(hora_inicio):
        return jsonify({"success": False, "message": "Elige la hora (HH:MM)."}), 400
    for valor in (fecha_inicio, fecha_fin):
        if valor and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", valor):
            return jsonify({"success": False, "message": "Fechas con formato inválido (AAAA-MM-DD)."}), 400
    hoy = datetime.now(COLOMBIA_TZ).date().isoformat()
    if fecha_fin and (fecha_fin < hoy or (fecha_inicio and fecha_fin < fecha_inicio)):
        return jsonify({"success": False, "message": "La fecha fin ya pasó o es anterior a la de inicio."}), 400
    intervalo, error_intervalo = leer_formulario(data)
    if error_intervalo:
        return jsonify({"success": False, "message": error_intervalo}), 400

    try:
        rows, error_response = _get_sms_rows(query)
        if error_response:
            return error_response
        from services.email_service import validar_variables_plantilla
        if rows:  # por vueltas la consulta puede venir vacía al programar
            validacion = validar_variables_plantilla(rows, plantilla, asunto)
            if not validacion["valido"]:
                return jsonify({"success": False, "message": validacion["error"], "validacion": validacion}), 400
        sin_campo, _ = _variables_sin_campo_email(plantilla, asunto)
        if sin_campo:
            return jsonify({"success": False, "message":
                f"Estas variables no tienen campo personalizado en la cuenta de email y el envío fallaría: "
                f"{', '.join(sin_campo)}. Créalas en la cuenta o quítalas de la plantilla."}), 400
        if not rows and not intervalo:
            return jsonify({"success": False, "message": "La consulta no trae registros hoy."}), 400

        plantilla_guardada = _plantilla_email_del_envio(data)
        prog = ProgramacionEmailRecurrente(
            campana=_campana_con_plantilla((data.get("campana") or "").strip(), plantilla_guardada) or "",
            consulta_sql=query, plantilla=plantilla, asunto=asunto,
            reply_email=(data.get("reply_email") or "").strip() or None,
            confirmar_reenvio=bool(data.get("confirmar_reenvio", False)),
            usuario=registro_logs.usuario_sesion() or (data.get("usuario") or "").strip() or None,
            hora_inicio=hora_inicio, fecha_inicio=fecha_inicio, fecha_fin=fecha_fin,
            **intervalo,
        )
        db.session.add(prog)
        db.session.commit()
        agendar_email_recurrente(prog)
        _registrar_uso_plantilla_email(plantilla_guardada)
        cuando = descripcion_intervalo(prog) or f"todos los días a las {hora_inicio}"
        log_activity(f"🗓️ Email recurrente #{prog.id} '{prog.campana}': {cuando}")
        return jsonify({"success": True, "id": prog.id, "intervalo": descripcion_intervalo(prog),
                        "total_destinatarios": len(rows),
                        "message": f"Email recurrente #{prog.id}: {cuando}. Solo dentro del horario de contacto."})
    except (ValueError, EmailServiceError) as exc:
        db.session.rollback()
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        db.session.rollback()
        logger.exception("Error programando email recurrente")
        return jsonify({"success": False, "message": str(exc)}), 500


@app.route("/api/email/programaciones-recurrentes", methods=["GET"])
def email_programaciones_recurrentes():
    from database import ProgramacionEmailRecurrente
    progs = ProgramacionEmailRecurrente.query.order_by(ProgramacionEmailRecurrente.id.desc()).limit(100).all()
    return jsonify({"success": True, "items": [p.to_dict() for p in progs]})


@app.route("/api/email/programaciones-recurrentes/<int:prog_id>/cancelar", methods=["POST"])
def email_cancelar_recurrente(prog_id):
    from database import ProgramacionEmailRecurrente
    prog = db.session.get(ProgramacionEmailRecurrente, prog_id)
    if not prog:
        return jsonify({"success": False, "message": "Programación no encontrada."}), 404
    if prog.estado != "pendiente":
        return jsonify({"success": False, "message": f"Solo se cancelan las pendientes (está {prog.estado})."}), 409
    prog.estado = "cancelado"
    db.session.commit()
    agendar_email_recurrente(prog)  # quita el job
    log_activity(f"🗑️ Email recurrente #{prog.id} '{prog.campana}' cancelado")
    return jsonify({"success": True, "message": f"Email recurrente #{prog.id} cancelado."})


@app.route("/api/email/programaciones-recurrentes/<int:prog_id>/eliminar", methods=["POST"])
def email_eliminar_recurrente(prog_id):
    """Borra un email recurrente (menos mientras envía): su job y sus clientes de las vueltas."""
    from database import ProgramacionEmailRecurrente
    prog = db.session.get(ProgramacionEmailRecurrente, prog_id)
    if not prog:
        return jsonify({"success": False, "message": "Programación no encontrada."}), 404
    if ("email", str(prog_id)) in _EN_MARCHA:
        return jsonify({"success": False, "message": "Está enviando ahora: espera a que termine."}), 409
    campana = prog.campana
    try:
        _vuelta_olvidar_programacion("email", prog.id)
        db.session.delete(prog)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.exception(f"No se pudo eliminar el email recurrente #{prog_id}")
        return jsonify({"success": False, "message": f"No se pudo eliminar: {exc}"}), 500
    for job_id in (_email_recurrente_job_id(prog_id), f"email_reenvio_{prog_id}"):
        try:
            scheduler.remove_job(job_id)
        except Exception:
            pass
    log_activity(f"🗑️ Email recurrente #{prog_id} '{campana}' eliminado")
    return jsonify({"success": True, "message": f"Email recurrente #{prog_id} eliminado."})


# ==================== EMAIL - PLANTILLAS ====================
# Plantillas guardadas (PlantillaEmail): asunto + HTML con {{variables}}. Una
# plantilla ya usada no cambia su contenido: al editarla se guarda como "<nombre> v2".

@app.route("/email/plantillas", methods=["GET"])
def email_plantillas_pagina():
    return render_template("email_plantillas.html")


@app.route("/api/email/plantillas", methods=["GET"])
def email_plantillas_listar():
    from database import PlantillaEmail
    consulta = PlantillaEmail.query
    if request.args.get("todas") != "1":
        consulta = consulta.filter_by(activa=True)
    plantillas = consulta.order_by(PlantillaEmail.activa.desc(), PlantillaEmail.nombre).all()
    return jsonify({"success": True, "plantillas": [p.a_dict() for p in plantillas]})


def _leer_plantilla_formulario():
    """(nombre, asunto, html, usuario, errores) del JSON recibido."""
    from services.email_service import errores_plantilla
    data = request.get_json(silent=True) or {}
    nombre = re.sub(r"\s+", " ", str(data.get("nombre") or "")).strip()
    asunto = str(data.get("asunto") or "").strip()
    html = str(data.get("html") or "").strip()
    usuario = str(data.get("usuario") or "").strip() or None
    return nombre, asunto, html, usuario, errores_plantilla(nombre, asunto, html)


def _nombre_plantilla_repetido(nombre, excepto_id=None):
    from database import PlantillaEmail
    otra = PlantillaEmail.query.filter(db.func.lower(PlantillaEmail.nombre) == nombre.lower()).first()
    return otra is not None and otra.id != excepto_id


def _nombres_plantillas():
    from database import PlantillaEmail
    return [n for (n,) in db.session.query(PlantillaEmail.nombre).all()]


@app.route("/api/email/plantillas", methods=["POST"])
def email_plantillas_crear():
    from database import PlantillaEmail
    nombre, asunto, html, usuario, errores = _leer_plantilla_formulario()
    if not errores and _nombre_plantilla_repetido(nombre):
        errores.append(f"Ya existe una plantilla llamada '{nombre}'.")
    if errores:
        return jsonify({"success": False, "message": " ".join(errores)}), 400
    plantilla = PlantillaEmail(nombre=nombre, asunto=asunto, html=html, usuario=usuario, activa=True)
    db.session.add(plantilla)
    db.session.commit()
    log_activity(f"📧 Plantilla de email creada (id {plantilla.id}): {nombre}")
    return jsonify({"success": True, "plantilla": plantilla.a_dict()})


@app.route("/api/email/plantillas/<int:plantilla_id>", methods=["PUT"])
def email_plantillas_editar(plantilla_id):
    """
    Edita una plantilla. Si ya se usó y cambia el asunto o el HTML, responde 409
    (requiere_nueva); con {"como_nueva": true} la guarda como "<nombre> v2".
    """
    from database import PlantillaEmail
    from services.email_service import nombre_libre
    plantilla = db.session.get(PlantillaEmail, plantilla_id)
    if not plantilla:
        return jsonify({"success": False, "message": "Plantilla no encontrada."}), 404
    nombre, asunto, html, usuario, errores = _leer_plantilla_formulario()
    if errores:
        return jsonify({"success": False, "message": " ".join(errores)}), 400
    cambia_contenido = asunto != (plantilla.asunto or "") or html != plantilla.html
    if plantilla.usos and cambia_contenido:
        if not (request.get_json(silent=True) or {}).get("como_nueva"):
            return jsonify({
                "success": False, "requiere_nueva": True,
                "nombre_nueva": nombre_libre(nombre, _nombres_plantillas(), "v"),
                "message": f"Esta plantilla ya se usó en {plantilla.usos} envío(s). "
                           "¿Guardar los cambios como una plantilla nueva?",
            }), 409
        nueva = PlantillaEmail(nombre=nombre_libre(nombre, _nombres_plantillas(), "v"),
                               asunto=asunto, html=html, usuario=usuario, activa=True)
        db.session.add(nueva)
        db.session.commit()
        log_activity(f"📧 Plantilla de email '{plantilla.nombre}' guardada como nueva: {nueva.nombre}")
        return jsonify({"success": True, "plantilla": nueva.a_dict(), "nueva": True})
    if _nombre_plantilla_repetido(nombre, excepto_id=plantilla.id):
        return jsonify({"success": False, "message": f"Ya existe una plantilla llamada '{nombre}'."}), 400
    plantilla.nombre, plantilla.asunto, plantilla.html = nombre, asunto, html
    if usuario:
        plantilla.usuario = usuario
    db.session.commit()
    log_activity(f"📧 Plantilla de email editada (id {plantilla.id}): {nombre}")
    return jsonify({"success": True, "plantilla": plantilla.a_dict()})


@app.route("/api/email/plantillas/<int:plantilla_id>/duplicar", methods=["POST"])
def email_plantillas_duplicar(plantilla_id):
    from database import PlantillaEmail
    from services.email_service import nombre_libre
    original = db.session.get(PlantillaEmail, plantilla_id)
    if not original:
        return jsonify({"success": False, "message": "Plantilla no encontrada."}), 404
    usuario = str((request.get_json(silent=True) or {}).get("usuario") or "").strip() or original.usuario
    copia = PlantillaEmail(nombre=nombre_libre(original.nombre, _nombres_plantillas(), "copia "),
                           asunto=original.asunto, html=original.html, usuario=usuario, activa=True)
    db.session.add(copia)
    db.session.commit()
    log_activity(f"📧 Plantilla de email duplicada: {original.nombre} -> {copia.nombre}")
    return jsonify({"success": True, "plantilla": copia.a_dict()})


@app.route("/api/email/plantillas/<int:plantilla_id>/activa", methods=["POST"])
def email_plantillas_activa(plantilla_id):
    """Activa o desactiva. No se borran: su nombre queda en los envíos."""
    from database import PlantillaEmail
    plantilla = db.session.get(PlantillaEmail, plantilla_id)
    if not plantilla:
        return jsonify({"success": False, "message": "Plantilla no encontrada."}), 404
    plantilla.activa = bool((request.get_json(silent=True) or {}).get("activa"))
    db.session.commit()
    log_activity(f"📧 Plantilla de email {'activada' if plantilla.activa else 'desactivada'}: {plantilla.nombre}")
    return jsonify({"success": True, "plantilla": plantilla.a_dict()})


@app.route("/api/email/plantillas/<int:plantilla_id>", methods=["DELETE"])
def email_plantillas_eliminar(plantilla_id):
    """Elimina una plantilla que nunca se usó; una usada solo se desactiva (su nombre queda en los envíos)."""
    from database import PlantillaEmail
    plantilla = db.session.get(PlantillaEmail, plantilla_id)
    if not plantilla:
        return jsonify({"success": False, "message": "Plantilla no encontrada."}), 404
    if plantilla.usos:
        return jsonify({"success": False, "message": f"La plantilla '{plantilla.nombre}' ya se usó en {plantilla.usos} "
                        "envío(s): no se puede eliminar, desactívela."}), 409
    nombre = plantilla.nombre
    db.session.delete(plantilla)
    db.session.commit()
    log_activity(f"🗑️ Plantilla de email eliminada: {nombre}")
    return jsonify({"success": True})


@app.route("/plantillas")
def plantillas_galeria():
    """Galería de plantillas de email y SMS (traída de Valoro): vista como le llega al cliente y CRUD."""
    return render_template("plantillas.html", momentos=_momentos_sms(), etapas=ETAPAS_SMS)


@app.route("/programaciones")
def programaciones_historial():
    """
    Historial de programaciones SMS y email en una sola tabla (traído de Valoro):
    ver el mensaje, si se ejecutó, cancelar y, en SMS, reintentar y eliminar.
    Usa las APIs de cada canal.
    """
    return render_template("programaciones_historial.html")


# ==================== HISTORIAL DE ENVÍOS (traído de Valoro) ====================
# Todo lo que salió por SMS (SmsLog + estado de Infobip en SmsInfobip) y email
# (EmailLog, un envío por campaña de la plataforma). Consultas en historial_envios.py.

@app.route("/envios")
def envios_pagina():
    """Historial de envíos: qué salió, cuándo, a cuántos, entregados/fallidos, costo y destinatarios."""
    return render_template("envios.html")


def _rango_envios():
    """(desde, hasta) en UTC de ?desde=&hasta= (días de Colombia, por defecto los últimos 7). ValueError si no sirven."""
    hoy = datetime.now(COLOMBIA_TZ).date()
    desde = datetime.strptime(request.args.get("desde") or (hoy - timedelta(days=6)).isoformat(), "%Y-%m-%d")
    hasta = datetime.strptime(request.args.get("hasta") or hoy.isoformat(), "%Y-%m-%d")
    if hasta < desde:
        raise ValueError("La fecha 'hasta' es anterior a 'desde'.")
    if (hasta - desde).days > 92:
        raise ValueError("El rango máximo es de 93 días.")
    return (COLOMBIA_TZ.localize(desde).astimezone(timezone.utc),
            COLOMBIA_TZ.localize(hasta + timedelta(days=1)).astimezone(timezone.utc))


def _a_colombia(fecha):
    """Timestamp de BigQuery (UTC) → 'AAAA-MM-DD HH:MM:SS' en hora de Colombia."""
    return fecha.astimezone(COLOMBIA_TZ).strftime("%Y-%m-%d %H:%M:%S") if fecha else ""


def _programaciones_para_origen(desde, hasta):
    """
    [(canal, id, campaña en minúsculas, fecha o None, ['HH:MM', ...])] de las
    programaciones, para saber qué envío salió de una: SMS (app.db, con sus
    vueltas), emails recurrentes (app.db) y emails de una vez (BigQuery).
    """
    from database import ProgramacionSms, ProgramacionEmailRecurrente
    from programaciones_intervalo import vueltas_de_la_jornada

    def horas(prog):
        return (vueltas_de_la_jornada(prog.cada_minutos, prog.hora_inicio, prog.hora_fin,
                                      prog.descanso_inicio, prog.descanso_fin)
                if prog.cada_minutos else [(prog.hora_inicio or "08:00")[:5]])

    progs = []
    for p in ProgramacionSms.query.all():
        if (p.tipo_programacion or "simple").lower() == "recurrente":
            progs.append(("sms", str(p.id), (p.campana or "").strip().lower(), None, horas(p)))
        elif p.fecha_programada:
            progs.append(("sms", str(p.id), (p.campana or "").strip().lower(), p.fecha_programada.date(),
                          [p.fecha_programada.strftime("%H:%M")]))
    for p in ProgramacionEmailRecurrente.query.all():
        progs.append(("email", f"R{p.id}", (p.campana or "").strip().lower(), None, horas(p)))
    try:  # una vez: guardada en hora de Colombia como si fuera UTC
        from google.cloud import bigquery
        filas = bq_client.query(
            f"SELECT id, campana, fecha_programada FROM `{PROGRAMACION_EMAIL_TABLE}` "
            "WHERE estado = 'enviado' AND fecha_programada BETWEEN @desde AND @hasta",
            job_config=bigquery.QueryJobConfig(query_parameters=[
                bigquery.ScalarQueryParameter("desde", "TIMESTAMP", (desde - timedelta(days=1)).replace(tzinfo=None)),
                bigquery.ScalarQueryParameter("hasta", "TIMESTAMP", (hasta + timedelta(days=1)).replace(tzinfo=None))])).result()
        for f in filas:
            fecha = f["fecha_programada"].replace(tzinfo=None)
            progs.append(("email", f["id"], (f["campana"] or "").strip().lower(), fecha.date(), [fecha.strftime("%H:%M")]))
    except Exception as exc:
        logger.warning(f"Historial de envíos: no se leyeron las programaciones de email de BigQuery ({exc})")
    return progs


def _origen_envio(canal, campana, inicio, progs):
    """
    {"tipo": "programacion"/"manual", "id"}: programación si hay una con esa
    campaña y una hora (o vuelta) a menos de 15 min del envío. inicio: hora de
    Colombia sin zona.
    """
    nombre = (campana or "").strip().lower()
    minuto = inicio.hour * 60 + inicio.minute
    for c, pid, camp, fecha, horas in progs:
        if c != canal or camp != nombre or (fecha and fecha != inicio.date()):
            continue
        if any(abs(int(h[:2]) * 60 + int(h[3:5]) - minuto) <= 15 for h in horas):
            return {"tipo": "programacion", "id": pid}
    return {"tipo": "manual", "id": None}


@app.route("/api/envios")
def api_envios():
    """
    Envíos entre ?desde y ?hasta (días de Colombia) de ?canal=sms|email (los dos
    si no va). ?destino= solo los envíos que incluyen ese teléfono o email. Si
    un canal falla, el otro responde igual y el error va en 'avisos'.
    """
    import historial_envios
    try:
        desde, hasta = _rango_envios()
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    if bq_client is None:
        init_bigquery()
    if bq_client is None:
        return jsonify({"success": False, "message": "No se pudo conectar a BigQuery."}), 500
    canal = request.args.get("canal") or ""
    destino = (request.args.get("destino") or "").strip()
    progs = _programaciones_para_origen(desde, hasta)
    items, avisos = [], []

    if canal in ("", "sms"):
        try:
            for e in historial_envios.envios_sms(bq_client, desde, hasta, destino):
                inicio = e["inicio"].astimezone(COLOMBIA_TZ).replace(tzinfo=None)
                items.append({
                    "canal": "sms", "campana": e["campana"], "usuario": e["usuario"],
                    "inicio": _a_colombia(e["inicio"]), "fin": _a_colombia(e["fin"]),
                    "inicio_utc": e["inicio"].isoformat(), "fin_utc": e["fin"].isoformat(),
                    "mensaje": e["plantilla"], "ejemplo": e["ejemplo"], "consulta": e["consulta"],
                    "mensajes": e["mensajes"], "entregados": e["entregados"], "fallidos": e["fallidos"],
                    "pendientes": e["pendientes"], "sin_reporte": e["sin_reporte"], "costo": round(e["costo"]),
                    "bulk_ids": e["bulk_ids"], "origen": _origen_envio("sms", e["campana"], inicio, progs),
                })
        except Exception as exc:
            logger.exception("❌ Error leyendo el historial de envíos SMS")
            avisos.append(f"SMS: {str(exc)[:300]}")

    if canal in ("", "email"):
        try:
            for e in historial_envios.envios_email(bq_client, desde, hasta, destino):
                inicio = e["inicio"].astimezone(COLOMBIA_TZ).replace(tzinfo=None)
                items.append({
                    "canal": "email", "campana": e["campana"] or "", "usuario": e["usuario"],
                    "inicio": _a_colombia(e["inicio"]), "fin": _a_colombia(e["fin"]),
                    "mensaje": e["asunto"] or "", "ejemplo": e["contenido"] or "", "consulta": "",
                    "mensajes": e["mensajes"], "entregados": None, "fallidos": e["fallidos"],
                    "pendientes": None, "sin_reporte": None, "costo": None,
                    "bulk_ids": [e["bulk_id"]] if e["bulk_id"] else [], "campana_id": e["bulk_id"],
                    "origen": _origen_envio("email", e["campana"], inicio, progs),
                })
        except Exception as exc:
            logger.exception("❌ Error leyendo el historial de envíos de email")
            avisos.append(f"Email: {str(exc)[:300]}")

    items.sort(key=lambda i: i["inicio"], reverse=True)
    return jsonify({"success": True, "items": items, "avisos": avisos,
                    "desde": desde.astimezone(COLOMBIA_TZ).date().isoformat(),
                    "hasta": (hasta.astimezone(COLOMBIA_TZ) - timedelta(days=1)).date().isoformat()})


def _detalle_envio():
    """Filas del detalle de un envío según ?canal (sms: campana, inicio_utc, fin_utc; email: campana_id)."""
    import historial_envios
    if request.args.get("canal") == "email":
        filas = historial_envios.detalle_email(bq_client, request.args.get("campana_id") or "")
        return [{"destino": f["email"], "fecha": _a_colombia(f["fecha_envio"]), "estado": f["resultado"] or "",
                 "error": f["error"] or "", "mensaje": f["asunto"] or ""} for f in filas]
    inicio = datetime.fromisoformat(request.args["inicio_utc"])
    fin = datetime.fromisoformat(request.args["fin_utc"])
    filas = historial_envios.detalle_sms(bq_client, request.args.get("campana") or "", inicio, fin)
    return [{"destino": f["telefono"], "fecha": _a_colombia(f["fecha_envio"]), "estado": f["categoria"],
             "estado_infobip": f["estado_infobip"] or f["resultado"] or "", "error": f["error"] or "",
             "mensaje": f["mensaje"] or "", "costo": round(f["costo"] or 0, 1), "bulk_id": f["bulk_id"] or "",
             "message_id": f["message_id"] or ""} for f in filas]


@app.route("/api/envios/detalle")
def api_envios_detalle():
    """Cada mensaje de un envío (máximo 5.000), con su estado."""
    if bq_client is None:
        init_bigquery()
    if bq_client is None:
        return jsonify({"success": False, "message": "No se pudo conectar a BigQuery."}), 500
    try:
        return jsonify({"success": True, "filas": _detalle_envio()})
    except (KeyError, ValueError):
        return jsonify({"success": False, "message": "Faltan los datos del envío."}), 400
    except Exception as exc:
        logger.exception("Error leyendo el detalle del envío")
        return jsonify({"success": False, "message": str(exc)[:300]}), 500


@app.route("/api/envios/exportar")
def api_envios_exportar():
    """CSV (;) con cada mensaje de un envío (queda en el registro como descarga)."""
    import csv
    if bq_client is None:
        init_bigquery()
    if bq_client is None:
        return jsonify({"success": False, "message": "No se pudo conectar a BigQuery."}), 500
    try:
        filas = _detalle_envio()
    except (KeyError, ValueError):
        return jsonify({"success": False, "message": "Faltan los datos del envío."}), 400
    salida = io.StringIO()
    salida.write("﻿")
    columnas = ["destino", "fecha", "estado", "estado_infobip", "error", "costo", "mensaje", "bulk_id", "message_id"]
    escritor = csv.DictWriter(salida, fieldnames=columnas, delimiter=";", extrasaction="ignore")
    escritor.writeheader()
    escritor.writerows(filas)
    nombre = re.sub(r"[^\w\-]+", "_", request.args.get("campana") or request.args.get("campana_id") or "envio")[:60]
    return send_file(io.BytesIO(salida.getvalue().encode("utf-8")), as_attachment=True,
                     download_name=f"envio_{request.args.get('canal') or 'sms'}_{nombre}.csv", mimetype="text/csv")


@app.route("/api/envios/email/<campana_id>/estado")
def api_envios_email_estado(campana_id):
    """Estado de la campaña en la plataforma de email (si salió, a cuántos, cuándo empezó y terminó)."""
    email_config = (CONFIG or load_config()).get("email", {})
    if not email_config.get("api_key"):
        return jsonify({"success": False, "message": "Falta email.api_key en config.json."}), 400
    try:
        datos = EmailClient(email_config["api_key"]).detalle_campana(campana_id).get("data", {})
    except EmailClientError as exc:
        if "NotFound" in str(exc):
            return jsonify({"success": True, "existe": False, "message":
                            "Esta campaña no existe en la cuenta de email configurada: no salió por esta cuenta."})
        return jsonify({"success": False, "message": f"La plataforma de email no respondió: {exc}"}), 502
    return jsonify({"success": True, "existe": True, "status": datos.get("status"),
                    "destinatarios": datos.get("recipients_count"), "inicio": datos.get("start_date"),
                    "fin": datos.get("finish_date"), "remitente": datos.get("fromEmail")})


def _plantilla_email_del_envio(data):
    """PlantillaEmail elegida en /config-email (o None)."""
    from database import PlantillaEmail
    try:
        plantilla_id = int(data.get("plantilla_id") or 0)
    except (TypeError, ValueError):
        return None
    return db.session.get(PlantillaEmail, plantilla_id) if plantilla_id else None


def _registrar_uso_plantilla_email(plantilla):
    """Suma un uso (envío o programación) a la plantilla."""
    if not plantilla:
        return
    try:
        plantilla.usos = (plantilla.usos or 0) + 1
        plantilla.fecha_ultimo_uso = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.exception(f"No se pudo registrar el uso de la plantilla de email {plantilla.id}")


def _campana_con_plantilla(campana, plantilla):
    """
    Nombre de campaña con la plantilla: EmailLog y ProgramacionEmail no tienen
    columna plantilla_id, así que va en el nombre (como "· Saludo" en Wolkvox).
    """
    if not plantilla:
        return campana
    base = campana or f"Email {datetime.now(COLOMBIA_TZ):%Y-%m-%d %H:%M}"
    return f"{base} · Plantilla #{plantilla.id} {plantilla.nombre}"


# ==================== EMAIL - REPORTES (Enviados / Clics / Rebote) ====================
# Reportes por campaña de la plataforma de email (api.esmsv.com) con los scripts
# Enviados.py, Click.py y Rebote.py (Rebote.py descarga las APERTURAS, endpoint
# reads; los rebotes duros/blandos salen en Enviados.py). Solo leen la API, no
# escriben en BigQuery ni envían nada. Click/Rebote consultan cada contacto, así
# que pueden tardar minutos: corren en un hilo y la página consulta el estado.
#
# Hay dos cuentas (aplicativos) en la plataforma y los IDs de campaña se repiten
# entre ellas: cada campaña se identifica con (cuenta, id).
import time
from flask import redirect

EMAIL_REPORTES = {
    "enviados": {"titulo": "Enviados", "icono": "fa-paper-plane", "script": "Enviados",
                 "descripcion": "Correos enviados de la campaña con su estado: Enviado, Rebote duro o Rebote blando.",
                 "archivo": "reporte_enviados_campana_{id}_{cuenta}.xlsx", "hoja": "Enviados"},
    "clicks": {"titulo": "Clics", "icono": "fa-mouse-pointer", "script": "Click",
               "descripcion": "Clics en los links del correo, con los campos personalizados de cada contacto.",
               "archivo": "reporte_completo_campana_{id}_{cuenta}.xlsx", "hoja": "Sheet1"},
    "rebote": {"titulo": "Aperturas", "icono": "fa-envelope-open", "script": "Rebote",
               "descripcion": "Aperturas del correo (país, ciudad, dispositivo) con los campos personalizados de cada contacto.",
               "archivo": "reporte_aperturas_campana_{id}_{cuenta}.xlsx", "hoja": "Sheet1"},
}
# Cuenta -> campo de config.json["email"] con su token. El anterior va en
# api_anterior; si no está, se usa api_key (la de Enviar Email), como antes.
EMAIL_CUENTAS = {
    "actual": {"nombre": "Aplicativo actual", "campo": "api_Campañas"},
    "anterior": {"nombre": "Aplicativo anterior", "campo": "api_anterior", "respaldo": "api_key"},
}
CACHE_CAMPANAS_EMAIL_SEGUNDOS = 300
_email_campanas_cache = {}
_email_reportes_trabajos = {}
_email_reportes_modulos = {}
_email_reportes_lock = _threading.Lock()
MAX_TRABAJOS_EMAIL_REPORTES = 20


def _api_key_email_cuenta(cuenta):
    # Tolera espacios en el nombre del campo (p. ej. "api_Campañas " escrito a mano en config.json).
    email = {str(k).strip(): v for k, v in (CONFIG or load_config()).get("email", {}).items()}
    conf = EMAIL_CUENTAS[cuenta]
    return (email.get(conf["campo"]) or email.get(conf.get("respaldo") or "") or "").strip()


def _modulo_email_reporte(script, cuenta):
    """
    Copia del script (Enviados/Click/Rebote) para una cuenta. Los scripts toman
    el token de variables globales (HEADERS, API_KEY): cada cuenta tiene su propia
    copia del módulo para que dos reportes de cuentas distintas no se pisen.
    """
    with _email_reportes_lock:
        modulo = _email_reportes_modulos.get((script, cuenta))
        if modulo is None:
            import importlib.util
            ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"{script}.py")
            spec = importlib.util.spec_from_file_location(f"_email_{script}_{cuenta}", ruta)
            modulo = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(modulo)
            _email_reportes_modulos[(script, cuenta)] = modulo
    api_key = _api_key_email_cuenta(cuenta)
    for nombre in ("HEADERS", "HEADERS_FORM", "HEADERS_GET"):
        if isinstance(getattr(modulo, nombre, None), dict):
            getattr(modulo, nombre)["Authorization"] = api_key
    if hasattr(modulo, "API_KEY"):
        modulo.API_KEY = api_key
    return modulo


def _generar_email_reporte(tipo, cuenta, campaign_id):
    """DataFrame del reporte con la función del script correspondiente."""
    modulo = _modulo_email_reporte(EMAIL_REPORTES[tipo]["script"], cuenta)
    if tipo == "rebote":
        import asyncio
        return asyncio.run(modulo.construir_reporte_aperturas(campaign_id))
    return modulo.construir_reporte(campaign_id)


def _correr_email_reporte(trabajo_id):
    trabajo = _email_reportes_trabajos[trabajo_id]
    try:
        df = _generar_email_reporte(trabajo["tipo"], trabajo["cuenta"], trabajo["campaign_id"])
        if df is None or df.empty:
            trabajo.update(estado="vacio", fin=time.time())
            return
        bio = io.BytesIO()
        with pd.ExcelWriter(bio, engine="openpyxl") as writer:
            df.to_excel(writer, sheet_name=EMAIL_REPORTES[trabajo["tipo"]]["hoja"], index=False)
        trabajo.update(estado="listo", filas=len(df), excel=bio.getvalue(), fin=time.time())
        log_activity(f"📧 Reporte email {EMAIL_REPORTES[trabajo['tipo']]['titulo']} de la campaña "
                     f"{trabajo['campaign_id']} ({EMAIL_CUENTAS[trabajo['cuenta']]['nombre']}): {len(df)} filas")
    except Exception as exc:
        logger.exception(f"Error generando reporte email {trabajo['tipo']} campaña {trabajo['campaign_id']} "
                         f"cuenta {trabajo['cuenta']}")
        trabajo.update(estado="error", mensaje=_mensaje_error_email_reporte(exc), fin=time.time())


def _mensaje_error_email_reporte(exc):
    """Error de la API de email en palabras: el 400 trae el motivo en el cuerpo."""
    respuesta = getattr(exc, "response", None)
    cuerpo = respuesta.text if respuesta is not None else str(exc)
    if "errorMsg_campaignNotFound" in cuerpo:
        return "La plataforma no tiene reporte de esta campaña: está en borrador o no se ha enviado."
    if isinstance(exc, (requests.exceptions.ConnectionError, requests.exceptions.Timeout)):
        return "La plataforma de email (api.esmsv.com) no respondió. Intenta de nuevo en unos minutos."
    return str(exc) if respuesta is None else f"{exc} — {cuerpo[:300]}"


def _campanas_email_cuenta(cuenta):
    """
    Todas las campañas de una cuenta (100 por página). api.esmsv.com corta la
    conexión a ratos: cada página se reintenta hasta 4 veces.
    """
    sesion = requests.Session()
    sesion.headers.update({"Authorization": _api_key_email_cuenta(cuenta), "Accept": "application/json"})
    campanas, page, ultima = [], 1, 1
    while page <= ultima and page <= 50:
        for intento in range(1, 5):
            try:
                resp = sesion.post("https://api.esmsv.com/v1/campaign/getAll",
                                   data={"limit": 100, "page": page}, timeout=(8, 40))
                resultado = resp.json()
                break
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
                if intento == 4:
                    raise
                time.sleep(2 * intento)
        if resultado.get("status") != "ok":
            raise RuntimeError(f"La plataforma respondió: {resultado.get('code', resultado)}")
        data = resultado.get("data", {})
        for c in data.get("data", []):
            campanas.append({
                "cuenta": cuenta, "id": c.get("id"), "nombre": c.get("name", ""), "estado": c.get("status", ""),
                "fecha": c.get("start_date") or c.get("created") or "",
                "destinatarios": c.get("recipients_count") or 0,
            })
        ultima = int(data.get("last_page") or 1)
        page += 1
    return campanas


@app.route("/email/reportes", methods=["GET"])
def email_reportes_pagina():
    """Una sola pestaña para los tres reportes (Enviados, Clics, Aperturas): se elige con ?tipo=."""
    tipo = request.args.get("tipo") or "enviados"
    if tipo not in EMAIL_REPORTES:
        tipo = "enviados"
    return render_template("email_reporte.html", tipo=tipo, reportes=EMAIL_REPORTES,
                           cuentas={k: v["nombre"] for k, v in EMAIL_CUENTAS.items()})


@app.route("/email/reportes/<tipo>", methods=["GET"])
def email_reporte_pagina(tipo):
    # Direcciones viejas (una pestaña por reporte): van a la pestaña única.
    return redirect("/email/reportes" + (f"?tipo={tipo}" if tipo in EMAIL_REPORTES else ""))


@app.route("/api/email/reportes/campanas", methods=["GET"])
def email_reportes_campanas():
    """
    Campañas de las dos cuentas, más recientes primero. Se guardan 5 minutos;
    ?refrescar=1 las vuelve a pedir. Si una cuenta falla, se devuelve la otra con aviso.
    """
    from concurrent.futures import ThreadPoolExecutor
    refrescar = request.args.get("refrescar") == "1"
    ahora = time.time()
    cuentas = [c for c in EMAIL_CUENTAS if _api_key_email_cuenta(c)]
    if not cuentas:
        return jsonify({"success": False, "message": "Falta email.api_Campañas / email.api_key en config.json."}), 400

    pendientes = [c for c in cuentas if refrescar or c not in _email_campanas_cache
                  or ahora - _email_campanas_cache[c][0] > CACHE_CAMPANAS_EMAIL_SEGUNDOS]
    avisos = []
    with ThreadPoolExecutor(max_workers=len(EMAIL_CUENTAS)) as pool:
        futuros = {c: pool.submit(_campanas_email_cuenta, c) for c in pendientes}
    for cuenta, futuro in futuros.items():
        try:
            _email_campanas_cache[cuenta] = (ahora, futuro.result())
        except Exception as exc:
            logger.exception(f"Error listando campañas de email ({cuenta})")
            nombre = EMAIL_CUENTAS[cuenta]["nombre"]
            if cuenta in _email_campanas_cache:
                avisos.append(f"{nombre}: no respondió, se muestra la última lista cargada.")
            else:
                avisos.append(f"{nombre}: no se pudieron cargar sus campañas ({_mensaje_error_email_reporte(exc)})")

    campanas = [c for cuenta in cuentas if cuenta in _email_campanas_cache for c in _email_campanas_cache[cuenta][1]]
    campanas.sort(key=lambda c: (c["fecha"], int(c["id"] or 0)), reverse=True)
    return jsonify({"success": True, "campanas": campanas, "avisos": avisos})


CACHE_CONTEOS_EMAIL_SEGUNDOS = 900
_email_conteos_cache = {}


def _pagina_email_reporte(cuenta, campaign_id, endpoint, pagina, limite):
    """Una página de reads/clicks. {} si la campaña no tiene registros; None si la plataforma no respondió."""
    for intento in range(1, 4):
        try:
            resp = requests.post(f"https://api.esmsv.com/v1/report/campaign/{endpoint}",
                                 headers={"Authorization": _api_key_email_cuenta(cuenta), "Accept": "application/json"},
                                 data={"id": campaign_id, "limit": limite, "page": pagina, "order": "asc"},
                                 timeout=(8, 60))
            resultado = resp.json()
            break
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout, ValueError):
            if intento == 3:
                return None
            time.sleep(2 * intento)
    if resultado.get("status") != "ok":
        return {} if "NotFound" in str(resultado.get("code", "")) else None
    return resultado.get("data", {})


def _conteos_email_campana(cuenta, campaign_id):
    """
    Aperturas = personas distintas que abrieron (recorre todas las páginas de reads, 100 por página, que
    es el máximo de la API). Clics = total de clics (lo trae la paginación). None si la plataforma falló.
    """
    from concurrent.futures import ThreadPoolExecutor
    clics = _pagina_email_reporte(cuenta, campaign_id, "clicks", 1, 1)
    clics = None if clics is None else int(clics.get("total") or 0)
    primera = _pagina_email_reporte(cuenta, campaign_id, "reads", 1, 100)
    if primera is None:
        return {"aperturas": None, "clics": clics}
    paginas = [primera]
    ultima = int(primera.get("last_page") or 1)
    if ultima > 1:
        with ThreadPoolExecutor(max_workers=4) as pool:
            paginas += list(pool.map(lambda p: _pagina_email_reporte(cuenta, campaign_id, "reads", p, 100),
                                     range(2, ultima + 1)))
    if any(p is None for p in paginas):
        return {"aperturas": None, "clics": clics}
    correos = {str(r.get("email", "")).strip().lower() for p in paginas for r in p.get("data", []) if r.get("email")}
    return {"aperturas": len(correos), "clics": clics}


@app.route("/api/email/reportes/conteos", methods=["POST"])
def email_reportes_conteos():
    """
    Aperturas (personas) y clics (total) de las campañas pedidas, ["actual:92", ...].
    Se guardan 15 minutos: las aperturas de una campaña grande son decenas de páginas.
    """
    from concurrent.futures import ThreadPoolExecutor
    claves = [str(c) for c in (request.get_json(silent=True) or {}).get("campanas", [])][:60]
    ahora = time.time()
    pendientes = []
    for clave in claves:
        cuenta, _, campaign_id = clave.partition(":")
        if cuenta in EMAIL_CUENTAS and campaign_id.isdigit():
            guardado = _email_conteos_cache.get(clave)
            if not guardado or ahora - guardado[0] > CACHE_CONTEOS_EMAIL_SEGUNDOS:
                pendientes.append((clave, cuenta, int(campaign_id)))

    def contar(tarea):
        clave, cuenta, campaign_id = tarea
        return clave, _conteos_email_campana(cuenta, campaign_id)

    conteos = {clave: _email_conteos_cache[clave][1] for clave in claves if clave in _email_conteos_cache}
    if pendientes:
        with ThreadPoolExecutor(max_workers=4) as pool:
            for clave, conteo in pool.map(contar, pendientes):
                conteos[clave] = conteo  # None = la plataforma no respondió (no se guarda: se reintenta)
                if None not in conteo.values():
                    _email_conteos_cache[clave] = (ahora, conteo)
    return jsonify({"success": True, "conteos": conteos})


@app.route("/api/email/reportes/<tipo>/generar", methods=["POST"])
def email_reportes_generar(tipo):
    if tipo not in EMAIL_REPORTES:
        return jsonify({"success": False, "message": "Reporte no válido."}), 404
    data = request.get_json(silent=True) or {}
    cuenta = data.get("cuenta")
    try:
        campaign_id = int(data.get("campaign_id") or 0)
    except (TypeError, ValueError):
        campaign_id = 0
    if cuenta not in EMAIL_CUENTAS or campaign_id <= 0:
        return jsonify({"success": False, "message": "Elige una campaña válida."}), 400
    if not _api_key_email_cuenta(cuenta):
        return jsonify({"success": False,
                        "message": f"Falta email.{EMAIL_CUENTAS[cuenta]['campo']} en config.json."}), 400

    import uuid
    with _email_reportes_lock:
        # El mismo reporte de la misma campaña en curso: se reutiliza.
        for trabajo_id, t in _email_reportes_trabajos.items():
            if (t["tipo"], t["cuenta"], t["campaign_id"]) == (tipo, cuenta, campaign_id) and t["estado"] == "corriendo":
                return jsonify({"success": True, "trabajo_id": trabajo_id})
        terminados = sorted((t["inicio"], k) for k, t in _email_reportes_trabajos.items() if t["estado"] != "corriendo")
        while len(_email_reportes_trabajos) >= MAX_TRABAJOS_EMAIL_REPORTES and terminados:
            _email_reportes_trabajos.pop(terminados.pop(0)[1], None)
        trabajo_id = uuid.uuid4().hex
        _email_reportes_trabajos[trabajo_id] = {"tipo": tipo, "cuenta": cuenta, "campaign_id": campaign_id,
                                                "estado": "corriendo", "inicio": time.time(), "fin": None,
                                                "filas": 0, "mensaje": ""}
    _threading.Thread(target=_correr_email_reporte, args=(trabajo_id,), daemon=True).start()
    return jsonify({"success": True, "trabajo_id": trabajo_id})


@app.route("/api/email/reportes/estado/<trabajo_id>", methods=["GET"])
def email_reportes_estado(trabajo_id):
    t = _email_reportes_trabajos.get(trabajo_id)
    if not t:
        return jsonify({"success": False, "message": "El reporte ya no existe; vuelve a generarlo."}), 404
    return jsonify({"success": True, "estado": t["estado"], "filas": t["filas"], "mensaje": t["mensaje"],
                    "segundos": int((t["fin"] or time.time()) - t["inicio"])})


@app.route("/api/email/reportes/descargar/<trabajo_id>", methods=["GET"])
def email_reportes_descargar(trabajo_id):
    t = _email_reportes_trabajos.get(trabajo_id)
    if not t or t["estado"] != "listo":
        return jsonify({"success": False, "message": "El reporte no está listo."}), 404
    nombre = EMAIL_REPORTES[t["tipo"]]["archivo"].format(id=t["campaign_id"], cuenta=t["cuenta"])
    return send_file(io.BytesIO(t["excel"]), as_attachment=True, download_name=nombre,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ==================== AUTO CAMPAIGNS (WOLKVOX) ====================

@app.route("/auto-campaigns", methods=["GET"])
def auto_campaigns_index():
    campaigns = list_auto_campaigns()
    return render_template("auto_campaigns/index.html", campaigns=campaigns)


@app.route("/auto-campaigns/new", methods=["GET"])
def auto_campaigns_new():
    return render_template("auto_campaigns/form.html", **_auto_campaign_form_context())


@app.route("/auto-campaigns", methods=["POST"])
def create_auto_campaign():
    from database import AutoCampaign, db
    data = request.get_json() or {}
    required = ['name', 'wolkvox_campaign_id', 'server_name', 'bigquery_query']
    for field in required:
        if not data.get(field):
            return jsonify({"success": False, "message": f"Falta el campo: {field}"}), 400
    try:
        validar_consulta_lectura(data['bigquery_query'])
    except ConsultaNoPermitida as exc:
        return jsonify({"success": False, "message": str(exc)}), 400

    # Copia de prueba: no se crean AutoCampaigns fuera de 'prueba'/campaña permitida.
    from modo_prueba import motivo_bloqueo_objetivo
    motivo_copia = motivo_bloqueo_objetivo(data.get('server_name'), data.get('wolkvox_campaign_id'))
    if motivo_copia:
        logger.warning(f"🧪 AutoCampaign no creada: {motivo_copia}")
        return jsonify({"success": False, "message": motivo_copia}), 403

    # URL de carga: la del servidor en config.json. Los ID de campaña son
    # distintos en cada servidor, así que no se acepta una URL de otro servidor.
    try:
        server_url = _url_servidor_configurado(data.get('server_name'))
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    if not data.get('wolkvox_add_record_endpoint'):
        campaign_id = data.get('wolkvox_campaign_id')
        campaign_type = data.get('campaign_type', 'predictive')
        data['wolkvox_add_record_endpoint'] = f"{server_url}/api/v2/campaign.php?api=add_record&type_campaign={campaign_type}&campaign_id={campaign_id}&campaign_status=1"
    from wolkvox_filtros import motivo_destino_otro_servidor
    # {{servidor}} se reemplaza al ejecutar por la URL del servidor: se compara ya resuelto.
    endpoint_resuelto = (
        str(data['wolkvox_add_record_endpoint'])
        .replace("{{servidor}}", server_url).replace("{{server}}", server_url)
    )
    motivo_servidor = motivo_destino_otro_servidor(
        endpoint_resuelto, server_url, data.get('server_name')
    )
    if motivo_servidor:
        return jsonify({"success": False, "message": motivo_servidor}), 400

    campaign = AutoCampaign(
        name=data['name'],
        wolkvox_campaign_id=data['wolkvox_campaign_id'],
        server_name=data['server_name'],
        bigquery_query=data['bigquery_query'],
        campaign_type=data.get('campaign_type', 'predictive'),
        wolkvox_add_record_endpoint=data['wolkvox_add_record_endpoint'],
        field_mapping=data.get('field_mapping', {}),
        status=data.get('status', True) if isinstance(data.get('status'), bool) else True,
    )
    db.session.add(campaign)
    db.session.commit()
    return jsonify({"success": True, "campaign": {"id": campaign.id, "name": campaign.name}})


@app.route("/auto-campaigns/<int:campaign_id>", methods=["GET"])
def auto_campaigns_detail(campaign_id):
    campaign = get_auto_campaign(campaign_id)
    if not campaign:
        return jsonify({"success": False, "message": "No se encontró la campaña."}), 404
    logs = list_execution_logs(campaign_id)
    if request.headers.get("Accept", "").find("application/json") >= 0:
        return jsonify({"success": True, "campaign": campaign, "logs": logs})
    return render_template("auto_campaigns/form.html", **_auto_campaign_form_context(campaign, logs))



@app.route("/auto-campaigns/<int:campaign_id>/report", methods=["GET"])
def auto_campaigns_report(campaign_id):
    from database import AutoCampaignExecutionLog
    execution_id = parse_auto_campaign_id(request.args.get("execution_id"))
    query = AutoCampaignExecutionLog.query.filter_by(auto_campaign_id=campaign_id)
    if execution_id is not None:
        query = query.filter_by(id=execution_id)
    log = query.order_by(AutoCampaignExecutionLog.start_time.desc()).first()
    if not log:
        return jsonify({"success": False, "message": "No hay informes."}), 404
    payload = {
        "execution_id": log.id, "auto_campaign_id": log.auto_campaign_id,
        "start_time": log.start_time.strftime("%Y-%m-%d %H:%M:%S") if log.start_time else "",
        "end_time": log.end_time.strftime("%Y-%m-%d %H:%M:%S") if log.end_time else "",
        "records_fetched": log.records_fetched, "records_sent": log.records_sent,
        "records_failed": log.records_failed, "error_message": log.error_message or "",
        "csv_file_path": log.csv_file_path or "", "report_file_path": log.report_file_path or "",
    }
    bio = io.BytesIO(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
    return send_file(bio, as_attachment=True, download_name=f"auto_campaign_{campaign_id}_{log.id}.json", mimetype="application/json")





@app.route("/auto-campaigns/validate-query-fields", methods=["POST"])
def auto_campaigns_validate_query_fields():
    from services.query_validator import validate_and_normalize, describe_field_aliases, map_column_name

    data = request.get_json() or {}
    query = (data.get("query") or "").strip()
    if not query:
        return jsonify({"success": False, "message": "La consulta SQL es obligatoria."}), 400

    global bq_client
    if bq_client is None:
        init_bigquery()
    if bq_client is None:
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500

    try:
        try:
            query_text = verificar_consulta_lectura(bq_client, query)
        except ConsultaNoPermitida as exc:
            return jsonify({"success": False, "message": str(exc)}), 400

        job = bq_client.query(query_text)
        result = job.result(max_results=1)
        rows = list(result)
        if not rows:
            return jsonify({"success": False, "message": "La consulta no retorna resultados."}), 400

        success, normalized_rows, error_msg = validate_and_normalize(rows)
        raw_columns = list(rows[0].keys()) if rows else []
        mapped_columns = {}
        for col in raw_columns:
            mapped = map_column_name(col)
            mapped_columns[col] = mapped or "NO_MAPEADO"

        sample_row = None
        if rows:
            try:
                sample_row = dict(rows[0].items())
            except:
                sample_row = {k: str(v) for k, v in rows[0].items()}

        response = {
            "success": success,
            "message": error_msg or "Consulta válida.",
            "detected_columns": raw_columns,
            "column_mapping": mapped_columns,
            "field_aliases": describe_field_aliases(),
            "sample_row": sample_row,
        }
        if not success:
            return jsonify(response), 400
        return jsonify(response)
    except Exception as exc:
        return jsonify({"success": False, "message": str(exc)}), 500


def validar_consulta_wolkvox(query= None, excluir_duplicados=True, rows_override=None, filtrar_filas=None):
    """filtrar_filas: función opcional filas -> filas que se aplica después de
    completar el formato (vueltas de una recurrente cada N minutos: solo clientes nuevos)."""

    # ============================================================
    # 1. EJECUTAR CONSULTA PRINCIPAL
    # ============================================================
    if rows_override is not None:
        rows = rows_override
        logger.info(f"📥 Usando {len(rows)} registros provistos (override)")
    else:
        rows = fetch_data_from_bigquery(query)

    if not rows:
        raise ValueError("La consulta no retornó registros.")

    # ============================================================
    # 1.1 FORMATO WOLKVOX: la consulta puede traer solo Contacto__c;
    # lo que falte se completa con las reglas de la consulta guía
    # (intradía, WhatsApp, skill y fecha de gestión; valor oferta solo si
    # lo trae la consulta). Ver completar_consulta_wolkvox.
    # ============================================================
    if rows_override is None:
        from wolkvox_filtros import completar_consulta_wolkvox

        columnas_originales = list(rows[0].keys())
        try:
            rows, resumen_formato = completar_consulta_wolkvox(rows, bq_client)
        except Exception as exc:
            raise ValueError(f"No fue posible completar la consulta desde Campanas_intradia: {exc}")

        usadas = resumen_formato.get("columnas_consulta", {})
        if "tel1" not in usadas and "Contacto__c" not in usadas:
            raise ValueError(
                f"La consulta debe traer Contacto__c o una columna de teléfono. "
                f"Columnas disponibles: {columnas_originales}"
            )
        logger.info(
            f"🧩 Formato Wolkvox: columnas de la consulta={usadas} | "
            f"completados desde intradía={resumen_formato.get('completados', {})} | "
            f"contactos no encontrados en intradía={resumen_formato.get('no_encontrados_intradia', 0)}"
        )

    # 1.2 Vuelta de una recurrente cada N minutos: sin los clientes que ya se cargaron hoy.
    if filtrar_filas is not None:
        rows = filtrar_filas(rows)

    # 1.3 Filtro de cartera (filtro_cartera.py), siempre: etapas judiciales cerradas de
    # Mantenimiento/Jurídico, asesor de confirmación y mora -99 de Mantenimiento, recaudo del mes.
    # Si no se puede leer lanza ErrorFiltroCartera (= ErrorTutelas): no se toca Wolkvox.
    total_base = len(rows)
    cartera = _filtro_cartera_filas(rows)
    rows = cartera["filas"]
    import filtro_cartera
    if not rows:
        raise ValueError(f"Todos los registros fueron quitados por el filtro de cartera: {filtro_cartera.texto(cartera)}.")

    # ============================================================
    # 2. DETECTAR COLUMNA DE TELÉFONO
    # ============================================================
    columnas = list(rows[0].keys())

    telefono_col = None

    for candidata in [
        'tel1',
        'telefono',
        'celular',
        'Celular',
        'movil',
        'phone'
    ]:
        if candidata in columnas:
            telefono_col = candidata
            break

    if not telefono_col:
        raise ValueError(
            f"No se encontró columna de teléfono. "
            f"Columnas disponibles: {columnas}"
        )

    logger.info(
        f"📞 Columna de teléfono detectada: {telefono_col}"
    )

    # ============================================================
    # 3. LISTA NEGRA + VALIDACIÓN
    # Si la consulta de tutelas falla, get_blacklist_phones lanza
    # ErrorTutelas y la carga se cancela antes de tocar Wolkvox.
    # ============================================================
    blacklist = get_blacklist_phones()

    registros_validos = []
    registros_bloqueados = []
    registros_invalidos = 0

    for row in rows:

        telefono_raw = str(
            row.get(telefono_col, '')
        ).strip()

        telefono_limpio = digitos_telefono(telefono_raw)

        # --------------------------------------------------------
        # Teléfono inválido
        # --------------------------------------------------------
        if len(telefono_limpio) < 10:

            registros_invalidos += 1

            continue

        # --------------------------------------------------------
        # Quitar prefijo 57 para comparar
        # --------------------------------------------------------
        if (
            telefono_limpio.startswith('57')
            and len(telefono_limpio) == 12
        ):
            telefono_limpio = telefono_limpio[2:]

        # --------------------------------------------------------
        # Lista negra (también sin el prefijo de marcación que
        # agrega la carga desde Excel, si el registro lo trae)
        # --------------------------------------------------------
        if telefono_bloqueado(telefono_raw, blacklist, row.get('prefijo')):

            registros_bloqueados.append({
                'telefono': telefono_limpio,
                'motivo': 'Lista negra'
            })

            continue

        registros_validos.append(row)

    # ============================================================
    # 4. DUPLICADOS DEL DÍA
    #
    # Tabla:
    # Operacion_Analitica.Embudos_Robot_Advanced
    #
    # IMPORTANTE:
    # Fecha_dia es STRING con formato YYYY-MM-DD
    # ============================================================
    telefonos_duplicados = set()
    registros_duplicados = []

    if registros_validos:

        # --------------------------------------------------------
        # Normalizar teléfonos de la consulta
        # --------------------------------------------------------
        telefonos_limpios = []

        for row in registros_validos:

            telefono_raw = str(
                row.get(telefono_col, '')
            ).strip()

            # Sin 9157 / 95 / 57: Embudos guarda el prefijo con que se marcó.
            t_limpio = telefono_sin_prefijo(telefono_raw)

            if len(t_limpio) >= 10:

                telefonos_limpios.append(
                    t_limpio
                )

        # --------------------------------------------------------
        # Eliminar repetidos antes del IN
        # --------------------------------------------------------
        telefonos_limpios = list(
            set(telefonos_limpios)
        )

        if telefonos_limpios:

            logger.info(
                f"🔎 Buscando "
                f"{len(telefonos_limpios)} teléfonos "
                f"en Embudos_Robot_Advanced..."
            )

            # ----------------------------------------------------
            # Construir IN
            # ----------------------------------------------------
            telefonos_str = ", ".join(
                f"'{telefono}'"
                for telefono in telefonos_limpios
            )

            # ----------------------------------------------------
            # CONSULTA CORREGIDA
            #
            # Fecha_dia es STRING
            # ----------------------------------------------------
            query_dup = f"""
                SELECT DISTINCT

                    REGEXP_REPLACE(
                        CAST(TELEPHONE AS STRING),
                        r'{REGEX_SIN_PREFIJO_BQ}',
                        r'\\2'
                    ) AS telefono_limpio

                FROM `capable-arbor-209819.Operacion_Analitica.Embudos_Robot_Advanced`

                WHERE SAFE_CAST(
                    Fecha_dia AS DATE
                ) = CURRENT_DATE('America/Bogota')

                -- Sin 9157 / 95 / 57, igual que telefono_sin_prefijo().
                AND REGEXP_REPLACE(
                    CAST(TELEPHONE AS STRING),
                    r'{REGEX_SIN_PREFIJO_BQ}',
                    r'\\2'
                ) IN ({telefonos_str})
            """

            try:

                df_dup = (
                    bq_client
                    .query(query_dup)
                    .to_dataframe()
                )

                # ------------------------------------------------
                # RESULTADOS ENCONTRADOS
                # ------------------------------------------------
                if not df_dup.empty:

                    telefonos_duplicados = set(
                        df_dup[
                            'telefono_limpio'
                        ]
                        .astype(str)
                        .str.strip()
                        .tolist()
                    )

                    logger.info(
                        f"🔁 Teléfonos únicos encontrados "
                        f"en Advanced: "
                        f"{len(telefonos_duplicados)}"
                    )

                    # ------------------------------------------------
                    # AHORA CONTAMOS LOS REGISTROS DE LA BASE
                    # QUE REALMENTE DEBEN SER EXCLUIDOS
                    # ------------------------------------------------
                    for row in registros_validos:

                        telefono_raw = str(
                            row.get(
                                telefono_col,
                                ''
                            )
                        ).strip()

                        t_limpio = telefono_sin_prefijo(telefono_raw)

                        if (
                            t_limpio
                            in telefonos_duplicados
                        ):

                            registros_duplicados.append({
                                'telefono': t_limpio,

                                'customer_id': str(
                                    row.get(
                                        'customer_id',
                                        ''
                                    )
                                ),

                                'customer_name': str(
                                    row.get(
                                        'customer_name',
                                        ''
                                    )
                                ),
                            })

                    logger.info(
                        f"🚫 Registros que serán excluidos "
                        f"por duplicados: "
                        f"{len(registros_duplicados)}"
                    )

                else:

                    logger.info(
                        "✅ No se encontraron "
                        "duplicados para hoy."
                    )

            except Exception as e:

                logger.error(
                    f"❌ Error consultando duplicados: {e}"
                )

                # IMPORTANTE:
                # Si la consulta falla, NO debemos fingir
                # que hay 0 duplicados.
                #
                # Dejamos la validación en estado de error.
                raise RuntimeError(
                    f"No fue posible validar duplicados "
                    f"contra Embudos_Robot_Advanced: {e}"
                )

    # ============================================================
    # 5. ESTADÍSTICAS
    # ============================================================
    total_consulta = total_base

    validos = len(registros_validos)

    invalidos = registros_invalidos

    lista_negra = len(registros_bloqueados)

    # Cantidad REAL de registros que se eliminarán
    duplicados = len(registros_duplicados)

    # ============================================================
    # 6. TOTAL A ENVIAR
    # ============================================================
    if excluir_duplicados:

        a_enviar = validos - duplicados

    else:

        a_enviar = validos

    a_enviar = max(0, a_enviar)

    # ============================================================
    # 7. LOG FINAL
    # ============================================================
    logger.info(
        f"📊 Validación Wolkvox: "
        f"total={total_consulta} | "
        f"válidos={validos} | "
        f"inválidos={invalidos} | "
        f"lista_negra={lista_negra} | "
        f"duplicados={duplicados} | "
        f"filtro_cartera={cartera['quitados']} | "
        f"a_enviar={a_enviar} | "
        f"excluir_dup={excluir_duplicados}"
    )

    # ============================================================
    # 8. RETORNAR RESULTADO
    # ============================================================
    return {
        "success": True,
        "rows": rows,
        "telefono_col": telefono_col,
        "registros_validos": registros_validos,
        "registros_bloqueados": registros_bloqueados,
        "registros_duplicados": registros_duplicados,
        "telefonos_duplicados": telefonos_duplicados,
        "blacklist": blacklist,
        "total_consulta": total_consulta,
        "validos": validos,
        "invalidos": invalidos,
        "duplicados": duplicados,
        "lista_negra": lista_negra,
        "filtro_cartera": cartera["quitados"],
        "filtro_cartera_texto": filtro_cartera.texto(cartera),
        "a_enviar": a_enviar,
    }


def numero_a_letras_es(numero):
    """
    Convierte un número entero a su representación en letras en español.
    Soporta hasta 999,999,999,999 (miles de millones).

    Ejemplos:
        100000     -> "cien mil"
        407815     -> "cuatrocientos siete mil ochocientos quince"
        989597     -> "novecientos ochenta y nueve mil quinientos noventa y siete"
        1500000    -> "un millón quinientos mil"
        2500000000 -> "dos mil quinientos millones"
    """
    if numero is None:
        return ""

    # Convertir a entero si viene como string, float o Decimal. Antes se
    # borraba el punto decimal (100000.0 → 1000000, "un millón"); ahora se
    # toma la parte entera del monto (wolkvox_filtros.monto_a_entero).
    from wolkvox_filtros import monto_a_entero
    numero = monto_a_entero(numero)
    if numero is None:
        return ""

    if numero == 0:
        return "cero"

    if numero < 0:
        return "menos " + numero_a_letras_es(abs(numero))

    # ═══ Diccionarios base ═══
    UNIDADES = [
        "", "uno", "dos", "tres", "cuatro", "cinco",
        "seis", "siete", "ocho", "nueve", "diez",
        "once", "doce", "trece", "catorce", "quince",
        "dieciséis", "diecisiete", "dieciocho", "diecinueve",
        "veinte", "veintiuno", "veintidós", "veintitrés",
        "veinticuatro", "veinticinco", "veintiséis",
        "veintisiete", "veintiocho", "veintinueve"
    ]
    DECENAS = [
        "", "", "", "treinta", "cuarenta", "cincuenta",
        "sesenta", "setenta", "ochenta", "noventa"
    ]
    CENTENAS = [
        "", "ciento", "doscientos", "trescientos", "cuatrocientos",
        "quinientos", "seiscientos", "setecientos", "ochocientos", "novecientos"
    ]

    def _convertir_centenas(n):
        """Convierte de 0 a 999."""
        if n == 0:
            return ""
        if n == 100:
            return "cien"
        if n < 30:
            return UNIDADES[n]

        c = n // 100
        resto = n % 100

        if c == 0:
            d = n // 10
            u = n % 10
            if u == 0:
                return DECENAS[d]
            return f"{DECENAS[d]} y {UNIDADES[u]}"

        resultado = CENTENAS[c]
        if resto > 0:
            if resto < 30:
                resultado += f" {UNIDADES[resto]}"
            else:
                d = resto // 10
                u = resto % 10
                if u == 0:
                    resultado += f" {DECENAS[d]}"
                else:
                    resultado += f" {DECENAS[d]} y {UNIDADES[u]}"
        return resultado

    def _apocope(texto):
        """Ajusta 'uno' -> 'un' ('veintiuno' -> 'veintiún') antes de 'mil' o 'millón'."""
        if texto.endswith("veintiuno"):
            return texto[:-9] + "veintiún"
        if texto.endswith("uno"):
            return texto[:-3] + "un"
        if texto == "uno":
            return "un"
        return texto

    # ═══ Casos ═══
    if numero < 1000:
        return _convertir_centenas(numero)

    if numero < 1_000_000:
        miles = numero // 1000
        resto = numero % 1000
        if miles == 1:
            texto = "mil"
        else:
            texto = _apocope(_convertir_centenas(miles)) + " mil"
        if resto > 0:
            texto += " " + _convertir_centenas(resto)
        return texto

    if numero < 1_000_000_000_000:
        # Los millones se cuentan hasta 999.999 y se nombran una sola vez:
        # 2.500.000.000 → "dos mil quinientos millones" (antes salía
        # "dos mil millones quinientos millones").
        millones = numero // 1_000_000
        resto = numero % 1_000_000
        if millones == 1:
            texto = "un millón"
        else:
            texto = _apocope(numero_a_letras_es(millones)) + " millones"
        if resto > 0:
            texto += " " + numero_a_letras_es(resto)
        return texto

    return str(numero)


def Cargue_Wolkvox(campaign, token, excluir_duplicados=True, rows_override=None,
                   detener_antes_de_limpiar=False, prefijo=None, iniciar=True,
                   agregar=False, saludo=None, filtrar_filas=None):
    """Carga a Wolkvox (_cargue_wolkvox_con_horario) y deja el envío en logs/envios
    y en la carpeta de quien lo envió (registro_logs), salga bien o mal."""
    reloj = registro_logs.Cronometro()
    nombre = getattr(campaign, "name", "") or ""
    datos = {
        "Wolkvox": f"campaña {getattr(campaign, 'wolkvox_campaign_id', '')} · servidor "
                   f"{getattr(campaign, 'server_name', '')} · tipo {getattr(campaign, 'campaign_type', '') or '-'}",
        "Opciones": ", ".join(x for x in (
            "agregar sin tocar" if agregar else "",
            "sin iniciar" if not iniciar and not agregar else "",
            "detener antes de limpiar" if detener_antes_de_limpiar else "",
            "incluye duplicados" if not excluir_duplicados else "",
            f"prefijo {prefijo}" if prefijo else "",
            f"saludo {saludo['nombre']}" if saludo else "",
            "base de Excel" if rows_override is not None else "",
            "vuelta: solo clientes nuevos" if filtrar_filas is not None else "",
        ) if x),
    }
    comun = dict(usuario=getattr(campaign, "usuario", None) or getattr(campaign, "user_name", None),
                 campana=nombre, consulta=getattr(campaign, "bigquery_query", "") if rows_override is None else "",
                 programacion=getattr(campaign, "programacion_id", None), datos=datos)
    try:
        resultado = _cargue_wolkvox_con_horario(
            campaign, token, excluir_duplicados=excluir_duplicados, rows_override=rows_override,
            detener_antes_de_limpiar=detener_antes_de_limpiar, prefijo=prefijo, iniciar=iniciar,
            agregar=agregar, saludo=saludo, filtrar_filas=filtrar_filas,
        )
    except Exception as exc:
        # Vuelta sin clientes nuevos, consulta vacía o filtros que quitaron a todos: no se tocó
        # Wolkvox y no es un error (SIN CLIENTES, para que Programaciones › General diga por qué).
        if isinstance(exc, SinClientesNuevos) or (isinstance(exc, ValueError) and str(exc).startswith(
                ("Todos los registros fueron", "La consulta no retornó registros"))):
            datos["Motivo"] = " ".join(str(exc).split())[:500]
            registro_logs.registrar_envio("WOLKVOX", "SIN CLIENTES", duracion=reloj.segundos(),
                                          **{**comun, "consulta": ""})
        else:
            registro_logs.registrar_envio("WOLKVOX", "ERROR", error=f"{type(exc).__name__}: {exc}",
                                          duracion=reloj.segundos(), **comun)
        raise
    errores = resultado.get("errors") or []
    datos["Wolkvox antes"] = resultado.get("estado_antes")
    datos["Wolkvox después"] = resultado.get("estado_despues")
    datos["Resultado"] = resultado.get("message")
    comun["campana"] = getattr(campaign, "name", "") or nombre  # con "· Saludo ..." si lo lleva
    registro_logs.registrar_envio(
        "WOLKVOX", "ENVIADO" if not errores else ("PARCIAL" if resultado.get("records_sent") else "ERROR"),
        clientes={
            "consultados": resultado.get("records_fetched"),
            "enviados": resultado.get("records_sent"),
            "fallidos": resultado.get("records_failed"),
            "lista negra": resultado.get("records_blocked"),
            "duplicados": resultado.get("duplicados"),
            "inválidos": resultado.get("invalidos"),
            "sin dato del saludo": resultado.get("excluidos_saludo") or None,
        },
        error="; ".join(str(e) for e in errores[:5]) if errores else None,
        duracion=reloj.segundos(), **comun,
    )
    return resultado


def _cargue_wolkvox_con_horario(campaign, token, excluir_duplicados=True, rows_override=None,
                                detener_antes_de_limpiar=False, prefijo=None, iniciar=True,
                                agregar=False, saludo=None, filtrar_filas=None):
    """
    Antes de tocar Wolkvox:
      - Horario de contacto (horario_contacto.py): fuera de la ventana lanza
        FueraDeHorario.
      - Una sola carga a la vez por campaña: si ya hay otra carga en curso a
        la misma campaña del mismo servidor, lanza CargaEnCurso.
    El trabajo lo hace _cargue_wolkvox_reservado.
    """
    from wolkvox_filtros import reservar_carga, liberar_carga
    from horario_contacto import FueraDeHorario, motivo_fuera_de_horario

    # Horario de contacto (todas las cargas): fuera de la ventana no se toca Wolkvox.
    motivo_horario = motivo_fuera_de_horario(datetime.now(COLOMBIA_TZ))
    if motivo_horario:
        raise FueraDeHorario(f"{motivo_horario} No se limpió ni se envió nada.")

    clave = reservar_carga(campaign.server_name, campaign.wolkvox_campaign_id)
    try:
        return _cargue_wolkvox_reservado(
            campaign, token,
            excluir_duplicados=excluir_duplicados,
            rows_override=rows_override,
            detener_antes_de_limpiar=detener_antes_de_limpiar,
            prefijo=prefijo,
            iniciar=iniciar,
            agregar=agregar,
            saludo=saludo,
            filtrar_filas=filtrar_filas,
        )
    finally:
        liberar_carga(clave)


def _cargue_wolkvox_reservado(campaign, token, excluir_duplicados=True, rows_override=None,
                              detener_antes_de_limpiar=False, prefijo=None, iniciar=True,
                              agregar=False, saludo=None, filtrar_filas=None):
    """
    Formatea registros y envía a Wolkvox en lotes.
    Limpia la campaña antes de cargar para evitar acumulación.

    Args:
        campaign: objeto de campaña
        token: token de Wolkvox
        excluir_duplicados: si True, filtra teléfonos ya enviados hoy
        detener_antes_de_limpiar: si True (programaciones recurrentes), detiene
            la campaña (api=stop) antes de limpiarla. La carga con
            campaign_status=1 la vuelve a poner en play (confirmado en Wolkvox).
        prefijo: prefijo de marcación elegido en Terminator ('9157' o '95')
            para tel1/tel2/tel3. None: se deja el que traiga cada teléfono
            y, si no trae, se pone 9157 (aplicar_prefijo_marcacion).
        iniciar: si False, la carga deja la campaña detenida (campaign_status=0,
            probado en la 20213 el 2026-09-28) para darle play a mano después.
            Siempre detiene antes de limpiar, para no dejarla en play.
        agregar: "Agregar sin tocar". Solo agrega los registros a lo que ya
            tiene la campaña: no detiene, no limpia, no libera otras campañas
            ni la detiene al final. Para dejar lista una base encima de una
            campaña que está marcando. Ignora iniciar y detener_antes_de_limpiar.
        saludo: dict de SaludoRobot (_saludo_para_carga) o None. Todos los
            registros llevan su texto en customer_last_name y se excluyen los
            que no tienen el dato de un marcador que usa (saludos_robot.py).
        filtrar_filas: vueltas de una recurrente cada N minutos (filas -> filas
            sin los clientes ya cargados hoy; lanza SinClientesNuevos si no queda
            ninguno, antes de tocar Wolkvox).
    """
    from backend import limpiar_campana_wolkvox_por_id
    from datetime import datetime
    import json as _json
    from modo_prueba import exigir_objetivo_permitido, motivo_bloqueo_destino, AccionBloqueadaEnCopia
    from wolkvox_filtros import (
        monto_texto_para_wolkvox, telefono_sin_decimal, digitos_telefono,
        aplicar_prefijo_marcacion,
    )
    import wolkvox_filtros as _filtros  # ESPERA_TRAS_LIMPIAR_SEGUNDOS (se lee al usarla)
    import time as _time

    # 0. Copia de prueba: solo el servidor 'prueba' y la campaña permitida
    # (antes de consultar nada).
    exigir_objetivo_permitido(campaign.server_name, campaign.wolkvox_campaign_id)

    # 1. Validar consulta
    validacion = validar_consulta_wolkvox(
        campaign.bigquery_query,
        excluir_duplicados=excluir_duplicados,
        rows_override=rows_override,
        filtrar_filas=filtrar_filas,
    )
    registros_validos = validacion["registros_validos"]
    telefono_col = validacion["telefono_col"]

    if not registros_validos:
        raise ValueError("Todos los registros fueron bloqueados por lista negra.")

    # 1.2 Filtrar duplicados si aplica
    if excluir_duplicados:
        telefonos_dup = validacion.get("telefonos_duplicados", set())
        if telefonos_dup:
            antes = len(registros_validos)
            registros_validos = filtrar_duplicados(registros_validos, telefono_col, telefonos_dup)
            logger.info(f"🔁 Duplicados excluidos: {antes - len(registros_validos)} de {antes}")

            if not registros_validos:
                raise ValueError("Todos los registros fueron excluidos por duplicados.")

    # 1.25 Saludo del robot: mismo texto para todos; sin el dato de un
    # marcador ({OFERTA}, {SALDO}) el registro no se carga.
    excluidos_saludo = {}
    if saludo:
        from saludos_robot import filtrar_por_marcadores, describir_excluidas
        antes = len(registros_validos)
        registros_validos, excluidos_saludo = filtrar_por_marcadores(registros_validos, saludo["texto"])
        logger.info(
            f"💬 Saludo '{saludo['nombre']}' (id {saludo['id']}) para {campaign.name}: "
            f"{len(registros_validos)} de {antes} con los datos del saludo"
            + (f" | excluidos: {describir_excluidas(excluidos_saludo)}" if excluidos_saludo else "")
        )
        if not registros_validos:
            raise ValueError(
                f"Ningún registro tiene los datos que usa el saludo '{saludo['nombre']}' "
                f"({describir_excluidas(excluidos_saludo)}). No se cargó nada."
            )
        # En el log y en WolkvoxLog, para medir los positivos por saludo.
        campaign.name = f"{campaign.name} · Saludo {saludo['nombre']}"

    # 1.3 La limpieza de la campaña se hace en el paso 4.1, justo antes
    # del envío, para no vaciarla si la carga se cancela antes.

    # ═══════════ HELPERS ═══════════
    def formatear_telefono(telefono):
        # Sin el '.0' de un teléfono leído como número (3001234567.0 → 3001234567).
        return digitos_telefono(telefono)

    def _clean(val, default=''):
        if val is None:
            return default
        # Sin el '.0' de un entero leído como número (5.0 / '5.0' → '5'),
        # con la misma regla que los montos; cualquier otro texto queda igual.
        s = monto_texto_para_wolkvox(val)
        return default if s in ('nan', 'None', 'NaT', 'NoneType', '') else s

    def normalizar_gender(val):
        s = _clean(val).upper()
        if s.startswith('M') or s in ('MASCULINO', 'HOMBRE', 'MALE'):
            return "M"
        if s.startswith('F') or s in ('FEMENINO', 'MUJER', 'FEMALE'):
            return "F"
        return "O"

    # 2. Formatear registros
    blacklist = validacion["blacklist"]
    bloqueados_tel1 = 0
    telefonos_vaciados = 0
    records = []
    for idx, row in enumerate(registros_validos):
        # ID del cliente: Contacto__c (nombre real del campo) o, si no trae
        # valor, Contaco__c (nombre que usa la carga desde Excel).
        Contaco__c = _clean(row.get('Contacto__c', '')) or _clean(row.get('Contaco__c', ''))
        if not Contaco__c:
            Contaco__c = _clean(row.get('tel1', '')) or f"CLI-{idx}"

        if prefijo is None and row.get('prefijo'):
            # Excel: tel1 ya trae el prefijo que se escribió en esa pestaña.
            telefono_formateado = formatear_telefono(row.get('tel1', ''))
        else:
            telefono_formateado = aplicar_prefijo_marcacion(row.get('tel1', ''), prefijo)
        
        Name = _clean(row.get('Name', '')) or 'Sin Nombre'

        # Montos en cifras: sin '.0' cuando son enteros (100000.0 → '100000').
        saldo_raw = row.get('Saldo_Capital_cliente', '')
        opt7_valor = monto_texto_para_wolkvox(saldo_raw)
        opt11_valor = numero_a_letras_es(saldo_raw)

        valor_oferta = row.get('AcuVrTotalAcuerdo', '')
        opt4_valor = monto_texto_para_wolkvox(valor_oferta)
        opt12_valor = numero_a_letras_es(valor_oferta)

        apellido = _clean(row.get('customer_last_name', ''))
        MailPreferente = _clean(row.get('MailPreferente', ''))

        record = {
            "customer_name": Name,
            # Con saludo: el mismo texto en todos (el flujo arma el saludo con él).
            "customer_last_name": saludo["texto"] if saludo else apellido,
            "id_type": "CC",
            "customer_id": Contaco__c,
            "tel1": telefono_formateado,
            "tel2": aplicar_prefijo_marcacion(row.get('Telefono_2', ''), prefijo),
            "tel3": aplicar_prefijo_marcacion(row.get('Telefono_3', ''), prefijo),
            # WhatsApp: va con 57 desde la consulta, sin prefijo de marcación.
            "tel4": telefono_sin_decimal(row.get('Telefono_Whatsapp', '')),
            "tel5": "",
            "tel6": "", "tel7": "", "tel8": "", "tel9": "", "tel10": "",
            "tel_extra": "",
            "email": MailPreferente,

            "age":     _clean(row.get('AcuDiaPagoCuotaMensual', '')),
            "gender":  normalizar_gender(row.get('AcuFechaCuota1', '')),
            "country": _clean(row.get('AcuFuenteDeIngresos', '')) or "COL",
            "state":   _clean(row.get('AcuGacsPorcentaje', '')),
            "city":    _clean(row.get('AcuGacsPorcentajeIva', '')),
            "zone":    _clean(row.get('AcuGacsValorTotal', '')),
            "address": _clean(row.get('AcuMotivoMora', '')),

            "opt1":  _clean(row.get('AcuPlazoAceptado', '')),
            "opt2":  _clean(row.get('AcuVrCuota1', '')),
            "opt3":  _clean(row.get('AcuVrCuotaMensual', '')),
            "opt4":  opt4_valor,
            "opt5":  _clean(row.get('Ubicacion_Contacto__c', '')),
            "opt6":  _clean(row.get('UbicacionName__c', '')),
            "opt7":  opt7_valor,
            "opt8":  _clean(row.get('Fecha_Gestion__c', '')),
            "opt9":  _clean(row.get('OportunityProducts', '')),
            "opt10": _clean(row.get('Skill_TELEAMIGO', '')),
            "opt11": opt11_valor,
            "opt12": opt12_valor,

            # Rellamada: siempre vacía.
            "recall_date":      "",
            "recall_telephone": "",
        }

        # 2.1 Tutelas sobre TODOS los teléfonos que se envían:
        # tel1 bloqueado → no se carga el registro; tel2-tel4 y
        # recall_telephone bloqueados → se dejan vacíos.
        record, principal_bloqueado, vaciados = aplicar_tutelas_a_registro(
            record, blacklist, prefijo=row.get('prefijo')
        )
        if principal_bloqueado:
            bloqueados_tel1 += 1
            continue
        telefonos_vaciados += len(vaciados)
        records.append(record)

    logger.info(
        f"🚫 Tutelas en registro final: {bloqueados_tel1} registros excluidos por tel1, "
        f"{telefonos_vaciados} teléfonos adicionales vaciados"
    )
    if not records:
        raise ValueError("Todos los registros fueron bloqueados por lista de tutelas.")

    # 3. Señuelos
    senuelos_data_ = [
    ]
    start_id = len(records) + 1
    for i, senuelo_data in enumerate(senuelos_data_, start=start_id):
        # Verificar que tenga 3 elementos
        if len(senuelo_data) != 3:
            logger.warning(f"⚠️ Señuelo mal formado (se esperan 3 valores): {senuelo_data}")
            continue
        
        nombre_s, telefono_s, customer_id_s = senuelo_data
        
        senuelo = {
            "customer_name": nombre_s,
            "customer_last_name": "",
            "id_type": "CC",
            "customer_id": customer_id_s,
            "tel1": formatear_telefono(telefono_s),
            "tel2": "", "tel3": "", "tel4": "", "tel5": "",
            "tel6": "", "tel7": "", "tel8": "", "tel9": "", "tel10": "",
            "tel_extra": "", "email": "",
            "age": "30", "gender": "O", "country": "COL",
            "state": "", "city": "", "zone": "", "address": "",
            "opt1": "", "opt2": "", "opt3": "", "opt4": "",
            "opt5": "", "opt6": "", "opt7": "", "opt8": "", "opt9": "",
            "opt10": "", "opt11": "", "opt12": "",
            "recall_date": "",
            "recall_telephone": "",
        }
        records.append(senuelo)
        from datos_personales import enmascarar_telefono
        logger_programacion.info(f"Señuelo agregado: tel {enmascarar_telefono(telefono_s)}")

    # 4. URL Wolkvox: la del servidor en config.json (la misma que usan detener
    # y limpiar). Los ID de campaña son distintos en cada servidor, así que un
    # servidor sin URL configurada cancela la carga en vez de ir a otro.
    server_url = _url_servidor_configurado(campaign.server_name)
    url = f"{server_url}/api/v2/campaign.php"

    # 4.0 Copia de prueba: si la URL de carga no apunta al mismo host que el
    # servidor 'prueba', no se limpia ni se carga nada.
    motivo_destino = motivo_bloqueo_destino(url)
    if motivo_destino:
        raise AccionBloqueadaEnCopia(motivo_destino)

    # Agregar sin tocar: campaign_status=0 para no pedirle a Wolkvox que la
    # inicie; el estado antes y después queda en el log.
    if agregar:
        iniciar = False
        detener_antes_de_limpiar = False
    # Sin iniciar: detener → limpiar → cargar con campaign_status=0 (queda detenida).
    elif not iniciar:
        detener_antes_de_limpiar = True

    params = {
        "api": "add_record",
        "type_campaign": campaign.campaign_type or "predictive",
        "campaign_id": campaign.wolkvox_campaign_id,
        "campaign_status": "1" if iniciar else "0"
    }

    if records:
        # Enmascarado: el log no debe guardar nombres, teléfonos, identificaciones ni montos.
        from datos_personales import enmascarar_registro
        logger.info(
            f"📤 PAYLOAD PRIMER REGISTRO (enmascarado, {len(records)} registros):\n"
            f"{_json.dumps(enmascarar_registro(records[0]), indent=2, ensure_ascii=False, default=str)}"
        )

    # 4.02 Agregar sin tocar: no se detiene, limpia ni libera nada.
    estado_antes = None
    if agregar:
        estado_antes = _estado_campana_wolkvox(campaign.server_name, campaign.wolkvox_campaign_id)
        logger.info(
            f"➕ Agregar sin tocar a la campaña {campaign.wolkvox_campaign_id} en "
            f"{campaign.server_name}: sin detener ni limpiar | antes: {estado_antes}"
        )

    # 4.05 Campañas del mismo servidor que ya terminaron (en play con 0
    # registros): se detienen y limpian para liberar su cupo. No cancela la carga.
    from backend import liberar_campanas_terminadas
    if not agregar:
        liberar_campanas_terminadas(campaign.server_name, campaign.wolkvox_campaign_id, token=token)

    # 4.1 Limpiar campaña antes de cargar. Si falla, se cancela la carga:
    # cargar sobre una campaña sin limpiar acumula registros viejos.
    # Con detener_antes_de_limpiar (recurrentes): detener → limpiar → cargar.
    # Solo la limpieza cancela la carga; si detener falla, se registra y se sigue.
    detenida_antes = None
    if agregar:
        limpieza_ok = None  # no se limpia
    elif detener_antes_de_limpiar:
        logger.info(
            f"⏹️🧹 Deteniendo y limpiando campaña {campaign.wolkvox_campaign_id} "
            f"en {campaign.server_name} antes de cargar..."
        )
        resultado_previo = _detener_y_limpiar_campana(
            campaign.server_name,
            campaign.wolkvox_campaign_id,
            f"Carga de {campaign.name}",
            token=token,
        )
        detenida_antes = resultado_previo["detenida"]
        limpieza_ok = resultado_previo["limpia"]
    else:
        logger.info(f"🧹 Limpiando campaña {campaign.wolkvox_campaign_id} en {campaign.server_name}...")
        limpieza_ok = limpiar_campana_wolkvox_por_id(
            server_name=campaign.server_name,
            campaign_id=campaign.wolkvox_campaign_id,
            token=token,
        )

    if not agregar and not limpieza_ok:
        logger.error(
            f"❌ No se pudo limpiar campaña {campaign.wolkvox_campaign_id} "
            f"en {campaign.server_name}: carga cancelada"
        )
        raise RuntimeError(
            f"No se pudo limpiar la campaña {campaign.wolkvox_campaign_id} en "
            f"{campaign.server_name}. La carga se canceló y no se envió ningún registro."
        )

    # 4.2 Recurrentes: Wolkvox responde 202 a stop/clear_campaign (acepta y puede
    # procesar después). Se espera antes del primer add_record para que una
    # limpieza tardía no borre lo recién cargado.
    espera = _filtros.ESPERA_TRAS_LIMPIAR_SEGUNDOS
    if detener_antes_de_limpiar and espera and espera > 0:
        logger.info(f"⏳ Esperando {espera} s tras limpiar la campaña {campaign.wolkvox_campaign_id} antes de cargar")
        _time.sleep(espera)

    # 5. Enviar en lotes
    headers = {"wolkvox-token": token, "Content-Type": "application/json"}
    batch_size = 100
    total_enviados = 0
    errores = []

    for i in range(0, len(records), batch_size):
        batch = records[i:i+batch_size]
        try:
            response = requests.post(url, params=params, headers=headers, json=batch, timeout=60)
            logger.info(f"📥 Wolkvox HTTP {response.status_code}: {response.text[:1500]}")

            if response.status_code in [200, 201]:
                total_enviados += len(batch)
                logger.info(f"✅ Lote {i//batch_size + 1}: {len(batch)} registros enviados")
            else:
                errores.append({"status": response.status_code, "response": response.text[:500]})
                logger.warning(f"❌ Lote {i//batch_size + 1}: HTTP {response.status_code}")
        except Exception as e:
            errores.append({"error": str(e)})
            logger.warning(f"❌ Lote {i//batch_size + 1}: Error {str(e)}")

    # 5.1 Sin iniciar: campaign_status=0 no basta. El 2026-09-29 la 20731
    # venía en play, se detuvo y limpió, se cargó con status=0 y Wolkvox la
    # dejó en Started. Se detiene otra vez al terminar y se registra el
    # estado real (la prueba del 28/09 fue sobre una campaña ya detenida).
    detenida_despues = None
    estado_despues = None
    if agregar:
        estado_despues = _estado_campana_wolkvox(campaign.server_name, campaign.wolkvox_campaign_id)
        logger.info(
            f"➕ Agregar sin tocar a {campaign.name}: {total_enviados} registros agregados | "
            f"antes: {estado_antes} | después: {estado_despues}"
        )
        # Agregar sin tocar tampoco debe prender una campaña detenida: el
        # 2026-09-29 la 20213 estaba Stopped y con add_record (status=0)
        # Wolkvox la dejó Started. Si estaba detenida, se detiene otra vez.
        if (total_enviados and "status=Stopped" in (estado_antes or "")
                and "status=Stopped" not in (estado_despues or "")):
            cuerpo_stop, _ = _ejecutar_accion_wolkvox(
                str(campaign.wolkvox_campaign_id), campaign.server_name, "stop", "PUT"
            )
            detenida_despues = bool(cuerpo_stop.get("success"))
            estado_despues = _estado_campana_wolkvox(campaign.server_name, campaign.wolkvox_campaign_id)
            logger.info(
                f"⏹️ Agregar sin tocar a {campaign.name}: estaba detenida y Wolkvox la inició; "
                f"stop → detenida={detenida_despues} | Wolkvox dice {estado_despues}"
            )
    elif not iniciar and total_enviados:
        cuerpo_stop, _ = _ejecutar_accion_wolkvox(
            str(campaign.wolkvox_campaign_id), campaign.server_name, "stop", "PUT"
        )
        detenida_despues = bool(cuerpo_stop.get("success"))
        estado_final = _estado_campana_wolkvox(campaign.server_name, campaign.wolkvox_campaign_id)
        logger.info(
            f"⏹️ Carga sin iniciar de {campaign.name}: stop tras cargar → "
            f"detenida={detenida_despues} | Wolkvox dice {estado_final}"
        )

    # 5.2 Saludo usado: desde aquí su texto ya no se puede editar.
    if saludo and total_enviados:
        try:
            from database import SaludoRobot
            registro_saludo = db.session.get(SaludoRobot, saludo["id"])
            if registro_saludo:
                registro_saludo.usos = (registro_saludo.usos or 0) + 1
                registro_saludo.fecha_ultimo_uso = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
                db.session.commit()
        except Exception as e:
            db.session.rollback()
            logger.warning(f"No se pudo registrar el uso del saludo {saludo['id']}: {e}")

    # 6. Guardar WolkvoxLog
    if records:
        try:
            guardar_wolkvox_log(bq_client, records, campaign, usuario='sistema')
        except Exception as e:
            logger.warning(f"Error guardando WolkvoxLog: {e}")

    return {
        "success": len(errores) == 0,
        "records_sent": total_enviados,
        "records_fetched": validacion["total_consulta"],
        "records_blocked": validacion["lista_negra"] + bloqueados_tel1,
        "telefonos_adicionales_vaciados": telefonos_vaciados,
        "records_failed": len(records) - total_enviados,
        "duplicados": validacion["duplicados"],
        "invalidos": validacion["invalidos"],
        "errors": errores,
        "limpieza_previa": limpieza_ok,
        "detenida_antes": detenida_antes,  # None si no se pidió detener
        "detenida_despues": detenida_despues,  # None si se cargó iniciando
        "agregada": agregar,  # True: se agregó sin detener ni limpiar
        "estado_antes": estado_antes,
        "estado_despues": estado_despues,
        "iniciada": None if agregar else iniciar,  # False: quedó detenida
        "saludo": saludo["nombre"] if saludo else None,
        "excluidos_saludo": sum(excluidos_saludo.values()),
        "excluidos_saludo_detalle": excluidos_saludo,
        "message": (
            f"{total_enviados} registros "
            f"{'agregados sin detener ni limpiar' if agregar else 'cargados'}"
            f"{'' if iniciar or agregar else ' (campaña detenida: falta darle play)'}. "
            f"{validacion['lista_negra'] + bloqueados_tel1} bloqueados. "
            f"{telefonos_vaciados} teléfonos adicionales vaciados por tutela."
            + (f" Saludo '{saludo['nombre']}'." if saludo else "")
            + (f" {sum(excluidos_saludo.values())} excluidos por el saludo "
               f"({describir_excluidas(excluidos_saludo)})." if excluidos_saludo else "")
        )
    }










@app.route("/api/wolkvox/validar", methods=["POST"])
def wolkvox_validar():
    """Valida consulta y devuelve estadísticas (con soporte de exclusión de duplicados)."""
    global bq_client
    if bq_client is None:
        init_bigquery()
    if bq_client is None:
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    
    data = request.get_json(silent=True) or {}
    query = (data.get("query") or "").strip()
    excluir_duplicados = bool(data.get("excluir_duplicados", True))  
    
    if not query:
        return jsonify({"success": False, "message": "Consulta SQL requerida"}), 400
    
    try:
        resultado = validar_consulta_wolkvox(query, excluir_duplicados=excluir_duplicados)
        return jsonify({
            "success": True,
            "total_consulta": resultado["total_consulta"],
            "validos": resultado["validos"],
            "invalidos": resultado["invalidos"],
            "duplicados": resultado["duplicados"],
            "lista_negra": resultado["lista_negra"],
            "filtro_cartera": resultado["filtro_cartera"],
            "filtro_cartera_texto": resultado["filtro_cartera_texto"],
            "a_enviar": resultado["a_enviar"],
            "excluir_duplicados": excluir_duplicados,  
        })
    except Exception as exc:
        logger.exception("Error validando consulta Wolkvox")
        return jsonify({"success": False, "message": str(exc)}), 500


def _leer_iniciar_al_cargar(data):
    """
    'iniciar_al_cargar' del formulario (Enviar y Programar). Por defecto True:
    solo un False explícito deja la campaña detenida al cargar.
    """
    valor = data.get("iniciar_al_cargar", True)
    if isinstance(valor, str):
        return valor.strip().lower() not in ("false", "0", "no")
    return valor is not False and valor != 0


def _leer_esperar_campana(data, server_name, wolkvox_campaign_id):
    """
    Campaña a esperar ("Al terminar") del formulario de Programar/Editar.
    Solo aplica si la carga queda detenida. Devuelve (servidor, campaña, error).
    """
    from wolkvox_programaciones import leer_esperar_campana
    if _leer_iniciar_al_cargar(data):
        return None, None, None
    return leer_esperar_campana(
        data.get("esperar_servidor"), data.get("esperar_campana"),
        server_name, wolkvox_campaign_id,
    )


@app.route("/auto-campaigns/cargar", methods=["POST"])
def auto_campaigns_cargar_directo():
    """
    Terminator: carga a Wolkvox con los datos que están en pantalla
    (servidor, campaña, tipo, prefijo y consulta), sin guardar la campaña.
    """
    from wolkvox_filtros import PREFIJOS_MARCACION
    from wolkvox_programaciones import normalizar_tipo_campana

    data = request.get_json(silent=True) or {}
    server_name = str(data.get("server_name") or "").strip()
    wolkvox_campaign_id = str(data.get("wolkvox_campaign_id") or "").strip()
    bigquery_query = str(data.get("bigquery_query") or "").strip()
    prefijo = str(data.get("prefijo") or "").strip()
    nombre = " ".join(str(data.get("nombre") or "").split())[:120]
    excluir_duplicados = bool(data.get("excluir_duplicados", True))
    iniciar = _leer_iniciar_al_cargar(data)
    agregar = data.get("agregar_sin_tocar") is True

    if not nombre:
        return jsonify({"success": False, "message": "Escribe el nombre de la carga."}), 400
    if not server_name or not wolkvox_campaign_id or not bigquery_query:
        return jsonify({"success": False, "message": "Faltan servidor, Campaign ID o consulta."}), 400
    # Prefijo obligatorio: sin él no se carga nada.
    if prefijo not in PREFIJOS_MARCACION:
        return jsonify({
            "success": False,
            "message": f"Elige el prefijo ({' o '.join(PREFIJOS_MARCACION)}) antes de cargar.",
        }), 400
    campaign_type, error_tipo = normalizar_tipo_campana(data.get("campaign_type"))
    if error_tipo:
        return jsonify({"success": False, "message": error_tipo}), 400
    try:
        validar_consulta_lectura(bigquery_query)
    except ConsultaNoPermitida as exc:
        return jsonify({"success": False, "message": str(exc)}), 400

    saludo, error_saludo = _saludo_para_carga(data.get("saludo_id"))
    if error_saludo:
        return jsonify({"success": False, "message": error_saludo}), 400

    token = _get_token_desde_server(server_name)
    if not token:
        return jsonify({"success": False, "message": f"Sin token para {server_name}."}), 400

    # Campaña temporal (como las programaciones y el Excel).
    class CampaignWrapper:
        pass

    campaign = CampaignWrapper()
    campaign.id = 0   # no aplica
    # Nombre en el log y en WolkvoxLog (pestaña Positivos): el que se escribió,
    # más la campaña y el prefijo con que se cargó.
    campaign.name = f"{nombre} · Terminator {wolkvox_campaign_id} · {prefijo}"
    campaign.bigquery_query = bigquery_query
    campaign.wolkvox_campaign_id = wolkvox_campaign_id
    campaign.server_name = server_name
    campaign.campaign_type = campaign_type

    logger.info(
        f"📤 Terminator: carga a campaña {wolkvox_campaign_id} ({server_name}), "
        f"prefijo {prefijo}"
        f"{', agregar sin tocar' if agregar else '' if iniciar else ', sin iniciar (queda detenida)'}"
    )
    try:
        resultado = Cargue_Wolkvox(
            campaign, token,
            excluir_duplicados=excluir_duplicados,
            # Igual que las recurrentes: detener → limpiar → cargar (la carga la
            # vuelve a poner en play, salvo que se pida no iniciar).
            detener_antes_de_limpiar=True,
            prefijo=prefijo,
            iniciar=iniciar,
            agregar=agregar,
            saludo=saludo,
        )
        return jsonify(resultado)
    except Exception as e:
        logger.error(f"❌ Terminator: carga a campaña {wolkvox_campaign_id} falló: {e}")
        return jsonify({"success": False, "message": str(e)}), 500


#============= Programcion Simple ==================#
@app.route("/auto-campaigns/programar", methods=["POST"])
def campaigns_schedule_simple():
    """Programa un envío UNA sola vez con datos del formulario."""
    from database import ProgramacionCampana, db

    # ═══════════════════════════════════════════════════════════════
    # LOG 1: Entró la petición
    # ═══════════════════════════════════════════════════════════════
    logger_programacion.info("=" * 70)
    logger_programacion.info("🟢 [SIMPLE-1] Petición recibida en /auto-campaigns/programar")

    data = request.get_json(silent=True) or {}
    logger_programacion.info(f"🟢 [SIMPLE-1] Payload crudo: {data}")

    # 1. Leer TODOS los datos del formulario
    nombre = (data.get("nombre") or "").strip()
    bigquery_query = (data.get("bigquery_query") or "").strip()
    wolkvox_campaign_id = (data.get("wolkvox_campaign_id") or "").strip()
    server_name = (data.get("server_name") or "").strip()
    fecha_programada = (data.get("fecha_programada") or "").strip()
    hora_terminar = (data.get("hora_fin") or "").strip()
    from wolkvox_programaciones import normalizar_tipo_campana
    campaign_type, error_tipo = normalizar_tipo_campana(data.get("campaign_type"))
    if error_tipo:
        return jsonify({"success": False, "message": error_tipo}), 400
    from wolkvox_filtros import normalizar_prefijo
    prefijo, error_prefijo = normalizar_prefijo(data.get("prefijo"))
    if error_prefijo:
        return jsonify({"success": False, "message": error_prefijo}), 400

    # ═══════════════════════════════════════════════════════════════
    # LOG 2: Campos leídos
    # ═══════════════════════════════════════════════════════════════
    logger_programacion.info(
        f"🟢 [SIMPLE-2] Campos leídos:\n"
        f"     nombre               = '{nombre}'\n"
        f"     wolkvox_campaign_id  = '{wolkvox_campaign_id}'\n"
        f"     server_name          = '{server_name}'\n"
        f"     fecha_programada     = '{fecha_programada}'\n"
        f"     hora_fin             = '{hora_terminar}'\n"
        f"     query (primeros 80)  = '{bigquery_query[:80]}...'"
    )

    # 2. Validar campos obligatorios
    if not nombre:

        return jsonify({"success": False, "message": "El nombre es obligatorio."}), 400
    if not bigquery_query:
        logger_programacion.warning("🔴 [SIMPLE-3] Validación: query vacía")
        return jsonify({"success": False, "message": "La consulta SQL es obligatoria."}), 400
    try:
        validar_consulta_lectura(bigquery_query)
    except ConsultaNoPermitida as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    if not wolkvox_campaign_id: 
        return jsonify({"success": False, "message": "El Campaign ID es obligatorio."}), 400
    if not server_name:
        
        return jsonify({"success": False, "message": "El servidor es obligatorio."}), 400
    if not fecha_programada:
        return jsonify({"success": False, "message": "La fecha programada es obligatoria."}), 400
    if not hora_terminar:
        return jsonify({"success": False, "message": "No hay una fecha para terminar la programación"}), 400

    # Copia de prueba: no se crean programaciones fuera de 'prueba'/campaña permitida.
    from modo_prueba import motivo_bloqueo_objetivo
    motivo_copia = motivo_bloqueo_objetivo(server_name, wolkvox_campaign_id)
    if motivo_copia:
        logger_programacion.warning(f"🧪 Programación simple no creada: {motivo_copia}")
        return jsonify({"success": False, "message": motivo_copia}), 403

    saludo, error_saludo = _saludo_para_carga(data.get("saludo_id"))
    if error_saludo:
        return jsonify({"success": False, "message": error_saludo}), 400

    esperar_servidor, esperar_campana, error_esperar = _leer_esperar_campana(
        data, server_name, wolkvox_campaign_id
    )
    if error_esperar:
        return jsonify({"success": False, "message": error_esperar}), 400

    logger_programacion.info(" Programcion simple Validaciones OK")

    try:
        # ═══════════════════════════════════════════════════════════
        # LOG 4: Parseo de fecha
        # ═══════════════════════════════════════════════════════════
        try:
            run_date = datetime.fromisoformat(fecha_programada)
        except ValueError as e:
            return jsonify({"success": False, "message": f"Formato de fecha inválido: {e}"}), 400

        # Normalizar SIEMPRE a Colombia
        if run_date.tzinfo is None:
        # Asignar zona Colombia correctamente
            run_date = COLOMBIA_TZ.localize(run_date)
        else:
            # Convertir a zona Colombia si ya tiene zona
            run_date = run_date.astimezone(COLOMBIA_TZ)
        # ═══════════════════════════════════════════════════════════
        # LOG 5: Parseo de hora_fin
        # ═══════════════════════════════════════════════════════════
        try:
            hora_fin = datetime.strptime(hora_terminar, "%H:%M").strftime("%H:%M")
        except ValueError as e:
            return jsonify({
                "success": False,
                "message": "Formato de hora de finalización inválido. Use HH:MM."
            }), 400

        ahora = datetime.now(COLOMBIA_TZ)

        # hora_fin posterior a la hora de inicio y a la hora actual: si no, la
        # programación se cerraría sola en el siguiente minuto sin cargar.
        from wolkvox_programaciones import motivo_horario_invalido_simple
        motivo_horario = motivo_horario_invalido_simple(
            run_date, run_date.strftime('%H:%M'), hora_fin, ahora
        )
        if motivo_horario:
            logger_programacion.warning(f"Programación simple no creada: {motivo_horario}")
            return jsonify({"success": False, "message": motivo_horario}), 400

        # ═══════════════════════════════════════════════════════════
        # LOG 7: Crear registro en DB
        # ═══════════════════════════════════════════════════════════
        logger_programacion.info("Programcion simple Creando ")
        nueva = ProgramacionCampana(
            nombre=nombre,
            bigquery_query=bigquery_query,
            wolkvox_campaign_id=wolkvox_campaign_id,
            server_name=server_name,
            tipo_programacion='simple',
            campaign_type=campaign_type,
            prefijo=prefijo,
            iniciar_al_cargar=_leer_iniciar_al_cargar(data),
            saludo_id=saludo["id"] if saludo else None,
            excluir_duplicados=data.get("excluir_duplicados", True) is not False,
            esperar_servidor=esperar_servidor,
            esperar_campana=esperar_campana,
            usuario=registro_logs.usuario_sesion(),
            fecha_programada=run_date,
            hora_inicio=run_date.strftime('%H:%M'),
            hora_fin=hora_fin,
            fecha_creacion=ahora,
            estado='pendiente'
        )
        db.session.add(nueva)
        db.session.commit()

        return jsonify({
            "success": True,
            "id": nueva.id,
            "tipo_programacion": "simple",
            "fecha_programada": run_date.isoformat(),
            "message": "Programación simple creada."
        })

    except Exception as exc:
        db.session.rollback()
        logger_programacion.exception("🔴 [SIMPLE-ERROR] Error programando Wolkvox simple")
        return jsonify({"success": False, "message": str(exc)}), 500
    
    
    
    
# ==================== PROGRAMAR RECURRENTE ====================

@app.route("/auto-campaigns/programar-recurrente", methods=["POST"])
def campaigns_schedule_recurrent():
    """Programa un envío recurrente diario con datos del formulario."""
    from database import ProgramacionCampana, db

    data = request.get_json(silent=True) or {}

    nombre = (data.get("nombre") or "").strip()
    bigquery_query = (data.get("bigquery_query") or "").strip()
    wolkvox_campaign_id = (data.get("wolkvox_campaign_id") or "").strip()
    server_name = (data.get("server_name") or "").strip()
    from wolkvox_programaciones import normalizar_tipo_campana
    campaign_type, error_tipo = normalizar_tipo_campana(data.get("campaign_type"))
    if error_tipo:
        return jsonify({"success": False, "message": error_tipo}), 400
    from wolkvox_filtros import normalizar_prefijo
    prefijo, error_prefijo = normalizar_prefijo(data.get("prefijo"))
    if error_prefijo:
        return jsonify({"success": False, "message": error_prefijo}), 400
    hora_inicio = (data.get("hora_inicio") or "").strip()
    fecha_fin = (data.get("fecha_fin") or "").strip() or None
    fecha_inicio = (data.get("fecha_inicio") or "").strip() or None  # 🆕

    # 2. Validar campos obligatorios
    if not nombre:
        return jsonify({"success": False, "message": "El nombre es obligatorio."}), 400
    if not bigquery_query:
        return jsonify({"success": False, "message": "La consulta SQL es obligatoria."}), 400
    try:
        validar_consulta_lectura(bigquery_query)
    except ConsultaNoPermitida as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    if not server_name:
        return jsonify({"success": False, "message": "El servidor es obligatorio."}), 400
    if not hora_inicio:
        return jsonify({"success": False, "message": "La hora de envío es obligatoria."}), 400
    if not re.match(r'^\d{2}:\d{2}$', hora_inicio):
        return jsonify({"success": False, "message": "Formato de hora inválido. Use HH:MM."}), 400
    if not wolkvox_campaign_id:
        return jsonify({"success": False, "message": "El Campaign ID es obligatorio."}), 400

    if fecha_inicio and not re.match(r'^\d{4}-\d{2}-\d{2}$', fecha_inicio):
        return jsonify({"success": False, "message": "Formato de fecha de inicio inválido. Use YYYY-MM-DD."}), 400

    # Cada N minutos (opcional): la primera vuelta del día detiene, limpia y carga;
    # las siguientes solo agregan los clientes nuevos ("Agregar sin tocar").
    from programaciones_intervalo import leer_formulario
    intervalo, error_intervalo = leer_formulario(data)
    if error_intervalo:
        return jsonify({"success": False, "message": error_intervalo}), 400

    # Copia de prueba: no se crean programaciones fuera de 'prueba'/campaña permitida.
    from modo_prueba import motivo_bloqueo_objetivo
    motivo_copia = motivo_bloqueo_objetivo(server_name, wolkvox_campaign_id)
    if motivo_copia:
        logger_programacion.warning(f"🧪 Programación recurrente no creada: {motivo_copia}")
        return jsonify({"success": False, "message": motivo_copia}), 403

    saludo, error_saludo = _saludo_para_carga(data.get("saludo_id"))
    if error_saludo:
        return jsonify({"success": False, "message": error_saludo}), 400

    esperar_servidor, esperar_campana, error_esperar = _leer_esperar_campana(
        data, server_name, wolkvox_campaign_id
    )
    if error_esperar:
        return jsonify({"success": False, "message": error_esperar}), 400

    try:
        nueva = ProgramacionCampana(
            nombre=nombre,
            bigquery_query=bigquery_query,
            wolkvox_campaign_id=wolkvox_campaign_id,
            server_name=server_name,
            tipo_programacion='recurrente',
            campaign_type=campaign_type,
            prefijo=prefijo,
            iniciar_al_cargar=_leer_iniciar_al_cargar(data),
            saludo_id=saludo["id"] if saludo else None,
            excluir_duplicados=data.get("excluir_duplicados", True) is not False,
            esperar_servidor=esperar_servidor,
            esperar_campana=esperar_campana,
            usuario=registro_logs.usuario_sesion(),
            hora_inicio=hora_inicio,
            fecha_inicio=fecha_inicio,  #
            fecha_fin=fecha_fin,
            estado='pendiente',
            **intervalo,
        )
        db.session.add(nueva)
        db.session.commit()

        from programaciones_intervalo import descripcion as descripcion_intervalo
        cuando = descripcion_intervalo(nueva)
        return jsonify({"success": True, "id": nueva.id, "intervalo": cuando,
                        "message": f"Programación recurrente creada{': ' + cuando if cuando else ''}."})
    except Exception as exc:
        db.session.rollback()
        logger_programacion.exception("Error programando Wolkvox recurrente")
        return jsonify({"success": False, "message": str(exc)}), 500

    
# ==================== SCHEDULER ====================
def execute_wolkvox_schedule():
 
    from database import ProgramacionCampana, db

    with app.app_context():
        try:
            ahora = datetime.now(COLOMBIA_TZ)
            hoy_str = ahora.strftime("%Y-%m-%d")
            hora_actual = ahora.strftime("%H:%M")

            # ═══════════════════════════════════════════════════════════
            # Traer TODAS las programaciones no completadas
            # ═══════════════════════════════════════════════════════════
            pendientes = ProgramacionCampana.query.filter(
                ProgramacionCampana.estado.in_(['pendiente', 'enviado'])
            ).all()

            simples = [p for p in pendientes if p.tipo_programacion == 'simple']
            recurrentes = [p for p in pendientes if p.tipo_programacion == 'recurrente']

            # ═══════════════════════════════════════════════════════════
            # LOG DE RESUMEN (siempre, incluso si no hay nada)
            # ═══════════════════════════════════════════════════════════
            logger.info(
                f"[SCANNER] {hora_actual} | "
                f"Simples: {len(simples)} | Recurrentes: {len(recurrentes)}"
            )

            # ═══════════════════════════════════════════════════════════
            # Detalle de SIMPLES
            # ═══════════════════════════════════════════════════════════
            for prog in simples:
                try:
                    fecha_prog_str = (
                        prog.fecha_programada.strftime("%Y-%m-%d")
                        if prog.fecha_programada else hoy_str
                    )

                    # Estado: en espera por fecha futura
                    if fecha_prog_str > hoy_str:
                        logger.info(
                            f"   ⏳ Simple #{prog.id} '{prog.nombre}': "
                            f"programada para {fecha_prog_str} (faltan días)"
                        )
                        continue

                    # Estado: fuera de ventana (ya pasó hora_fin)
                    if prog.hora_fin and hora_actual >= prog.hora_fin:
                        logger.info(
                            f"   🧹 Simple #{prog.id} '{prog.nombre}': "
                            f"fuera de ventana ({hora_actual} >= {prog.hora_fin}), "
                            f"se limpiará"
                        )
                        continue

                    # Estado: ya se ejecutó hoy y está en ventana
                    if prog.fecha_ejecucion:
                        fe_ejec = prog.fecha_ejecucion.strftime("%Y-%m-%d")
                        if fe_ejec == hoy_str:
                            logger.info(
                                f"   ✔️ Simple #{prog.id} '{prog.nombre}': "
                                f"ya ejecutada hoy a las "
                                f"{prog.fecha_ejecucion.strftime('%H:%M')}"
                            )
                            continue

                    # Estado: aún no es la hora
                    if prog.hora_inicio and hora_actual < prog.hora_inicio:
                        h_ini, m_ini = map(int, prog.hora_inicio.split(":"))
                        h_act, m_act = map(int, hora_actual.split(":"))
                        delta_min = (h_ini * 60 + m_ini) - (h_act * 60 + m_act)
                        logger.info(
                            f"   ⏰ Simple #{prog.id} '{prog.nombre}': "
                            f"hora_inicio={prog.hora_inicio} "
                            f"(en {delta_min} min)"
                        )
                        continue

                    # Estado: LISTA para ejecutar
                    logger.info(
                        f"   ✅ Simple #{prog.id} '{prog.nombre}': "
                        f"LISTA para ejecutar (hora_inicio={prog.hora_inicio}, "
                        f"hora_fin={prog.hora_fin or '—'})"
                    )

                except Exception as e:
                    logger.warning(
                        f"   ⚠️ Error calculando estado de Simple #{prog.id}: {e}"
                    )

            # ═══════════════════════════════════════════════════════════
            # Detalle de RECURRENTES
            # ═══════════════════════════════════════════════════════════
            for prog in recurrentes:
                try:
                    from programaciones_intervalo import tiene_intervalo as _tiene_intervalo, descripcion as _desc_intervalo
                    if _tiene_intervalo(prog):
                        logger.info(f"   🔁 Recurrente #{prog.id} '{prog.nombre}': {_desc_intervalo(prog)}"
                                    f"{' | ' + prog.resumen_vuelta if prog.resumen_vuelta else ''}")
                        continue

                    # Estado: fecha de inicio futura
                    if prog.fecha_inicio and hoy_str < prog.fecha_inicio:
                        logger.info(
                            f"   ⏳ Recurrente #{prog.id} '{prog.nombre}': "
                            f"inicia el {prog.fecha_inicio} (faltan días)"
                        )
                        continue

                    # Estado: fuera de rango por fecha_fin
                    if prog.fecha_fin and hoy_str > prog.fecha_fin:
                        logger.info(
                            f"   ⏹️ Recurrente #{prog.id} '{prog.nombre}': "
                            f"venció el {prog.fecha_fin}, se completará"
                        )
                        continue

                    # Estado: ya se ejecutó hoy
                    if prog.fecha_ejecucion:
                        fe_ejec = prog.fecha_ejecucion.strftime("%Y-%m-%d")
                        if fe_ejec == hoy_str:
                            logger.info(
                                f"   ✔️ Recurrente #{prog.id} '{prog.nombre}': "
                                f"ya ejecutada hoy a las "
                                f"{prog.fecha_ejecucion.strftime('%H:%M')}"
                            )
                            continue

                    # Hora efectiva de hoy según el horario de contacto
                    # (p. ej. 07:00 → 08:00 el sábado; None = hoy no se carga).
                    from horario_contacto import hora_de_carga_efectiva, motivo_fuera_de_horario
                    hora_efectiva = hora_de_carga_efectiva(ahora.date(), prog.hora_inicio)
                    if hora_efectiva is None:
                        logger.info(
                            f"   🌙 Recurrente #{prog.id} '{prog.nombre}': hoy no se carga "
                            f"(domingo, festivo o fuera del horario de contacto)"
                        )
                        continue

                    # Estado: aún no es la hora
                    if hora_actual < hora_efectiva:
                        h_ini, m_ini = map(int, hora_efectiva.split(":"))
                        h_act, m_act = map(int, hora_actual.split(":"))
                        delta_min = (h_ini * 60 + m_ini) - (h_act * 60 + m_act)
                        logger.info(
                            f"   ⏰ Recurrente #{prog.id} '{prog.nombre}': "
                            f"hora={hora_efectiva} (en {delta_min} min)"
                        )
                        continue

                    # Estado: ya cerró la ventana de hoy
                    motivo_horario = motivo_fuera_de_horario(ahora)
                    if motivo_horario:
                        logger.info(f"   🌙 Recurrente #{prog.id} '{prog.nombre}': {motivo_horario}")
                        continue

                    # Estado: LISTA para ejecutar
                    logger.info(
                        f"   ✅ Recurrente #{prog.id} '{prog.nombre}': "
                        f"LISTA para ejecutar (hora={hora_efectiva})"
                    )

                except Exception as e:
                    logger.warning(
                        f"   ⚠️ Error calculando estado de Recurrente #{prog.id}: {e}"
                    )

            # ═══════════════════════════════════════════════════════════
            # EJECUCIÓN
            # ═══════════════════════════════════════════════════════════
            if not pendientes:
                return

            from modo_prueba import es_copia_prueba, motivo_bloqueo_objetivo

            for prog in pendientes:
                # Con su carga todavía en curso (en otro hilo) no se toca.
                with _programaciones_cargando_lock:
                    if prog.id in _programaciones_cargando:
                        continue
                # Copia de prueba: una programación fuera de 'prueba'/campaña permitida
                # no se toca (ni carga, ni limpieza en hora_fin, ni intento) y se marca
                # UNA vez como 'bloqueado_copia': el buscador solo toma pendiente/enviado,
                # así que no vuelve a revisarla ni correría si luego se arranca sin la
                # variable, hasta que alguien la reactive a mano.
                motivo_copia = motivo_bloqueo_objetivo(
                    prog.server_name,
                    prog.wolkvox_campaign_id,
                    url=_get_base_url_wolkvox(prog.server_name) if es_copia_prueba() else None,
                )
                if motivo_copia:
                    logger.warning(f"🧪 Programación {prog.id} marcada como bloqueado_copia: {motivo_copia}")
                    try:
                        prog.estado = 'bloqueado_copia'
                        prog.ultimo_error = motivo_copia
                        prog.fecha_actualizacion = ahora.replace(tzinfo=None)
                        db.session.commit()
                    except Exception:
                        db.session.rollback()
                        logger.exception(f"No se pudo marcar la programación {prog.id} como bloqueado_copia")
                    continue
                try:
                    # ================== RECURRENTE ==================
                    if prog.tipo_programacion == 'recurrente':
                        if prog.fecha_inicio and hoy_str < prog.fecha_inicio:
                            continue

                        # Cada N minutos: una carga por vuelta (programaciones_intervalo.py),
                        # sin los reintentos del día; si falla, sigue la próxima vuelta.
                        from programaciones_intervalo import tiene_intervalo, vuelta_pendiente, empezar_vuelta
                        if tiene_intervalo(prog):
                            if prog.fecha_fin and hoy_str > prog.fecha_fin:
                                prog.estado = 'completado'
                                db.session.commit()
                                continue
                            vuelta = vuelta_pendiente(prog, ahora)
                            if not vuelta:
                                continue
                            empezar_vuelta(prog, vuelta, ahora)
                            db.session.commit()
                            logger.info(f"Procesando programación {prog.id}: {prog.nombre} (vuelta {vuelta})")
                            _lanzar_carga_programacion(prog.id, ahora, vuelta=vuelta)
                            continue

                        if hora_actual < prog.hora_inicio:
                            continue

                        if prog.fecha_ejecucion:
                            fe_ejec = prog.fecha_ejecucion.strftime("%Y-%m-%d")
                            if fe_ejec == hoy_str:
                                continue

                        if prog.fecha_fin and hoy_str > prog.fecha_fin:
                            prog.estado = 'completado'
                            db.session.commit()
                            continue

                        logger.info(
                            f"Procesando programación {prog.id}: {prog.nombre} "
                            f"(tipo: {prog.tipo_programacion})"
                        )

                    # ==================== SIMPLE ====================
                    elif prog.tipo_programacion == 'simple':
                        logger.info(f"Procesando campaña simple {prog.id}: {prog.nombre}")

                        fecha_prog_str = (
                            prog.fecha_programada.strftime("%Y-%m-%d")
                            if prog.fecha_programada else hoy_str
                        )

                        if fecha_prog_str > hoy_str:
                            continue

                        # COND 1: hora_fin alcanzada -> cerrar. Solo se limpia la
                        # campaña si esta programación llegó a cargar (éxito o
                        # carga parcial); si nunca cargó, no se toca Wolkvox.
                        if prog.hora_fin and hora_actual >= prog.hora_fin:
                            if llego_a_cargar(prog):
                                # Detener (libera uno de los cupos de campañas en play)
                                # y después limpiar con la limpieza común.
                                _detener_y_limpiar_campana(
                                    prog.server_name,
                                    prog.wolkvox_campaign_id,
                                    f"Cierre en hora_fin de la programación {prog.id}",
                                )
                            else:
                                logger.info(
                                    f"Programación {prog.id} llegó a hora_fin sin haber cargado: "
                                    f"se cierra sin tocar la campaña {prog.wolkvox_campaign_id}"
                                )

                            # Sin ejecución exitosa en su ventana → 'fallido'.
                            prog.estado = estado_al_cerrar_simple(prog)
                            if prog.estado == 'fallido' and not prog.ultimo_error:
                                prog.ultimo_error = (
                                    "Llegó a hora_fin sin una ejecución exitosa."
                                    if llego_a_cargar(prog) else
                                    "Llegó a hora_fin sin haber cargado; la campaña no se tocó."
                                )
                            db.session.commit()

                            try:
                                scheduler.remove_job(f"wolkvox_simple_{prog.id}")
                            except Exception:
                                pass
                            continue

                        if prog.fecha_ejecucion:
                            logger.info(
                                f"Campaña simple {prog.id} ya ejecutada a las "
                                f"{prog.fecha_ejecucion}"
                            )
                            continue

                        if hora_actual < prog.hora_inicio:
                            continue

                        logger.info(
                            f"Campaña simple {prog.id} lista para ejecutar: "
                            f"hora_inicio={prog.hora_inicio}, "
                            f"hora_fin={prog.hora_fin}, hora_actual={hora_actual}"
                        )

                    # 2.4 Horario de contacto (horario_contacto.py): fuera de la
                    # ventana (domingo, festivo, antes de abrir o después de cerrar)
                    # no se intenta ni se cuenta el intento; se espera.
                    from horario_contacto import motivo_fuera_de_horario
                    motivo_horario = motivo_fuera_de_horario(ahora)
                    if motivo_horario:
                        continue

                    # 2.5 Límite de intentos: máximo 2 por día y 10 min entre ellos.
                    # El intento se guarda ANTES de cargar, para que cuente aunque
                    # el proceso se caiga a mitad de la carga.
                    motivo = motivo_para_no_intentar(prog, ahora)
                    if motivo:
                        logger.info(f"⏸️ Programación {prog.id} '{prog.nombre}': {motivo}")
                        continue
                    registrar_intento(prog, ahora)
                    db.session.commit()

                    # 3. La carga corre en su propio hilo: así las programaciones de la
                    # misma hora cargan a la vez (antes iban en fila y la última
                    # quedaba lista 15 min tarde).
                    _lanzar_carga_programacion(prog.id, ahora)

                except Exception as e:
                    logger.exception(f"Error con programación {prog.id}")
                    try:
                        db.session.rollback()
                        registrar_fallo(prog, ahora, f"{type(e).__name__}: {e}")
                        db.session.commit()
                    except Exception:
                        logger.exception(f"No se pudo registrar el fallo de la programación {prog.id}")

        except Exception as exc:
            logger.exception("Error en scheduler Wolkvox")


# Programaciones con una carga en curso (ids). El escáner no las vuelve a tomar
# hasta que su hilo termine, aunque la carga dure más de 10 minutos.
_programaciones_cargando = set()
_programaciones_cargando_lock = _threading.Lock()


def _lanzar_carga_programacion(prog_id, ahora, vuelta=None):
    """Arranca la carga de la programación en un hilo aparte (una por id)."""
    with _programaciones_cargando_lock:
        if prog_id in _programaciones_cargando:
            return
        _programaciones_cargando.add(prog_id)
    _threading.Thread(
        target=_cargar_programacion_hilo,
        args=(prog_id, ahora, vuelta),
        name=f"carga_programacion_{prog_id}",
        daemon=True,
    ).start()


def _cargar_vuelta_robot(prog, ahora, vuelta, token, saludo):
    """
    Vuelta de una recurrente Robot cada N minutos. Si hoy todavía no cargó con
    éxito, carga como siempre (detener → limpiar → cargar); si ya cargó, solo
    agrega a la campaña los clientes nuevos ("Agregar sin tocar"): nunca vuelve
    a cargar a quien ya se cargó hoy en esta programación.
    """
    from programaciones_intervalo import terminar_vuelta
    from wolkvox_programaciones import registrar_exito, mensaje_de_resultado_fallido

    dia = ahora.date()
    ya_cargo_hoy = bool(prog.fecha_ejecucion and prog.fecha_ejecucion.date() == dia)
    cuenta = {"nuevos": 0, "repetidos": 0}
    claves = set()

    def solo_nuevos(filas):
        nuevas, claves_nuevas, repetidas = _vuelta_filtrar(
            "robot", prog, filas, lambda f: f.get("Contacto__c") or f.get("Contaco__c") or f.get("tel1"), dia)
        cuenta.update(nuevos=len(nuevas), repetidos=repetidas)
        if not nuevas:
            raise SinClientesNuevos(f"Vuelta {vuelta}: sin clientes nuevos ({repetidas} ya se cargaron hoy).")
        claves.update(_vuelta_guardar_enviados("robot", prog, dia, claves_nuevas))
        return nuevas

    class CampaignWrapper:
        pass

    campaign = CampaignWrapper()
    campaign.id = prog.id
    campaign.name = prog.nombre
    campaign.bigquery_query = prog.bigquery_query
    campaign.wolkvox_campaign_id = prog.wolkvox_campaign_id
    campaign.server_name = prog.server_name
    campaign.campaign_type = getattr(prog, 'campaign_type', None) or 'predictive'
    campaign.usuario = getattr(prog, 'usuario', None)
    campaign.programacion_id = prog.id

    logger.info(f"📤 Programación {prog.id} vuelta {vuelta}: "
                f"{'agrega clientes nuevos' if ya_cargo_hoy else 'primera carga del día (detener → limpiar → cargar)'}")
    try:
        resultado = Cargue_Wolkvox(
            campaign, token,
            excluir_duplicados=getattr(prog, 'excluir_duplicados', True) is not False,
            detener_antes_de_limpiar=not ya_cargo_hoy,
            prefijo=getattr(prog, 'prefijo', None) or None,
            iniciar=getattr(prog, 'iniciar_al_cargar', True) is not False,
            agregar=ya_cargo_hoy,
            saludo=saludo,
            filtrar_filas=solo_nuevos,
        )
    except SinClientesNuevos:
        terminar_vuelta(prog, vuelta, 0, 0, cuenta["repetidos"])
        db.session.commit()
        return
    except ValueError as exc:
        # Consulta vacía en esta vuelta, o lista negra, tutelas o duplicados del día
        # quitaron a todos los nuevos (siguen bloqueados todo el día): vuelta sin envío.
        if str(exc).startswith(("Todos los registros fueron", "La consulta no retornó registros")):
            terminar_vuelta(prog, vuelta, 0, cuenta["nuevos"], cuenta["repetidos"])
            db.session.commit()
            logger.info(f"Programación {prog.id} vuelta {vuelta}: {exc}")
            return
        db.session.rollback()
        _vuelta_quitar_enviados("robot", prog.id, dia, claves)
        raise
    except Exception:
        db.session.rollback()
        _vuelta_quitar_enviados("robot", prog.id, dia, claves)
        raise

    if resultado.get("success"):
        registrar_exito(prog, ahora, resultado)
        terminar_vuelta(prog, vuelta, resultado.get("records_sent", 0), cuenta["nuevos"], cuenta["repetidos"])
        prog.total_destinatarios = prog.enviados_hoy or 0
    else:
        if not resultado.get("records_sent"):
            _vuelta_quitar_enviados("robot", prog.id, dia, claves)
        prog.ultimo_error = f"Vuelta {vuelta}: {mensaje_de_resultado_fallido(resultado)}"
        terminar_vuelta(prog, vuelta, error=prog.ultimo_error)
        logger.warning(f"⚠️ Programación {prog.id} vuelta {vuelta} falló: {prog.ultimo_error}")
    db.session.commit()


def _cargar_programacion_hilo(prog_id, ahora, vuelta=None):
    """Carga a Wolkvox una programación (el intento ya quedó registrado)."""
    from database import ProgramacionCampana, db
    from wolkvox_programaciones import registrar_exito, registrar_fallo, mensaje_de_resultado_fallido

    try:
        with app.app_context():
            prog = ProgramacionCampana.query.get(prog_id)
            if not prog:
                return
            otro = _otro_pc_la_corre("robot", prog.id, prog.nombre, prog.bigquery_query)
            if otro:   # un solo PC: la corre otro; esta vuelta (o el día) no se carga aquí
                from wolkvox_programaciones import MAX_INTENTOS_POR_DIA
                prog.ultimo_error = _motivo_otro_pc(otro)
                if vuelta:
                    prog.resumen_vuelta = f"{vuelta}: la corre el PC {otro}"
                else:
                    prog.intentos_hoy = MAX_INTENTOS_POR_DIA
                db.session.commit()
                registro_logs.registrar_envio("WOLKVOX", "NO CORRIÓ", usuario=prog.usuario, campana=prog.nombre or "",
                                              programacion=prog.id, error=prog.ultimo_error)
                log_activity(f"⚠️ Robot #{prog.id} '{prog.nombre}': lo corre el PC «{otro}», aquí no se carga.", "WARNING")
                return
            if vuelta:
                try:
                    token = _get_token_desde_server(prog.server_name)
                    if not token:
                        raise RuntimeError(f"Sin token Wolkvox para el servidor '{prog.server_name}'.")
                    saludo, error_saludo = _saludo_para_carga(getattr(prog, 'saludo_id', None))
                    if error_saludo:
                        raise RuntimeError(error_saludo)
                    _cargar_vuelta_robot(prog, ahora, vuelta, token, saludo)
                except Exception as e:
                    logger.exception(f"Error con programación {prog.id} (vuelta {vuelta})")
                    try:
                        from programaciones_intervalo import terminar_vuelta
                        db.session.rollback()
                        prog.ultimo_error = f"Vuelta {vuelta}: {type(e).__name__}: {e}"[:1000]
                        terminar_vuelta(prog, vuelta, error=prog.ultimo_error)
                        db.session.commit()
                        log_activity(f"⚠️ Robot recurrente #{prog.id} '{prog.nombre}' vuelta {vuelta} falló: "
                                     f"{e} (sigue en la próxima vuelta)", "WARNING")
                    except Exception:
                        logger.exception(f"No se pudo registrar el fallo de la vuelta {vuelta} de la programación {prog.id}")
                finally:
                    db.session.remove()
                return
            try:
                # 3.1 Token
                token = _get_token_desde_server(prog.server_name)
                if not token:
                    logger.warning(f"Sin token para ejecutar campaña simple {prog.id}")
                    registrar_fallo(
                        prog, ahora,
                        f"Sin token Wolkvox para el servidor '{prog.server_name}'.",
                    )
                    db.session.commit()
                    return

                # 3.2 Saludo guardado en la programación: si lo desactivaron o
                # ya no es válido, no se carga (se registra como fallo).
                saludo, error_saludo = _saludo_para_carga(getattr(prog, 'saludo_id', None))
                if error_saludo:
                    logger.warning(f"Programación {prog.id}: {error_saludo}")
                    registrar_fallo(prog, ahora, error_saludo)
                    db.session.commit()
                    return

                # 4. Crear objeto temporal
                class CampaignWrapper:
                    pass

                campaign = CampaignWrapper()
                campaign.id = prog.id
                campaign.name = prog.nombre
                campaign.bigquery_query = prog.bigquery_query
                campaign.wolkvox_campaign_id = prog.wolkvox_campaign_id
                campaign.server_name = prog.server_name
                # Tipo guardado en la programación (antes siempre 'predictive').
                campaign.campaign_type = getattr(prog, 'campaign_type', None) or 'predictive'
                # Para logs/ (registro_logs): quién la programó y qué programación es.
                campaign.usuario = getattr(prog, 'usuario', None)
                campaign.programacion_id = prog.id

                # 5. Ejecutar carga
                logger.info(f"📤 Ejecutando campaña simple {prog.id}: {prog.nombre}")
                # Recurrente: detener + limpiar antes de cargar (la carga la vuelve a
                # poner en play; Wolkvox pausa todo a las 00:01). Simples: solo limpiar.
                resultado = Cargue_Wolkvox(
                    campaign, token,
                    # False: incluye teléfonos ya cargados hoy (interruptor de Programar).
                    excluir_duplicados=getattr(prog, 'excluir_duplicados', True) is not False,
                    detener_antes_de_limpiar=(prog.tipo_programacion == 'recurrente'),
                    # Sin prefijo (programaciones anteriores): el que traiga la consulta.
                    prefijo=getattr(prog, 'prefijo', None) or None,
                    # False: queda detenida; el play se da en Programaciones.
                    iniciar=getattr(prog, 'iniciar_al_cargar', True) is not False,
                    saludo=saludo,
                )

                # 6. Actualizar registro. Solo una carga exitosa marca la
                # ejecución; un fallo deja la programación reintentable.
                if resultado.get("success"):
                    registrar_exito(prog, ahora, resultado)
                    logger.info(
                        f"📊 Programación {prog.id} ejecutada: "
                        f"{prog.total_destinatarios} destinatarios"
                    )
                else:
                    prog.total_destinatarios = resultado.get("records_sent", 0)
                    registrar_fallo(prog, ahora, mensaje_de_resultado_fallido(resultado))
                    logger.warning(
                        f"⚠️ Programación {prog.id} falló (intento "
                        f"{prog.intentos_hoy} de hoy): {prog.ultimo_error}"
                    )

                db.session.commit()

            except Exception as e:
                logger.exception(f"Error con programación {prog.id}")
                try:
                    db.session.rollback()
                    registrar_fallo(prog, ahora, f"{type(e).__name__}: {e}")
                    db.session.commit()
                except Exception:
                    logger.exception(f"No se pudo registrar el fallo de la programación {prog.id}")
            finally:
                db.session.remove()
    except Exception:
        logger.exception(f"Error en el hilo de carga de la programación {prog_id}")
    finally:
        with _programaciones_cargando_lock:
            _programaciones_cargando.discard(prog_id)


scheduler.add_job(
    execute_wolkvox_schedule,
    trigger=IntervalTrigger(seconds=60),
    id="wolkvox_schedule_scanner",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=120,
)


def iniciar_al_terminar_scanner():
    """
    "Al terminar": a las programaciones que cargaron detenidas hoy y esperan
    otra campaña, les da play cuando esa campaña termina (en el tablero de
    Wolkvox, llamados = total). Antes del play detiene (sin limpiar) la
    campaña terminada, que sigue en 'started' ocupando cupo. Un play por día;
    si Wolkvox lo rechaza se reintenta en la siguiente revisión.
    Una consulta de solo lectura al tablero por servidor.
    """
    from database import ProgramacionCampana, db
    from backend import _fetch_servidor
    from horario_contacto import motivo_fuera_de_horario
    from wolkvox_programaciones import buscar_en_tablero, campana_termino, motivo_para_no_esperar

    with app.app_context():
        try:
            ahora = datetime.now(COLOMBIA_TZ)
            progs = [
                p for p in ProgramacionCampana.query.filter(
                    ProgramacionCampana.esperar_campana.isnot(None),
                    ProgramacionCampana.estado.in_(['pendiente', 'enviado']),
                ).all()
                if not motivo_para_no_esperar(p, ahora)
            ]
            if not progs or motivo_fuera_de_horario(ahora):
                return

            tableros = {}
            for prog in progs:
                servidor = prog.esperar_servidor or prog.server_name
                if servidor not in tableros:
                    tableros[servidor] = _fetch_servidor(servidor, app)[1]
                termino, detalle = campana_termino(
                    buscar_en_tablero(tableros[servidor], prog.esperar_campana)
                )
                if not termino:
                    continue

                logger.info(
                    f"🏁 Programación {prog.id} '{prog.nombre}': la campaña "
                    f"{prog.esperar_campana} de {servidor} terminó ({detalle}); "
                    f"iniciando {prog.wolkvox_campaign_id} en {prog.server_name}"
                )
                # La terminada sigue en 'started' y ocupa cupo (operacion-interna:
                # máximo 3 en play): se detiene, sin limpiar, antes del play.
                # Si no se puede detener, igual se intenta el play.
                fila = buscar_en_tablero(tableros[servidor], prog.esperar_campana)
                if str((fila or {}).get("status", "")).strip().lower() == "started":
                    parada, _status = _ejecutar_accion_wolkvox(
                        prog.esperar_campana, servidor, "stop", "PUT"
                    )
                    if parada.get("success"):
                        fila["status"] = "stopped"
                        logger.info(
                            f"⏹️ Programación {prog.id}: campaña terminada "
                            f"{prog.esperar_campana} detenida (sin limpiar) para liberar cupo"
                        )
                    else:
                        logger.warning(
                            f"⏹️ Programación {prog.id}: no se pudo detener la campaña "
                            f"terminada {prog.esperar_campana} ({parada.get('message')})"
                        )
                result, _status = _ejecutar_accion_wolkvox(
                    prog.wolkvox_campaign_id, prog.server_name, "start", "PUT"
                )
                if result.get("success"):
                    prog.fecha_inicio_al_terminar = ahora.replace(tzinfo=None)
                    db.session.commit()
                    logger.info(f"▶️ Programación {prog.id}: campaña {prog.wolkvox_campaign_id} en play")
                else:
                    logger.warning(
                        f"▶️ Programación {prog.id}: no se pudo iniciar la campaña "
                        f"{prog.wolkvox_campaign_id} ({result.get('message')}); se reintenta"
                    )
        except Exception:
            db.session.rollback()
            logger.exception("Error en el escáner 'al terminar'")
        finally:
            db.session.remove()


scheduler.add_job(
    iniciar_al_terminar_scanner,
    trigger=IntervalTrigger(seconds=120),
    id="wolkvox_iniciar_al_terminar",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=120,
)

import re




import requests
from flask import request, jsonify
from datetime import datetime

# ============================================
# FUNCIONES AUXILIARES
# ============================================

import requests
from flask import request, jsonify

# ============================================
# FUNCIONES AUXILIARES (compartidas)


def _get_base_url_wolkvox(server_name: str) -> str:
    """Obtiene la URL base de Wolkvox para un servidor."""
    from backend import get_server
    
    try:
        srv = get_server(server_name)
    except Exception:
        srv = None
    
    if srv:
        prefix = (srv.get("url") or "").strip().rstrip("/")
        if prefix.lower().startswith("http"):
            return prefix
        return f"https://wv{prefix}.wolkvox.com"
    else:
        if server_name.lower().startswith("http"):
            return server_name.rstrip("/")
        return f"https://wv{server_name}.wolkvox.com"

def _url_servidor_configurado(server_name: str) -> str:
    """
    URL base del servidor según config.json (cada servidor tiene su URL y su
    token). A diferencia de _get_base_url_wolkvox, no inventa una URL: si el
    servidor no existe o no tiene URL, lanza ValueError.
    """
    from backend import get_server
    from modo_prueba import url_base_de_config

    try:
        srv = get_server(server_name) if server_name else None
    except Exception:
        srv = None
    url = url_base_de_config((srv or {}).get("url"))
    if not url:
        raise ValueError(f"El servidor '{server_name}' no está configurado en config.json (sin URL).")
    return url


def _ejecutar_accion_wolkvox(campaign_id, server_name, accion, metodo_http):
    """
    Función genérica para ejecutar acciones en Wolkvox.
    
    Args:
        campaign_id: ID de la campaña en Wolkvox
        server_name: Nombre del servidor
        accion: 'start', 'stop', 'clear_campaign'
        metodo_http: 'POST', 'PUT', 'DELETE'
    """
    # Validar server_name
    if not server_name:
        return {"success": False, "message": "Se requiere server_name"}, 400

    # Copia de prueba: solo el servidor 'prueba' y la campaña permitida
    # (antes de buscar el token).
    from modo_prueba import motivo_bloqueo_objetivo, motivo_bloqueo_destino
    motivo = motivo_bloqueo_objetivo(server_name, campaign_id)
    if motivo:
        logger.warning(f"🧪 {motivo} (acción={accion}, campaña={campaign_id})")
        return {"success": False, "message": motivo}, 403

    # Registro de cada acción: código HTTP y texto de la respuesta, sin token
    # (***), sin números largos ([num]), sin URL completa ni cabeceras. Las
    # excepciones se registran solo por su tipo (su mensaje puede traer la URL).
    from wolkvox_filtros import resumen_respuesta_segura
    etiqueta = f"🎛️ acción={accion} campaña={campaign_id} servidor={server_name}"

    # Obtener token
    token = _obtener_token_servidor(server_name)
    if not token:
        logger.warning(f"{etiqueta} → no enviada: sin token para el servidor")
        return {"success": False, "message": f"Token no encontrado para {server_name}"}, 400

    # Construir URL
    base_url = _get_base_url_wolkvox(server_name)
    url = f"{base_url}/api/v2/campaign.php?api={accion}&campaign_id={campaign_id}"

    # Copia de prueba: el host debe ser el de 'prueba' (wv0016).
    motivo = motivo_bloqueo_destino(base_url)
    if motivo:
        logger.warning(f"🧪 {motivo} (acción={accion}, campaña={campaign_id})")
        return {"success": False, "message": motivo}, 403

    # Ejecutar petición
    try:
        response = requests.request(
            method=metodo_http,
            url=url,
            headers={"wolkvox-token": token},
            timeout=60
        )

        linea = (
            f"{etiqueta} método={metodo_http} → HTTP {response.status_code} | respuesta: "
            f"{resumen_respuesta_segura(response.text, token)}"
        )

        if response.ok:
            logger.info(linea)
            return {"success": True, "message": f"Campaña {campaign_id} {accion.replace('_', 'da ')}"}, 200
        else:
            logger.warning(linea)
            return {"success": False, "message": f"Error HTTP {response.status_code}"}, response.status_code
    except requests.Timeout:
        logger.warning(f"{etiqueta} método={metodo_http} → Timeout")
        return {"success": False, "message": f"Timeout en {server_name}"}, 504
    except Exception as e:
        logger.error(f"{etiqueta} método={metodo_http} → error ({type(e).__name__})")
        return {"success": False, "message": str(e)}, 500


def _estado_campana_wolkvox(server_name, campaign_id):
    """
    Estado real de una campaña en Wolkvox (api=campaigns de information.php,
    solo lectura), como texto para el log: "status=Stopped records=15641".
    Nunca lanza: si no se puede consultar, devuelve el motivo.
    """
    from modo_prueba import motivo_bloqueo_servidor
    if motivo_bloqueo_servidor(server_name):
        return "sin consultar (copia de prueba)"
    token = _obtener_token_servidor(server_name)
    if not token:
        return "sin consultar (sin token)"
    try:
        resp = requests.get(
            f"{_get_base_url_wolkvox(server_name)}/api/v2/information.php?api=campaigns",
            headers={"wolkvox-token": token},
            timeout=30,
        )
        if not resp.ok:
            return f"sin consultar (HTTP {resp.status_code})"
        for camp in resp.json().get("data", []):
            if str(camp.get("campaign_id", "")).strip() == str(campaign_id).strip():
                return f"status={camp.get('status')} records={camp.get('records')}"
        return "campaña no encontrada"
    except Exception as exc:
        return f"sin consultar ({type(exc).__name__})"


def _detener_y_limpiar_campana(server_name, campaign_id, contexto, token=None):
    """
    Detiene la campaña en Wolkvox (misma acción que el botón rojo "Detener":
    api=stop) y DESPUÉS la limpia (limpiar_campana_wolkvox_por_id: clear_campaign
    con tipo detectado, registro '🧹' y regla del 404 "ya vacía").

    Orden detener → limpiar: es el que usa el flujo de campañas (Parar →
    Borrar clientes) y la limpieza diaria solo limpia campañas detenidas.
    Si la detención falla, igual se intenta limpiar. En operacion-interna solo
    puede haber 3 campañas en play: detenerla libera el cupo.

    token: token para la limpieza (por defecto, el del servidor).
    Devuelve {"detenida": bool, "limpia": bool}.
    """
    from backend import limpiar_campana_wolkvox_por_id

    resultado = {"detenida": False, "limpia": False}
    try:
        cuerpo, _estado = _ejecutar_accion_wolkvox(str(campaign_id), server_name, "stop", "PUT")
        resultado["detenida"] = bool(cuerpo.get("success"))
        if not resultado["detenida"]:
            logger.warning(
                f"⏹️ {contexto}: no se pudo detener la campaña {campaign_id} en "
                f"{server_name}: {cuerpo.get('message')}"
            )
    except Exception as exc:
        logger.error(f"⏹️ {contexto}: error al detener la campaña {campaign_id} ({type(exc).__name__})")

    try:
        resultado["limpia"] = bool(limpiar_campana_wolkvox_por_id(
            server_name=server_name,
            campaign_id=campaign_id,
            token=token or _get_token_desde_server(server_name) or None,
        ))
        if not resultado["limpia"]:
            logger.warning(f"🧹 {contexto}: no se pudo limpiar la campaña {campaign_id} en {server_name}")
    except Exception as exc:
        logger.error(f"🧹 {contexto}: error al limpiar la campaña {campaign_id} ({type(exc).__name__})")

    logger.info(
        f"⏹️🧹 {contexto}: campaña {campaign_id} en {server_name} → "
        f"detenida={resultado['detenida']}, limpia={resultado['limpia']}"
    )
    return resultado


# ============================================
# ENDPOINTS (solo lo esencial)
# ============================================

@app.route("/api/campaigns/<string:campaign_id>/start", methods=["POST"])
def api_campaigns_start(campaign_id):
    data = request.get_json() or {}
    server_name = data.get("server_name", "").strip()
    # Wolkvox solo acepta PUT en api=start (con POST responde 405).
    result, status = _ejecutar_accion_wolkvox(campaign_id, server_name, "start", "PUT")
    return jsonify(result), status


@app.route("/api/campaigns/<string:campaign_id>/stop", methods=["POST"])
def api_campaigns_stop(campaign_id):
    data = request.get_json() or {}
    server_name = data.get("server_name", "").strip()
    result, status = _ejecutar_accion_wolkvox(campaign_id, server_name, "stop", "PUT")
    return jsonify(result), status


@app.route("/api/campaigns/<string:campaign_id>/clear", methods=["DELETE"])
def api_campaigns_clear(campaign_id):
    """
    Limpia con la misma función que Cargue_Wolkvox (limpiar_campana_wolkvox_por_id):
    tipo de campaña detectado y registro '🧹 clear_campaign'.
    """
    from backend import limpiar_campana_wolkvox_por_id
    from modo_prueba import motivo_bloqueo_objetivo

    data = request.get_json() or {}
    server_name = data.get("server_name", "").strip()
    if not server_name:
        return jsonify({"success": False, "message": "Se requiere server_name"}), 400

    # Copia de prueba: solo el servidor 'prueba' y la campaña permitida
    # (antes de buscar el token).
    motivo = motivo_bloqueo_objetivo(server_name, campaign_id)
    if motivo:
        logger.warning(f"🧪 {motivo} (acción=limpiar, campaña={campaign_id})")
        return jsonify({"success": False, "message": motivo}), 403

    token = _obtener_token_servidor(server_name)
    if not token:
        logger.warning(f"🧹 clear_campaign campaña={campaign_id} servidor={server_name} → no enviada: sin token")
        return jsonify({"success": False, "message": f"Token no encontrado para {server_name}"}), 400

    if limpiar_campana_wolkvox_por_id(server_name=server_name, campaign_id=campaign_id, token=token):
        return jsonify({"success": True, "message": f"Campaña {campaign_id} limpiada"}), 200
    return jsonify({
        "success": False,
        "message": (
            f"No se pudo limpiar la campaña {campaign_id} en {server_name}. "
            f"Revisa la línea '🧹 clear_campaign' en el registro."
        ),
    }), 502



# ================== LISTAR PROGRAMACIONES (API) ==================
@app.route("/api/programaciones", methods=["GET"])
def list_programacion():
    from database import ProgramacionCampana, db

    query = ProgramacionCampana.query

    # El filtro por estado usa el estado que se muestra (incluye 'en_curso'),
    # así coincide con lo que se ve en el Historial.
    estado = request.args.get("estado")
    from wolkvox_programaciones import estado_para_mostrar, llego_a_cargar

    tipo = request.args.get("tipo_programacion")
    if tipo:
        query = query.filter_by(tipo_programacion=tipo)

    programaciones = query.order_by(ProgramacionCampana.id.desc()).all()

    data = []
    for prog in programaciones:
        if estado and estado_para_mostrar(prog) != estado:
            continue
        data.append({
            'id': prog.id,
            'nombre': prog.nombre,
            'campana_id': prog.campana_id,
            'bigquery_query': prog.bigquery_query,
            'wolkvox_campaign_id': prog.wolkvox_campaign_id,
            'server_name': prog.server_name,
            'tipo_programacion': prog.tipo_programacion,
            'fecha_programada': prog.fecha_programada.isoformat() if prog.fecha_programada else None,
            'hora_inicio': prog.hora_inicio,
            'hora_fin': prog.hora_fin,
            'fecha_fin': prog.fecha_fin,
            'estado': prog.estado,
            'fecha_ejecucion': prog.fecha_ejecucion.isoformat() if prog.fecha_ejecucion else None,
            'total_destinatarios': prog.total_destinatarios,
            'fecha_creacion': prog.fecha_creacion.isoformat() if prog.fecha_creacion else None,
            'fecha_actualizacion': prog.fecha_actualizacion.isoformat() if prog.fecha_actualizacion else None,
            'ultimo_error': prog.ultimo_error,
            'intentos_hoy': intentos_de_hoy(prog, datetime.now(COLOMBIA_TZ)),
            'campaign_type': getattr(prog, 'campaign_type', None) or 'predictive',
            'prefijo': getattr(prog, 'prefijo', None) or '',
            'iniciar_al_cargar': getattr(prog, 'iniciar_al_cargar', True) is not False,
            'saludo_id': getattr(prog, 'saludo_id', None),
            'excluir_duplicados': getattr(prog, 'excluir_duplicados', True) is not False,
            'esperar_servidor': getattr(prog, 'esperar_servidor', None) or '',
            'esperar_campana': getattr(prog, 'esperar_campana', None) or '',
            'fecha_inicio_al_terminar': (
                prog.fecha_inicio_al_terminar.isoformat()
                if getattr(prog, 'fecha_inicio_al_terminar', None) else None
            ),
            'saludo_nombre': _nombre_saludo(getattr(prog, 'saludo_id', None)),
            'estado_mostrado': estado_para_mostrar(prog),
            # Misma regla que la ruta /cancelar: si ya cargó, cancelar detiene y limpia la campaña.
            'llego_a_cargar': llego_a_cargar(prog),
            **prog.intervalo_dict(),
        })

    return jsonify({
        "success": True,
        "total": len(data),
        "data": data
    }), 200
# ================== VER UNA ==================

@app.route("/auto-campaigns/programaciones/<int:prog_id>", methods=["GET"])
def get_programacion(prog_id):
    from database import ProgramacionCampana

    prog = ProgramacionCampana.query.get(prog_id)
    if not prog:
        return jsonify({"success": False, "error": "Programación no encontrada"}), 404
    return jsonify({"success": True, "data": _robot_programacion_dict(prog)}), 200


def _robot_programacion_dict(prog):
    """Lo que lee la ventana de Editar del Robot (también lo sube Programaciones › General para editarla desde otro PC)."""
    from wolkvox_programaciones import estado_para_mostrar, llego_a_cargar
    return {
            'id': prog.id,
            'nombre': prog.nombre,
            'campana_id': prog.campana_id,
            'bigquery_query': prog.bigquery_query,
            'wolkvox_campaign_id': prog.wolkvox_campaign_id,
            'server_name': prog.server_name,
            'tipo_programacion': prog.tipo_programacion,
            'fecha_programada': prog.fecha_programada.isoformat() if prog.fecha_programada else None,
            'hora_inicio': prog.hora_inicio,
            'hora_fin': prog.hora_fin,
            'fecha_fin': prog.fecha_fin,
            'estado': prog.estado,
            'fecha_ejecucion': prog.fecha_ejecucion.isoformat() if prog.fecha_ejecucion else None,
            'total_destinatarios': prog.total_destinatarios,
            'fecha_creacion': prog.fecha_creacion.isoformat() if prog.fecha_creacion else None,
            'fecha_actualizacion': prog.fecha_actualizacion.isoformat() if prog.fecha_actualizacion else None,
            'ultimo_error': prog.ultimo_error,
            'intentos_hoy': intentos_de_hoy(prog, datetime.now(COLOMBIA_TZ)),
            'campaign_type': getattr(prog, 'campaign_type', None) or 'predictive',
            'prefijo': getattr(prog, 'prefijo', None) or '',
            'iniciar_al_cargar': getattr(prog, 'iniciar_al_cargar', True) is not False,
            'saludo_id': getattr(prog, 'saludo_id', None),
            'excluir_duplicados': getattr(prog, 'excluir_duplicados', True) is not False,
            'esperar_servidor': getattr(prog, 'esperar_servidor', None) or '',
            'esperar_campana': getattr(prog, 'esperar_campana', None) or '',
            'fecha_inicio_al_terminar': (
                prog.fecha_inicio_al_terminar.isoformat()
                if getattr(prog, 'fecha_inicio_al_terminar', None) else None
            ),
            'saludo_nombre': _nombre_saludo(getattr(prog, 'saludo_id', None)),
            'estado_mostrado': estado_para_mostrar(prog),
            # Misma regla que la ruta /cancelar: si ya cargó, cancelar detiene y limpia la campaña.
            'llego_a_cargar': llego_a_cargar(prog),
            **prog.intervalo_dict(),
    }


# ================== EDITAR ==================

@app.route("/auto-campaigns/programaciones/<int:prog_id>", methods=["PATCH"])
def editar_programacion(prog_id):
    from database import ProgramacionCampana, db
    from datetime import datetime
    import re

    prog = ProgramacionCampana.query.get(prog_id)
    if not prog:
        return jsonify({"success": False, "error": "Programación no encontrada"}), 404

    body = request.get_json(silent=True)
    if not body:
        return jsonify({"success": False, "error": "JSON inválido o vacío"}), 400

    # Columnas válidas de tu modelo
    columnas_validas = {
        'nombre', 'campana_id', 'bigquery_query', 'wolkvox_campaign_id',
        'server_name', 'tipo_programacion', 'fecha_programada', 'hora_inicio',
        'hora_fin', 'fecha_fin', 'estado', 'total_destinatarios', 'campaign_type',
        'prefijo', 'iniciar_al_cargar', 'saludo_id', 'excluir_duplicados',
        'esperar_servidor', 'esperar_campana',
        # Recurrente cada N minutos (programaciones_intervalo.py)
        'cada_minutos', 'descanso_inicio', 'descanso_fin',
    }

    # "Al terminar": se valida aparte (depende de iniciar_al_cargar, servidor
    # y campaña). Si llega iniciar_al_cargar=True, se borra la espera.
    if 'esperar_campana' in body or 'iniciar_al_cargar' in body:
        datos_espera = {
            'iniciar_al_cargar': body.get('iniciar_al_cargar', prog.iniciar_al_cargar),
            'esperar_servidor': body.get('esperar_servidor', prog.esperar_servidor),
            'esperar_campana': body.get('esperar_campana', prog.esperar_campana),
        }
        esperar_servidor, esperar_campana, error_esperar = _leer_esperar_campana(
            datos_espera,
            body.get('server_name') or prog.server_name,
            body.get('wolkvox_campaign_id') or prog.wolkvox_campaign_id,
        )
        if error_esperar:
            return jsonify({"success": False, "error": error_esperar}), 400
        body = dict(body, esperar_servidor=esperar_servidor, esperar_campana=esperar_campana)

    campos_ignorados = []
    campos_actualizados = []

    for campo, valor in body.items():
        if campo not in columnas_validas:
            campos_ignorados.append(campo)
            continue

        if campo == 'bigquery_query':
            try:
                validar_consulta_lectura(valor)
            except ConsultaNoPermitida as exc:
                return jsonify({"success": False, "error": str(exc)}), 400
        
        # 🔥 CONVERTIR fecha_programada de string a datetime
        if campo == 'fecha_programada' and valor:
            try:
                if isinstance(valor, str):
                    # Intentar formato ISO (2026-09-01T16:51)
                    if 'T' in valor:
                        valor = datetime.fromisoformat(valor)
                    else:
                        valor = datetime.strptime(valor, "%Y-%m-%d %H:%M:%S")
                # Si ya es datetime, usarlo tal cual
            except (ValueError, TypeError) as e:
                return jsonify({
                    "success": False, 
                    "error": f"Formato de fecha inválido: {valor}. Use formato ISO (YYYY-MM-DDTHH:MM)"
                }), 400
        elif campo == 'fecha_programada' and not valor:
            # Si viene vacío o null, mantenerlo como None
            valor = None
        
        # Validar formato de hora_fin (HH:MM)
        if campo == 'hora_fin' and valor:
            if not re.match(r'^\d{2}:\d{2}$', valor):
                return jsonify({
                    "success": False,
                    "error": f"Formato de hora inválido: {valor}. Use HH:MM"
                }), 400

        # Tipo de campaña: solo los valores de la pantalla (predictive / preview).
        if campo == 'campaign_type':
            from wolkvox_programaciones import normalizar_tipo_campana
            valor, error_tipo = normalizar_tipo_campana(valor)
            if error_tipo:
                return jsonify({"success": False, "error": error_tipo}), 400

        # Prefijo: solo 9157 o 95.
        if campo == 'prefijo':
            from wolkvox_filtros import normalizar_prefijo
            valor, error_prefijo = normalizar_prefijo(valor)
            if error_prefijo:
                return jsonify({"success": False, "error": error_prefijo}), 400

        if campo == 'iniciar_al_cargar':
            valor = _leer_iniciar_al_cargar(body)

        if campo == 'excluir_duplicados':
            valor = valor is not False

        if campo == 'cada_minutos':
            from programaciones_intervalo import leer_intervalo
            valor = leer_intervalo(valor)
        if campo in ('descanso_inicio', 'descanso_fin'):
            valor = str(valor or '').strip()[:5] or None

        # Saludo: vacío = sin saludo. Si no cambia se deja aunque esté
        # desactivado (la ejecución lo rechaza y queda como fallo).
        if campo == 'saludo_id':
            valor = int(valor) if str(valor or '').strip().isdigit() else None
            if valor and valor != prog.saludo_id:
                _, error_saludo = _saludo_para_carga(valor)
                if error_saludo:
                    return jsonify({"success": False, "error": error_saludo}), 400

        setattr(prog, campo, valor)
        campos_actualizados.append(campo)

    if not campos_actualizados:
        return jsonify({
            "success": False,
            "error": "No se envió ningún campo válido para actualizar",
            "campos_ignorados": campos_ignorados,
        }), 400

    # Simple: fecha_programada y hora_inicio con la misma hora.
    from wolkvox_programaciones import sincronizar_hora_simple
    motivo_sincronia = sincronizar_hora_simple(prog, campos_actualizados)
    if motivo_sincronia:
        db.session.rollback()
        return jsonify({"success": False, "error": motivo_sincronia}), 400

    # Cada N minutos: solo recurrentes, con horario válido (hora_fin = hasta cuándo hay vueltas).
    if prog.cada_minutos:
        from programaciones_intervalo import motivo_intervalo_invalido
        motivo_intervalo = ("Cada N minutos solo aplica a las recurrentes." if prog.tipo_programacion != 'recurrente'
                            else motivo_intervalo_invalido(prog.cada_minutos, prog.hora_inicio, prog.hora_fin,
                                                           prog.descanso_inicio, prog.descanso_fin))
        if motivo_intervalo:
            db.session.rollback()
            return jsonify({"success": False, "error": motivo_intervalo}), 400

    # Simple que queda ejecutable: hora_fin posterior a la hora de inicio y a la
    # hora actual (si no, se cerraría sola en el siguiente minuto sin cargar).
    campos_de_horario = ('fecha_programada', 'hora_inicio', 'hora_fin', 'estado', 'tipo_programacion')
    if (prog.tipo_programacion == 'simple' and prog.estado in ('pendiente', 'enviado')
            and prog.fecha_programada and prog.hora_fin
            and any(c in campos_actualizados for c in campos_de_horario)):
        from wolkvox_programaciones import motivo_horario_invalido_simple
        motivo_horario = motivo_horario_invalido_simple(
            prog.fecha_programada,
            prog.hora_inicio or prog.fecha_programada.strftime('%H:%M'),
            prog.hora_fin,
            datetime.now(COLOMBIA_TZ),
        )
        if motivo_horario:
            db.session.rollback()
            return jsonify({"success": False, "error": motivo_horario}), 400

    # Copia de prueba: una programación que queda ejecutable (pendiente/enviado)
    # debe ser de 'prueba' y de la campaña permitida. Cancelarla o cerrarla sí se puede.
    from modo_prueba import motivo_bloqueo_objetivo
    if prog.estado in ('pendiente', 'enviado'):
        motivo_copia = motivo_bloqueo_objetivo(prog.server_name, prog.wolkvox_campaign_id)
        if motivo_copia:
            db.session.rollback()
            logger.warning(f"🧪 Programación {prog_id} no modificada: {motivo_copia}")
            return jsonify({"success": False, "error": motivo_copia}), 403

    # Reactivación manual: al volver a 'pendiente' se reinician los intentos del día.
    if 'estado' in campos_actualizados and prog.estado == 'pendiente':
        reiniciar_intentos(prog)

    try:
        # Actualizar fecha_actualizacion
        prog.fecha_actualizacion = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.exception(f"Error editando programación {prog_id}")
        return jsonify({"success": False, "error": str(e)}), 500

    logger.info(f"✏️ Programación {prog_id} actualizada: {campos_actualizados}")

    return jsonify({
        "success": True,
        "campos_actualizados": campos_actualizados,
        "campos_ignorados": campos_ignorados,
        "data": {
            'id': prog.id,
            'nombre': prog.nombre,
            'campana_id': prog.campana_id,
            'bigquery_query': prog.bigquery_query,
            'wolkvox_campaign_id': prog.wolkvox_campaign_id,
            'server_name': prog.server_name,
            'tipo_programacion': prog.tipo_programacion,
            'fecha_programada': prog.fecha_programada.isoformat() if prog.fecha_programada else None,
            'hora_inicio': prog.hora_inicio,
            'hora_fin': prog.hora_fin,
            'fecha_fin': prog.fecha_fin,
            'estado': prog.estado,
            'fecha_ejecucion': prog.fecha_ejecucion.isoformat() if prog.fecha_ejecucion else None,
            'total_destinatarios': prog.total_destinatarios,
            'fecha_creacion': prog.fecha_creacion.isoformat() if prog.fecha_creacion else None,
            'fecha_actualizacion': prog.fecha_actualizacion.isoformat() if prog.fecha_actualizacion else None,
        }
    }), 200

@app.route("/auto-campaigns/programaciones/<int:prog_id>", methods=["DELETE"])
def eliminar_programacion(prog_id):
    from database import ProgramacionCampana, db

    prog = ProgramacionCampana.query.get(prog_id)
    if not prog:
        return jsonify({"success": False, "error": "Programación no encontrada"}), 404

    # Simple "en curso" (mismo criterio que el Historial): la campaña está cargada en
    # Wolkvox. Borrar la fila no la detiene ni la limpia y se perdería el cierre en
    # hora_fin; primero se cancela (POST /cancelar), luego se puede eliminar.
    from wolkvox_programaciones import estado_para_mostrar, ESTADO_EN_CURSO
    if estado_para_mostrar(prog) == ESTADO_EN_CURSO:
        logger.warning(f"🗑️ Programación {prog_id} no eliminada: está en curso")
        return jsonify({
            "success": False,
            "error": (
                f"La programación #{prog.id} está en curso: su campaña {prog.wolkvox_campaign_id} "
                f"está cargada en Wolkvox. Cancélala primero (eso la detiene y la limpia) "
                f"y después podrás eliminarla."
            ),
        }), 409
    if prog.id in _programaciones_cargando:
        return jsonify({"success": False, "error": "Está cargando ahora: espera a que termine."}), 409

    # Si tiene job en scheduler, lo removemos
    try:
        scheduler.remove_job(f"wolkvox_simple_{prog.id}")
    except Exception:
        pass
    try:
        scheduler.remove_job(f"wolkvox_recurrente_{prog.id}")
    except Exception:
        pass

    try:
        _vuelta_olvidar_programacion("robot", prog.id)
        db.session.delete(prog)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.exception(f"Error eliminando programación {prog_id}")
        return jsonify({"success": False, "error": str(e)}), 500

    logger.info(f"🗑️ Programación {prog_id} eliminada")

    return jsonify({"success": True, "message": f"Programación {prog_id} eliminada"}), 200


@app.route("/auto-campaigns/programaciones/<int:prog_id>/cancelar", methods=["POST"])
def cancelar_programacion_wolkvox(prog_id):
    """
    Cancela una programación de Wolkvox (el Historial ya llamaba a esta ruta,
    pero no existía). Si la programación llegó a cargar su campaña (p. ej. una
    simple "en curso"), además la detiene y la limpia en Wolkvox, igual que el
    cierre en hora_fin; si nunca cargó, no toca Wolkvox.
    """
    from database import ProgramacionCampana, db
    from wolkvox_programaciones import llego_a_cargar

    prog = ProgramacionCampana.query.get(prog_id)
    if not prog:
        return jsonify({"success": False, "error": "Programación no encontrada"}), 404
    if prog.estado not in ('pendiente', 'enviado'):
        return jsonify({
            "success": False,
            "error": (
                f"Solo se puede cancelar una programación pendiente o en curso "
                f"(estado actual: {prog.estado})."
            ),
        }), 400

    campana_cargada = llego_a_cargar(prog)
    resultado = {"detenida": None, "limpia": None}
    if campana_cargada:
        resultado = _detener_y_limpiar_campana(
            prog.server_name, prog.wolkvox_campaign_id, f"Cancelación de la programación {prog.id}"
        )

    aviso = None
    if campana_cargada and not (resultado["detenida"] and resultado["limpia"]):
        pendientes = [n for n, ok in (("detener", resultado["detenida"]), ("limpiar", resultado["limpia"])) if not ok]
        aviso = (
            f"Programación cancelada, pero no se pudo {' ni '.join(pendientes)} la campaña "
            f"{prog.wolkvox_campaign_id} en Wolkvox: revísala a mano."
        )

    try:
        prog.estado = 'cancelado'
        if aviso:
            prog.ultimo_error = aviso
        prog.fecha_actualizacion = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.exception(f"Error cancelando programación {prog_id}")
        return jsonify({"success": False, "error": str(e)}), 500

    if campana_cargada:
        mensaje = aviso or f"Programación cancelada; campaña {prog.wolkvox_campaign_id} detenida y limpiada en Wolkvox."
    else:
        mensaje = "Programación cancelada (nunca cargó: no se tocó la campaña en Wolkvox)."
    logger.info(f"⛔ Programación {prog_id} cancelada: {mensaje}")
    return jsonify({
        "success": True,
        "message": mensaje,
        "aviso": bool(aviso),
        "campana_detenida": resultado["detenida"],
        "campana_limpia": resultado["limpia"],
    }), 200


@app.route("/auto-campaigns/programaciones/<int:prog_id>/iniciar", methods=["POST"])
def iniciar_campana_programacion(prog_id):
    """
    Play a la campaña de una programación que ya cargó hoy (pensado para las
    que se cargan detenidas: iniciar_al_cargar=False). Respeta el horario de
    contacto: fuera de la ventana no se inicia.
    """
    from database import ProgramacionCampana
    from wolkvox_programaciones import motivo_para_no_iniciar
    from horario_contacto import motivo_fuera_de_horario

    prog = ProgramacionCampana.query.get(prog_id)
    if not prog:
        return jsonify({"success": False, "message": "Programación no encontrada"}), 404

    ahora = datetime.now(COLOMBIA_TZ)
    motivo = motivo_para_no_iniciar(prog, ahora)
    if not motivo:
        try:
            motivo = motivo_fuera_de_horario(ahora)
        except Exception as exc:
            motivo = f"No se pudo revisar el horario de contacto: {exc}"
    if motivo:
        logger.warning(f"▶️ Programación {prog_id}: no se inicia la campaña {prog.wolkvox_campaign_id}: {motivo}")
        return jsonify({"success": False, "message": motivo}), 400

    logger.info(
        f"▶️ Programación {prog_id} '{prog.nombre}': iniciando campaña "
        f"{prog.wolkvox_campaign_id} en {prog.server_name}"
    )
    # Wolkvox solo acepta PUT en api=start.
    result, status = _ejecutar_accion_wolkvox(prog.wolkvox_campaign_id, prog.server_name, "start", "PUT")
    return jsonify(result), status


@app.route("/auto-campaigns/programaciones/<int:prog_id>/detener", methods=["POST"])
def detener_campana_programacion(prog_id):
    """Detiene (sin limpiar) la campaña de una programación."""
    from database import ProgramacionCampana

    prog = ProgramacionCampana.query.get(prog_id)
    if not prog:
        return jsonify({"success": False, "message": "Programación no encontrada"}), 404

    logger.info(
        f"⏹️ Programación {prog_id} '{prog.nombre}': deteniendo campaña "
        f"{prog.wolkvox_campaign_id} en {prog.server_name}"
    )
    result, status = _ejecutar_accion_wolkvox(prog.wolkvox_campaign_id, prog.server_name, "stop", "PUT")
    return jsonify(result), status


@app.route("/auto-campaigns/programaciones/estado-wolkvox", methods=["GET"])
def estado_wolkvox_programaciones():
    """
    Estado en vivo (status y registros) de las campañas de las programaciones
    activas, para ver en Programaciones cuándo una campaña se quedó sin
    registros. Una consulta de solo lectura por servidor.
    Devuelve {"data": {"<servidor>|<campaña>": {"status", "records"}}}.
    """
    from database import ProgramacionCampana
    from modo_prueba import motivo_bloqueo_servidor

    activas = ProgramacionCampana.query.filter(
        ProgramacionCampana.estado.in_(['pendiente', 'enviado'])
    ).all()
    por_servidor = {}
    for prog in activas:
        por_servidor.setdefault(prog.server_name, set()).add(str(prog.wolkvox_campaign_id).strip())

    data, errores = {}, {}
    for server_name, campanas in por_servidor.items():
        if motivo_bloqueo_servidor(server_name):
            continue
        token = _obtener_token_servidor(server_name)
        if not token:
            errores[server_name] = "sin token"
            continue
        try:
            resp = requests.get(
                f"{_get_base_url_wolkvox(server_name)}/api/v2/information.php?api=campaigns",
                headers={"wolkvox-token": token},
                timeout=30,
            )
            if not resp.ok:
                errores[server_name] = f"HTTP {resp.status_code}"
                continue
            for camp in resp.json().get("data", []):
                cid = str(camp.get("campaign_id", "")).strip()
                if cid in campanas:
                    data[f"{server_name}|{cid}"] = {
                        "status": camp.get("status"),
                        "records": camp.get("records"),
                    }
        except Exception as exc:
            errores[server_name] = type(exc).__name__

    return jsonify({"success": True, "data": data, "errores": errores}), 200




#=========Informacion Campañas Wolkvox=======================#
@app.route("/api/servers/<server_name>/url", methods=["GET"])
def get_server_url(server_name):
    try:
        server = get_server(server_name)
        if server:
            url = (server.get('url') or '').strip().rstrip('/')
            if url and not url.startswith(('http://', 'https://')):
                url = f'https://wv{url}.wolkvox.com'
            return jsonify({"success": True, "url": url})
        return jsonify({"success": False, "message": "Servidor no encontrado"}), 404
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500
def _get_token_desde_server(server_name):
    """Obtiene token de Wolkvox desde config.json según server_name."""
    from backend import get_authorization_headers, load_config
    
    load_config()
    headers = get_authorization_headers(server_name or None)
    return headers.get("wolkvox-token") or ""



# ==================== funcion para guardar logs en Wolkvox ====================
def guardar_wolkvox_log(client, records, campaign, usuario='sistema', resultado='enviado'):
    """
    Guarda cada registro enviado a Wolkvox en BigQuery.

    campana_id es el ID interno de la app (programación, campaña; 0 en
    Terminator y Excel) y id_campana_origen el ID de la campaña en Wolkvox.
    """
    from modo_prueba import es_copia_prueba

    if es_copia_prueba():
        logger.info(
            f"🧪 WOLKVOX_COPIA_PRUEBA=1: no se escriben {len(records or [])} "
            f"registros en Temporal.WolkvoxLog"
        )
        return

    from google.cloud import bigquery

    if not records:
        return
    
    now = datetime.now(COLOMBIA_TZ).isoformat()
    wolkvox_campaign_id = str(getattr(campaign, "wolkvox_campaign_id", "") or "").strip()
    batch_size = 200
    total_guardados = 0
    
    for i in range(0, len(records), batch_size):
        batch = records[i:i+batch_size]
        
        insert_sql = """
        INSERT INTO `capable-arbor-209819.Temporal.WolkvoxLog`
        (id, telefono, customer_id, customer_name, customer_last_name, email,
         fecha_pago, fecha_pago_2, valor_pagar, valor_pagar_2,
         valor_oferta_esp, valor_oferta_esp_2, cuotas, porcentaje, porcentaje_2,
         segmento, link_pago, id_campana_origen, id_mensaje,
         descripcion_campana, objetivo_campana, nombre_banco, nombre_campana,
         canal_ley, ley_contacto, empresa, nit_empresa, direccion_cliente,
         valor_capital, valor_total, campana_id, campana_nombre,
         usuario, resultado, error, fecha_carga)
        VALUES
        """
        
        value_rows = []
        parameters = []
        
        for idx, record in enumerate(batch):
            value_rows.append(f"""
                (@id_{idx}, @telefono_{idx}, @customer_id_{idx}, @customer_name_{idx},
                 @customer_last_name_{idx}, @email_{idx}, @fecha_pago_{idx}, @fecha_pago_2_{idx},
                 @valor_pagar_{idx}, @valor_pagar_2_{idx}, @valor_oferta_esp_{idx},
                 @valor_oferta_esp_2_{idx}, @cuotas_{idx}, @porcentaje_{idx},
                 @porcentaje_2_{idx}, @segmento_{idx}, @link_pago_{idx},
                 @id_campana_origen_{idx}, @id_mensaje_{idx}, @descripcion_campana_{idx},
                 @objetivo_campana_{idx}, @nombre_banco_{idx}, @nombre_campana_{idx},
                 @canal_ley_{idx}, @ley_contacto_{idx}, @empresa_{idx},
                 @nit_empresa_{idx}, @direccion_cliente_{idx}, @valor_capital_{idx},
                 @valor_total_{idx}, @campana_id_{idx}, @campana_nombre_{idx},
                 @usuario_{idx}, @resultado_{idx}, @error_{idx}, @fecha_carga_{idx})
            """)
            
            parameters.extend([
                bigquery.ScalarQueryParameter(f"id_{idx}", "STRING", str(uuid4())),
                bigquery.ScalarQueryParameter(f"telefono_{idx}", "STRING", record.get('tel1', '')),
                bigquery.ScalarQueryParameter(f"customer_id_{idx}", "STRING", record.get('customer_id', '')),
                bigquery.ScalarQueryParameter(f"customer_name_{idx}", "STRING", record.get('customer_name', '')),
                bigquery.ScalarQueryParameter(f"customer_last_name_{idx}", "STRING", record.get('customer_last_name', '')),
                bigquery.ScalarQueryParameter(f"email_{idx}", "STRING", record.get('email', '')),
                bigquery.ScalarQueryParameter(f"fecha_pago_{idx}", "STRING", record.get('opt1', '')),
                bigquery.ScalarQueryParameter(f"fecha_pago_2_{idx}", "STRING", record.get('opt5', '')),
                bigquery.ScalarQueryParameter(f"valor_pagar_{idx}", "STRING", record.get('opt2', '')),
                bigquery.ScalarQueryParameter(f"valor_pagar_2_{idx}", "STRING", record.get('opt6', '')),
                bigquery.ScalarQueryParameter(f"valor_oferta_esp_{idx}", "STRING", record.get('opt7', '')),
                bigquery.ScalarQueryParameter(f"valor_oferta_esp_2_{idx}", "STRING", record.get('opt8', '')),
                bigquery.ScalarQueryParameter(f"cuotas_{idx}", "STRING", record.get('opt9', '')),
                bigquery.ScalarQueryParameter(f"porcentaje_{idx}", "STRING", record.get('opt10', '')),
                bigquery.ScalarQueryParameter(f"porcentaje_2_{idx}", "STRING", record.get('opt11', '')),
                bigquery.ScalarQueryParameter(f"segmento_{idx}", "STRING", record.get('opt3', '')),
                bigquery.ScalarQueryParameter(f"link_pago_{idx}", "STRING", record.get('opt12', '')),
                bigquery.ScalarQueryParameter(f"id_campana_origen_{idx}", "STRING", wolkvox_campaign_id),
                bigquery.ScalarQueryParameter(f"id_mensaje_{idx}", "STRING", ''),
                bigquery.ScalarQueryParameter(f"descripcion_campana_{idx}", "STRING", ''),
                bigquery.ScalarQueryParameter(f"objetivo_campana_{idx}", "STRING", ''),
                bigquery.ScalarQueryParameter(f"nombre_banco_{idx}", "STRING", ''),
                bigquery.ScalarQueryParameter(f"nombre_campana_{idx}", "STRING", campaign.name if campaign else ''),
                bigquery.ScalarQueryParameter(f"canal_ley_{idx}", "STRING", ''),
                bigquery.ScalarQueryParameter(f"ley_contacto_{idx}", "STRING", ''),
                bigquery.ScalarQueryParameter(f"empresa_{idx}", "STRING", ''),
                bigquery.ScalarQueryParameter(f"nit_empresa_{idx}", "STRING", ''),
                bigquery.ScalarQueryParameter(f"direccion_cliente_{idx}", "STRING", ''),
                bigquery.ScalarQueryParameter(f"valor_capital_{idx}", "STRING", ''),
                bigquery.ScalarQueryParameter(f"valor_total_{idx}", "STRING", ''),
                bigquery.ScalarQueryParameter(f"campana_id_{idx}", "STRING", str(campaign.id) if campaign else ''),
                bigquery.ScalarQueryParameter(f"campana_nombre_{idx}", "STRING", campaign.name if campaign else ''),
                bigquery.ScalarQueryParameter(f"usuario_{idx}", "STRING", usuario),
                bigquery.ScalarQueryParameter(f"resultado_{idx}", "STRING", resultado),
                bigquery.ScalarQueryParameter(f"error_{idx}", "STRING", ''),
                bigquery.ScalarQueryParameter(f"fecha_carga_{idx}", "TIMESTAMP", now),
            ])
        
        insert_sql += ", ".join(value_rows)
        job_config = bigquery.QueryJobConfig(query_parameters=parameters)
        
        client.query(insert_sql, job_config=job_config).result()
        total_guardados += len(batch)
    
    logger.info(f"✅ {total_guardados} registros guardados en WolkvoxLog")

# ==================== DASHBOARD ====================

@app.route("/api/dashboard", methods=["GET"])
def api_dashboard():
    return jsonify({"success": True, **get_dashboard_data()})


#https://wv0016.wolkvox.com/api/v2/real_time.php?api=campaigns
# == Listar informacion de las campañas de wolkvox=====#
@app.route("/api/dashboard/refresh", methods=["POST"])
def api_dashboard_refresh():
    from backend import total_campañas_hoy
    
    try:
        datos_campañas = total_campañas_hoy()
        campañas = datos_campañas.get("campañas", [])
        
        # Calcular estadísticas
        total_campanas = len(campañas)
        total_clientes = sum(int(c.get("records", 0)) for c in campañas)
        total_llamados = sum(int(c.get("dial", 0)) for c in campañas)
        total_contactados = sum(int(c.get("answer", 0)) for c in campañas)
        total_pendientes = total_clientes - total_contactados
        llamadas_x_minuto = sum(int(c.get("calls_x_min", 0)) for c in campañas)
        
        porcentaje = 0
        if total_clientes > 0:
            porcentaje = round((total_contactados / total_clientes) * 100, 1)
        
        # Procesar campañas para la tabla
        campañas_procesadas = []
        for c in campañas:
            nombre_completo = c.get("campaign", "Sin nombre")
            camp_id = nombre_completo.split("-")[0].strip() if "-" in nombre_completo else nombre_completo
            
            estado = c.get("status", "desconocido")
            estado_label = {
                "started": "En curso",
                "stopped": "Detenida",
                "paused": "Pausada",
                "finished": "Terminada"
            }.get(estado, estado.capitalize())
            
            campañas_procesadas.append({
                "nombre": nombre_completo,
                "id": camp_id,  # ← Este es el ID de Wolkvox (ej: "20717")
                "servidor": c.get("servidor", "No asignado"),
                "tipo": "Predictivo",
                "estado": estado,
                "estado_label": estado_label,
                "records": int(c.get("records", 0) or 0),
                "dial": int(c.get("dial", 0) or 0),
                "answer": int(c.get("answer", 0) or 0),
                "clean": int(c.get("clean", 0) or 0),
                "clientes": int(c.get("records", 0) or 0),
                "llamados": int(c.get("dial", 0) or 0),
                "contactados": int(c.get("answer", 0) or 0),
                "llamadas_x_minuto": int(c.get("calls_x_min", 0) or 0),
                "faltantes": int(c.get("records", 0) or 0) - int(c.get("answer", 0) or 0)
            })
        
        data = {
            "campañas": campañas_procesadas,
            "servidores_count": len(datos_campañas.get("servidores", [])),
            "porcentaje_progreso": f"{porcentaje}%",
            "clientes_contactados": total_contactados,
            "clientes_pendientes": total_pendientes,
            "total_campanas": total_campanas,
            "total_clientes": total_clientes,
            "total_llamados": total_llamados,
            "llamadas_x_minuto": llamadas_x_minuto
        }
        
        return jsonify({
            "success": True,
            "data": data,
            "timestamp": datetime.now().isoformat()
        })
        
    except Exception as exc:
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "message": str(exc)}), 500
















@app.route("/api/recent_logs", methods=["GET"])
def api_recent_logs():
    return jsonify(read_recent_log_lines(200))


@app.route("/downloads/<filename>", methods=["GET"])
def download_file(filename):
    try:
        return send_from_directory(str(DOWNLOAD_FOLDER), filename, as_attachment=True)
    except Exception as e:
        return jsonify({"error": "Archivo no encontrado"}), 404





















# ================== RUTAS PARA LOS NUEVOS TEMPLATES ==================

@app.route("/auto-campaigns/form")
def auto_campaigns_form():
    """Página para crear/editar campaña"""
    campaign_id = request.args.get("id")
    campaign = None
    if campaign_id:
        from database import AutoCampaign
        campaign = AutoCampaign.query.get(int(campaign_id))

    result = load_servers()
    servers = result.get("servers", []) if result.get("success") else []
    return render_template("auto_campaigns/form.html", campaign=campaign, servers=servers)

@app.route("/auto-campaigns/programar")
def auto_campaigns_programar():
    """Página para programar envíos"""
    result = load_servers()
    servers = result.get("servers", []) if result.get("success") else []
    return render_template("auto_campaigns/programar.html", servers=servers)

@app.route("/auto-campaigns/ver_programaciones")
def auto_campaigns_programaciones():
    """Página para ver todas las programaciones"""
    result = load_servers()
    servers = result.get("servers", []) if result.get("success") else []
    return render_template("auto_campaigns/programaciones.html", servers=servers)



# ================== RUTAS PARA LOS TEMPLATES ==================

@app.route("/api/sms/editar", methods=["POST", "GET"])
def auto_campaigns_forms():
    """Página para crear/editar campaña"""
    sms_id = request.args.get("id")
    campana = None
    if sms_id:
        from database import ProgramacionSms
        campana = ProgramacionSms.query.get(int(sms_id))

    result = load_servers()
    usuario = result.get("usuario", []) if result.get("success") else []
    return render_template("sms/Programaiones.html",
                           campana=campana,
                           usuario=usuario
                          )


@app.route("/api/sms/programars")
def auto_campaigns_programars():
    """Página para programar envíos"""
    result = load_servers()
    servers = result.get("servers", []) if result.get("success") else []
    return render_template("auto_campaigns/programar.html", servers=servers)


@app.route("/api/sms/ver_programaciones")
def auto_campaigns_programacioness():
    """Página para ver todas las programaciones"""
    result = load_servers()
    servers = result.get("servers", []) if result.get("success") else []
    return render_template("sms/programaciones.html", servers=servers)


# ================== API PROGRAMACIONES ==================

@app.route("/api/sms/programaciones", methods=["GET"])
def api_list_programaciones_sms():
    """API para listar programaciones de SMS (JSON) desde SQLite."""
    from database import ProgramacionSms

    estado = request.args.get("estado")
    tipo = request.args.get("tipo_programacion")
    query = ProgramacionSms.query
    if estado:
        query = query.filter_by(estado=estado)
    if tipo:
        query = query.filter_by(tipo_programacion=tipo)

    programaciones = query.order_by(ProgramacionSms.id.desc()).all()

    data = []
    for prog in programaciones:
        data.append(_sms_programacion_dict(prog))
    logger.info(f"📄 Listando {len(data)} programaciones de SMS")

    return jsonify({
        "success": True,
        "total": len(data),
        "data": data
    }), 200


@app.route("/api/sms/programaciones/<int:prog_id>", methods=["GET"])
def api_get_programacion(prog_id):
    from database import ProgramacionSms
    prog = ProgramacionSms.query.get(prog_id)
    if not prog:
        return jsonify({"success": False, "error": "No encontrada"}), 404
    logger.info(f"📄 Obteniendo programación de SMS con ID {prog_id}")
    return jsonify({"success": True, "data": _sms_programacion_dict(prog)}), 200


def _sms_programacion_dict(prog):
    """Una programación de SMS como la leen su lista y su ventana de Editar (y Programaciones › General para editarla desde otro PC)."""
    return {
            'id': prog.id,
            'nombre': prog.campana,
            'bigquery_query': prog.consulta_sql,
            'tipo_programacion': prog.tipo_programacion,
            'consulta_sql': prog.consulta_sql,
            'origen': 'excel' if prog.filas_excel else 'consulta',
            'plantilla': prog.plantilla,
            'campana': prog.campana,
            'usuario': prog.usuario,
            'estado': prog.estado,
            'total_destinatarios': prog.total_destinatarios,
            'confirmar_reenvio': prog.confirmar_reenvio,
            'fecha_programada': prog.fecha_programada.isoformat() if prog.fecha_programada else None,
            'hora_inicio': prog.hora_inicio,
            'fecha_fin': prog.fecha_fin,
            'fecha_ejecucion': prog.fecha_ejecucion.isoformat() if prog.fecha_ejecucion else None,
            'fecha_creacion': prog.fecha_creacion.isoformat() if prog.fecha_creacion else None,
            'fecha_actualizacion': prog.fecha_actualizacion.isoformat() if prog.fecha_actualizacion else None,
            'ultimo_error': prog.ultimo_error or '',
            'intentos_hoy': prog.intentos_hoy or 0,
            'proveedor': prog.proveedor or 'cocom',
            'flash': bool(prog.flash),
            **prog.intervalo_dict(),
    }


@app.route("/api/sms/programaciones/<int:prog_id>", methods=["PATCH"])
def api_update_programacion(prog_id):
    from database import ProgramacionSms, db
    prog = ProgramacionSms.query.get(prog_id)
    if not prog:
        return jsonify({"success": False, "error": "No encontrada"}), 404
    if prog.estado == 'enviando':
        return jsonify({"success": False, "error": SMS_RAPTOR_ENVIANDO}), 409

    data = request.get_json() or {}
    logger.info(f"📄 Actualizando programación de SMS con ID {prog_id}")
    campos = [
        'tipo_programacion', 'consulta_sql', 'plantilla',
        'campana', 'usuario', 'estado', 'total_destinatarios',
        'confirmar_reenvio', 'hora_inicio', 'fecha_fin'
    ]
    for campo in campos:
        if campo in data:
            setattr(prog, campo, data[campo])

    # Cada N minutos: cada_minutos vacío = una vez al día.
    from programaciones_intervalo import leer_intervalo, motivo_intervalo_invalido
    if 'cada_minutos' in data:
        prog.cada_minutos = leer_intervalo(data.get('cada_minutos'))
    for campo in ('hora_fin', 'descanso_inicio', 'descanso_fin'):
        if campo in data:
            setattr(prog, campo, (str(data.get(campo) or '').strip()[:5] or None))
    if 'proveedor' in data:
        try:
            prog.proveedor = _sms_proveedor(data)
        except ValueError as exc:
            db.session.rollback()
            return jsonify({"success": False, "error": str(exc)}), 400
    if 'flash' in data:
        prog.flash = _sms_flash(data, prog.proveedor or 'cocom')
    if prog.cada_minutos and (prog.proveedor or 'cocom') == 'raptor':
        db.session.rollback()
        return jsonify({"success": False, "error": SMS_RAPTOR_SIN_INTERVALO}), 400
    if prog.cada_minutos:
        if (prog.tipo_programacion or 'simple').lower() != 'recurrente':
            db.session.rollback()
            return jsonify({"success": False, "error": "Cada N minutos solo aplica a las recurrentes."}), 400
        motivo = motivo_intervalo_invalido(prog.cada_minutos, prog.hora_inicio, prog.hora_fin,
                                           prog.descanso_inicio, prog.descanso_fin)
        if motivo:
            db.session.rollback()
            return jsonify({"success": False, "error": motivo}), 400

    if 'fecha_programada' in data and data['fecha_programada']:
        try:
            prog.fecha_programada = datetime.fromisoformat(
                data['fecha_programada'].replace('Z', '+00:00')
            )
        except Exception as e:
            return jsonify({"success": False, "error": f"Fecha inválida: {e}"}), 400
    elif 'fecha_programada' in data:
        prog.fecha_programada = None

    try:
        db.session.commit()
        agendar_programacion_sms(prog)  # quita el job anterior; lo vuelve a crear si sigue pendiente
        return jsonify({"success": True}), 200
    except Exception as e:
        db.session.rollback()
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/sms/programaciones/<int:prog_id>", methods=["DELETE"])
def api_delete_programacion(prog_id):
    from database import ProgramacionSms, db
    prog = ProgramacionSms.query.get(prog_id)
    if not prog:
        return jsonify({"success": False, "error": "No encontrada"}), 404
    if prog.estado == 'enviando':
        return jsonify({"success": False, "error": SMS_RAPTOR_ENVIANDO}), 409
    if ("sms", str(prog_id)) in _EN_MARCHA:
        return jsonify({"success": False, "error": "Está enviando ahora: espera a que termine."}), 409
    logger.info(f"📄 Eliminando programación de SMS con ID {prog_id}")
    try:
        _sms_desagendar(prog)
        _vuelta_olvidar_programacion("sms", prog.id)
        db.session.delete(prog)
        db.session.commit()
        return jsonify({"success": True}), 200
    except Exception as e:
        db.session.rollback()
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/sms/programaciones/<int:prog_id>/cancelar", methods=["POST"])
def api_cancelar_programacion(prog_id):
    logger.info(f"📄 Cancelando programación de SMS con ID {prog_id}")
    from database import ProgramacionSms, db
    prog = ProgramacionSms.query.get(prog_id)
    if not prog:
        return jsonify({"success": False, "error": "No encontrada"}), 404
    if prog.estado == 'enviando':
        return jsonify({"success": False, "error": SMS_RAPTOR_ENVIANDO}), 409
    prog.estado = 'cancelado'
    try:
        db.session.commit()
        _sms_desagendar(prog)
        return jsonify({"success": True}), 200
    except Exception as e:
        db.session.rollback()
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/sms/programaciones/<int:prog_id>/reejecutar", methods=["POST"])
def api_reejecutar_programacion(prog_id):
    from database import ProgramacionSms, db
    prog = ProgramacionSms.query.get(prog_id)
    if not prog:
        return jsonify({"success": False, "error": "No encontrada"}), 404
    if prog.estado == 'enviando':
        return jsonify({"success": False, "error": SMS_RAPTOR_ENVIANDO}), 409
    from wolkvox_programaciones import reiniciar_intentos
    prog.estado = 'pendiente'
    prog.fecha_ejecucion = None
    prog.ultimo_error = None
    reiniciar_intentos(prog)
    if (prog.tipo_programacion or 'simple').lower() == 'simple':
        # Una simple vuelve a salir ya (en 5 segundos), no a su hora original.
        prog.fecha_programada = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    try:
        db.session.commit()
        agendar_programacion_sms(prog)  # antes quedaba 'pendiente' sin job y no salía
        return jsonify({"success": True}), 200
    except Exception as e:
        db.session.rollback()
        return jsonify({"success": False, "error": str(e)}), 500

# ══════════════════════════════════════════════════════════════════════
# Excel: Funciones y subida de excel
# ══════════════════════════════════════════════════════════════════════


def _clean_expired_cache():
    """Limpia entradas expiradas del cache."""
    ahora = datetime.now(COLOMBIA_TZ)
    expirados = [k for k, v in _EXCEL_CACHE.items() if v["expires"] < ahora]
    for k in expirados:
        _EXCEL_CACHE.pop(k, None)
    if expirados:
        logger.info(f"[CACHE] Limpiados {len(expirados)} uploads expirados")


# ══════════════════════════════════════════════════════════════════════
# VISTA: Formulario de Excel (standalone)
# ══════════════════════════════════════════════════════════════════════

@app.route("/auto-campaigns/excel", methods=["GET"])
@app.route("/auto-campaigns/<int:campaign_id>/excel", methods=["GET"])
def campaign_form_excel(campaign_id=None):
    """
    Vista standalone para enviar Excel a Wolkvox.
    Con campaign_id (opción "desde una campaña") el formulario llega lleno con
    el nombre, servidor, Campaign ID y tipo de esa campaña automática; todo
    sigue siendo editable y el envío es el mismo.
    """
    from servers import load_servers
    from database import AutoCampaign

    # load_servers devuelve {"success", "servers", "options"}: la plantilla
    # necesita la lista (antes recibía el dict y salían opciones vacías).
    result = load_servers()
    servers = result.get("servers", []) if result.get("success") else []

    campana = None
    if campaign_id is not None:
        campana = AutoCampaign.query.get(campaign_id)
        if not campana:
            return "Campaña no encontrada", 404

    campanas = AutoCampaign.query.order_by(AutoCampaign.name).all()

    return render_template(
        "campaign_form_excel.html",
        servers=servers,
        campana=campana,
        campanas=campanas,
    )


# ══════════════════════════════════════════════════════════════════════
# ENDPOINT: Subir Excel y validar
# ══════════════════════════════════════════════════════════════════════

@app.route("/auto-campaigns/upload-excel", methods=["POST"])
def auto_campaigns_upload_excel():
    """
    Recibe el Excel, enriquece con BQ, valida, guarda en cache.
    NO requiere campaign_id. Genera un upload_id temporal.
    """
    from services.excel_campaigns import excel_a_registros
    import uuid

    logger.info("[UPLOAD-1] Petición recibida en /auto-campaigns/upload-excel")

    # Limpiar cache expirado
    _clean_expired_cache()

    if bq_client is None:
        init_bigquery()

    if "file" not in request.files:
        logger.warning("[UPLOAD-2] Sin archivo")
        return jsonify({"success": False, "message": "No se envió archivo."}), 400

    file = request.files["file"]
    from wolkvox_filtros import normalizar_prefijo
    prefijo, error_prefijo = normalizar_prefijo(request.form.get("prefijo"))

    # "Duplicados del día": por defecto se excluyen los teléfonos ya cargados hoy.
    excluir_duplicados = str(request.form.get("excluir_duplicados", "1")).strip() != "0"
    logger.info(
        f"[UPLOAD-2] Archivo: {file.filename} | Prefijo: {prefijo} | "
        f"excluir duplicados: {excluir_duplicados}"
    )

    if not file or not file.filename:
        return jsonify({"success": False, "message": "Archivo vacío."}), 400

    if not file.filename.lower().endswith((".xlsx", ".xls")):
        return jsonify({"success": False, "message": "Debe ser .xlsx o .xls"}), 400

    if error_prefijo:
        return jsonify({"success": False, "message": error_prefijo}), 400

    try:
        logger.info("[UPLOAD-3] Procesando Excel...")
        registros = excel_a_registros(file, prefijo, bq_client)

        logger.info(f"[UPLOAD-4] Aplicando validaciones a {len(registros)} registros...")
        validacion = validar_consulta_wolkvox(
            excluir_duplicados=excluir_duplicados,
            rows_override=registros,
        )

        # Guardar en cache con upload_id temporal
        upload_id = str(uuid.uuid4())
        _EXCEL_CACHE[upload_id] = {
            "registros": validacion["registros_validos"],
            "prefijo": prefijo,
            "excluir_duplicados": excluir_duplicados,
            "expires": datetime.now(COLOMBIA_TZ) + timedelta(hours=1),
        }

        logger.info(
            f"[UPLOAD-5] Validación OK: "
            f"total={validacion['total_consulta']} | "
            f"válidos={validacion['validos']} | "
            f"inválidos={validacion['invalidos']} | "
            f"lista_negra={validacion['lista_negra']} | "
            f"duplicados={validacion['duplicados']} | "
            f"a_enviar={validacion['a_enviar']} | "
            f"upload_id={upload_id}"
        )

        return jsonify({
            "success": True,
            "upload_id": upload_id,
            "total_consulta": validacion["total_consulta"],
            "validos": validacion["validos"],
            "invalidos": validacion["invalidos"],
            "duplicados": validacion["duplicados"],
            "lista_negra": validacion["lista_negra"],
            "filtro_cartera": validacion["filtro_cartera"],
            "filtro_cartera_texto": validacion["filtro_cartera_texto"],
            "a_enviar": validacion["a_enviar"],
            "excluir_duplicados": excluir_duplicados,
        })

    except ValueError as ve:
        logger.warning(f"[UPLOAD-ERROR] {ve}")
        return jsonify({"success": False, "message": str(ve)}), 400
    except Exception as exc:
        logger.exception("[UPLOAD-ERROR] Error procesando Excel")
        return jsonify({"success": False, "message": f"Error: {exc}"}), 500


# ══════════════════════════════════════════════════════════════════════
# ENDPOINT: Enviar Excel a Wolkvox (con datos del form)
# ══════════════════════════════════════════════════════════════════════

@app.route("/auto-campaigns/load-excel-wkv", methods=["POST"])
def auto_campaigns_load_excel_wkv():
    """
    Recibe upload_id + datos del form. Envía a Wolkvox con Cargue_Wolkvox.
    NO usa AutoCampaign. Arma un CampaignWrapper temporal.
    """
    from auto_campaign_executor import _get_token, _get_base_url_wolkvox

    logger.info("[SEND-1] Petición de envío recibida")

    data = request.get_json(silent=True) or {}
    upload_id = data.get("upload_id")
    wolkvox_campaign_id = (data.get("wolkvox_campaign_id") or "").strip()
    server_name = (data.get("server_name") or "").strip()
    campaign_type = (data.get("campaign_type") or "predictive").strip()
    nombre = " ".join(str(data.get("nombre") or "").split())[:120]

    # Validaciones
    if not upload_id:
        return jsonify({"success": False, "message": "upload_id es obligatorio."}), 400
    if not nombre:
        return jsonify({"success": False, "message": "Escribe el nombre de la carga."}), 400
    if not wolkvox_campaign_id:
        return jsonify({"success": False, "message": "Campaign ID es obligatorio."}), 400
    if not server_name:
        return jsonify({"success": False, "message": "Servidor es obligatorio."}), 400

    logger.info(
        f"[SEND-2] Datos: upload_id={upload_id} | "
        f"campaign_id={wolkvox_campaign_id} | "
        f"server={server_name} | tipo={campaign_type}"
    )

    # Recuperar del cache
    cache = _EXCEL_CACHE.get(upload_id)
    if not cache:
        logger.warning(f"[SEND-3] upload_id={upload_id} no encontrado en cache")
        return jsonify({"success": False, "message": "Excel no cargado o expiró."}), 400

    if cache["expires"] < datetime.now(COLOMBIA_TZ):
        logger.warning(f"[SEND-3] upload_id={upload_id} expiró")
        _EXCEL_CACHE.pop(upload_id, None)
        return jsonify({"success": False, "message": "El Excel expiró. Vuelve a subirlo."}), 400

    registros = cache["registros"]
    logger.info(f"[SEND-4] {len(registros)} registros recuperados del cache")

    if not registros:
        return jsonify({"success": False, "message": "Sin registros para enviar."}), 400

    saludo, error_saludo = _saludo_para_carga(data.get("saludo_id"))
    if error_saludo:
        return jsonify({"success": False, "message": error_saludo}), 400

    # Obtener token del servidor
    token = _get_token_desde_server(server_name)
    if not token:
        logger.warning(f"[SEND-5] Sin token para {server_name}")
        return jsonify({"success": False, "message": f"Sin token para {server_name}."}), 400

    try:
        # Armar un CampaignWrapper temporal (como hace el scanner)
        class CampaignWrapper:
            pass

        campaign = CampaignWrapper()
        campaign.id = 0   # no aplica
        # Nombre en el log y en WolkvoxLog (pestaña Positivos): el que se escribió,
        # más la campaña y el prefijo con que se enriqueció.
        campaign.name = f"{nombre} · Excel {wolkvox_campaign_id} · {cache.get('prefijo', '')}".strip(" ·")
        campaign.bigquery_query = ""   # no aplica
        campaign.wolkvox_campaign_id = wolkvox_campaign_id
        campaign.server_name = server_name
        campaign.campaign_type = campaign_type

        logger.info(f"[SEND-6] Enviando {len(registros)} registros a Wolkvox...")

        # Enviar reutilizando Cargue_Wolkvox con rows_override
        resultado = Cargue_Wolkvox(
            campaign,
            token,
            # Lo elegido al enriquecer (por defecto excluir).
            excluir_duplicados=cache.get("excluir_duplicados", True) is not False,
            rows_override=registros,
            # Igual que las recurrentes: detener → limpiar → cargar.
            detener_antes_de_limpiar=True,
            saludo=saludo,
        )

        logger.info(f"[SEND-7] Envío OK: {resultado.get('records_sent')} enviados")

        # Limpiar cache
        _EXCEL_CACHE.pop(upload_id, None)
        logger.info(f"[SEND-8] Cache limpiado para upload_id={upload_id}")

        return jsonify(resultado)

    except Exception as e:
        logger.exception("[SEND-ERROR] Error en el envío")
        return jsonify({"success": False, "message": str(e)}), 500





# ==================== GASTOS WOLKVOX ====================
# Ver gastos_wolkvox.py: consumo diario por servidor guardado en
# ConsumoWolkvoxDia; la pestaña suma el mes y lo multiplica por TarifaWolkvox.

_gastos_lock = _threading.Lock()
_gastos_estado = {"corriendo": False, "mensaje": "", "inicio": None, "fin": None, "ok": None}


def _tarifas_wolkvox():
    """Tarifas guardadas; la primera vez siembra gastos_wolkvox.ITEMS_DEFECTO."""
    from database import TarifaWolkvox
    from gastos_wolkvox import ITEMS_DEFECTO
    if TarifaWolkvox.query.count() == 0:
        for orden, it in enumerate(ITEMS_DEFECTO):
            db.session.add(TarifaWolkvox(clave=it["clave"], nombre=it["nombre"], fuente=it["fuente"],
                                         cantidad=it["cantidad"], valor=it["valor"], orden=orden))
        db.session.commit()
    return [t.a_dict() for t in TarifaWolkvox.query.order_by(TarifaWolkvox.orden).all()]


def _guardar_consumo_dia(fecha):
    """Trae y guarda (reemplaza) el consumo de un día en cada servidor."""
    import gastos_wolkvox as _gw
    from database import ConsumoWolkvoxDia
    from servers import get_server
    from modo_prueba import es_copia_prueba
    errores = []
    for nombre, _etiqueta in _gw.SERVIDORES:
        try:
            servidor = get_server(nombre)
            if not servidor:
                raise _gw.ErrorConsumo("no está en config.json")
            datos, detalle = _gw.consumo_dia_con_detalle(servidor, fecha, requests.get)
        except Exception as e:
            errores.append(f"{nombre} {fecha}: {e}")
            continue
        # TTS y ASR por llamada: costo exacto por llamada en el tablero de robots
        if not es_copia_prueba():
            try:
                _gw.subir_detalle_bq(get_bigquery_client(), fecha, nombre, detalle)
            except Exception as e:
                errores.append(f"{nombre} {fecha}: detalle por llamada a BigQuery: {e}")
        fila = ConsumoWolkvoxDia.query.filter_by(fecha=fecha, servidor=nombre).first()
        if not fila:
            fila = ConsumoWolkvoxDia(fecha=fecha, servidor=nombre)
            db.session.add(fila)
        for campo, valor in datos.items():
            setattr(fila, campo, valor)
        fila.actualizado_en = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
        db.session.commit()
    return errores


def _sincronizar_gastos(mes, incluir_hoy=False, repetir_ayer=False):
    """Guarda los días cerrados del mes que falten (y si se pide, ayer y hoy otra vez)."""
    import gastos_wolkvox as _gw
    from database import ConsumoWolkvoxDia
    hoy = datetime.now(COLOMBIA_TZ).date()
    ayer = (hoy - timedelta(days=1)).isoformat()
    por_dia = {}
    for f in ConsumoWolkvoxDia.query.filter(ConsumoWolkvoxDia.fecha.like(f"{mes}-%")).all():
        por_dia.setdefault(f.fecha, set()).add(f.servidor)
    servidores = {n for n, _ in _gw.SERVIDORES}
    guardados = {d for d, s in por_dia.items() if servidores <= s}
    dias = _gw.dias_pendientes(mes, guardados, hoy)
    if repetir_ayer and ayer.startswith(mes) and ayer not in dias:
        dias.append(ayer)
    if incluir_hoy and hoy.isoformat().startswith(mes):
        dias.append(hoy.isoformat())
    errores = []
    for i, fecha in enumerate(dias, 1):
        _gastos_estado["mensaje"] = f"Consultando {fecha} ({i}/{len(dias)})…"
        errores += _guardar_consumo_dia(fecha)
    return dias, errores


def _subir_gastos_bq(mes):
    """Sube a BigQuery los costos diarios del mes (tablero de robots en Looker)."""
    from modo_prueba import es_copia_prueba
    import gastos_wolkvox as _gw
    from database import ConsumoWolkvoxDia
    if es_copia_prueba():
        return 0
    filas = [f.a_dict() for f in ConsumoWolkvoxDia.query.filter(ConsumoWolkvoxDia.fecha.like(f"{mes}-%")).all()]
    return _gw.subir_costos_bq(get_bigquery_client(), _gw.filas_costos_bq(filas, _tarifas_wolkvox()))


def _gastos_hilo(mes, incluir_hoy, repetir_ayer, origen):
    try:
        with app.app_context():
            try:
                dias, errores = _sincronizar_gastos(mes, incluir_hoy, repetir_ayer)
                try:
                    _subir_gastos_bq(mes)
                except Exception as e:
                    errores.append(f"subida a BigQuery: {e}")
            finally:
                db.session.remove()
        if errores:
            mensaje = f"{len(dias)} día(s) consultados, {len(errores)} con error: " + "; ".join(errores[:5])
            log_task(f"⚠️ Gastos Wolkvox ({origen}) {mes}: {mensaje}", level="WARNING")
        else:
            mensaje = f"{len(dias)} día(s) actualizados." if dias else "El mes ya estaba completo."
            log_task(f"💰 Gastos Wolkvox ({origen}) {mes}: {mensaje}")
        _gastos_estado.update(ok=not errores, mensaje=mensaje)
    except Exception as e:
        logger.exception("Error actualizando gastos Wolkvox")
        _gastos_estado.update(ok=False, mensaje=f"Error: {e}")
    finally:
        _gastos_estado.update(corriendo=False, fin=datetime.now(COLOMBIA_TZ).strftime("%H:%M:%S"))
        _gastos_lock.release()


def _lanzar_gastos(mes, incluir_hoy=False, repetir_ayer=False, origen="manual"):
    """Corre la sincronización en un hilo. False si ya hay una en curso."""
    if not _gastos_lock.acquire(blocking=False):
        return False
    _gastos_estado.update(corriendo=True, ok=None, fin=None, mensaje="Iniciando…",
                          inicio=datetime.now(COLOMBIA_TZ).strftime("%H:%M:%S"))
    _threading.Thread(target=_gastos_hilo, args=(mes, incluir_hoy, repetir_ayer, origen), daemon=True).start()
    return True


def gastos_wolkvox_diario():
    """Tarea diaria: ayer (siempre se vuelve a pedir) y los días que falten de su mes."""
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return
    ayer = datetime.now(COLOMBIA_TZ).date() - timedelta(days=1)
    _lanzar_gastos(ayer.strftime("%Y-%m"), repetir_ayer=True, origen="diario")


def gastos_wolkvox_arranque():
    """Al arrancar solo completa los días que falten del mes (no repite ninguno)."""
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return
    ayer = datetime.now(COLOMBIA_TZ).date() - timedelta(days=1)
    _lanzar_gastos(ayer.strftime("%Y-%m"), origen="arranque")


scheduler.add_job(
    gastos_wolkvox_diario,
    trigger=CronTrigger(hour=6, minute=0, timezone=COLOMBIA_TZ),
    id="gastos_wolkvox_diario",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=3600,
)
scheduler.add_job(
    gastos_wolkvox_arranque,
    trigger=DateTrigger(run_date=datetime.now(COLOMBIA_TZ) + timedelta(minutes=2)),
    id="gastos_wolkvox_arranque",
    replace_existing=True,
)


# ========== TABLERO ROBOTS ==========
# Ver tablero_robots.py: lee Robot_Saludo_Dia, que bigquery_processor regenera
# en cada actualización del embudo (botón, 10:46, 18:05 y 06:30). Los datos se
# guardan hasta que la tabla cambia: cada pedido revisa su fecha de
# modificación (metadatos, menos de un segundo). ?refrescar=1 fuerza la lectura.
_tablero_robots_cache = {"datos": None, "hora": None, "modificada": None}
_TABLERO_ROBOTS_TTL = timedelta(minutes=10)  # solo si no se puede leer la fecha de la tabla


@app.route("/tablero-robots")
def tablero_robots_pagina():
    return render_template("tablero_robots.html")


@app.route("/api/tablero-robots/datos")
def tablero_robots_datos():
    import tablero_robots as _tr
    ahora = datetime.now(COLOMBIA_TZ)
    cache = _tablero_robots_cache
    try:
        client = get_bigquery_client()
        modificada = _tr.ultima_modificacion(client)
        vigente = cache["datos"] is not None and modificada == cache["modificada"]
    except Exception as e:
        logger.warning(f"Tablero robots: no se pudo leer la fecha de la tabla ({e}); se usa la caché de 10 minutos")
        client, modificada = None, None
        vigente = cache["datos"] is not None and ahora - cache["hora"] < _TABLERO_ROBOTS_TTL
    if not vigente or request.args.get("refrescar") == "1":
        try:
            cache["datos"] = _tr.datos_tablero(client or get_bigquery_client(), ahora)
            cache["hora"], cache["modificada"] = ahora, modificada
            if modificada:
                cache["datos"]["actualizado"] = modificada.astimezone(COLOMBIA_TZ).strftime("%d/%m/%Y %H:%M")
        except Exception as e:
            logger.exception("Error leyendo datos del tablero de robots")
            return jsonify({"error": f"No se pudieron leer los datos de BigQuery: {e}"}), 500
    return jsonify(cache["datos"])


# ========== WHATSAPP › TABLERO ==========
# Ver whatsapp_tablero.py: WhatsApp en dos frentes (NOX y TeleAmigo) y el global,
# por día, operador, frente y asesor, más las conversaciones de TeleAmigo.
# El cálculo lee ~8 GB y tarda ~30 s: se guarda en memoria y en
# cache/whatsapp_tablero.json (sobrevive a reinicios) y se rehace solo si
# qnt_GestionOportunidad cambió y el cálculo tiene más de 15 minutos.
# ?refrescar=1 lo rehace si tiene más de 2 minutos. La respuesta va comprimida.
_whatsapp_tablero_cache = {"datos": None, "hora": None, "modificada": None}
_whatsapp_tablero_lock = _threading.Lock()
_WHATSAPP_TABLERO_VIGENCIA = timedelta(minutes=15)
_WHATSAPP_TABLERO_MIN_REFRESCO = timedelta(minutes=2)


@app.route("/whatsapp/tablero")
def whatsapp_tablero_pagina():
    return render_template("whatsapp/tablero.html")


@app.route("/api/whatsapp/tablero/datos")
def whatsapp_tablero_datos():
    import gzip as _gzip
    from flask import Response as _Response
    import whatsapp_tablero as _wt
    ahora = datetime.now(COLOMBIA_TZ)
    cache = _whatsapp_tablero_cache
    with _whatsapp_tablero_lock:  # un solo cálculo a la vez (~8 GB)
        if cache["datos"] is None:
            guardado = _wt.leer_cache()
            if guardado and guardado.get("_hora") and guardado.get("version") == _wt.VERSION:
                cache["datos"] = guardado
                cache["hora"] = datetime.fromisoformat(guardado["_hora"])
                cache["modificada"] = guardado.get("_modificada")
        try:
            client = get_bigquery_client()
            m = _wt.ultima_modificacion(client)
            modificada = m.isoformat() if m else None
        except Exception as e:
            logger.warning(f"Tablero WhatsApp: no se pudo leer la fecha de qnt_GestionOportunidad ({e})")
            client, modificada = None, cache["modificada"]
        edad = ahora - cache["hora"] if cache["hora"] else None
        if cache["datos"] is None or cache["datos"].get("version") != _wt.VERSION:
            rehacer = True
        elif request.args.get("refrescar") == "1":
            rehacer = edad >= _WHATSAPP_TABLERO_MIN_REFRESCO
        else:
            rehacer = modificada != cache["modificada"] and edad >= _WHATSAPP_TABLERO_VIGENCIA
        if rehacer:
            try:
                datos = _wt.datos_tablero(client or get_bigquery_client(), ahora)
                datos["_hora"], datos["_modificada"] = ahora.isoformat(), modificada
                if modificada:
                    datos["actualizado"] = datetime.fromisoformat(modificada).astimezone(COLOMBIA_TZ).strftime("%d/%m/%Y %H:%M")
                cache["datos"], cache["hora"], cache["modificada"] = datos, ahora, modificada
                try:
                    _wt.guardar_cache(datos)
                except OSError as e:
                    logger.warning(f"Tablero WhatsApp: no se pudo guardar la caché en disco ({e})")
            except Exception as e:
                logger.exception("Error leyendo datos del tablero de WhatsApp")
                if cache["datos"] is None:
                    return jsonify({"error": f"No se pudieron leer los datos de BigQuery: {e}"}), 500
        cuerpo = json.dumps(cache["datos"], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if "gzip" in (request.headers.get("Accept-Encoding") or ""):
        resp = _Response(_gzip.compress(cuerpo, 5), mimetype="application/json")
        resp.headers["Content-Encoding"] = "gzip"
        return resp
    return _Response(cuerpo, mimetype="application/json")


# ========== CONTACTO ==========
# Ver contacto.py: contacto único del mes por tipo (Nuevo_Localizado,
# Contacto_Mes, Recontacto_Mes), gráficas de contacto/cierres/recaudo,
# clientes por estado de localización y alertas. Los datos se guardan en
# caché (10 min el mes en curso; ?refrescar=1 fuerza la lectura).
# Fotos diarias en Temporal.Contacto_Foto_Diaria: al arrancar se completan los
# días que falten del mes y a las 23:55 se toma la del día.

@app.route("/contacto/diario")
def contacto_diario_pagina():
    return render_template("contacto/diario.html")


@app.route("/contacto/graficas")
def contacto_graficas_pagina():
    return render_template("contacto/graficas.html")


@app.route("/contacto/clientes")
def contacto_clientes_pagina():
    return render_template("contacto/clientes.html")


@app.route("/contacto/alertas")
def contacto_alertas_pagina():
    return render_template("contacto/alertas.html")


def _contacto_mes_pedido(hoy):
    import contacto as _ct
    mes = (request.args.get("mes") or "").strip()
    meses = _ct.meses_del_anio(hoy)
    return mes if mes in meses else _ct.mes_de(hoy)


def _contacto_operadores(filas):
    pares = sorted({(f["g"], f["o"]) for f in filas if f.get("o")})
    return [{"grupo": g, "operador": o} for g, o in pares]


def _contacto_series(client, hoy, refrescar=False):
    """Filas (m, d, o, g, v) y eje de cada KPI de las gráficas del año:
    contacto, cierres (Contactos/Cierres_Dias_Habiles), ventas = acuerdos del comité sin
    prohibidos (contacto.acuerdos_performance) y recaudo (día igual)."""
    import contacto as _ct
    meses = _ct.meses_del_anio(hoy)
    datos = dict(_ct.series_graficas(client, hoy, refrescar))
    datos["ventas"] = _ct.a_dia_habil(_ct.acuerdos_performance(client, hoy, refrescar))
    habiles = {m: len(_ct.dias_habiles(m)) for m in meses}
    salida = {}
    for kpi in ("contactos", "cierres", "ventas", "recaudo"):
        filas = datos[kpi]
        if kpi == "recaudo":
            # dia_igual ya viene alineado al cierre: todos los meses terminan en el mismo día.
            tope = max((int(f["d"]) for f in filas if f["d"] is not None), default=26)
            largos = {m: tope for m in habiles}
        else:
            largos = habiles
        salida[kpi] = (filas, largos)
    return salida


def _contacto_diario(client, mes, grupo, operador, ahora, refrescar=False):
    import contacto as _ct
    hoy = ahora.date()
    agg = _ct.agregado_mes(client, mes, hoy, refrescar)
    series = _contacto_series(client, hoy, refrescar)
    historico = series["contactos"][0]
    filas = _ct._filtrar(agg, grupo, operador)
    comp = _ct.comparativo(historico, mes, hoy, grupo, operador)
    # Dona de cumplimiento: contactos contra la meta del comité a la misma fecha (no contra el mes anterior).
    metas = _ct.metas_contacto(client, mes, hoy, refrescar)
    comp["meta"] = _ct.cumplimiento_meta(metas, comp["actual"], comp["fecha"], grupo, operador, hoy)
    # Nuevos localizados vs el histórico con los mismos días hábiles al cierre: solo por
    # Fecha_Primer_contacto del intradía, sin filtro de operador ni de pago (hesanchez 26/11/2026).
    from concurrent.futures import ThreadPoolExecutor
    meses_n = sorted(m for m in set(_ct.meses_del_anio(hoy)) | {_ct.mes_anterior(mes)} if m <= mes)
    with ThreadPoolExecutor(max_workers=6) as pool:
        f_meses = {m: pool.submit(_ct.nuevos_primer_contacto, client, m, hoy, refrescar) for m in meses_n}
        por_mes_n = {m: f.result() for m, f in f_meses.items()}
    nuevos_hist = _ct.nuevos_vs_historico(por_mes_n, mes, hoy, metas, grupo, operador)
    nuevos_grupo = _ct.por_grupo_tipo(_ct._filtrar(por_mes_n.get(mes, []), grupo, operador), "Nuevo_Localizado")
    ant = comp["anterior"]
    kpis_ant = None
    if ant["fecha"]:
        kpis_ant = _ct.kpis_mes([f for f in _ct._filtrar(_ct.agregado_mes(client, ant["mes"], hoy), grupo, operador)
                                 if f["f"] <= ant["fecha"]])
    kpis = _ct.kpis_mes(filas)
    grupos = _ct.por_grupo(historico, mes, hoy)
    hoy_prom = dia = None
    if mes == _ct.mes_de(hoy):
        # Los contactos de hoy salen del intradía: se comparan hasta la hora que trae, no la actual.
        hora = _ct.hora_corte(agg, hoy, ahora.hour)
        hoy_prom = _ct.hoy_vs_promedio(filas, hoy, hora, _ct.dias_habiles(mes))
        dia = {}
        for kpi, (filas_kpi, largos) in series.items():
            if kpi == "ventas":
                continue
            s = _ct.serie_grafica(filas_kpi, mes, largos, grupo, operador)
            if kpi == "contactos":
                # Mismo total que "Hoy vs lo que viene del mes": contactos de hoy (intradía) hasta esa hora.
                meses_dia = {m: _ct.agregado_mes(client, m, hoy) for m in {_ct.mes_anterior(mes), s["mejor"]} if m}
                meses_dia[mes] = agg
                dia[kpi] = _ct.contacto_dia_en_curso(meses_dia, mes, hoy, hora, s["mejor"], grupo, operador)
            else:
                dia[kpi] = _ct.dia_en_curso(filas_kpi, mes, largos, s["mejor"], grupo, operador, s["dia_actual"])
    # Detalle de los KPIs al pasar el mouse: días hábiles con su fecha y proyección
    # de cierre (contacto y recaudo), y nuevos localizados por grupo.
    filas_c, largos_c = series["contactos"]
    s_con = _ct.serie_grafica(filas_c, mes, largos_c, grupo, operador)
    cierre = {"dias": _ct.dias_y_proyeccion(filas_c, mes, s_con, grupo, operador),
              "contactos_actual": s_con["resumen"]["actual"],
              "contactos_proyeccion": s_con["resumen"]["proyeccion_total"]}
    if mes == _ct.mes_de(hoy):
        filas_r, largos_r = series["recaudo"]
        s_rec = _ct.serie_grafica(filas_r, mes, largos_r, grupo, operador)
        cierre.update(recaudo_actual=s_rec["resumen"]["actual"], recaudo_proyeccion=s_rec["resumen"]["proyeccion_total"])
    sh = _ct.resumen_semana_hora(_ct.semana_hora_mes(client, mes, hoy, refrescar), grupo, operador)
    sh_ant = _ct.resumen_semana_hora(_ct.semana_hora_mes(client, ant["mes"], hoy), grupo, operador)
    alertas = (_ct.alertas_diario(comp, grupos, hoy_prom, kpis, kpis_ant)
               + _ct.alertas_franjas(sh, sh_ant))
    return {
        "mes": mes, "meses": _ct.meses_del_anio(hoy), "grupos_lista": list(_ct.GRUPOS),
        "operadores": _contacto_operadores(agg),
        "tabla": _ct.tabla_diaria(filas), "kpis": kpis, "kpis_anterior": kpis_ant,
        "comparativo": comp, "por_grupo": grupos, "hoy": hoy_prom, "dia_en_curso": dia,
        "cierre": cierre, "nuevos_por_grupo": nuevos_grupo,
        "nuevos_historico": nuevos_hist,
        "semana_hora": sh, "semana_hora_anterior": sh_ant, "alertas": alertas,
        "intradia": _ct.hora_intradia(mes, hoy),
    }


def _contacto_graficas(client, mes_det, grupo, operador, ahora, refrescar=False):
    import contacto as _ct
    hoy = ahora.date()
    mes_actual = _ct.mes_de(hoy)
    datos = _contacto_series(client, hoy, refrescar)
    salida, para_tabla = {}, {}
    for kpi, (filas, largos) in datos.items():
        s = _ct.serie_grafica(filas, mes_actual, largos, grupo, operador)
        salida[kpi] = s
        para_tabla[kpi] = (filas, s["dia_actual"])
    operadores = _ct.tabla_operadores(para_tabla, mes_actual, grupo, operador)
    agg = _ct.agregado_mes(client, mes_det, hoy, refrescar)
    detalle = {}
    for f in _ct._filtrar(agg, grupo, operador):
        clave = (f["f"], f["g"], f["o"], f["t"])
        detalle[clave] = detalle.get(clave, 0) + f["n"]
    # Embudo del mes en curso contra el cierre del mes anterior, y recuperación de perdidos.
    emb_filas = _ct.embudo_mes(client, mes_actual, hoy, refrescar)
    emb = _ct.embudo(emb_filas, grupo, operador)
    emb_ant = _ct.embudo(_ct.embudo_mes(client, _ct.mes_anterior(mes_actual), hoy), grupo, operador)
    perdidos = _ct.perdidos_por_operador(emb_filas, grupo, operador)
    mes_prox = _ct.mes_menos(mes_actual, _ct.MESES_PARA_PERDERSE)
    todos = [f for filas, _ in datos.values() for f in filas] + agg
    resumenes = {k: v["resumen"] for k, v in salida.items() if k != "ventas"}
    por_fecha = _ct.tabla_por_fecha(_ct.kpis_por_fecha(client, hoy, refrescar), mes_actual, hoy, grupo, operador)
    return {
        "mes_actual": mes_actual, "mes_detalle": mes_det, "meses": _ct.meses_del_anio(hoy),
        "grupos_lista": list(_ct.GRUPOS), "operadores_lista": _contacto_operadores(todos),
        "graficas": salida, "operadores": operadores,
        "detalle": [{"f": k[0], "g": k[1], "o": k[2], "t": k[3], "n": n} for k, n in sorted(detalle.items())],
        "embudo": emb, "embudo_anterior": emb_ant, "perdidos": perdidos, "mes_proximos": mes_prox,
        "mes_anterior": _ct.mes_anterior(mes_actual), "por_fecha": por_fecha,
        "prohibidos": list(_ct.OPERADORES_PROHIBIDOS),
        "alertas": _ct.alertas_graficas(resumenes, operadores,
                                        {e: (emb[e], emb_ant[e]) for e in _ct.ESTADOS_INICIO},
                                        perdidos, mes_prox),
        # El mes en curso siempre se calcula aquí (kpis_por_fecha); el elegido en el detalle puede ser otro.
        "intradia": _ct.hora_intradia(mes_actual, hoy),
    }


def _contacto_clientes(client, mes, ahora, refrescar=False):
    import contacto as _ct
    hoy = ahora.date()
    filas = _ct.clientes_mes(client, mes, hoy, refrescar=refrescar)
    grupos = _ct.clientes_por_grupo(filas)
    # Mes anterior con las gestiones hasta el mismo número de días hábiles antes del cierre.
    ant = _ct.mes_anterior(mes)
    hab = _ct.dias_habiles(mes)
    restantes = len(hab) - _ct.posicion_habil(hab, min(hoy, _ct.fin_mes(mes)))
    fecha_ant = _ct.fecha_con_mismos_restantes(_ct.dias_habiles(ant), restantes)
    grupos_ant = []
    if fecha_ant:
        grupos_ant = _ct.clientes_por_grupo(_ct.clientes_mes(client, ant, hoy, hasta=fecha_ant))
    return {
        "mes": mes, "meses": _ct.meses_del_anio(hoy), "mes_anterior": ant,
        "fecha_anterior": fecha_ant.isoformat() if fecha_ant else None,
        "grupos": grupos, "grupos_anterior": grupos_ant,
        "alertas": _ct.alertas_clientes(grupos, grupos_ant),
        "intradia": _ct.hora_intradia(mes, hoy, de="clientes"),
    }


def _contacto_responder(construir):
    ahora = datetime.now(COLOMBIA_TZ)
    try:
        datos = construir(get_bigquery_client(), ahora)
    except Exception as e:
        logger.exception("Error leyendo datos de Contacto")
        return jsonify({"error": f"No se pudieron leer los datos de BigQuery: {e}"}), 500
    datos["actualizado"] = ahora.strftime("%d/%m/%Y %H:%M")
    return jsonify(datos)


def _contacto_filtros():
    return (request.args.get("grupo") or "").strip(), (request.args.get("operador") or "").strip(), \
        request.args.get("refrescar") == "1"


@app.route("/api/contacto/diario")
def contacto_diario_datos():
    grupo, operador, refrescar = _contacto_filtros()
    return _contacto_responder(lambda client, ahora: _contacto_diario(
        client, _contacto_mes_pedido(ahora.date()), grupo, operador, ahora, refrescar))


@app.route("/api/contacto/graficas")
def contacto_graficas_datos():
    grupo, operador, refrescar = _contacto_filtros()
    return _contacto_responder(lambda client, ahora: _contacto_graficas(
        client, _contacto_mes_pedido(ahora.date()), grupo, operador, ahora, refrescar))


def _inicio_mes(client, ahora, refrescar=False, corte=None, operacion=""):
    """Los cuadros del mes del Inicio (acuerdos, valor de los acuerdos, clientes
    con recaudo y recaudo; abajo contacto y nuevos localizados), cada uno vs el mes anterior y el mejor mes del año al
    mismo punto del mes, con lo que trajo cada día del mes para la minigráfica.
    operacion: texto de FiltroOperacion ('G:DIGITAL,O:QNT_COBRO', '' = todas): filtra
    cuadros, proyección y meta (jcdelgadillo 02/12/2026).
    Acuerdos, su valor (cuota 1), recaudo y contacto siguen las reglas del Looker
    del comité (contacto.inicio_comite); los clientes con recaudo, los pagos detrás
    de Recaudo_Dias_Habiles (contacto.sql_clientes_recaudo)."""
    import contacto as _ct
    from concurrent.futures import ThreadPoolExecutor
    hoy = ahora.date()
    # Mes del comité: mientras el mes nuevo no tenga metas, el Looker sigue en el anterior;
    # el Inicio también, comparado como si hoy fuera su último día (ref).
    mes = _ct.mes_comite(client, hoy, refrescar)
    ref = hoy if mes == _ct.mes_de(hoy) else _ct.fin_mes(mes)
    if corte is not None:
        # "Ver como el día": el Inicio como se veía al cierre del día `corte` (para comparar
        # la proyección de ese día con cómo cerró el mes).
        mes, ref = _ct.mes_de(corte), min(corte, hoy)
    meses = sorted(set(_ct.meses_del_anio(ref)) | {_ct.mes_anterior(mes)})
    # Las tres fuentes van en paralelo (antes una tras otra: ~24 s en frío).
    with ThreadPoolExecutor(max_workers=6) as pool:
        f_comite = pool.submit(_ct.inicio_comite, client, hoy, refrescar)
        f_clientes = pool.submit(_ct.clientes_recaudo_anio, client, hoy, refrescar)
        # Nuevos localizados del intradía: un agregado por mes (los cerrados quedan en caché 6 h).
        f_nuevos = {m: pool.submit(_ct.agregado_mes, client, m, hoy) for m in meses}
        comite, clientes = f_comite.result(), f_clientes.result()
        por_mes = {m: f.result() for m, f in f_nuevos.items()}
    # Catálogo del filtro: operaciones del año (acuerdos, recaudo, contacto, nuevos) con
    # los acuerdos del mes como cantidad; se arma antes de filtrar.
    catalogo = _ct.catalogo_operaciones(
        [{**f, "n": 0} for d in (comite["acuerdos"], comite["recaudo"], por_mes) for filas in d.values() for f in filas]
        + [{**f, "n": 0} for f in comite["contactos"]]
        + [f for f in comite["acuerdos"].get(mes, [])])
    if operacion:
        filtrar = lambda d: {m: _ct.filtrar_operacion(filas, operacion) for m, filas in d.items()}
        comite = {**comite, "acuerdos": filtrar(comite["acuerdos"]), "recaudo": filtrar(comite["recaudo"]),
                  "contactos": _ct.filtrar_operacion(comite["contactos"], operacion)}
        clientes, por_mes = filtrar(clientes), filtrar(por_mes)
    habiles = {m: len(_ct.dias_habiles(m)) for m in _ct.meses_del_anio(ref)}
    fuentes = {
        "acuerdos": (_ct.a_dia_habil(comite["acuerdos"]), habiles),
        "valor_acuerdos": (_ct.a_dia_habil_valor(comite["acuerdos"]), habiles),
        "clientes_recaudo": (_ct.a_dia_habil(clientes), habiles),
        "recaudo": (_ct.a_dia_habil(comite["recaudo"]), habiles),
    }
    hab_mes = _ct.dias_habiles(mes)
    pos_hoy = _ct.posicion_habil(hab_mes, ref)
    salida = {"mes": mes, "fin": _ct.fin_mes(mes).isoformat(), "comite_abierto": mes != _ct.mes_de(hoy),
              "restantes": len(hab_mes) - pos_hoy, "corte": comite.get("corte"),
              "catalogo": catalogo, "operacion": operacion}
    fecha_hoy = hab_mes[pos_hoy - 1].isoformat() if 1 <= pos_hoy <= len(hab_mes) else None
    dia_corte = pos_hoy if corte is not None else None
    series_cierre = {}

    def hasta_hoy(diario):
        # La minigráfica y su número llegan hasta el día de hoy (0 si aún no trae nada),
        # no hasta el último día con datos: "6" del sábado se leía como lo de hoy (09/11/2026).
        return diario + [0] * (pos_hoy - len(diario))

    for kpi, (filas, largos) in fuentes.items():
        s = _ct.serie_grafica(filas, mes, largos, dia_actual=dia_corte)
        dia = s["dia_actual"]
        salida[kpi] = {**_ct.comparar_con_meses(s["resumen"]["actual"], _ct.puntos_al_mismo_dia(s["series"], dia), mes),
                       "diario": hasta_hoy(_ct.diario_de_acumulado(s["series"].get(mes) or [])),
                       "fecha": fecha_hoy}
        series_cierre[kpi] = (filas, largos, s)
    # Contacto como "Primer contacto en el mes" del comité (Contactos_Dias_Habiles_2,
    # cruce en el último día hábil con dato).
    comp = _ct.comparativo(comite["contactos"], mes, ref)
    s_con = _ct.serie_grafica(comite["contactos"], mes, habiles, dia_actual=dia_corte)
    salida["contacto"] = {"actual": comp["actual"], "anterior": comp["anterior"], "mejor": comp["mejor_mismo_punto"],
                          "diario": hasta_hoy(_ct.diario_de_acumulado(s_con["series"].get(mes) or [])), "fecha": fecha_hoy}
    series_cierre["contacto"] = (comite["contactos"], habiles, s_con)
    salida["nuevos"] = _ct.nuevos_comparados(por_mes, mes, ref)
    salida["nuevos"].update(diario=hasta_hoy(salida["nuevos"]["diario"]), fecha=fecha_hoy)
    filas_nuevos = _ct.a_dia_habil({m: [f for f in filas if f["t"] == "Nuevo_Localizado"] for m, filas in por_mes.items()})
    series_cierre["nuevos"] = (filas_nuevos, habiles, _ct.serie_grafica(filas_nuevos, mes, habiles, dia_actual=dia_corte))

    # Cierre proyectado por los días que quedan (jcdelgadillo 02/12/2026), todos los días
    # hábiles con el mismo peso, contra el cierre real del mes anterior / mejor mes y la meta.
    # El día en curso no entra al ritmo (va a medias); con `corte` ese día ya está cerrado.
    hoy_en_curso = corte is None and ref == hoy and hoy in hab_mes
    dias_cerrados = pos_hoy - (1 if hoy_en_curso else 0)
    metas = _ct.metas_mes_inicio(client, mes, hoy, refrescar, operacion)
    meta_de = {"recaudo": "recaudo", "acuerdos": "acuerdos", "contacto": "contacto", "nuevos": "nuevos"}
    for kpi, (filas, largos, s) in series_cierre.items():
        cierres = {m: v[-1] for m, v in s["series"].items() if v and m != mes}
        cierre = _ct.proyeccion_cierre(s["series"].get(mes) or [], dias_cerrados, len(hab_mes), cierres, mes,
                                       metas.get(meta_de.get(kpi)), s["resumen"]["proyeccion_total"])
        if corte is not None:
            # Cómo cerró de verdad, para ver qué tan bien proyectaba ese día.
            completa = _ct.serie_grafica(filas, mes, largos)["series"].get(mes) or []
            cierre["real"] = completa[-1] if completa and mes < _ct.mes_de(hoy) else None
        salida[kpi]["cierre"] = cierre
    salida["dias_cerrados"], salida["dias_mes"], salida["simulado"] = dias_cerrados, len(hab_mes), \
        corte.isoformat() if corte else None
    return salida


@app.route("/api/inicio/mes")
def inicio_mes_datos():
    refrescar = request.args.get("refrescar") == "1"
    corte = None
    if request.args.get("corte"):
        try:
            corte = datetime.strptime(request.args["corte"], "%Y-%m-%d").date()
        except ValueError:
            return jsonify({"error": "Fecha de corte inválida (AAAA-MM-DD)."}), 400
    operacion = (request.args.get("operacion") or "").strip()
    return _contacto_responder(lambda client, ahora: _inicio_mes(client, ahora, refrescar, corte, operacion))


_INICIO_KPIS = ("acuerdos", "valor_acuerdos", "clientes_recaudo", "recaudo", "contacto", "nuevos")


def _inicio_desglose(client, ahora, kpi, desde, hasta, operacion, parte="", refrescar=False):
    """Desglose de un cuadro de "El mes" (al hacer clic en él): por hora, por día y
    share por operación entre desde y hasta, filtrado por operación. Por día y por
    operación usan las mismas filas del cuadro (cuadran con él; ya están en memoria
    por el Inicio); la hora sale de contacto.horas_mes (acuerdos, recaudo, clientes)
    o de las filas de Contacto (contacto, nuevos localizados).
    parte: "dia" (día y share, al instante), "hora" (solo por_hora: puede ir a
    BigQuery) o "" (las dos). La página pide las dos partes por separado para pintar
    primero lo que ya está y no esperar la hora."""
    import contacto as _ct
    from concurrent.futures import ThreadPoolExecutor
    hoy = ahora.date()
    meses = sorted({(desde + timedelta(days=i)).strftime("%Y-%m") for i in range((hasta - desde).days + 1)})
    solo_mes_actual = meses == [_ct.mes_de(hoy)]
    campo = "valor" if kpi == "valor_acuerdos" else "n"

    def por_mes(fn):
        # Un mes por hilo (cada uno con su caché): un rango de 3 meses no espera 3 veces.
        with ThreadPoolExecutor(max_workers=max(1, min(len(meses), 4))) as ex:
            return list(ex.map(fn, meses))

    def filas_dia():
        if kpi in ("acuerdos", "valor_acuerdos", "recaudo"):
            datos = _ct.inicio_comite(client, hoy)["acuerdos" if kpi != "recaudo" else "recaudo"]
            return [f for mes in meses for f in datos.get(mes, [])]
        if kpi == "clientes_recaudo":
            datos = _ct.clientes_recaudo_anio(client, hoy)
            return [f for mes in meses for f in datos.get(mes, [])]
        if kpi == "contacto":
            return [{"f": f["f"], "g": f["g"], "o": f["o"], "n": f["v"]}
                    for f in _ct.inicio_comite(client, hoy)["contactos"] if f["m"] in meses and f.get("f")]
        return [f for filas in por_mes(lambda m: _ct.agregado_mes(client, m, hoy)) for f in filas
                if f["t"] == "Nuevo_Localizado"]

    def filas_hora():
        if kpi in ("acuerdos", "valor_acuerdos"):
            return [f for h in por_mes(lambda m: _ct.horas_mes(client, m, hoy, refrescar)) for f in h["acuerdos"]]
        if kpi in ("recaudo", "clientes_recaudo"):
            if not solo_mes_actual:
                return None
            return _ct.horas_mes(client, meses[0], hoy, refrescar)["recaudo" if kpi == "recaudo" else "clientes"]
        tipos = ("Contacto_Mes", "Nuevo_Localizado") if kpi == "contacto" else ("Nuevo_Localizado",)
        return [f for filas in por_mes(lambda m: _ct.agregado_mes(client, m, hoy)) for f in filas if f["t"] in tipos]

    notas = {
        "acuerdos": "Por hora: hora en que se creó el acuerdo.",
        "valor_acuerdos": "Por hora: hora en que se creó el acuerdo.",
        "recaudo": ("Por hora: hora del pago en MySql (puede diferir un poco del total del día)." if solo_mes_actual
                    else "La hora del pago solo está para el mes en curso."),
        "clientes_recaudo": ("Por hora: hora del primer pago del cliente en el mes (MySql)." if solo_mes_actual
                             else "La hora del pago solo está para el mes en curso."),
        "contacto": "Por hora: hora de la gestión de primer contacto del mes (sin operadores prohibidos); "
                    "puede diferir un poco del total del comité.",
    }.get(kpi)
    base = {"kpi": kpi, "desde": desde.isoformat(), "hasta": hasta.isoformat(), "operacion": operacion,
            "notas": [notas] if notas else [], "minimo": f"{hoy.year}-01-01", "hoy": hoy.isoformat()}
    if parte == "hora":
        return {**base, "por_hora": _ct.desglose([], filas_hora(), desde, hasta, operacion, campo)["por_hora"]}
    if parte == "dia":
        dia, hora = filas_dia(), None
    else:
        with ThreadPoolExecutor(max_workers=2) as ex:
            f_dia, f_hora = ex.submit(filas_dia), ex.submit(filas_hora)
            dia, hora = f_dia.result(), f_hora.result()
    datos = _ct.desglose(dia, hora, desde, hasta, operacion, campo)
    if parte == "dia":
        datos.pop("por_hora")
    en_rango = [f for f in dia if f.get("f") and desde.isoformat() <= f["f"][:10] <= hasta.isoformat()]
    return {**base, **datos, "catalogo": _ct.catalogo_operaciones(en_rango, campo)}


@app.route("/api/inicio/desglose")
def inicio_desglose_datos():
    import contacto as _ct
    kpi = request.args.get("kpi") or ""
    if kpi not in _INICIO_KPIS:
        return jsonify({"error": "Cuadro desconocido."}), 400
    hoy = datetime.now(COLOMBIA_TZ).date()
    try:
        desde = datetime.strptime(request.args.get("desde") or _ct.inicio_mes(_ct.mes_de(hoy)).isoformat(), "%Y-%m-%d").date()
        hasta = datetime.strptime(request.args.get("hasta") or hoy.isoformat(), "%Y-%m-%d").date()
    except ValueError:
        return jsonify({"error": "Fecha inválida (AAAA-MM-DD)."}), 400
    hasta = min(hasta, hoy)
    desde = max(desde, hoy.replace(month=1, day=1))
    if desde > hasta:
        return jsonify({"error": "La fecha desde es posterior a la fecha hasta."}), 400
    operacion = (request.args.get("operacion") or "").strip()
    parte = request.args.get("parte") or ""
    if parte not in ("", "dia", "hora"):
        return jsonify({"error": "parte debe ser dia u hora."}), 400
    refrescar = request.args.get("refrescar") == "1"
    return _contacto_responder(lambda client, ahora: _inicio_desglose(
        client, ahora, kpi, desde, hasta, operacion, parte, refrescar))


@app.route("/api/contacto/clientes")
def contacto_clientes_datos():
    _, _, refrescar = _contacto_filtros()
    return _contacto_responder(lambda client, ahora: _contacto_clientes(
        client, _contacto_mes_pedido(ahora.date()), ahora, refrescar))


# ─── Intensidad a la venta (intensidad_venta.py, docs/performance.md; bcrodriguez 11/12/2026) ──
@app.route("/contacto/intensidad")
def contacto_intensidad_pagina():
    return render_template("contacto/intensidad.html")


def _intensidad_args(hoy):
    """(mes de referencia, mes en curso, grupo, operador). Referencia: un mes cerrado con foto
    diaria (desde 2026-10); por defecto el anterior."""
    import contacto as _ct
    actual = _ct.mes_de(hoy)
    cerrados = [m for m in _ct.meses_del_anio(hoy) if "2026-10" <= m < actual]
    if not cerrados:
        cerrados = [_ct.mes_anterior(actual)]
    ref = (request.args.get("ref") or "").strip()
    grupo, operador, _ = _contacto_filtros()
    return (ref if ref in cerrados else cerrados[-1]), actual, cerrados, grupo, operador


def _intensidad_datos(client, ahora, refrescar=False):
    import intensidad_venta as _iv
    hoy = ahora.date()
    ref, actual, cerrados, grupo, operador = _intensidad_args(hoy)
    filas_ref = _iv.agregado(client, ref, hoy, refrescar)
    filas_act = _iv.agregado(client, actual, hoy, refrescar)
    pares = sorted({(f["g"], f["o"]) for f in filas_ref + filas_act if f.get("o")})
    return {"ref": ref, "mes": actual, "refs": cerrados, "grupo": grupo, "operador": operador,
            "operadores": [{"grupo": g, "operador": o} for g, o in pares],
            "resumen": _iv.analizar(filas_ref, filas_act, grupo, operador),
            "por_operador": _iv.por_operador(filas_ref, filas_act, grupo)}


@app.route("/api/contacto/intensidad")
def contacto_intensidad_datos():
    refrescar = request.args.get("refrescar") == "1"
    return _contacto_responder(lambda client, ahora: _intensidad_datos(client, ahora, refrescar))


@app.route("/api/contacto/intensidad/clientes.xlsx")
def contacto_intensidad_excel():
    """Contactados del mes SIN acuerdo, con cuartil y barridos que faltan para la meta (sin
    teléfonos ni fallecidos). q = 1..4 o vacío (todos). Se registra como descarga."""
    import intensidad_venta as _iv
    ahora = datetime.now(COLOMBIA_TZ)
    q = (request.args.get("q") or "").strip()
    if q not in ("", "1", "2", "3", "4"):
        return jsonify({"error": "Cuartil no válido"}), 400
    try:
        client = get_bigquery_client()
        datos = _intensidad_datos(client, ahora)
        res = datos["resumen"]
        rango = next(([d, h] for k, d, h in res["rangos"] if str(k) == q), [None, None]) if q else [None, None]
        if q and rango[0] is None:
            return jsonify({"error": "Ese cuartil no existe para el filtro elegido"}), 400
        # El último cuartil incluye a los que ya pasaron su tope (cuartil_de los manda al más cercano).
        hasta_b = None if q and int(q) == res["rangos"][-1][0] else rango[1]
        desde_b = None if q and int(q) == res["rangos"][0][0] else rango[0]
        intradia, rebanca, hasta = _iv.tablas_y_corte(client, datos["mes"], ahora.date())
        import contacto as _ct
        filas = _ct._filas(client, _iv.sql_detalle(intradia, rebanca, datos["mes"], hasta, datos["grupo"],
                                                   datos["operador"], desde_b, hasta_b))
        contenido = _iv.excel(filas, res, q)
    except Exception as e:
        logger.exception("Intensidad a la venta: no se pudo descargar")
        return jsonify({"error": f"No se pudo descargar: {e}"}), 500
    nombre = re.sub(r"[^\w\-]+", "_", "_".join(x for x in ["intensidad", datos["mes"], datos["grupo"], datos["operador"],
                                                             f"Q{q}" if q else "todos"] if x))
    return send_file(io.BytesIO(contenido), as_attachment=True, download_name=nombre[:120] + ".xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.route("/api/contacto/alertas")
def contacto_alertas_datos():
    import contacto as _ct

    def construir(client, ahora):
        mes = _ct.mes_de(ahora.date())
        secciones = {}
        for nombre, fn in (("Diario", lambda: _contacto_diario(client, mes, "", "", ahora)),
                           ("Gráficas", lambda: _contacto_graficas(client, mes, "", "", ahora)),
                           ("Clientes", lambda: _contacto_clientes(client, mes, ahora))):
            try:
                secciones[nombre] = fn()["alertas"]
            except Exception as e:
                logger.exception(f"Contacto: no se pudieron calcular las alertas de {nombre}")
                secciones[nombre] = [{"nivel": "warn", "seccion": nombre, "titulo": "No se pudieron calcular",
                                      "detalle": str(e)}]
        return {"mes": mes, "alertas": [a for lista in secciones.values() for a in lista],
                "intradia": _ct.hora_intradia(mes, ahora.date())}
    return _contacto_responder(construir)


@app.route("/api/contacto/excel")
def contacto_excel():
    """Excel con el detalle de lo que se ve: tipo = diario, detalle, contactos_dia,
    recaudo, cierres, contactos, ventas, operadores, clientes, franjas, embudo o proximos."""
    import contacto as _ct
    tipo = (request.args.get("tipo") or "").strip()
    grupo, operador, _ = _contacto_filtros()
    ahora = datetime.now(COLOMBIA_TZ)
    hoy = ahora.date()
    mes = _contacto_mes_pedido(hoy)
    dia = None
    if tipo == "contactos_dia" and request.args.get("fecha"):
        try:
            dia = datetime.strptime(request.args["fecha"], "%Y-%m-%d").date()
        except ValueError:
            return jsonify({"error": "Fecha no válida"}), 400
        if _ct.mes_de(dia) != mes or dia > hoy:
            return jsonify({"error": "La fecha no es del mes elegido"}), 400
    try:
        client = get_bigquery_client()
        if tipo == "diario":
            filas = _ct.tabla_diaria(_ct._filtrar(_ct.agregado_mes(client, mes, hoy), grupo, operador))
            df = pd.DataFrame(filas).rename(columns={
                "fecha": "Fecha", "total": "Total", "unicos": "Contactos_Unicos_Diarios",
                "unicos_acum": "Contactos_Unicos_Acum", "pct_recontacto": "% Recontacto"})
        elif tipo == "detalle":
            df = pd.DataFrame(_ct.filas_detalle(client, mes, hoy))
            if grupo:
                df = df[df["OPERADOR"] == grupo]
            if operador:
                df = df[df["Operado_Por__c"] == operador]
        elif tipo == "contactos_dia":
            # Los contactos de un día (o del mes) de la tabla "Contacto día a día", uno por cliente × día, con su gestión.
            df = pd.DataFrame(_ct.contactos_mes(client, mes, hoy, grupo, operador, dia), columns=_ct.COLUMNAS_CONTACTOS)
        elif tipo in ("recaudo", "cierres", "contactos", "ventas"):
            filas = _ct._filtrar(_contacto_series(client, hoy)[tipo][0], grupo, operador)
            eje = "dia_igual" if tipo == "recaudo" else "Numero_Dia_Habil"
            valor = {"recaudo": "Valor_Pagos", "cierres": "Cierres", "contactos": "Contactos",
                     "ventas": "Acuerdos"}[tipo]
            df = pd.DataFrame(filas).rename(columns={"m": "Mes", "d": eje, "o": "Operado_Por__c",
                                                    "g": "Grupo", "v": valor})
            if not df.empty:
                df = df.sort_values(["Mes", eje, "Grupo", "Operado_Por__c"])
        elif tipo == "proximos":
            mes = _ct.mes_de(hoy)
            df = pd.DataFrame(_ct.proximos_a_perderse(client, mes, hoy))
            if not df.empty:
                if grupo:
                    df = df[df["Grupo"] == grupo]
                if operador:
                    df = df[df["Operado_Por__c"] == operador]
        elif tipo == "embudo":
            filas = _ct._filtrar(_ct.embudo_mes(client, _ct.mes_de(hoy), hoy), grupo, operador)
            df = pd.DataFrame(filas).rename(columns={
                "g": "Grupo", "o": "Operado_Por__c", "e": "Estado_Contacto_Inicio_Mes", "base": "Clientes",
                "con": "Contactados", "ven": "Ventas", "cie": "Cierres", "rec_con": "Recaudo_Contactados",
                "rec_cie": "Recaudo_Cierres", "prox": "Proximos_a_Perderse"}).drop(columns=["Recaudo_Contactados"], errors="ignore")
        elif tipo == "operadores":
            filas = [f for f in _ct._filtrar(_ct.agregado_mes(client, mes, hoy), grupo, operador)]
            df = pd.DataFrame(filas)
            if not df.empty:
                df = (df.pivot_table(index=["f", "g", "o"], columns="t", values="n", aggfunc="sum", fill_value=0)
                      .reset_index().rename(columns={"f": "Fecha", "g": "Grupo", "o": "Operado_Por__c"}))
        elif tipo == "clientes":
            df = pd.DataFrame(_ct.clientes_mes(client, mes, hoy)).rename(columns={
                "g": "Grupo", "o": "Operado_Por__c", "total": "Total_Clientes", "loc": "Localizados",
                "loc_con": "Localizados_Con_Contacto", "loc_sin": "Localizados_Sin_Contacto",
                "no_loc": "No_Localizados", "perdidos": "Perdidos"})
        elif tipo == "franjas":
            df = pd.DataFrame(_ct._filtrar(_ct.semana_hora_mes(client, mes, hoy), grupo, operador)).rename(columns={
                "d": "Dia_Semana (1=Dom)", "h": "Hora_Colombia", "g": "Grupo", "o": "Operado_Por__c",
                "ges": "Gestiones", "con": "Contactados"})
        else:
            return jsonify({"error": "Tipo de Excel no válido"}), 400
    except Exception as e:
        logger.exception("Error generando Excel de Contacto")
        return jsonify({"error": f"No se pudo generar el Excel: {e}"}), 500
    bio = io.BytesIO()
    df.to_excel(bio, index=False, sheet_name=tipo[:31])
    bio.seek(0)
    sufijo = "_".join(x for x in (dia.isoformat() if dia else mes, grupo, operador) if x)
    return send_file(bio, as_attachment=True, download_name=f"Contacto_{tipo}_{sufijo}.xlsx",
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


def contacto_fotos(incluir_hoy=False):
    """Completa las fotos diarias que falten (y con incluir_hoy, la de hoy)."""
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        logger.info("🧪 WOLKVOX_COPIA_PRUEBA=1: no se toman fotos de Contacto en BigQuery")
        return
    import contacto as _ct
    try:
        tomadas = _ct.completar_fotos(get_bigquery_client(), datetime.now(COLOMBIA_TZ).date(), incluir_hoy)
        if tomadas:
            log_task(f"📸 Contacto: fotos guardadas de {', '.join(d.isoformat() for d in tomadas)}")
    except Exception as e:
        logger.exception(f"Contacto: no se pudieron tomar las fotos diarias: {e}")


scheduler.add_job(
    contacto_fotos,
    trigger=CronTrigger(hour=23, minute=55, timezone=COLOMBIA_TZ),
    kwargs={"incluir_hoy": True},
    id="contacto_foto_diaria",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=600,
)
scheduler.add_job(
    contacto_fotos,
    trigger=DateTrigger(run_date=datetime.now(COLOMBIA_TZ) + timedelta(minutes=1)),
    id="contacto_fotos_arranque",
    replace_existing=True,
)


# ========== ESTADO DE CADA TELÉFONO (telefonos_estado.py) ==========
# Una fila por cliente × teléfono (familia + marcados) con su estado: contacto, contesta, buzón,
# no contesta, sin probar, desconectado (3 seguidos, vence a los 6 meses), equivocado, lista negra.
# Se rehace cada día a las 05:30 (la familia se actualiza a la 01:00) y al arrancar si hoy no se hizo.

def telefonos_estado_programado(solo_si_falta=False):
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return
    import telefonos_estado as _te
    client = get_bigquery_client()
    try:
        ahora = datetime.now(COLOMBIA_TZ)
        try:
            hecha = client.get_table(_te.tabla()).modified.astimezone(COLOMBIA_TZ)
        except Exception:
            hecha = None   # no existe todavía: se crea
        # Al arrancar: si ya se hizo hoy, no se repite. A las 05:30: si otra copia de Omnic ya la
        # rehízo hoy después de las 05:00 (la familia se actualiza a la 01:00), tampoco (~12 GB).
        if hecha and hecha.date() == ahora.date() and (solo_si_falta or hecha.hour >= 5):
            if not _te.cliente_listo(client, ahora.date()):
                _te.actualizar_cliente(client, ahora.date())   # el resumen por cliente del Ciclo (~1 GB)
                log_task("📞 Estado de teléfonos: resumen por cliente del Ciclo rehecho")
            return
        r = _te.actualizar(client)
        log_task(f"📞 Estado de teléfonos actualizado en {r['segundos']} s ({r['gb']} GB): "
                 + ", ".join(f"{e} {d['telefonos']:,}".replace(",", ".") for e, d in sorted(r["estados"].items())))
    except Exception as e:
        logger.exception(f"Estado de teléfonos: no se pudo actualizar: {e}")


scheduler.add_job(
    telefonos_estado_programado,
    trigger=CronTrigger(hour=5, minute=30, timezone=COLOMBIA_TZ),
    id="telefonos_estado_diario",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=3600,
)
scheduler.add_job(
    telefonos_estado_programado,
    trigger=DateTrigger(run_date=datetime.now(COLOMBIA_TZ) + timedelta(minutes=2)),
    kwargs={"solo_si_falta": True},
    id="telefonos_estado_arranque",
    replace_existing=True,
)


# ========== TRANSCRIPCIÓN DE LLAMADAS DEL MARCADOR (bcrodriguez 09/11/2026) ==========
# Cada noche (transcripcion.hora_inicio → hora_fin; la del sábado sigue hasta el lunes) baja de EstaQ
# las grabaciones de las skills de transcripcion.skills (hoy, ayer… dias_atras) a una cola local y las
# transcribe por prioridad con Whisper local (CPU, gratis) → Temporal.transcripciones_llamadas
# (services/transcripcion_llamadas.py). Apagado por defecto (transcripcion.activo): una sola copia de
# Omnic debe correrlo. Si Omnic se reinicia de noche, el arranque retoma; nada se repite. De día se
# lanza a mano en /transcripcion (Admin) con menos hilos y para sola a la hora_inicio. Lo transcrito
# que no alcanzó a subir se sube con el botón "Subir ya" o al cerrar Omnic.

def transcripcion_9028_programado(arranque=False):
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return
    import services.transcripcion_llamadas as _tl
    cfg = _tl.leer_config(load_config())
    if not cfg["activo"] or (arranque and not _tl.en_ventana(cfg)):
        return
    try:   # si hay una corrida de día, espera a que termine la llamada en curso (para sola a esta hora)
        _tl.correr(cfg, client=get_bigquery_client(), log=log_task, hasta=_tl.hasta_hora_fin(cfg),
                   espera=60 if arranque else 20 * 60, origen="noche")
    except Exception as e:
        logger.exception(f"Transcripción: se detuvo: {e}")


def transcripcion_9028_manual(skills, fechas, limite, hilos, quien):
    """skills = códigos (None = todas); fechas = días (None = hoy y los pendientes, como la noche)."""
    import services.transcripcion_llamadas as _tl
    cfg = _tl.leer_config(load_config())
    cfg["cpu_threads"] = hilos
    hasta = _tl.hasta_manual(cfg)
    if fechas:
        que = f"skills {', '.join(skills) if skills else 'todas'}, días {fechas[-1]} a {fechas[0]}"
        que += f", hasta {limite} por día" if limite else ""
    else:
        que = "todas las skills, hoy y los días pendientes"
    log_task(f"🎙️ Transcripción a mano ({quien}): {que}, {hilos} hilos de CPU, para a las {hasta:%H:%M}")
    try:
        _tl.correr(cfg, client=get_bigquery_client(), log=log_task, skills=skills, fechas=fechas, limite=limite,
                   hasta=hasta, origen=f"a mano ({quien})", toda_la_cola=not fechas)
    except Exception as e:
        logger.exception(f"Transcripción a mano: se detuvo: {e}")


def transcripcion_migrar_arranque():
    """Al arrancar Omnic: copia a la tabla nueva lo que falte de la anterior (la página lee la nueva)."""
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return
    import services.transcripcion_llamadas as _tl
    cfg = _tl.leer_config(load_config())
    if cfg["activo"]:
        try:
            _tl.migrar_tabla(get_bigquery_client(), cfg, log=log_task)
        except Exception as e:
            logger.warning(f"Transcripción: no se pudo copiar la tabla anterior: {e}")


_transcripcion_resumen = {}   # (desde, hasta, skill) → (cuándo, filas): 5 min


@app.route("/transcripcion", methods=["GET"])
def transcripcion_pagina():
    return render_template("transcripcion.html")


@app.route("/api/transcripcion/estado", methods=["GET"])
def transcripcion_estado():
    """Corrida en curso (avance por día × skill, tiempo que falta), lo que falta por subir, la última
    corrida y, de la tabla, por día y skill entre desde y hasta (5 min en memoria)."""
    import services.transcripcion_llamadas as _tl
    cfg = _tl.leer_config(load_config())
    hoy = datetime.now(COLOMBIA_TZ).date()
    try:
        hasta = date.fromisoformat(request.args.get("hasta") or hoy.isoformat())
        desde = date.fromisoformat(request.args.get("desde") or (hasta - timedelta(days=7)).isoformat())
    except ValueError:
        return jsonify({"success": False, "message": "Fechas no válidas."}), 400
    skill = (request.args.get("skill") or "").strip() or None
    clave = (str(desde), str(hasta), skill)
    guardado = _transcripcion_resumen.get(clave)
    if not guardado or time.time() - guardado[0] > 300 or request.args.get("refrescar") == "1":
        try:
            guardado = (time.time(), _tl.resumen(get_bigquery_client(), cfg, desde, hasta, skill))
            _transcripcion_resumen[clave] = guardado
        except Exception as e:
            logger.warning(f"Transcripción: no se pudo leer el resumen de la tabla: {e}")
            guardado = guardado or (0, [])
    ultima = {k: v for k, v in _tl.ULTIMA.items()}
    return jsonify({
        "success": True, "corriendo": _tl.CORRIENDO.locked(),
        "avance": _tl.estado_corrida(cfg) if _tl.CORRIENDO.locked() else None,
        "por_subir": _tl.por_subir(), "ultima": ultima, "resumen": guardado[1], "hoy": hoy.isoformat(),
        "desde": str(desde), "hasta": str(hasta),
        "config": {"activo": cfg["activo"], "skills": cfg["skills"], "hora_inicio": cfg["hora_inicio"],
                   "hora_fin": cfg["hora_fin"], "dias_atras": cfg["dias_atras"], "incluir_hoy": cfg["incluir_hoy"],
                   "cpu_threads_manual": cfg["cpu_threads_manual"], "tabla": _tl.tabla(cfg),
                   "fin_de_semana_hasta_lunes": cfg["fin_de_semana_hasta_lunes"]},
    })


@app.route("/api/transcripcion/llamadas", methods=["GET"])
def transcripcion_llamadas():
    """Transcripciones de un día (primeros 300 caracteres), por página."""
    import services.transcripcion_llamadas as _tl
    try:
        fecha = date.fromisoformat(request.args.get("fecha") or "")
        pagina = int(request.args.get("pagina") or 1)
    except ValueError:
        return jsonify({"success": False, "message": "Fecha o página no válidas."}), 400
    cfg = _tl.leer_config(load_config())
    datos = _tl.llamadas_dia(get_bigquery_client(), cfg, fecha, (request.args.get("skill") or "").strip() or None, pagina)
    return jsonify({"success": True, **datos})


@app.route("/api/transcripcion/subir", methods=["POST"])
def transcripcion_subir():
    """Sube ya a BigQuery lo transcrito que aún no está, sin parar la corrida."""
    import services.transcripcion_llamadas as _tl
    try:
        n = _tl.subir_ya(log_task)
    except Exception as e:
        return jsonify({"success": False, "message": f"No se pudo subir: {str(e)[:300]}"}), 500
    _transcripcion_resumen.clear()
    return jsonify({"success": True, "message": f"{n} llamadas subidas a BigQuery." if n else "No había nada por subir."})


@app.route("/api/transcripcion/correr", methods=["POST"])
def transcripcion_correr():
    """Lanza ya, dentro de Omnic (respeta SESION_UNICA): modo=pendientes (todas las skills, hoy y los
    días pendientes) o modo=rango (desde, hasta, skill, limite por día); hilos = CPU."""
    from flask import g
    from modo_prueba import es_copia_prueba
    import services.transcripcion_llamadas as _tl
    datos = request.get_json(silent=True) or request.values
    cfg = _tl.leer_config(load_config())
    if es_copia_prueba():
        return jsonify({"success": False, "message": "La copia de prueba no transcribe (no entra a EstaQ)."}), 409
    if not cfg["activo"]:
        return jsonify({"success": False, "message": "La transcripción está apagada en esta copia (config.json transcripcion.activo)."}), 409
    if _tl.CORRIENDO.locked():
        return jsonify({"success": False, "message": "Ya hay una transcripción corriendo; espera a que termine."}), 409
    hoy = datetime.now(COLOMBIA_TZ).date()
    try:
        hilos = max(1, min(8, int(datos.get("hilos") or cfg["cpu_threads_manual"])))
        limite = int(datos.get("limite") or 0) or None
        d1 = date.fromisoformat(str(datos.get("hasta") or datos.get("desde") or hoy.isoformat()))
        d0 = date.fromisoformat(str(datos.get("desde") or d1.isoformat()))
    except ValueError:
        return jsonify({"success": False, "message": "Fechas, límite o hilos no válidos."}), 400
    skills, fechas = None, None
    if datos.get("modo") != "pendientes":
        if d1 > hoy or d0 > d1 or (d1 - d0).days > 31:
            return jsonify({"success": False, "message": "Rango no válido (hasta hoy y máximo 31 días)."}), 400
        fechas = [(d1 - timedelta(days=i)).isoformat() for i in range((d1 - d0).days + 1)]
        skill = str(datos.get("skill") or "").strip()
        skills = [skill] if skill else None
    else:
        limite = None
    quien = getattr(getattr(g, "usuario", None), "usuario", "") or "sin usuario"
    scheduler.add_job(transcripcion_9028_manual, trigger=DateTrigger(run_date=datetime.now(COLOMBIA_TZ)),
                      args=[skills, fechas, limite, hilos, quien], id="transcripcion_9028_manual",
                      replace_existing=True, max_instances=1)
    if not fechas:
        que = "Transcripción de todas las skills, hoy y los días pendientes, lanzada"
    else:
        que = (f"Transcripción {'del ' + skills[0] if skills else 'de todas las skills'} del {d0:%d/%m} al {d1:%d/%m} lanzada"
               + (f" (hasta {limite} por día)" if limite else ""))
    return jsonify({"success": True, "message": f"{que} con {hilos} hilos de CPU; para sola a las "
                                                f"{_tl.hasta_manual(cfg):%H:%M}."})


def _hora_transcripcion():
    import services.transcripcion_llamadas as _tl
    return _tl._hora(_tl.leer_config(load_config())["hora_inicio"])


_HORA_TRANSCRIPCION = _hora_transcripcion()   # cambiarla en config.json pide reiniciar Omnic
scheduler.add_job(
    transcripcion_9028_programado,
    trigger=CronTrigger(hour=_HORA_TRANSCRIPCION[0], minute=_HORA_TRANSCRIPCION[1], timezone=COLOMBIA_TZ),
    id="transcripcion_9028",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=3600,
)
scheduler.add_job(
    transcripcion_9028_programado,
    trigger=DateTrigger(run_date=datetime.now(COLOMBIA_TZ) + timedelta(minutes=3)),
    kwargs={"arranque": True},
    id="transcripcion_9028_arranque",
    replace_existing=True,
)
scheduler.add_job(
    transcripcion_migrar_arranque,
    trigger=DateTrigger(run_date=datetime.now(COLOMBIA_TZ) + timedelta(minutes=1)),
    id="transcripcion_migrar_arranque",
    replace_existing=True,
)


def _registrar_subida_al_salir():
    import atexit
    import services.transcripcion_llamadas as _tl
    atexit.register(_tl.subir_al_salir)   # lo transcrito que no alcanzó a subir, antes de cerrar Omnic


_registrar_subida_al_salir()


# ========== ÚLTIMA VERSIÓN DE CADA ACUERDO (issue #88) ==========
# Temporal.Omnic_Acuerdos_Ultima: una fila por acuerdo (su última versión) para Ciclo, Inbound,
# Bitácora y bases_positivos, que antes leían las 48 M versiones de Acuerdo_Pago__c cada vez
# (6–7 GB). Cada 5 minutos se mira si Salesforce cargó algo (solo metadatos, no cuesta) y solo
# entonces se rehace (~9 GB, ~15 s; Salesforce carga más o menos una vez por hora).

def acuerdos_ultima_programado():
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return
    import acuerdos_ultima as _au
    try:
        r = _au.actualizar(get_bigquery_client())
        if r:
            log_task(f"🤝 Última versión de los acuerdos rehecha en {r['segundos']} s ({r['gb']} GB): "
                     f"{r['filas']:,} acuerdos".replace(",", "."))
    except Exception as e:
        logger.exception(f"Última versión de los acuerdos: no se pudo actualizar: {e}")


scheduler.add_job(
    acuerdos_ultima_programado,
    trigger=IntervalTrigger(minutes=5, timezone=COLOMBIA_TZ),
    next_run_time=datetime.now(COLOMBIA_TZ) + timedelta(seconds=40),
    id="acuerdos_ultima",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
)


# ========== MANTENIMIENTO OPERADORES (mantenimiento_operadores.py) ==========
# Operacion_Analitica.m_mantenimiento_operadores: clientes con acuerdo vigente que el intradía marca
# nicho_mes = 'MANTENIMIENTO_OPERADORES'. Dataform la dejó sin programar (congelada del 07/09 al
# 09/11/2026). Se rehace cada día a las 06:00, después del intradía de las 5:45 (lee Campanas_intradia
# y el de las 6:45 ya la usa), y al arrancar si hoy no se hizo (~7,5 GB).

def mantenimiento_operadores_programado(solo_si_falta=False):
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return
    import mantenimiento_operadores as _mo
    client = get_bigquery_client()
    try:
        ahora = datetime.now(COLOMBIA_TZ)
        hecha = _mo.modificada(client)
        hecha = hecha.astimezone(COLOMBIA_TZ) if hecha else None
        # Al arrancar: si ya se hizo hoy, no se repite. A las 06:00: si otra copia ya la hizo hoy
        # después de las 05:50, tampoco.
        if hecha and hecha.date() == ahora.date() and (solo_si_falta or (hecha.hour, hecha.minute) >= (5, 50)):
            return
        if solo_si_falta and ahora.hour < 6:
            return   # la de las 06:00 la hace
        r = _mo.actualizar(client)
        log_task(f"🧾 Mantenimiento operadores rehecha en {r['segundos']} s ({r['gb']} GB): "
                 f"{r['filas']:,} clientes".replace(",", "."))
    except Exception as e:
        logger.exception(f"Mantenimiento operadores: no se pudo actualizar: {e}")


scheduler.add_job(
    mantenimiento_operadores_programado,
    trigger=CronTrigger(hour=6, minute=0, timezone=COLOMBIA_TZ),
    id="mantenimiento_operadores_diario",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=3600,
)
scheduler.add_job(
    mantenimiento_operadores_programado,
    trigger=DateTrigger(run_date=datetime.now(COLOMBIA_TZ) + timedelta(minutes=3)),
    kwargs={"solo_si_falta": True},
    id="mantenimiento_operadores_arranque",
    replace_existing=True,
)


# ========== SEGMENTO BLACK (segmento_black.py) ==========
# Operacion_Analitica.m_contactos_black = segmento_clasificacion de QNT_Comercial.Intradia_Satelites.
# Dataform dejó de correrla (última foto 08/10/2026). Foto mensual: cada día a las 06:10 revisa (solo
# metadatos) si la foto es de un mes anterior y ya llegó el cierre del mes pasado; solo entonces la rehace
# (~0,2 GB) y guarda la vieja como m_contactos_black_AAAA_MM. El Intradia_Satelites de las 6:30 ya la trae.

def segmento_black_programado():
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return
    import segmento_black as _sb
    try:
        r = _sb.actualizar(get_bigquery_client())
        if r.get("hecho"):
            log_task(f"🖤 Segmento Black: foto de {r['mes']:%m/%Y} hecha en {r['segundos']} s ({r['gb']} GB), "
                     f"{r['filas']:,} clientes; la anterior quedó en {r['respaldo']}".replace(",", "."))
        elif not r.get("al_dia"):
            previa = f"{r['mes_actual']:%m/%Y}" if r.get("mes_actual") else "(ninguna)"
            log_task(f"🖤 Segmento Black: sigue la foto de {previa} ({r['motivo']})")
    except Exception as e:
        logger.exception(f"Segmento Black: no se pudo actualizar: {e}")


scheduler.add_job(
    segmento_black_programado,
    trigger=CronTrigger(hour=6, minute=10, timezone=COLOMBIA_TZ),
    id="segmento_black_diario",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=3600,
)
scheduler.add_job(
    segmento_black_programado,
    trigger=DateTrigger(run_date=datetime.now(COLOMBIA_TZ) + timedelta(minutes=4)),
    id="segmento_black_arranque",
    replace_existing=True,
)


# ========== SMS DE COCOM + RAPTOR EN UNA TABLA (Mensajeria.Omnic_SMS) ==========
# Deja la parte COCOM de cada día igual a Mensajeria_SMS: un día que falta entero se copia (copia
# de partición, no cuesta lectura) y a un día con filas de menos se le agregan solo las que faltan.
# Nunca borra; los SMS de Raptor del mismo día se quedan. El Colab sube el día anterior en la
# mañana sin hora fija, por eso se revisa cada hora; si todo cuadra no escribe nada.

def sms_omnic_programado():
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return
    import sms_omnic as _so
    try:
        r = _so.copiar(get_bigquery_client(), datetime.now(COLOMBIA_TZ).date())
        for aviso in r["avisos"]:
            logger.warning(f"📨 Omnic_SMS: {aviso}")
        if r["copiados"] or r["completados"]:
            log_task(f"📨 Omnic_SMS: de Mensajeria_SMS, días copiados {r['copiados'] or 'ninguno'}, "
                     f"filas completadas {r['completados'] or 'ninguna'} en {r['segundos']} s")
    except _so.Ocupado as e:
        logger.info(f"📨 Omnic_SMS: {e}")
    except Exception as e:
        logger.exception(f"📨 Omnic_SMS: no se pudo copiar de Mensajeria_SMS: {e}")


scheduler.add_job(
    sms_omnic_programado,
    trigger=CronTrigger(hour="7-21", minute=20, timezone=COLOMBIA_TZ),
    id="sms_omnic_diario",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=3600,
)


# Raptor: cada hora (a los :40, 7–22 h) baja sus dos fuentes (informe del portal de los últimos 7 días y detalle de
# envíos de la API desde el último día cargado) y agrega a Omnic_SMS solo los SMS que no estén ya
# (llave: teléfono + Communication_Start_Date + Communication_Name). No borra nada.

def sms_raptor_programado():
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return
    import sms_raptor as _sr
    import sms_omnic as _so
    try:
        r = _sr.correr(get_bigquery_client(), datetime.now(COLOMBIA_TZ).date())
        for aviso in r.get("avisos", []):
            logger.warning(f"📨 Raptor → Omnic_SMS: {aviso}")
        if r.get("nuevos"):
            log_task(f"📨 Raptor → Omnic_SMS: {r['nuevos']:,} SMS nuevos {r.get('nuevos_por_dia')} "
                     f"({r['ya_estaban']:,} ya estaban) en {r['segundos']} s".replace(",", "."))
    except _so.Ocupado as e:
        logger.info(f"📨 Raptor → Omnic_SMS: {e}")
    except Exception as e:
        logger.exception(f"📨 Raptor → Omnic_SMS: no se pudo cargar: {e}")


# Clics de los SMS enviados por Raptor desde Omnic (los que llevan link, últimos 7 días): cada 30 min
# (a los :20 y :50) pregunta a Raptor por message_id y llena clic en Omnic_SMS_Raptor_Envios y Clicks en Omnic_SMS.

def sms_raptor_clics_programado():
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return
    import services.raptor_sms as _rs
    try:
        r = _rs.actualizar_clics(get_bigquery_client(), CONFIG or load_config())
        if r.get("con_clic"):
            log_task(f"🖱️ Raptor clics: {r['con_clic']} con clic de {r.get('respondidos', 0)} consultados "
                     f"({r.get('omnic_sms_actualizados', 0)} en Omnic_SMS)")
    except Exception as e:
        logger.exception(f"🖱️ Raptor clics: no se pudieron actualizar: {e}")


scheduler.add_job(
    sms_raptor_clics_programado,
    trigger=CronTrigger(hour="7-22", minute="20,50", timezone=COLOMBIA_TZ),
    id="sms_raptor_clics",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=1800,
)

scheduler.add_job(
    sms_raptor_programado,
    trigger=CronTrigger(hour="7-22", minute=40, timezone=COLOMBIA_TZ),
    id="sms_raptor_cada_hora",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=3600,
)


# ========== RESPUESTAS DE EMAIL Y TABLA DEL TABLERO (email_respuestas.py) ==========
# Todos los días a las 7:30: lee del buzón de Gmail las respuestas de los deudores (lo que antes
# armaba a mano el Excel consolidado) y rehace Mensajeria.Email_Envios_Temporal (envíos, aperturas
# y clics de la plataforma + respuestas) de email_respuestas.desde_mes al mes actual. Solo con
# email_respuestas.activo en config.json (una sola copia de Omnic) y nunca en la copia de prueba.

def email_respuestas_programado():
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return
    import email_respuestas as _er
    try:
        if not _er.config().get("activo"):
            return
        r = _er.diario(get_bigquery_client())
        log_task(f"📧 Email: {r['nuevas']:,} respuestas nuevas del buzón, {r['reclasificadas']:,} cambiaron de "
                 f"clase; Email_Envios_Temporal con {r['filas_tabla']:,} filas ({r['segundos']} s)".replace(",", "."))
    except Exception as e:
        logger.exception(f"Email: no se pudieron actualizar las respuestas y la tabla del tablero: {e}")


scheduler.add_job(
    email_respuestas_programado,
    trigger=CronTrigger(hour=7, minute=30, timezone=COLOMBIA_TZ),
    id="email_respuestas_diario",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=3600,
)


# ========== SEGUIMIENTO DE TAREAS (Performance) ==========
# Bases cargadas (TareaSeguimiento en app.db) medidas en BigQuery desde la
# hora de carga: gestionados, efectivos, acuerdos, % contactabilidad y %
# efectividad de gestión, con el veredicto (buena / regular / mala) y qué hacer.
# Ver contacto.medir_tareas y contacto.seguimiento_tareas.

@app.route("/contacto/seguimiento")
def contacto_seguimiento_pagina():
    return render_template("contacto/seguimiento.html")


def _seguimiento_contactos(archivo) -> list:
    """Contacto__c de un Excel o CSV (columna Contacto__c, sin importar mayúsculas)."""
    nombre = (archivo.filename or "").lower()
    df = pd.read_csv(archivo, dtype=str, sep=None, engine="python") if nombre.endswith((".csv", ".txt")) \
        else pd.read_excel(archivo, dtype=str)
    col = next((c for c in df.columns if str(c).strip().lower() in ("contacto__c", "contacto", "contaco__c")), None)
    if col is None:
        raise ValueError(f"El archivo debe tener la columna Contacto__c. Columnas: {list(df.columns)}")
    return list(dict.fromkeys(v.strip() for v in df[col].dropna().astype(str) if v.strip()))


def _seguimiento_nueva(nombre, contactos, desde, operador="", objetivo="", estrategia="", p_esperado=None):
    from database import TareaSeguimiento
    t = TareaSeguimiento(nombre=nombre[:200], operador=operador or None, objetivo=objetivo or None,
                         estrategia=(estrategia or "")[:300] or None, desde=desde, registros=len(contactos),
                         contactos=json.dumps(contactos), p_esperado=p_esperado)
    db.session.add(t)
    return t


@app.route("/api/contacto/seguimiento", methods=["GET"])
def contacto_seguimiento_datos():
    """?fecha=AAAA-MM-DD (por defecto hoy): tareas cargadas ese día con sus medidas."""
    import contacto as _ct
    from database import TareaSeguimiento
    ahora = datetime.now(COLOMBIA_TZ)
    try:
        dia = datetime.strptime(request.args.get("fecha") or ahora.strftime("%Y-%m-%d"), "%Y-%m-%d")
    except ValueError:
        return jsonify({"error": "La fecha debe ser AAAA-MM-DD"}), 400
    filas = (TareaSeguimiento.query.filter(TareaSeguimiento.desde >= dia,
                                           TareaSeguimiento.desde < dia + timedelta(days=1))
             .order_by(TareaSeguimiento.desde, TareaSeguimiento.id).all())
    tareas = [{**t.to_dict(), "desde": t.desde, "hasta": t.hasta, "contactos": json.loads(t.contactos or "[]")}
              for t in filas]
    refrescar = request.args.get("refrescar") == "1"
    clave = ("seguimiento", tuple((t["id"], t["desde"], t["hasta"], t["registros"]) for t in tareas))
    try:
        medidas = _ct._guardado(clave, 180, lambda: _ct.medir_tareas(get_bigquery_client(), tareas, ahora),
                                refrescar) if tareas else {}
        # Campañas del marcador (EstaQ) del día: salen solas de BigQuery.
        marcador, medidas_m = _ct._guardado(("seguimiento_marcador", dia.date().isoformat()), 180,
                                            lambda: _ct.medir_marcador(get_bigquery_client(), dia.date(), ahora),
                                            refrescar)
    except Exception as e:
        logger.exception("Seguimiento de tareas: error leyendo BigQuery")
        return jsonify({"error": f"No se pudieron leer los datos de BigQuery: {e}"}), 500
    tareas = marcador + [{**t, "origen": "cargada"} for t in tareas]
    medidas = {**medidas, **medidas_m}
    datos = _ct.seguimiento_tareas(tareas, medidas, ahora)
    datos.update({"fecha": dia.strftime("%Y-%m-%d"), "actualizado": ahora.strftime("%d/%m/%Y %H:%M"),
                  "reglas": {"buena": _ct.SEG_BUENA, "mala": _ct.SEG_MALA, "min_minutos": _ct.SEG_MIN_MINUTOS,
                             "agotada": _ct.SEG_AGOTADA}})
    return jsonify(datos)


def _avisos_marcador_previos(dia, ahora) -> dict:
    """{CodCampanna: avisos "Mover ya" ya enviados el día}. Si ya se contó uno
    en esta misma hora (el job se repitió), no se cuenta dos veces."""
    from database import AvisoInformeMarcador
    hora = ahora.replace(tzinfo=None, minute=0, second=0, microsecond=0)
    return {a.campana: a.veces - (1 if a.ultima and a.ultima >= hora else 0)
            for a in AvisoInformeMarcador.query.filter_by(dia=dia).all()}


def _guardar_avisos_marcador(dia, avisadas, ahora) -> None:
    """Suma un aviso a cada campaña avisada "Mover ya" en un envío programado
    (como máximo uno por campaña y hora)."""
    from database import AvisoInformeMarcador
    ahora = ahora.replace(tzinfo=None, second=0, microsecond=0)
    hora = ahora.replace(minute=0)
    for f in avisadas:
        a = AvisoInformeMarcador.query.filter_by(dia=dia, campana=str(f["campana"])).first()
        if a is None:
            a = AvisoInformeMarcador(dia=dia, campana=str(f["campana"]), veces=0)
            db.session.add(a)
        if a.ultima and a.ultima >= hora:
            continue
        a.veces, a.ultima, a.nombre = (a.veces or 0) + 1, ahora, (f["nombre"] or "")[:200]
    db.session.commit()


def _informe_marcador_con_avisos(dia, ahora, refrescar=False):
    """Informe con el semáforo de avisos: (datos, campañas que este informe avisa)."""
    import informe_marcador as _im
    datos = _im.obtener_informe(get_bigquery_client(), dia, ahora, refrescar)
    avisadas = _im.aplicar_avisos(datos, _avisos_marcador_previos(dia, ahora))
    return datos, avisadas


def _informe_marcador_datos():
    """Informe gerencial de las campañas del marcador (?fecha=AAAA-MM-DD, por defecto hoy)."""
    import informe_marcador as _im
    ahora = datetime.now(COLOMBIA_TZ)
    dia = datetime.strptime(request.args.get("fecha") or ahora.strftime("%Y-%m-%d"), "%Y-%m-%d").date()
    return _im, _informe_marcador_con_avisos(dia, ahora, request.args.get("refrescar") == "1")[0]


@app.route("/contacto/seguimiento/informe")
def contacto_seguimiento_informe():
    """Vista previa del correo del informe gerencial (el mismo HTML que se envía)."""
    try:
        _im, datos = _informe_marcador_datos()
    except ValueError:
        return "La fecha debe ser AAAA-MM-DD", 400
    except Exception as e:
        logger.exception("Informe del marcador: error leyendo BigQuery")
        return f"No se pudieron leer los datos de BigQuery: {e}", 500
    barra = (f"<div style='font-family:Segoe UI,Arial,sans-serif;background:#eef4ff;padding:8px 12px;"
             f"margin-bottom:12px;font-size:13px'><b>Vista previa del correo</b> · "
             f"<a href='/api/contacto/seguimiento/informe.xlsx?fecha={datos['dia']}'>Descargar el Excel adjunto</a> · "
             f"<a href='?fecha={datos['dia']}&refrescar=1'>Actualizar</a> · "
             f"<a href='/contacto/seguimiento'>Volver a Seguimiento tareas</a> · "
             f"<button type='button' id='prueba' style='font:inherit;cursor:pointer'>Enviarme una prueba</button> "
             f"<span id='msg'></span></div>"
             "<script>document.getElementById('prueba').onclick=async function(){this.disabled=true;"
             "const m=document.getElementById('msg');m.textContent='Enviando…';"
             "const r=await fetch('/api/contacto/seguimiento/informe/prueba',{method:'POST'});"
             "const d=await r.json().catch(()=>({error:'Respuesta no válida'}));"
             "m.textContent=d.error?d.error:'Enviado a '+d.enviado_a;this.disabled=false;};</script>")
    return _im.documento_html(datos, antes=barra)


@app.route("/api/contacto/seguimiento/informe.xlsx")
def contacto_seguimiento_informe_excel():
    try:
        _im, datos = _informe_marcador_datos()
    except ValueError:
        return jsonify({"error": "La fecha debe ser AAAA-MM-DD"}), 400
    except Exception as e:
        logger.exception("Informe del marcador: error leyendo BigQuery")
        return jsonify({"error": f"No se pudieron leer los datos de BigQuery: {e}"}), 500
    return send_file(io.BytesIO(_im.excel_informe(datos)), as_attachment=True,
                     download_name=f"informe_marcador_{datos['dia']}_{datos['generado'][11:].replace(':', '')}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.route("/api/contacto/seguimiento/informe/prueba", methods=["POST"])
def contacto_seguimiento_informe_prueba():
    """Envía el informe solo al correo de la cuenta de Gmail (usuario), para revisarlo."""
    import backend as _be
    import informe_marcador as _im
    cfg = _im.leer_config_gmail(_be.load_config())
    try:
        ahora = datetime.now(COLOMBIA_TZ)
        datos = _informe_marcador_con_avisos(ahora.date(), ahora)[0]   # la prueba no cuenta avisos
        _im.enviar_informe(datos, cfg, [cfg["usuario"]] if cfg["usuario"] else [])
    except Exception as e:
        logger.exception("Informe del marcador: no se pudo enviar la prueba")
        return jsonify({"error": f"No se pudo enviar: {e}"}), 400
    log_activity(f"📧 Informe del marcador: prueba enviada a {cfg['usuario']}")
    return jsonify({"ok": True, "enviado_a": cfg["usuario"]})


def informe_marcador_programado():
    """Cada hora (minuto MINUTO_INFORME_MARCADOR): envía el informe a los destinatarios de
    la sección "gmail" de config.json si está activo y es un día y hora de los configurados.
    Se lee config.json en cada corrida: cambiar destinatarios u horario no pide reiniciar."""
    from modo_prueba import es_copia_prueba
    import backend as _be
    import informe_marcador as _im
    if es_copia_prueba():
        return
    cfg = _im.leer_config_gmail(_be.load_config())
    ahora = datetime.now(COLOMBIA_TZ)
    if not cfg["activo"] or not cfg["destinatarios"] or ahora.weekday() not in cfg["dias"] \
            or ahora.hour not in cfg["horas"]:
        return
    try:
        with app.app_context():
            datos, avisadas = _informe_marcador_con_avisos(ahora.date(), ahora, refrescar=True)
            if not datos["totales"]["activas"]:
                log_task("📧 Informe del marcador: sin campañas activas en la última hora, no se envía")
                return
            _im.enviar_informe(datos, cfg, cfg["destinatarios"])
            # Solo los envíos programados suman al semáforo de avisos.
            _guardar_avisos_marcador(ahora.date(), avisadas, ahora)
        log_task(f"📧 Informe del marcador enviado a {len(cfg['destinatarios'])} destinatario(s); "
                 f"{len(avisadas)} campaña(s) avisadas para mover")
    except Exception as e:
        logger.exception(f"Informe del marcador: no se pudo enviar: {e}")


# Minuto del envío (jcdelgadillo 26/11/2026, medido en INFORMATION_SCHEMA.JOBS): las gestiones de
# SalesForce (contactos, nuevos localizados) y Acuerdo_Pago__c bajan UNA vez por hora, al minuto
# :15, con lo que hubo hasta la hora en punto; el marcador cada ~15 min y la réplica MySql de
# acuerdos cada 5. A las :05 el correo salía con gestiones de hasta 65 min atrás; a las :20 (5 min
# de margen tras la carga) con 20, el mínimo posible, y el de las 18 trae la hora de 17 a 18.
MINUTO_INFORME_MARCADOR = 20

scheduler.add_job(
    informe_marcador_programado,
    trigger=CronTrigger(minute=MINUTO_INFORME_MARCADOR, timezone=COLOMBIA_TZ),
    id="informe_marcador_hora",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=600,
)


# ─── Resumen de cada hora para una persona (resumen_hora.py, hesanchez 27/11/2026) ──────────
# Cuadro por operador (contactos, nuevos localizados, ventas con su valor, recaudo; hoy y mes)
# por correo y/o aviso de Windows. A las :55 porque el intradía se recalcula a las :45. Solo
# corre donde config.json tiene "resumen_hora" con activo = true (se lee en cada corrida).
MINUTO_RESUMEN_HORA = 55


def _url_resumen_hora():
    return f"http://localhost:{os.environ.get('PORT', '5000')}/contacto/resumen-hora"


def resumen_hora_programado():
    from modo_prueba import es_copia_prueba
    import backend as _be
    import resumen_hora as _rh
    if es_copia_prueba():
        return
    cfg = _rh.leer_config(_be.load_config())
    ahora = datetime.now(COLOMBIA_TZ)
    if not _rh.toca_ahora(cfg, ahora):
        return
    try:
        hecho = _rh.enviar(get_bigquery_client(), cfg, ahora, _url_resumen_hora())
        log_task(f"📊 Resumen de la hora: correo {hecho.get('correo', 'apagado')} · "
                 f"aviso PC {hecho.get('aviso_pc', 'apagado')}")
    except Exception as e:
        logger.exception(f"Resumen de la hora: no se pudo armar: {e}")


# ─── Bitácora de campañas EstaQ en Google Sheets (bitacora_sheets.py, bcrodriguez 14/12/2026) ──
# Cada 2 horas (8:10–18:10 lun–sáb) y 19:10 de cierre. Solo donde config.json tiene
# "bitacora_sheets" con activo = true (una sola copia). Nunca escribe las columnas manuales.
def bitacora_sheets_programado():
    from modo_prueba import es_copia_prueba
    import backend as _be
    import bitacora_sheets as _bs
    if es_copia_prueba():
        return
    cfg = _bs.leer_config(_be.load_config())
    if not cfg["activo"]:
        return
    try:
        r = _bs.correr(get_bigquery_client(), {"bitacora_sheets": cfg})
        log_task(f"📒 Bitácora Sheets: {r['campanas']} campañas · {r.get('actualizadas', 0)} actualizadas · "
                 f"{r.get('agregadas', 0)} nuevas")
    except Exception as e:
        logger.exception(f"Bitácora Sheets: no se pudo llenar: {e}")


scheduler.add_job(
    bitacora_sheets_programado,
    trigger=CronTrigger(day_of_week="mon-sat", hour="8,10,12,14,16,18,19", minute=10, timezone=COLOMBIA_TZ),
    id="bitacora_sheets",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=900,
)


scheduler.add_job(
    resumen_hora_programado,
    trigger=CronTrigger(minute=MINUTO_RESUMEN_HORA, timezone=COLOMBIA_TZ),
    id="resumen_hora",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=600,
)


# ─── Reporte diario de acuerdos de ayer por operador (reporte_acuerdos.py, bcrodriguez 10/12/2026) ──
# La consulta de acuerdos del área → Excel con tabla dinámica (operador × cuenta y suma de la cuota
# inicial, filtro = ayer) → correo a las 7:00. Revisa cada 10 min y envía desde "hora" hasta
# "hora_limite" si hoy aún no salió (máx. 3 intentos por día). Solo donde config.json tiene
# "reporte_acuerdos" con activo = true (se lee en cada corrida); nunca en la copia de prueba.
def reporte_acuerdos_programado():
    from modo_prueba import es_copia_prueba
    import backend as _be
    import reporte_acuerdos as _ra
    if es_copia_prueba():
        return
    try:
        msg = _ra.corrida_programada(get_bigquery_client, _be.load_config(), datetime.now(COLOMBIA_TZ))
        if msg:
            log_task(msg)
    except Exception as e:
        logger.exception(f"Reporte de acuerdos: no salió el correo: {e}")


scheduler.add_job(
    reporte_acuerdos_programado,
    trigger=CronTrigger(minute="*/10", timezone=COLOMBIA_TZ),
    id="reporte_acuerdos",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=300,
)


@app.route("/contacto/resumen-hora")
def contacto_resumen_hora():
    """El cuadro de la hora (el mismo HTML del correo), calculado al abrirlo; lo abre el botón
    «Ver cuadro» del aviso de Windows. ?refrescar=1 vuelve a leer todo."""
    import resumen_hora as _rh
    try:
        d = _rh.calcular(get_bigquery_client(), datetime.now(COLOMBIA_TZ),
                         refrescar=request.args.get("refrescar") == "1")
    except Exception as e:
        logger.exception("Resumen de la hora: error leyendo BigQuery")
        return f"No se pudieron leer los datos de BigQuery: {e}", 500
    return _rh.documento_html(d)


def _cierre_marcador_datos(dia):
    """Cierre del día (todas las campañas y cómo terminaron) con los avisos que recibió."""
    return _informe_marcador_con_avisos(dia, datetime.now(COLOMBIA_TZ))[0]


@app.route("/contacto/seguimiento/cierre")
def contacto_seguimiento_cierre():
    """Vista previa del correo de cierre (?fecha=AAAA-MM-DD, por defecto el día que se enviaría hoy)."""
    import informe_marcador as _im
    try:
        hoy = datetime.now(COLOMBIA_TZ).date()
        dia = datetime.strptime(request.args["fecha"], "%Y-%m-%d").date() if request.args.get("fecha") \
            else _im.dia_cierre(hoy)
        datos = _cierre_marcador_datos(dia)
    except ValueError:
        return "La fecha debe ser AAAA-MM-DD", 400
    except Exception as e:
        logger.exception("Cierre del marcador: error leyendo BigQuery")
        return f"No se pudieron leer los datos de BigQuery: {e}", 500
    barra = (f"<div style='font-family:Segoe UI,Arial,sans-serif;background:#eef4ff;padding:8px 12px;"
             f"margin-bottom:12px;font-size:13px'><b>Vista previa del cierre</b> · "
             f"<a href='/api/contacto/seguimiento/cierre.xlsx?fecha={datos['dia']}'>Descargar el Excel adjunto</a> · "
             f"<a href='/contacto/seguimiento/informe'>Informe de cada hora</a> · "
             f"<button type='button' id='prueba' style='font:inherit;cursor:pointer'>Enviarme una prueba</button> "
             f"<span id='msg'></span></div>"
             "<script>document.getElementById('prueba').onclick=async function(){this.disabled=true;"
             "const m=document.getElementById('msg');m.textContent='Enviando…';"
             f"const r=await fetch('/api/contacto/seguimiento/cierre/prueba?fecha={datos['dia']}',{{method:'POST'}});"
             "const d=await r.json().catch(()=>({error:'Respuesta no válida'}));"
             "m.textContent=d.error?d.error:'Enviado a '+d.enviado_a;this.disabled=false;};</script>")
    return _im.documento_cierre_html(datos, antes=barra)


@app.route("/api/contacto/seguimiento/cierre.xlsx")
def contacto_seguimiento_cierre_excel():
    import informe_marcador as _im
    try:
        dia = datetime.strptime(request.args.get("fecha") or "", "%Y-%m-%d").date()
        datos = _cierre_marcador_datos(dia)
    except ValueError:
        return jsonify({"error": "La fecha debe ser AAAA-MM-DD"}), 400
    except Exception as e:
        logger.exception("Cierre del marcador: error leyendo BigQuery")
        return jsonify({"error": f"No se pudieron leer los datos de BigQuery: {e}"}), 500
    return send_file(io.BytesIO(_im.excel_cierre(datos)), as_attachment=True,
                     download_name=f"cierre_marcador_{datos['dia']}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.route("/api/contacto/seguimiento/cierre/prueba", methods=["POST"])
def contacto_seguimiento_cierre_prueba():
    """Envía el cierre solo al correo de la cuenta de Gmail, con "(PRUEBA)" en el asunto."""
    import backend as _be
    import informe_marcador as _im
    cfg = _im.leer_config_gmail(_be.load_config())
    try:
        hoy = datetime.now(COLOMBIA_TZ).date()
        dia = datetime.strptime(request.args["fecha"], "%Y-%m-%d").date() if request.args.get("fecha") \
            else _im.dia_cierre(hoy)
        _im.enviar_cierre(_cierre_marcador_datos(dia), cfg, [cfg["usuario"]] if cfg["usuario"] else [], "(PRUEBA)")
    except Exception as e:
        logger.exception("Cierre del marcador: no se pudo enviar la prueba")
        return jsonify({"error": f"No se pudo enviar: {e}"}), 400
    log_activity(f"📧 Cierre del marcador: prueba enviada a {cfg['usuario']}")
    return jsonify({"ok": True, "enviado_a": cfg["usuario"]})


def cierre_marcador_programado():
    """Cada hora en punto: a la hora_cierre (sección "gmail", por defecto 7) de
    los días configurados envía el cierre del día anterior (el lunes, el sábado)."""
    from modo_prueba import es_copia_prueba
    import backend as _be
    import informe_marcador as _im
    if es_copia_prueba():
        return
    cfg = _im.leer_config_gmail(_be.load_config())
    ahora = datetime.now(COLOMBIA_TZ)
    if not cfg["activo"] or not cfg["destinatarios"] or cfg["hora_cierre"] in (None, "") \
            or ahora.weekday() not in cfg["dias"] or ahora.hour != int(cfg["hora_cierre"]):
        return
    dia = _im.dia_cierre(ahora.date())
    try:
        with app.app_context():
            datos = _cierre_marcador_datos(dia)
            if not datos["filas"]:
                log_task(f"📧 Cierre del marcador: sin campañas el {dia}, no se envía")
                return
            _im.enviar_cierre(datos, cfg, cfg["destinatarios"])
        log_task(f"📧 Cierre del marcador del {dia} enviado a {len(cfg['destinatarios'])} destinatario(s); "
                 f"{len(datos['filas'])} campañas")
    except Exception as e:
        logger.exception(f"Cierre del marcador: no se pudo enviar: {e}")


scheduler.add_job(
    cierre_marcador_programado,
    trigger=CronTrigger(minute=0, timezone=COLOMBIA_TZ),
    id="cierre_marcador_dia",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=1800,
)


# ─── Bitácora de Analítica (bitacora.py) ─────────────────────────────────────
# Efectividad del mes (día 1 → corte) de las campañas del marcador cuyo nombre es de
# Analítica: base, intentos por canal, embudo (tipificación → contactos → localización
# → cierre → recaudo) y % contacto-base / contacto-gestión. Correo al inicio de la
# jornada y otro "actualizado" con la jornada de hoy.

def _bitacora_usuarios():
    import backend as _be
    import aviso_campanas as _av
    return _av.leer_config(_be.load_config())["usuarios"]


def _bitacora_corte(ahora):
    return datetime.strptime(request.args.get("corte") or ahora.date().isoformat(), "%Y-%m-%d").date()


@app.route("/bitacora")
def bitacora_pagina():
    return render_template("bitacora.html", hoy=datetime.now(COLOMBIA_TZ).date().isoformat())


@app.route("/api/bitacora")
def bitacora_datos():
    """?corte=AAAA-MM-DD (por defecto hoy) &refrescar=1: el mes del corte, del día 1 al corte."""
    import bitacora as _bi
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    try:
        corte = _bitacora_corte(ahora)
        filas = _bi.obtener(get_bigquery_client(), corte, ahora, request.args.get("refrescar") == "1",
                            usuarios=_bitacora_usuarios())
    except ValueError:
        return jsonify({"error": "La fecha debe ser AAAA-MM-DD"}), 400
    except Exception as e:
        logger.exception("Bitácora: no se pudo armar")
        return jsonify({"error": f"No se pudo armar la bitácora: {e}"}), 500
    return jsonify({"filas": filas, "resumen": _bi.resumen(filas, corte, ahora)})


@app.route("/api/bitacora/excel")
def bitacora_excel():
    import bitacora as _bi
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    try:
        corte = _bitacora_corte(ahora)
        filas = _bi.obtener(get_bigquery_client(), corte, ahora, usuarios=_bitacora_usuarios())
        # Filtro de la página: solo las filas visibles ("fecha|campaña" separadas por coma).
        if request.args.get("filas"):
            visibles = set(request.args["filas"].split(","))
            filas = [f for f in filas if f"{f['fecha_corte']}|{f['campana']}" in visibles]
        contenido = _bi.excel_bitacora(filas, _bi.resumen(filas, corte, ahora))
    except ValueError:
        return jsonify({"error": "La fecha debe ser AAAA-MM-DD"}), 400
    except Exception as e:
        logger.exception("Bitácora: no se pudo armar el Excel")
        return jsonify({"error": f"No se pudo armar el Excel: {e}"}), 500
    return send_file(io.BytesIO(contenido), as_attachment=True, download_name=f"bitacora_analitica_{corte}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# Marcador › Canales en vivo (canales_estaq.py, docs/marcador.md): canales usados de EstaQ
# minuto a minuto y alerta al llegar al tope (430 por defecto).
def _canales_cfg():
    import backend as _be
    import canales_estaq as _ce
    return _ce.leer_config(_be.load_config())


def _canales_avisar(texto):
    log_activity(texto, "WARNING")


@app.route("/ivr/canales")
def ivr_canales_pagina():
    return render_template("ivr/canales.html", umbral=_canales_cfg()["umbral"])


@app.route("/api/ivr/canales")
def ivr_canales_datos():
    import canales_estaq as _ce
    cfg = _canales_cfg()
    datos = _ce.leer(cfg["umbral"], datetime.now(COLOMBIA_TZ).replace(tzinfo=None), avisar=_canales_avisar)
    return jsonify({**datos, "monitor_activo": cfg["activo"]})


def canales_estaq_programado():
    """Cada minuto con canales_estaq.activo: lee EstaQ aunque nadie tenga la página abierta."""
    import canales_estaq as _ce
    cfg = _canales_cfg()
    if not cfg["activo"]:
        return
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    if not 6 <= ahora.hour < 21:
        return
    try:
        _ce.leer(cfg["umbral"], ahora, avisar=_canales_avisar)
    except Exception:
        logger.exception("Canales EstaQ: no se pudo leer")


scheduler.add_job(canales_estaq_programado, "interval", seconds=60, id="canales_estaq", replace_existing=True,
                  max_instances=1, coalesce=True)


# Marcador › Bitácora de tareas (bitacora_tareas.py, docs/marcador.md): diseño, descripción
# y cómo va cada campaña que el equipo sube a EstaQ (todas, no solo las de Analítica).
@app.route("/bitacora/tareas")
def bitacora_tareas_pagina():
    return render_template("bitacora_tareas.html", hoy=datetime.now(COLOMBIA_TZ).date().isoformat())


@app.route("/api/bitacora/tareas")
def bitacora_tareas_datos():
    """?corte=AAAA-MM-DD (por defecto hoy) &refrescar=1: las campañas del mes del corte."""
    import bitacora_tareas as _bt
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    try:
        corte = _bitacora_corte(ahora)
        datos = _bt.obtener(get_bigquery_client(), corte, ahora, _bitacora_usuarios(),
                            request.args.get("refrescar") == "1")
    except ValueError:
        return jsonify({"error": "La fecha debe ser AAAA-MM-DD"}), 400
    except Exception as e:
        logger.exception("Bitácora de tareas: no se pudo armar")
        return jsonify({"error": f"No se pudo armar la bitácora de tareas: {e}"}), 500
    return jsonify(datos)


@app.route("/api/bitacora/tareas/<campana>/ficha", methods=["POST"])
def bitacora_tareas_ficha(campana):
    """Guarda la ficha (objetivo, diseño, descripción) de una campaña. Solo Admin (no-GET)."""
    import bitacora_tareas as _bt
    from flask import g
    usuario = getattr(getattr(g, "usuario", None), "usuario", "") or ""
    try:
        fila = _bt.guardar_ficha(get_bigquery_client(), campana, request.get_json(silent=True) or {}, usuario,
                                 datetime.now(COLOMBIA_TZ))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.exception("Bitácora de tareas: no se pudo guardar la ficha")
        return jsonify({"error": f"No se pudo guardar la ficha: {e}"}), 500
    log_activity(f"📒 Bitácora de tareas: ficha de la campaña {fila['campana']} guardada por {usuario or 'sin usuario'}")
    return jsonify({"ok": True, "actualizado": fila["actualizado"]})


@app.route("/api/bitacora/prueba", methods=["POST"])
def bitacora_prueba():
    """?momento=inicio|actualizada: envía la bitácora solo a bitacora.correo_prueba, con "(PRUEBA)"."""
    import backend as _be
    import bitacora as _bi
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    momento = request.args.get("momento") or "actualizada"
    if momento not in ("inicio", "actualizada"):
        return jsonify({"error": "momento debe ser inicio o actualizada"}), 400
    try:
        hecho = _bi.correr(get_bigquery_client(), _be.load_config(), momento, ahora, prueba=True)
    except Exception as e:
        logger.exception("Bitácora: no se pudo correr la prueba")
        return jsonify({"error": f"No se pudo: {e}"}), 400
    log_activity(f"📒 Bitácora de Analítica ({momento}, prueba) al {hecho['corte']}: {hecho['campanas']} campañas"
                 + (f" · {hecho['error']}" if hecho["error"] else f" · enviada a {', '.join(hecho['para'])}"))
    return jsonify(hecho)


def bitacora_programada():
    """Cada hora (minuto 15), con bitacora.activo y en los días de la sección "gmail":
    a la hora_inicio envía el mes hasta ayer (el lunes, hasta el sábado); a la
    hora_actualizada, el mes hasta hoy con la jornada de hoy."""
    from modo_prueba import es_copia_prueba
    import backend as _be
    import bitacora as _bi
    import informe_marcador as _im
    if es_copia_prueba():
        return
    config = _be.load_config()
    cfg = _bi.leer_config(config)
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    if not cfg["activo"] or ahora.weekday() not in _im.leer_config_gmail(config)["dias"]:
        return
    momento = "inicio" if ahora.hour == cfg["hora_inicio"] else (
        "actualizada" if ahora.hour == cfg["hora_actualizada"] else None)
    if not momento:
        return
    try:
        hecho = _bi.correr(get_bigquery_client(), config, momento, ahora, prueba=False)
        log_task(f"📒 Bitácora de Analítica ({momento}) al {hecho['corte']}: {hecho['campanas']} campañas"
                 + (" · hoja de Google actualizada" if hecho["hoja"] else "")
                 + (f" · enviada a {len(hecho['para'])} correo(s)" if hecho["para"] else "")
                 + (f" · {hecho['error']}" if hecho["error"] else ""))
    except Exception as e:
        logger.exception(f"Bitácora: no se pudo correr: {e}")


scheduler.add_job(
    bitacora_programada,
    trigger=CronTrigger(minute=15, timezone=COLOMBIA_TZ),
    id="bitacora_campanas",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=1800,
)


def avisos_campanas_programado():
    """Cada minuto, a toda hora y todos los días, con bitacora.avisos.activo: avisa por correo
    las campañas de Analítica creadas directo en EstaQ con su base leída de EstaQ apenas
    termina de subir (~1-2 min; las cargadas desde Omnic se avisan al cargarlas). Cada minuto
    lee el listado de hoy (GET, ~9 s); cada 10 min, el de ayer y hoy (subidas tarde)."""
    from modo_prueba import es_copia_prueba
    import backend as _be
    import aviso_campanas as _av
    from services.estaq_service import EstaqClient
    if es_copia_prueba():
        return
    config = _be.load_config()
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    if not _av.leer_config(config)["activo"]:
        return
    if not _ESTAQ_EN_USO.acquire(blocking=False):
        return   # hay una carga o acción en EstaQ: no se le quita la sesión; se revisa el próximo minuto
    try:
        ayer, hoy = (ahora.date() - timedelta(days=1)).isoformat(), ahora.date().isoformat()
        estaq = EstaqClient()
        listado = estaq.campanas_detalle(ayer, hoy) if ahora.minute % 10 == 0 else estaq.campanas_detalle()
        hecho = _av.revisar(get_bigquery_client(), config, ahora, listado, estaq.registros_campana,
                            al_leer=lambda e, filas: _ciclo_registrar_carga(
                                e.get("id"), e.get("nombre"), e.get("creador"), "EstaQ", [f[0] for f in filas],
                                e.get("inicio")),
                            describir=lambda e, filas: _ciclo_descripcion_carga(
                                e.get("id"), e.get("nombre"), [f[0] for f in filas], e.get("inicio")))
        if hecho["avisadas"] or hecho["errores"]:
            log_task(f"📧 Analítica: {len(hecho['avisadas'])} campaña(s) avisada(s)"
                     + (f" · {'; '.join(hecho['errores'])}" if hecho["errores"] else ""))
    except Exception as e:
        logger.exception(f"Avisos de campañas de Analítica: no se pudo revisar: {e}")
    finally:
        _ESTAQ_EN_USO.release()


scheduler.add_job(
    avisos_campanas_programado,
    trigger=CronTrigger(minute="*", timezone=COLOMBIA_TZ),
    id="avisos_campanas_analitica",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=50,
)


def estaq_agentes_hoy_programado():
    """Cada 2 min (lun-sáb, 6-20 h) relee el informe "Hora de Conexion y
    Desconexion" de hoy en EstaQ (solo lectura, ~10 s) para Performance ›
    Agentes: conectados, llamadas de salida, chats, ocupación y tiempos. En el
    segundo 25 para no chocar con los avisos (segundo 0); si EstaQ está en uso
    se salta el turno (estaq_agentes.actualizar_hoy)."""
    from modo_prueba import es_copia_prueba
    import estaq_agentes as _ea
    if es_copia_prueba():
        return
    try:
        _ea.actualizar_hoy(datetime.now(COLOMBIA_TZ).date(), log=logger.info)
    except Exception as e:
        logger.warning(f"Agentes: no se pudo leer el informe de hoy de EstaQ: {e}")


def estaq_agentes_historia_programado():
    """Cada 2 min (segundo 45, a toda hora) baja de EstaQ hasta 2 días del año
    que aún no estén guardados, del más reciente al más antiguo, para que
    Performance › Agentes tenga los tiempos de cualquier fecha. Si EstaQ está en
    uso se salta el turno; cuando ya están todos no hace nada."""
    from modo_prueba import es_copia_prueba
    import estaq_agentes as _ea
    if es_copia_prueba():
        return
    try:
        _ea.completar_anio(datetime.now(COLOMBIA_TZ).date(), maximo=2, log=logger.info)
    except Exception as e:
        logger.warning(f"Agentes: no se pudo completar el año de EstaQ: {e}")


scheduler.add_job(
    estaq_agentes_historia_programado,
    trigger=CronTrigger(minute="*/2", second=45, timezone=COLOMBIA_TZ),
    id="estaq_agentes_historia",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=60,
)


scheduler.add_job(
    estaq_agentes_hoy_programado,
    trigger=CronTrigger(day_of_week="mon-sat", hour="6-20", minute="*/2", second=25, timezone=COLOMBIA_TZ),
    id="estaq_agentes_hoy",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=300,
)


@app.route("/api/contacto/seguimiento", methods=["POST"])
def contacto_seguimiento_crear():
    """Nueva tarea: nombre, operador, estrategia, desde (AAAA-MM-DDTHH:MM, por
    defecto ahora) y archivo (Excel/CSV con Contacto__c). Con un _tareas.json
    del generador de bases (lista de {nombre, operador, objetivo, estrategias,
    p_esperado, contactos}) crea todas sus tareas."""
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None, second=0, microsecond=0)
    archivo = request.files.get("archivo")
    if not archivo or not archivo.filename:
        return jsonify({"error": "Adjunta el Excel o CSV con la columna Contacto__c"}), 400
    try:
        desde = request.form.get("desde")
        desde = datetime.strptime(desde, "%Y-%m-%dT%H:%M") if desde else ahora
        if archivo.filename.lower().endswith(".json"):
            lista = json.load(archivo)
            creadas = [_seguimiento_nueva(x["nombre"], list(dict.fromkeys(x["contactos"])), desde, x.get("operador"),
                                          x.get("objetivo"), ", ".join(x.get("estrategias") or []), x.get("p_esperado"))
                       for x in lista if x.get("contactos")]
        else:
            contactos = _seguimiento_contactos(archivo)
            if not contactos:
                return jsonify({"error": "El archivo no trae ningún Contacto__c"}), 400
            nombre = (request.form.get("nombre") or "").strip() or archivo.filename.rsplit(".", 1)[0]
            creadas = [_seguimiento_nueva(nombre, contactos, desde, (request.form.get("operador") or "").strip(),
                                          "", (request.form.get("estrategia") or "").strip())]
        db.session.commit()
    except ValueError as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        db.session.rollback()
        logger.exception("Seguimiento de tareas: no se pudo crear la tarea")
        return jsonify({"error": f"No se pudo leer el archivo: {e}"}), 400
    log_activity(f"Seguimiento tareas: {len(creadas)} tarea(s) creada(s) desde {desde:%d/%m %H:%M}")
    return jsonify({"ok": True, "creadas": [t.to_dict() for t in creadas]})


@app.route("/api/contacto/seguimiento/<int:tarea_id>/<accion>", methods=["POST"])
def contacto_seguimiento_accion(tarea_id, accion):
    """accion = cargada (se mide desde ahora), cerrar (deja de medirse) o reabrir."""
    from database import TareaSeguimiento
    t = TareaSeguimiento.query.get_or_404(tarea_id)
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None, second=0, microsecond=0)
    if accion == "cargada":
        t.desde, t.hasta = ahora, None
    elif accion == "cerrar":
        t.hasta = ahora
    elif accion == "reabrir":
        t.hasta = None
    else:
        return jsonify({"error": "Acción no válida"}), 400
    db.session.commit()
    return jsonify({"ok": True, "tarea": t.to_dict()})


@app.route("/api/contacto/seguimiento/<int:tarea_id>", methods=["DELETE"])
def contacto_seguimiento_borrar(tarea_id):
    from database import TareaSeguimiento
    t = TareaSeguimiento.query.get_or_404(tarea_id)
    db.session.delete(t)
    db.session.commit()
    return jsonify({"ok": True})


@app.route("/api/contacto/seguimiento/<int:tarea_id>/excel")
def contacto_seguimiento_excel(tarea_id):
    """Los Contacto__c de la tarea, para volver a cargarla."""
    from database import TareaSeguimiento
    t = TareaSeguimiento.query.get_or_404(tarea_id)
    salida = io.BytesIO()
    pd.DataFrame({"Contacto__c": json.loads(t.contactos or "[]")}).to_excel(salida, index=False)
    salida.seek(0)
    return send_file(salida, as_attachment=True, download_name=f"{_safe_filename(t.nombre)}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ========== ESTRATEGIAS ==========
# Ver estrategias.py: tarea (según localizado_historico), operadores,
# cuartiles de barridos y de gestiones, banco de estrategias, día y franja →
# contactos y ventas esperadas y queries para SMS, MAIL, ROBOT y
# Predictivo / IVR. La historia (6 meses cerrados, vistos el mismo día del
# mes) se calcula una vez al día y queda en cache/ (solo lee BigQuery).

@app.route("/estrategias")
def estrategias_pagina():
    return render_template("estrategias.html")


@app.route("/api/estrategias")
def estrategias_datos():
    """?objetivo=&operadores=a|b&cuartiles_b=1,3&cuartiles_g=2&estrategias=x,y&fecha=AAAA-MM-DD&dia=&franja=&cantidad=&refrescar=1
    fecha (de envío de la base) manda sobre dia."""
    import estrategias as _es
    ahora = datetime.now(COLOMBIA_TZ)
    hoy = ahora.date()
    objetivo = (request.args.get("objetivo") or "todos").strip()
    if objetivo not in _es.OBJETIVOS:
        return jsonify({"error": "Objetivo no válido"}), 400
    ops = [o for o in (request.args.get("operadores") or "").split("|") if o.strip()]
    activas = [e for e in (request.args.get("estrategias") or "").split(",") if e.strip()]
    franja = (request.args.get("franja") or "").strip()
    try:
        cuartiles = {col: [int(q) for q in (request.args.get(f"cuartiles_{col}") or "").split(",") if q.strip()]
                     for col in _es.CUARTILES_DE}
        dia = int(request.args.get("dia") or 0)
        fecha = request.args.get("fecha")
        fecha = datetime.strptime(fecha, "%Y-%m-%d").date() if fecha else None
        cantidad = request.args.get("cantidad")
        cantidad = max(1, int(cantidad)) if cantidad not in (None, "") else None
    except ValueError:
        return jsonify({"error": "Cuartiles, día y cantidad deben ser números y la fecha AAAA-MM-DD"}), 400
    if fecha:
        dia = _es.dia_bigquery(fecha)
        if dia not in _es.DIAS:
            return jsonify({"error": "Los domingos no se gestiona: elige otra fecha"}), 400
    refrescar = request.args.get("refrescar") == "1"
    try:
        client = get_bigquery_client()
        hist = _es.historia(client, hoy)
        viv = _es.vivo(client, hoy, refrescar)
        lista_ops = _es.operadores(viv["clientes"])
        validos = {o["operador"] for o in lista_ops}
        ops = [o for o in ops if o in validos]
        datos = _es.generar(hist, viv, objetivo, ops, cuartiles, activas, dia, franja, cantidad, hoy, ahora, fecha)
    except Exception as e:
        logger.exception("Error generando la estrategia")
        return jsonify({"error": f"No se pudieron leer los datos de BigQuery: {e}"}), 500
    datos["operadores_lista"] = lista_ops
    datos["objetivos"] = {k: v["nombre"] for k, v in _es.OBJETIVOS.items()}
    datos["dias"] = _es.DIAS
    datos["franjas"] = [[k, v] for k, v in _es.NOMBRE_FRANJA.items()]  # lista: jsonify ordena las claves
    datos["actualizado"] = ahora.strftime("%d/%m/%Y %H:%M")
    return jsonify(datos)


def estrategias_historia_arranque():
    """Deja lista la historia del día para que la primera consulta no espere."""
    import estrategias as _es
    try:
        _es.historia(get_bigquery_client(), datetime.now(COLOMBIA_TZ).date())
    except Exception as e:
        logger.exception(f"Estrategias: no se pudo preparar la historia: {e}")


scheduler.add_job(
    estrategias_historia_arranque,
    trigger=DateTrigger(run_date=datetime.now(COLOMBIA_TZ) + timedelta(minutes=2)),
    id="estrategias_historia_arranque",
    replace_existing=True,
)
scheduler.add_job(
    estrategias_historia_arranque,
    trigger=CronTrigger(hour=6, minute=0, timezone=COLOMBIA_TZ),
    id="estrategias_historia_dia",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
    misfire_grace_time=3600,
)


# ========== AGENTES ==========
# Ver agentes.py: por operación del cliente y por agente, tiempo hablado
# (marcador), contactos (gestiones), ventas (acuerdos) y recaudo (al agente de
# la última gestión), comparados con el mejor agente de su operación.

@app.route("/agentes")
def agentes_pagina():
    return render_template("contacto/agentes.html")


def _agentes_datos(refrescar=False):
    """?desde=AAAA-MM-DD&hasta=AAAA-MM-DD (incluidos; por defecto hoy)."""
    import agentes as _ag
    ahora = datetime.now(COLOMBIA_TZ)

    def fecha(nombre):
        try:
            return datetime.strptime((request.args.get(nombre) or "").strip(), "%Y-%m-%d").date()
        except ValueError:
            return ahora.date()
    return _ag.datos(get_bigquery_client(), fecha("desde"), fecha("hasta"), ahora, refrescar), ahora


@app.route("/api/agentes")
def agentes_datos():
    """?desde=&hasta=&refrescar=1"""
    inicio = time.time()
    try:
        datos, ahora = _agentes_datos(request.args.get("refrescar") == "1")
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.exception("Error leyendo datos de Agentes")
        return jsonify({"error": f"No se pudieron leer los datos de BigQuery: {e}"}), 500
    # Hora de los datos (la lectura de BigQuery, que puede venir de la caché), no la del pedido.
    datos["actualizado"] = datos.get("leido_bigquery") or ahora.strftime("%d/%m/%Y %H:%M")
    logger.info(f"[AGENTES] datos {datos.get('desde')} → {datos.get('hasta')} en {time.time() - inicio:.1f} s")
    return jsonify(datos)


@app.route("/api/agentes/leer-estaq", methods=["POST"])
def agentes_leer_estaq():
    """Botón "Actualizar EstaQ" (jtortiz 29/10/2026): relee ya el informe de hoy, la foto en
    vivo y (si toca) los skills, lo mismo que el job estaq_agentes_hoy. Espera hasta 25 s a que
    EstaQ se desocupe (una carga o los avisos tienen la sesión única) y nunca la corta; si la
    última lectura tiene menos de 30 s no vuelve a entrar. Solo lee EstaQ."""
    from modo_prueba import es_copia_prueba
    import estaq_agentes as _ea
    if es_copia_prueba():
        return jsonify({"error": "La copia de prueba no entra a EstaQ."}), 409
    hoy = datetime.now(COLOMBIA_TZ).date()

    def leido():
        return (_ea.guardado(hoy.isoformat()) or {}).get("leido")

    antes = leido()
    if antes:
        hace = (datetime.now() - datetime.strptime(antes, "%Y-%m-%d %H:%M:%S")).total_seconds()
        if hace < 30:
            return jsonify({"ok": True, "leido": antes, "mensaje": f"EstaQ se leyó hace {int(hace)} s: ya está al día."})
    inicio = time.time()
    try:
        if not _ea.actualizar_hoy(hoy, log=logger.info, espera=25):
            return jsonify({"error": "EstaQ sigue ocupado (una carga de campañas o una revisión). Intenta en un minuto."}), 409
    except Exception as e:
        logger.warning(f"Agentes: no se pudo leer EstaQ: {e}")
        return jsonify({"error": f"No se pudo leer EstaQ: {e}"}), 502
    logger.info(f"[AGENTES] EstaQ leído con el botón en {time.time() - inicio:.1f} s")
    return jsonify({"ok": True, "leido": leido()})


@app.route("/api/agentes/excel")
def agentes_excel():
    """Excel con tres hojas: agentes, agentes por operación y alertas."""
    import agentes as _ag
    try:
        datos, ahora = _agentes_datos()
        hojas = _ag.hojas_excel(datos)
    except Exception as e:
        logger.exception("Error generando Excel de Agentes")
        return jsonify({"error": f"No se pudo generar el Excel: {e}"}), 500
    bio = io.BytesIO()
    with pd.ExcelWriter(bio) as xw:
        for nombre, filas in hojas.items():
            pd.DataFrame(filas).to_excel(xw, index=False, sheet_name=nombre)
    bio.seek(0)
    return send_file(bio, as_attachment=True,
                     download_name=f"Agentes_{datos['desde']}_a_{datos['hasta']}_{ahora.strftime('%Y%m%d_%H%M')}.xlsx",
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


# ========== ACUERDOS ==========
# Ver acuerdos.py: la página lee siempre Temporal.Omnic_Acuerdos y
# Omnic_Acuerdos_Flujos (pocos MB). "Actualizar datos" las recalcula (~26 GB,
# ~30 s), como mucho cada 30 minutos; en la copia de prueba no se escribe.

_acuerdos_bq = None


def _acuerdos_cliente():
    """Un solo cliente de BigQuery para Acuerdos (crearlo tarda ~2 s)."""
    global _acuerdos_bq
    if _acuerdos_bq is None:
        _acuerdos_bq = get_bigquery_client()
    return _acuerdos_bq


# ── Performance › Cumplimiento ──────────────────────────────────────────────
# Meta de recaudo contra recaudo por día y operación, con las reglas del Looker
# del comité (ver cumplimiento.py).

@app.route("/cumplimiento")
def cumplimiento_pagina():
    return render_template("contacto/cumplimiento.html")


@app.route("/api/cumplimiento")
def cumplimiento_datos():
    import cumplimiento as _cu
    ahora = datetime.now(COLOMBIA_TZ)
    hoy = ahora.date()
    meses = _cu.meses_disponibles(hoy)
    mes = request.args.get("mes")
    if mes and mes not in meses:
        return jsonify({"error": f"Mes no disponible: {mes}"}), 400
    try:
        import contacto as _ct
        client, refrescar = get_bigquery_client(), request.args.get("refrescar") == "1"
        # Abre en el mes que el comité tiene abierto (el anterior mientras el nuevo no tiene metas).
        mes_c = _ct.mes_comite(client, hoy, refrescar)
        mes = mes or mes_c
        en_curso = mes == mes_c
        datos = _cu.leer(client, mes, hoy, refrescar, en_curso)
        # Recaudo de hoy = el del Inicio (casi en vivo); el resto sigue siendo el del comité.
        rec_hoy = None
        if mes == hoy.strftime("%Y-%m"):
            try:
                rec_hoy = _cu.recaudo_hoy(client, hoy, refrescar)
            except Exception:
                logger.exception("Cumplimiento: no se pudo leer el recaudo de hoy del Inicio")
        salida = _cu.calcular(datos, mes, hoy, rec_hoy, en_curso)
        salida["mes_comite"] = mes_c
    except Exception as e:
        logger.exception("Error leyendo Cumplimiento")
        return jsonify({"error": f"No se pudieron leer los datos de BigQuery: {e}"}), 500
    salida["meses"] = meses
    salida["actualizado"] = ahora.strftime("%d/%m/%Y %H:%M")
    return jsonify(salida)


# ── Performance › Ritmo de recaudo ──────────────────────────────────────────
# Recaudo de hoy por operación contra nuestra meta, la del comité y el mejor mes en el mismo día
# hábil, y si a esta hora vamos bien o hay que apretar (ritmo_recaudo.py). Solo lee BigQuery;
# la meta propia vive en app.db (MetaRecaudoPropia) y solo Admin la cambia (POST).

@app.route("/recaudo-ritmo")
def recaudo_ritmo_pagina():
    return render_template("contacto/recaudo_ritmo.html")


def _ritmo_metas_propias() -> dict:
    from database import MetaRecaudoPropia
    return {m.bloque: m.valor for m in MetaRecaudoPropia.query.all()}


@app.route("/api/recaudo-ritmo")
def recaudo_ritmo_datos():
    import ritmo_recaudo as _rr
    ahora = datetime.now(COLOMBIA_TZ)
    curva = (load_config().get("ritmo_recaudo") or {}).get("curva") or None
    try:
        salida = _rr.leer(get_bigquery_client(), ahora.date(), ahora.hour * 60 + ahora.minute,
                          _ritmo_metas_propias(), curva, request.args.get("refrescar") == "1")
    except Exception as e:
        logger.exception("Error leyendo Ritmo de recaudo")
        return jsonify({"error": f"No se pudieron leer los datos de BigQuery: {e}"}), 500
    salida["actualizado"] = ahora.strftime("%d/%m/%Y %H:%M")
    salida["bloques_editables"] = [[b, n] for b, n in __import__("cumplimiento").BLOQUES if b in _rr.BLOQUES_RITMO]
    return jsonify(salida)


@app.route("/api/recaudo-ritmo/meta", methods=["POST"])
def recaudo_ritmo_meta():
    """{bloque, valor}: nuestra meta diaria de recaudo para ese bloque (0 la quita). Solo Admin."""
    import ritmo_recaudo as _rr
    from database import MetaRecaudoPropia
    data = request.get_json(silent=True) or {}
    bloque = str(data.get("bloque") or "").upper()
    if bloque not in _rr.BLOQUES_RITMO:
        return jsonify({"error": "Operación no válida."}), 400
    try:
        valor = float(str(data.get("valor") or 0).replace(".", "").replace(",", ".").replace("$", "").strip() or 0)
    except ValueError:
        return jsonify({"error": "El valor debe ser un número en pesos."}), 400
    if valor < 0 or valor > 1e11:
        return jsonify({"error": "Valor fuera de rango."}), 400
    m = MetaRecaudoPropia.query.get(bloque)
    if valor == 0:
        if m:
            db.session.delete(m)
    else:
        if not m:
            m = MetaRecaudoPropia(bloque=bloque)
            db.session.add(m)
        m.valor = valor
        m.actualizado = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
        m.usuario = registro_logs.usuario_sesion()
    db.session.commit()
    return jsonify({"ok": True, "metas": _ritmo_metas_propias()})


# ── Performance › Flujos ────────────────────────────────────────────────────
# Seguimiento de flujos (p. ej. RBK · Perdidos): pasos en orden con sus campañas del marcador,
# medidos en la página con /api/ivr/dashboard y /api/ivr/resultados (flujos_seguimiento.py).
# Crear, editar y borrar = POST/DELETE, solo Admin.

@app.route("/flujos")
def flujos_pagina():
    import flujos_seguimiento as _fs
    return render_template("contacto/flujos.html", canales=_fs.CANALES, operaciones=_fs.OPERACIONES,
                           canales_crear=_fs.CANALES_CREAR, defecto_crear=_fs.DEFECTO_CREAR, proveedores_sms=_fs.PROVEEDORES_SMS,
                           resultados=_fs.RESULTADOS, cajas=[[k, n, list(r)] for k, n, r in _fs.CAJAS],
                           recetas=_fs.recetas_para_pantalla(), max_lineas=_fs.MAX_LINEAS,
                           mensajes_defecto=_fs.mensajes_defecto(),
                           tipos_mensaje=[[k, n, l or _fs.MAX_MENSAJE_SMS, e] for k, n, l, e in _fs.TIPOS_MENSAJE],
                           nombres_op={**_fs.NOMBRE_OPERACION, "OTROS": "Otros"})


@app.route("/api/flujos")
def flujos_lista():
    import flujos_seguimiento as _fs
    from database import FlujoSeguimiento
    hoy = datetime.now(COLOMBIA_TZ).date()
    salida = []
    for f in FlujoSeguimiento.query.order_by(FlujoSeguimiento.desde.desc(), FlujoSeguimiento.id.desc()).all():
        d = f.to_dict()
        try:
            ini, fin = _fs.rango(f.desde, f.hasta, hoy)
            d["medir_desde"], d["medir_hasta"] = ini.isoformat(), fin.isoformat()
        except ValueError as e:
            d["medir_desde"] = d["medir_hasta"] = ""
            d["aviso"] = str(e)
        salida.append(d)
    return jsonify({"flujos": salida, "hoy": hoy.isoformat()})


@app.route("/api/flujos/<int:flujo_id>/atribucion")
def flujos_atribucion(flujo_id):
    """Resultados de campañas compartidas, repartidos por origen del Puente sin exponer clientes."""
    import flujos_seguimiento as _fs
    from database import FlujoSeguimiento, PuenteIvrEnviado
    flujo_db = FlujoSeguimiento.query.get(flujo_id)
    if flujo_db is None:
        return jsonify({"error": "Ese flujo ya no existe."}), 404
    flujos = [f.to_dict() for f in FlujoSeguimiento.query.all()]
    vacio = _fs.atribuir_eventos_compartidos(flujos, [], [], flujo_id)
    campanas = vacio["campanas_compartidas"]
    if not campanas:
        return jsonify(vacio)

    hoy = datetime.now(COLOMBIA_TZ).date()
    try:
        desde, hasta = _fs.rango(flujo_db.desde, flujo_db.hasta, hoy)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if not _ivr_init_bq():
        return jsonify({"error": "No se pudo inicializar BigQuery."}), 500
    try:
        from resultados_marcador import eventos_compartidos
        import puente_ivr as _pi
        eventos = eventos_compartidos(bq_client, desde, hasta, hoy, campanas)
        for evento in eventos:
            cliente = str(evento.get("cliente") or "").strip()
            evento["clave"] = _pi.clave_cliente(cliente, "") if cliente and cliente.upper() != "SENUELO" else ""
        envios = (PuenteIvrEnviado.query
                  .filter(PuenteIvrEnviado.campana_destino.in_(campanas),
                          PuenteIvrEnviado.dia <= hasta)
                  .all())
        datos_envios = [{"clave": e.clave, "campana_origen": e.campana_origen,
                         "campana_destino": e.campana_destino} for e in envios]
        return jsonify(_fs.atribuir_eventos_compartidos(flujos, eventos, datos_envios, flujo_id))
    except Exception as exc:
        logger.exception("Error atribuyendo resultados de campañas compartidas en Flujos")
        return jsonify({"error": str(exc)}), 500


@app.route("/api/flujos/<int:flujo_id>/recuperados")
def flujos_recuperados(flujo_id):
    """Perdidos que volvieron a tener contacto efectivo después de que el flujo los marcó, por
    operación y contra la meta (flujos_recuperados.py). campanas = IDs medidos del flujo. Solo
    cifras, sin clientes."""
    import flujos_seguimiento as _fs
    import flujos_recuperados as _fr
    from database import FlujoSeguimiento
    flujo_db = FlujoSeguimiento.query.get(flujo_id)
    if flujo_db is None:
        return jsonify({"error": "Ese flujo ya no existe."}), 404
    hoy = datetime.now(COLOMBIA_TZ).date()
    try:
        desde, hasta = _fs.rango(flujo_db.desde, flujo_db.hasta, hoy)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if not _ivr_init_bq():
        return jsonify({"error": "No se pudo inicializar BigQuery."}), 500
    try:
        return jsonify(_fr.obtener(bq_client, request.args.get("campanas") or "", desde, hasta, hoy))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        logger.exception("Error midiendo los recuperados de un flujo")
        return jsonify({"error": str(exc)}), 500


@app.route("/api/flujos", methods=["POST"])
@app.route("/api/flujos/<int:flujo_id>", methods=["POST"])
def flujos_guardar(flujo_id=None):
    import flujos_seguimiento as _fs
    from database import FlujoSeguimiento
    hoy = datetime.now(COLOMBIA_TZ).date()
    try:
        campos = _fs.leer_flujo(request.get_json(silent=True) or {}, hoy)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    f = FlujoSeguimiento.query.get(flujo_id) if flujo_id else FlujoSeguimiento()
    if f is None:
        return jsonify({"error": "Ese flujo ya no existe."}), 404
    f.nombre, f.operacion, f.objetivo = campos["nombre"], campos["operacion"], campos["objetivo"]
    f.desde, f.hasta, f.notas = campos["desde"], campos["hasta"], campos["notas"]
    f.pasos = json.dumps(campos["pasos"], ensure_ascii=False)
    f.actualizado = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    f.usuario = registro_logs.usuario_sesion()
    if not flujo_id:
        db.session.add(f)
    db.session.commit()
    return jsonify({"ok": True, "flujo": f.to_dict()})


def _flujos_ajustes():
    """⚙️ Ajustes de Flujos guardados en app.db (AjusteFlujos) → ajustes completos con valores por defecto."""
    import flujos_seguimiento as _fs
    from database import AjusteFlujos
    filas = []
    for a in AjusteFlujos.query.all():
        try:
            filas.append((a.clave, json.loads(a.datos or "{}")))
        except ValueError:
            continue
    return _fs.ajustes_de_filas(filas)


@app.route("/api/flujos/<int:flujo_id>/mensajes", methods=["POST"])
def flujos_mensajes_guardar(flujo_id):
    """Mensajes del flujo por operación: SMS, audio de la doble vía (solo para leerlo) y SMS a quien
    escuchó y no marcó (Admin, como toda ruta no-GET). Vacío = el de por defecto."""
    import flujos_seguimiento as _fs
    from database import FlujoSeguimiento
    f = FlujoSeguimiento.query.get(flujo_id)
    if f is None:
        return jsonify({"error": "Ese flujo ya no existe."}), 404
    try:
        mensajes = _fs.normalizar_mensajes(request.get_json(silent=True) or {})
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    f.mensajes = json.dumps(mensajes, ensure_ascii=False)
    f.actualizado = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    f.usuario = registro_logs.usuario_sesion()
    db.session.commit()
    return jsonify({"ok": True, "flujo": f.to_dict()})


@app.route("/api/flujos/ajustes")
def flujos_ajustes_ver():
    """La ruedita: ajustes actuales + quién y cuándo los cambió por última vez. No llama a EstaQ."""
    import flujos_seguimiento as _fs
    from database import AjusteFlujos
    ultima = AjusteFlujos.query.order_by(AjusteFlujos.actualizado.desc()).first()
    return jsonify({"ajustes": _flujos_ajustes(), "operaciones": list(_fs.OPERACIONES_AJUSTE),
                    "nombres": _fs.NOMBRE_OPERACION,
                    "actualizado": ultima.actualizado.strftime("%Y-%m-%d %H:%M") if ultima else "",
                    "usuario": (ultima.usuario or "") if ultima else ""})


@app.route("/api/flujos/ajustes", methods=["POST"])
def flujos_ajustes_guardar():
    """Guarda la ruedita completa (Admin, como toda ruta no-GET). Los operadores que ya no vienen se borran."""
    import flujos_seguimiento as _fs
    from database import AjusteFlujos
    try:
        ajustes = _fs.normalizar_ajustes(request.get_json(silent=True) or {})
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    ahora, quien = datetime.now(COLOMBIA_TZ).replace(tzinfo=None), registro_logs.usuario_sesion()
    filas = dict(_fs.filas_de_ajustes(ajustes))
    existentes = {a.clave: a for a in AjusteFlujos.query.all()}
    for clave, datos in filas.items():
        texto = json.dumps(datos, ensure_ascii=False, sort_keys=True)
        a = existentes.get(clave)
        if a is None:
            db.session.add(AjusteFlujos(clave=clave, datos=texto, actualizado=ahora, usuario=quien))
        elif a.datos != texto:
            a.datos, a.actualizado, a.usuario = texto, ahora, quien
    for clave, a in existentes.items():
        if clave not in filas:
            db.session.delete(a)
    db.session.commit()
    log_task(f"⚙️ Flujos: ajustes guardados por {quien or 'sin usuario'} "
             f"({len(ajustes['operadores'])} operador(es) con ajuste propio)")
    return jsonify({"ok": True, "ajustes": ajustes})


@app.route("/api/flujos/receta", methods=["POST"])
def flujos_armar_receta():
    """Receta + operación + segmento (+ líneas) → flujo para revisar en el formulario, con lo de la
    ruedita y lo que le falte en "faltan". No guarda nada."""
    import flujos_seguimiento as _fs
    d = request.get_json(silent=True) or {}
    try:
        flujo = _fs.armar_receta(d.get("receta"), d.get("operacion"), d.get("segmento"), d.get("lineas"),
                                 datetime.now(COLOMBIA_TZ).date(), _flujos_ajustes())
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"ok": True, "flujo": flujo})


@app.route("/api/flujos/<int:flujo_id>/copiar", methods=["POST"])
def flujos_copiar(flujo_id):
    """Copia un flujo a otra operación y lo guarda como flujo nuevo (los IDs de campaña no se copian)."""
    import flujos_seguimiento as _fs
    from database import FlujoSeguimiento
    origen = FlujoSeguimiento.query.get(flujo_id)
    if origen is None:
        return jsonify({"error": "Ese flujo ya no existe."}), 404
    hoy = datetime.now(COLOMBIA_TZ).date()
    try:
        datos, avisos = _fs.copiar_a_operacion(origen.to_dict(), (request.get_json(silent=True) or {}).get("operacion"),
                                               hoy, _flujos_ajustes())
        campos = _fs.leer_flujo(datos, hoy)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    f = FlujoSeguimiento(nombre=campos["nombre"], operacion=campos["operacion"], objetivo=campos["objetivo"],
                         desde=campos["desde"], hasta=campos["hasta"], notas=campos["notas"],
                         pasos=json.dumps(campos["pasos"], ensure_ascii=False), mensajes=origen.mensajes,
                         usuario=registro_logs.usuario_sesion())
    db.session.add(f)
    db.session.commit()
    return jsonify({"ok": True, "flujo": f.to_dict(), "avisos": avisos})


@app.route("/api/flujos/<int:flujo_id>/activar", methods=["POST"])
def flujos_activar(flujo_id):
    """
    «Activar» (rodri 07/12/2026): sin confirmar devuelve el plan de hoy (qué campañas crea, la carga del
    paso 1 y los puentes de las ramas) y lo que falta; con {"confirmar": true} lo hace: crea en EstaQ las
    campañas de los pasos «Omnic la crea», programa la carga de la consulta del paso 1 y crea un Puente en
    vivo por rama. Si algo falla a mitad, para y dice qué alcanzó a crear (nunca se reintenta solo: cada
    campaña creada es real). Una vez por día por flujo. Reglas en flujos_activar.py.
    """
    import flujos_activar as _fa
    from database import FlujoSeguimiento
    f = FlujoSeguimiento.query.get(flujo_id)
    if f is None:
        return jsonify({"error": "Ese flujo ya no existe."}), 404
    d = request.get_json(silent=True) or {}
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    hoy = ahora.date().isoformat()
    flujo = f.to_dict()
    pl = _fa.plan(flujo, _flujos_ajustes(), ahora.strftime("%H:%M"))
    previo = flujo.get("activado") or {}
    if previo.get("fecha") == hoy:
        pl["faltan"].insert(0, f"Este flujo ya se activó hoy a las {previo.get('hora', '?')} "
                               f"(campañas {', '.join('#' + str(x) for x in (previo.get('campanas') or {}).values()) or '—'}).")
    try:
        from horario_contacto import motivo_fuera_de_horario
        motivo = motivo_fuera_de_horario(ahora)
        if motivo:
            pl["faltan"].append(motivo)
    except Exception:
        pass
    resumen = {"plan": _fa.texto_plan(pl, flujo["pasos"]), "faltan": pl["faltan"], "avisos": pl["avisos"]}
    if not d.get("confirmar") or pl["faltan"]:
        return jsonify({"ok": not pl["faltan"], **resumen})
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return jsonify({"error": "La copia de prueba no crea campañas en EstaQ ni puentes."}), 400
    with _ESTAQ_EN_USO:
        hecho, error = _flujos_ejecutar_activacion(f, flujo, pl, ahora)
    f.activado = json.dumps({**hecho, "fecha": hoy, "hora": ahora.strftime("%H:%M"),
                             "usuario": registro_logs.usuario_sesion(), "error": error}, ensure_ascii=False)
    db.session.commit()
    creadas = ", ".join(f"paso {int(k) + 1}: #{v}" for k, v in hecho["campanas"].items())
    log_task(f"🚀 Flujo #{f.id} «{f.nombre}» activado: campañas {creadas or '—'}, programación "
             f"{hecho.get('programacion') or '—'}, puentes {hecho['puentes'] or '—'}" + (f" · ERROR: {error}" if error else ""))
    if error:
        return jsonify({"error": f"{error} Alcanzó a crear: campañas {creadas or 'ninguna'}; "
                                 f"puentes {', '.join('#' + str(x) for x in hecho['puentes']) or 'ninguno'}. "
                                 f"Revísalo antes de volver a activar.", "hecho": hecho}), 500
    return jsonify({"ok": True, "hecho": hecho, **resumen,
                    "message": f"Flujo activado: campañas {creadas or 'existentes'}, "
                               f"{len(hecho['puentes'])} puente(s)" + (", carga del paso 1 programada" if hecho.get("programacion") else "") + "."})


def _flujos_ejecutar_activacion(f, flujo, pl, ahora):
    """Hace el plan de flujos_activar. Devuelve (hecho, error o None); hecho = lo que sí quedó creado."""
    import flujos_activar as _fa
    import revision_predictivos as _rp
    import puente_ivr as _pi
    import puente_ivr_web as _piw
    from database import ProgramacionIvr, PuenteIvr, ProgramacionSms
    from services.estaq_service import EstaqClient, preparar_campos_tipo, COLUMNA_CONTACTO, DESTINO_CONTACTO
    hecho = {"campanas": {}, "programacion": None, "puentes": [], "sms": []}
    hoy = ahora.date().isoformat()
    usuario = registro_logs.usuario_sesion()
    ids, rutas = {}, {}   # rutas[paso] = [{clave, campana}]: cada cliente a la campaña de su operación
    try:
        cliente = None

        def crear(c, nombre_c, skill):
            nonlocal cliente
            if cliente is None:
                cliente = EstaqClient()
                cliente.login()
            campos = {"Nombre": nombre_c, "DiaInicio": hoy, "DiaFinal": hoy, "HoraInicio": c["hora"],
                      "Factor": str(c["lineas"]), "TiempoDial": "25"}
            audios = {}
            if c["tipo_marcado"] == "predictivo":
                campos.update(_rp.campos_estaq())
                campos["ColaDestino"] = str(skill)
            else:
                audios["AudioInicial"] = ("silencio.wav", _fa.audio_silencio())
            campos.update({"NroPasadas": str(c["vueltas"]), "TiempoRemarcar": str(c["remarcado_min"])})
            datos = preparar_campos_tipo(c["tipo_marcado"], campos, audios)
            campana_id, nombre = _ivr_crear_campana_estaq(cliente, datos, audios)
            _ivr_guardar_cargue(campana_id, nombre, c["tipo_marcado"], None, [], [], "creada",
                                f"Creada por «Activar» del flujo #{f.id}.", usuario=usuario)
            return str(campana_id), nombre

        for c in pl["campanas"]:
            if c.get("sms"):
                continue
            if c.get("grupos"):   # un predictivo por operación/operador, cada uno con su skill
                rutas[c["paso"]] = []
                for g in c["grupos"]:
                    cid, _ = crear(c, g["nombre"], g["skill"])
                    rutas[c["paso"]].append({"clave": g["clave"], "campana": cid})
                ids[c["paso"]] = [r["campana"] for r in rutas[c["paso"]]]
                hecho["campanas"][str(c["paso"])] = ", ".join(ids[c["paso"]])
                continue
            if c.get("rutas") and not c["crear"]:
                rutas[c["paso"]] = list(c["rutas"])
                ids[c["paso"]] = [r["campana"] for r in c["rutas"]]
                continue
            if not c["crear"]:
                ids[c["paso"]] = [str(x) for x in flujo["pasos"][c["paso"]].get("campanas") or []]
                continue
            campana_id, nombre = crear(c, c["nombre"], c["skill"])
            hecho["campanas"][str(c["paso"])] = campana_id
            ids[c["paso"]] = [campana_id]
            c["creada_nombre"] = nombre

        carga = pl["carga"]
        if carga and rutas.get(0):
            # Paso 1 de varias operaciones: puente con la consulta del paso 1 y una ruta por operación.
            p0 = PuenteIvr(nombre=f"Flujo {f.id} · carga P1 por operación"[:120], usuario=usuario,
                           campana_destino="", rutas=json.dumps(rutas[0], ensure_ascii=False), resultados="[]",
                           fuente=_pi.FUENTE_CONSULTA, consulta_sql=carga["consulta"].strip().rstrip(";"),
                           cada_minutos=_fa.CADA_CONSULTA_MIN,
                           hora_inicio=carga["hora"] if carga["hora"] > ahora.strftime("%H:%M") else None,
                           max_por_vuelta=_pi.MAX_POR_VUELTA_DEFECTO, activo=True)
            db.session.add(p0)
            db.session.commit()
            _piw.agendar(p0)
            hecho["puentes"].append(p0.id)
        elif carga and ids.get(0):
            columnas = _flujos_columnas_consulta(carga["consulta"])
            tel = next((x for x in (_fa.COLUMNA_TELEFONO, "Telefono", "telefono", "Telefono_1", "tel", "h1")
                        if x in columnas), None)
            if not tel:
                raise ValueError("La consulta del paso 1 no trae una columna de teléfono (tel1).")
            mapeo = {"Telefono 1": tel, DESTINO_CONTACTO: COLUMNA_CONTACTO}
            for col, destino in (("tel2", "Telefono 2"), ("tel3", "Telefono 3")):
                if col in columnas:
                    mapeo[destino] = col
            c0 = pl["campanas"][0]
            cuando = datetime.strptime(f"{hoy} {carga['hora']}", "%Y-%m-%d %H:%M")
            prog = ProgramacionIvr(nombre=(c0.get("creada_nombre") or c0["nombre"])[:100],
                                   tipo_marcado=c0["tipo_marcado"] or "predictivo",
                                   consulta_sql=carga["consulta"].strip().rstrip(";"),
                                   campos="{}",
                                   mapeo=json.dumps(mapeo, ensure_ascii=False), excluir_duplicados=True,
                                   alcance_duplicados="general", fecha_programada=max(cuando, ahora + timedelta(minutes=1)),
                                   tipo_programacion="simple", campana_id=ids[0][0], usuario=usuario)
            db.session.add(prog)
            db.session.flush()
            # La campaña ya existe, pero la carga revisa los campos del tipo: nombre, skill o audio mudo.
            campos_prog = {"Nombre": prog.nombre, "_descripcion_correo": f"Flujo {f.nombre}"[:300]}
            if prog.tipo_marcado == "predictivo":
                campos_prog["ColaDestino"] = str(c0.get("skill") or "")
            else:
                carpeta = os.path.join(IVR_CARPETA_AUDIOS, str(prog.id))
                os.makedirs(carpeta, exist_ok=True)
                ruta = os.path.join(carpeta, "AudioInicial.wav")
                with open(ruta, "wb") as fh:
                    fh.write(_fa.audio_silencio())
                campos_prog["_audios"] = {"AudioInicial": ruta}
            prog.campos = json.dumps(campos_prog, ensure_ascii=False)
            db.session.commit()
            agendar_programacion_ivr(prog)
            hecho["programacion"] = prog.id

        for b in pl["puentes"]:
            origen, destino = ids.get(b["de"]) or [], (ids.get(b["a"]) or [None])[0]
            if not origen or not destino:
                continue
            rutas_b = rutas.get(b["a"]) or []
            # Con rutas la general queda vacía: un cliente de una operación sin campaña no se pasa.
            p = PuenteIvr(nombre=b["nombre"], usuario=usuario, campana_destino="" if rutas_b else str(destino),
                          rutas=json.dumps(rutas_b, ensure_ascii=False),
                          resultados=json.dumps(b["resultados"], ensure_ascii=False),
                          cada_minutos=b["cada_minutos"], hora_inicio=b["hora_inicio"],
                          max_por_vuelta=_pi.MAX_POR_VUELTA_DEFECTO, activo=True)
            if b["fuente"] == "ivr":
                p.fuente, p.origen_ids = _pi.FUENTE_IVR, ", ".join(origen)
            else:
                p.fuente = _pi.FUENTE_CONSULTA
                p.consulta_sql = _fa.consulta_rama(origen, b["resultados"], b["tel_origen"], b["telefono"])
            db.session.add(p)
            db.session.commit()
            _piw.agendar(p)
            hecho["puentes"].append(p.id)

        # SMS (bcrodriguez 10/12/2026): una programación SMS de una vez a la hora del paso. El envío
        # aplica el filtro de cartera, tutelas, horario y la copia de prueba (agendar no la agenda).
        for m in pl.get("sms") or []:
            if m.get("resultados"):
                origen = ids.get(m["de"]) or []
                if not origen:
                    continue
                sql = _fa.consulta_rama(origen, m["resultados"], m["tel_origen"], m["telefono"])
            else:
                sql = m["consulta"].strip().rstrip(";")
            if m.get("mensajes"):   # sin mensaje propio: el de la operación de cada cliente
                sql = _fa.sql_con_mensaje(sql, m["mensajes"])
            cuando = datetime.strptime(f"{hoy} {m['hora']}", "%Y-%m-%d %H:%M")
            prog_sms = ProgramacionSms(tipo_programacion="simple", consulta_sql=sql, plantilla=m["mensaje"],
                                       campana=m["nombre"][:100], usuario=usuario or "flujos", estado="pendiente",
                                       fecha_programada=max(cuando, ahora + timedelta(minutes=1)),
                                       hora_inicio=m["hora"], proveedor=m["proveedor"])
            if m.get("cada_minutos"):
                # Rama → SMS: vueltas solo de hoy; cada cliente lo recibe una vez, apenas aparece en la rama.
                prog_sms.tipo_programacion, prog_sms.cada_minutos = "recurrente", m["cada_minutos"]
                prog_sms.hora_fin, prog_sms.fecha_fin = _fa.HORA_FIN_SMS_RAMA, str(hoy)[:10]
            db.session.add(prog_sms)
            db.session.commit()
            agendar_programacion_sms(prog_sms)
            hecho["sms"].append(prog_sms.id)
        return hecho, None
    except Exception as exc:
        db.session.rollback()
        logger.exception(f"Flujo #{f.id}: falló «Activar»")
        return hecho, " ".join(str(exc).split())[:500]


def _flujos_columnas_consulta(sql):
    """Columnas de una consulta con un dry run (no lee datos). [] si BigQuery no responde."""
    from google.cloud import bigquery
    if not _ivr_init_bq():
        return []
    job = bq_client.query(sql, job_config=bigquery.QueryJobConfig(dry_run=True, use_query_cache=False))
    return [campo.name for campo in (job.schema or [])]


@app.route("/api/flujos/<int:flujo_id>", methods=["DELETE"])
def flujos_borrar(flujo_id):
    from database import FlujoSeguimiento
    f = FlujoSeguimiento.query.get(flujo_id)
    if f:
        db.session.delete(f)
        db.session.commit()
    return jsonify({"ok": True})


# ── Performance › Recaudo esperado ──────────────────────────────────────────
# Las cuotas de los acuerdos que vencen cada día: cuánto se debía recaudar, si se pagó y, si no,
# qué pasó con ese cliente (recaudo_esperado.py, docs/performance.md). Solo lee BigQuery.

@app.route("/recaudo-esperado")
def recaudo_esperado_pagina():
    return render_template("contacto/recaudo_esperado.html")


def _recaudo_esperado_filtros(hoy):
    """(mes, filtros) de la petición, validados → ValueError con el motivo."""
    import recaudo_esperado as _re
    import contacto as _ct
    a = request.args
    mes = a.get("mes") or hoy.strftime("%Y-%m")
    if mes not in _re.meses_disponibles(hoy):
        raise ValueError(f"Mes no disponible: {mes}")
    situacion = a.get("situacion", "vivos")
    dia = a.get("dia", "")
    validos = {
        "grupo": ("", *_ct.GRUPOS), "tipo": ("", *dict(_re.TIPOS)), "estado": ("", *dict(_re.ESTADOS)),
        "motivo": ("", *dict(_re.MOTIVOS)), "situacion": ("vivos", "todas", *dict(_re.SITUACIONES)),
    }
    for clave, opciones in validos.items():
        if a.get(clave, opciones[0]) not in opciones:
            raise ValueError(f"Valor no válido para {clave}")
    if dia and dia != "proximos" and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", dia):
        raise ValueError("Día no válido")
    return mes, {"grupo": a.get("grupo", ""), "operador": a.get("operador", "")[:80],
                 "situacion_f": "" if situacion == "todas" else situacion, "tipo": a.get("tipo", ""),
                 "dia": dia, "estado": a.get("estado", ""), "motivo_f": a.get("motivo", "")}


@app.route("/api/recaudo-esperado")
def recaudo_esperado_datos():
    import recaudo_esperado as _re
    import contacto as _ct
    ahora = datetime.now(COLOMBIA_TZ)
    hoy = ahora.date()
    try:
        mes, filtros = _recaudo_esperado_filtros(hoy)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    try:
        datos = _re.leer(get_bigquery_client(), mes, hoy, request.args.get("refrescar") == "1")
        salida = _re.resumir(datos["filas"], datos["hoy"], mes, **filtros)
    except Exception as e:
        logger.exception("Error leyendo Recaudo esperado")
        return jsonify({"error": f"No se pudieron leer los datos de BigQuery: {e}"}), 500
    salida.update({
        "mes": mes, "meses": _re.meses_disponibles(hoy), "hoy": datos["hoy"],
        "corte_plan": datos["corte_plan"], "corte_gestiones": datos["corte_gestiones"],
        "actualizado": ahora.strftime("%d/%m/%Y %H:%M"), "grupos": list(_ct.GRUPOS),
        "situaciones_lista": _re.SITUACIONES, "estados_lista": _re.ESTADOS, "motivos_lista": _re.MOTIVOS,
        "tipos_lista": _re.TIPOS, "antes_lista": _re.ANTES,
        "reglas": {"dias_antes": _re.DIAS_ANTES, "dias_despues": _re.DIAS_DESPUES, "dias_proximos": _re.DIAS_PROXIMOS,
                   "valor_minimo": _re.VALOR_MINIMO, "limite": _re.LIMITE_CLIENTES},
    })
    return jsonify(salida)


@app.route("/api/recaudo-esperado/descargar")
def recaudo_esperado_descargar():
    """CSV de la lista que muestra la página (todo=1: todas las cuotas del mes con los filtros)."""
    import recaudo_esperado as _re
    hoy = datetime.now(COLOMBIA_TZ).date()
    try:
        mes, filtros = _recaudo_esperado_filtros(hoy)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    try:
        datos = _re.leer(get_bigquery_client(), mes, hoy)
    except Exception as e:
        logger.exception("Error leyendo Recaudo esperado (CSV)")
        return jsonify({"error": f"No se pudieron leer los datos de BigQuery: {e}"}), 500
    todo = request.args.get("todo") == "1"
    filas = _re.lista(datos["filas"], datos["hoy"], mes, todo=todo, **filtros)
    sufijo = "_todo" if todo else (f"_{filtros['dia']}" if filtros["dia"] else "")
    return send_file(io.BytesIO(_re.csv_texto(filas).encode("utf-8")), as_attachment=True,
                     download_name=f"recaudo_esperado_{mes}{sufijo}.csv", mimetype="text/csv")


@app.route("/api/recaudo-esperado/cliente")
def recaudo_esperado_cliente():
    """Acuerdos, plan de pagos, pagos y gestiones de un cliente (sin observaciones ni teléfonos)."""
    import recaudo_esperado as _re
    cli = request.args.get("cli", "")
    if not _re.cli_valido(cli):
        return jsonify({"error": "Cliente no válido"}), 400
    hoy = datetime.now(COLOMBIA_TZ).date()
    try:
        return jsonify(_re.detalle_cliente(get_bigquery_client(), cli, hoy, request.args.get("refrescar") == "1"))
    except Exception as e:
        logger.exception("Error leyendo el detalle de un cliente (Recaudo esperado)")
        return jsonify({"error": f"No se pudieron leer los datos de BigQuery: {e}"}), 500


# ── Performance › Ciclo de clientes ─────────────────────────────────────────
# Parte 1: propuestas por grupo × etapa × franja con las reglas de ciclo.py, aprobación (arma
# la base real en BigQuery) y descarga en Excel. Las tareas aprobadas y los ajustes viven en
# BigQuery (ciclo_bq.py), compartidos por todas las copias de Omnic. Aprobar, cancelar y los
# ajustes son solo Admin (como toda ruta que no es GET). Nunca carga a EstaQ/Wolkvox/Infobip.

def _ciclo_ajustes(refrescar=False) -> dict:
    import ciclo_bq as _cb
    return _cb.ajustes(get_bigquery_client(), refrescar)


def _ciclo_valor(hoy, refrescar=False) -> dict:
    """{curvas, capacidad, operaciones} para repartir las bases por valor (ciclo.cupos_por_valor) entre las
    operaciones del agente (activas y con skill; las demás siguen en 3.000): solo con el modelo
    de contacto encendido, ganando su prueba y con los puntajes de hoy; si no o si falla, {} y cada base
    sigue en 3.000. ~0,2 GB, guardado 1 h."""
    import ciclo_bq as _cb
    import contacto as _ct
    import modelo_contacto as _mc
    import agente_marcador as _am
    try:
        cfg = _agente_cfg()
        guardado = _mc.cargar() if cfg["modelo_contacto"] else None
        ops = sorted(_am.operaciones_listas(cfg))   # solo las operaciones del agente (activas y con skill)
        if not guardado or not (guardado.get("reporte") or {}).get("gana") or not ops:
            return {}
        client = get_bigquery_client()
        tabla_p = _cb.tabla_puntajes(client, hoy)
        if not tabla_p:
            return {}
        datos = _ct._guardado(("ciclo_valor", hoy.isoformat()), 3600,
                              lambda: {"curvas": _cb.curvas_valor(client, tabla_p),
                                       "capacidad": _cb.capacidad_marcado(client, hoy)}, refrescar)
        return {**datos, "operaciones": ops}
    except Exception:
        logger.exception("Ciclo: no se pudo leer el valor de las bases; cada base queda en 3.000")
        return {}


def _ciclo_ajustes_valor(hoy, refrescar=False) -> dict:
    """Los ajustes del Ciclo más el reparto por valor de hoy (para proponer)."""
    return {**_ciclo_ajustes(refrescar), "valor": _ciclo_valor(hoy, refrescar)}


def _ciclo_no_contactados(hoy, refrescar=False):
    """{archivo: [{cli, operador, etapa, tels}]}: clientes del predictivo de la mañana de hoy
    (tareas aprobadas en el Ciclo) sin contacto efectivo ni acuerdo hoy."""
    import ciclo as _ci
    import ciclo_bq as _cb
    import contacto as _ct
    client = get_bigquery_client()
    if not any(t["fecha_envio"] == hoy.isoformat() and t["franja"] == "AM" and t["canal"] == "Predictivo"
               for t in _cb.abiertas(client, hoy, refrescar)):
        return {}
    salen = _ct._guardado(("ciclo_salen", hoy.isoformat()), 600, lambda: _ci.salen_hoy(client, hoy), refrescar)
    return _cb.no_contactados(client, hoy, salen)


def _ciclo_tablero(hoy) -> dict:
    """Banco que itera: veredicto de cada estrategia (ciclo_bq.tablero_estrategias) con la
    evaluación que ya esté en memoria; la página no espera a medir (la mide aparte)."""
    import ciclo_bq as _cb
    import contacto as _ct
    g = _ct._cache.get(("ciclo_evaluacion", hoy.isoformat()))
    return _cb.tablero_estrategias(g[1] if g else {})


def _ciclo_propuestas(hoy, refrescar=False, ahora=None):
    """(envío, propuestas de mañana, tarde de hoy, tareas en medición, filas de conteo). La tarde
    de hoy solo existe en la ventana de ciclo.ventana_tarde (11:30–17:00 de un día hábil)."""
    import ciclo as _ci
    import ciclo_bq as _cb
    import contacto as _ct
    client = get_bigquery_client()
    filas = _ct._guardado(("ciclo_conteos", hoy.isoformat()), 600,
                          lambda: _ci.conteos(client, hoy, _cb.sql_abiertos()), refrescar)
    envio = _ci.fecha_envio(hoy)
    ajustes = _ciclo_ajustes(refrescar)
    abiertas = _cb.abiertas(client, hoy, refrescar)
    # Terminator guarda su descripción completa en pedido (JSON): se muestra tal cual en la fila y en la
    # ficha, también en las tareas ya en medición (jcdelgadillo 11/11/2026).
    for t in abiertas:
        if t.get("origen") == "terminator" and "descripcion" not in t:
            try:
                t["descripcion"] = (json.loads(t.get("pedido") or "{}") or {}).get("descripcion") or []
            except (TypeError, ValueError):
                t["descripcion"] = []
    previas = [t for t in abiertas if t["fecha_envio"] < envio.isoformat()]
    tablero = _ciclo_tablero(hoy)
    # Lo ya aprobado de cada vuelta del predictivo se descuenta del cupo (ciclo.ya_aprobado): sin esto,
    # al aprobar salía otra propuesta nueva para el mismo grupo y franja.
    props = _ci.proponer(filas, envio, {**ajustes, "valor": _ciclo_valor(hoy, refrescar)}, tablero,
                         ya=_ci.ya_aprobado(abiertas, envio, "pred"))
    tarde = []
    if _ci.ventana_tarde(ahora or datetime.now(COLOMBIA_TZ)):
        nc = _ciclo_no_contactados(hoy, refrescar)
        nc_n = {}
        for a, v in nc.items():
            for c in v:
                nc_n[(a, c["etapa"])] = nc_n.get((a, c["etapa"]), 0) + 1
        tarde = _ci.proponer_tarde(filas, hoy, ajustes, nc_n, tablero, ya=_ci.ya_aprobado(abiertas, hoy, "tarde"))
        # Para el filtro de Etapa: los bloques de la mañana (positivos, no contactados) solo traen
        # clientes de las etapas de su tarea (p["solo"]).
        for p in tarde:
            p["etapas_filtro"] = [e for e in (p.get("solo") or "").split("|") if e]
    aprobadas = {t["propuesta_id"]: t for t in abiertas if t["fecha_envio"] in (envio.isoformat(), hoy.isoformat())}
    for p in props + tarde:
        t = aprobadas.get(p["id"])
        p["nombre"] = _ci.nombre_tarea(p)
        p["estado"] = "Aprobada" if t else ("Por aprobar" if p["aprobable"] else "Plan")
        if t:
            # Lo que se guardó al aprobar, no la propuesta recalculada (que ya solo ve lo que quedó libre).
            p.update(tarea_id=t["id"], registros=t["registros"], aprobada_por=t["usuario"] or "", telefono=t["telefono"],
                     nombre=t["nombre"], etapas=[e for e in t["etapas"] if e], estrategia=t["estrategia"] or "",
                     nota="", disponible=t["registros"],
                     toma=_cb.etapas_de_tareas(client, envio, refrescar).get(t["id"], {}) if t["fecha_envio"] == envio.isoformat() else {})
    # Tareas aprobadas del día de envío que ya no salen de proponer, tal como se guardaron: las Nuevas
    # tareas (manuales) y las propuestas cuyo id cambió al recalcular (sus clientes quedaron apartados y
    # la propuesta de hoy ya es otra o no existe; 09/11/2026 Mantenimiento, Jurídico… no salían en Carga).
    # Igual con la tarde de hoy mientras está abierta su ventana (al aprobarla su etapa principal
    # puede cambiar y con ella el id de la propuesta).
    ids_props = {p["id"] for p in props + tarde}
    dias_extra = {envio.isoformat(): props}
    if _ci.ventana_tarde(ahora or datetime.now(COLOMBIA_TZ)):
        dias_extra.setdefault(hoy.isoformat(), tarde)
    for t in abiertas:
        # de hoy solo la tarde: la mañana de hoy ya va en en_medicion (previas)
        if (t["fecha_envio"] in dias_extra and t["propuesta_id"] not in ids_props
                and (t["fecha_envio"] == envio.isoformat() or t["franja"] == "PM")):
            ids_props.add(t["propuesta_id"])
            tipo = "manual" if t["origen"] == "manual" else (str(t["propuesta_id"]).split("|") + ["", "", ""])[2]
            dias_extra[t["fecha_envio"]].append({"id": t["propuesta_id"], "fecha": t["fecha_envio"], "franja": t["franja"], "aprobable": False,
                          "archivo": t["archivo"], "grupo": t["grupo"], "tipo": tipo, "etapas": [e for e in t["etapas"] if e],
                          "canal": t["canal"], "registros": t["registros"], "disponible": t["registros"],
                          "estrategia": t["estrategia"] or "", "nota": "", "motivo": t["motivo"], "telefonos": {},
                          "nombre": t["nombre"], "estado": "Aprobada", "tarea_id": t["id"], "aprobada_por": t["usuario"] or "",
                          "telefono": t["telefono"], "origen": t["origen"] or "propuesta",
                          "descripcion_fija": t.get("descripcion") or [],
                          "toma": _cb.etapas_de_tareas(client, envio, refrescar).get(t["id"], {})
                                  if t["fecha_envio"] == envio.isoformat() else {}})
    # Nueva tarea guardada sin aprobar: se vuelve a validar con lo de hoy y sale por aprobar (la de hoy
    # con la tarde, la del día de envío con las propuestas); al aprobarla se arma como las demás.
    guardadas = _cb.guardadas(client, hoy, refrescar)
    if guardadas:
        grupo_de = {f["archivo"]: f["grupo"] for f in filas}
        campos = _ciclo_campos_intradia(client) if any(
            any(c.get("estrategia") == "filtro" for c in t["pedido"].get("estrategias") or []) for t in guardadas) else []
        for t in guardadas:
            try:
                p = _ci.tarea_manual(t["pedido"], hoy, grupo_de, t["pedido"].get("clave") or t["id"][:8], campos)
            except ValueError:
                continue   # ya no aplica (p. ej. era para hoy y hoy no es hábil)
            if p["id"] in aprobadas:
                continue
            p.update(nombre=_ci.nombre_tarea(p), estado="Por aprobar", tarea_id=t["id"], guardada=True, origen="manual",
                     tel_def=t["telefono"], prioridad=1, nota=f"Guardada por {t['usuario'] or 'alguien'}: {t['motivo']}")
            (tarde if p["fecha"] == hoy.isoformat() else props).append(p)
    # Descripción en palabras: cuántos clientes y de dónde vienen (jcdelgadillo 05/11/2026).
    for p in props + tarde:
        p["descripcion"] = _ci.describir(p)
    return envio, props, tarde, previas, filas


def _ciclo_registrar_carga(campana_id, nombre, cargado_por, origen, clientes, dia=None):
    """Si la campaña recién cargada a EstaQ es de una tarea del Ciclo, la anota (ciclo_bq.registrar_carga):
    así el equipo ve en el Ciclo qué tareas ya se cargaron. dia = día en que empieza a marcar (texto
    AAAA-MM-DD o date; por defecto hoy). Nunca hace fallar la carga ni el aviso."""
    try:
        import ciclo_bq as _cb
        hoy = datetime.now(COLOMBIA_TZ).date()
        import ciclo as _ci
        try:
            dia = datetime.strptime(str(dia)[:10], "%Y-%m-%d").date()   # str(date) también es AAAA-MM-DD
        except (TypeError, ValueError):
            dia = hoy
        # El día del nombre («… - 29 OCT») manda sobre el del formulario: una campaña de mañana cargada
        # hoy con Día inicio = hoy se pegaba a las tareas de hoy (28/10/2026).
        dia = _ci.dia_del_nombre(nombre, hoy) or dia
        tid = _cb.registrar_carga(get_bigquery_client(), hoy, campana_id, nombre, cargado_por, origen, clientes, dia)
        if tid:
            log_task(f"🔁 Ciclo de clientes: campaña {nombre} ({campana_id}) = tarea {tid} ({origen}, {cargado_por})")
    except Exception:
        logger.exception(f"Ciclo de clientes: no se pudo anotar la carga de la campaña {campana_id}")


def _ciclo_descripcion_carga(campana_id, nombre, clientes, dia=None, tarea_id=None):
    """Descripción de la tarea del Ciclo de esta campaña para el correo con los clientes, o None
    (ciclo_bq.tarea_para_correo: si hay duda, el correo sale sin descripción). Nunca hace fallar el aviso."""
    try:
        import ciclo as _ci
        import ciclo_bq as _cb
        hoy = datetime.now(COLOMBIA_TZ).date()
        try:
            dia = datetime.strptime(str(dia)[:10], "%Y-%m-%d").date()
        except (TypeError, ValueError):
            dia = hoy
        dia = _ci.dia_del_nombre(nombre, hoy) or dia   # como _ciclo_registrar_carga
        t = _cb.tarea_para_correo(get_bigquery_client(), hoy, clientes, dia, tarea_id, nombre)
        if t:
            log_task(f"📧 Correo de la campaña {nombre} ({campana_id}): lleva la descripción de la tarea {t['id']} "
                     f"({'botón Cargar' if t['id'] == tarea_id else 'por sus clientes'})")
        return _ci.descripcion_tarea(t) if t else None
    except Exception:
        logger.exception(f"Ciclo de clientes: no se pudo buscar la descripción de la campaña {campana_id}")
        return None


_CICLO_APROBAR = _threading.Lock()   # una aprobación a la vez: dos armados juntos podrían repetir clientes


def _ciclo_medir(hoy):
    """Evaluación de las tareas (ciclo_bq.evaluacion) con la cifra QNT de sus campañas
    (resultados_marcador, mismas reglas del Inicio): la guardan la ruta y el recálculo tras
    aprobar. Las dos corren a la vez; la segunda no debe tumbar la primera."""
    import ciclo_bq as _cb
    import resultados_marcador as _rm
    from concurrent.futures import ThreadPoolExecutor
    client = get_bigquery_client()
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_ev = pool.submit(_cb.evaluacion, client, hoy)
        f_qnt = pool.submit(_rm.obtener_resultados, client, hoy - timedelta(days=_cb.DIAS_EVALUACION), hoy, hoy)
        ev = f_ev.result()
        try:
            return _cb.cifras_qnt(client, hoy, ev, f_qnt.result().get("por_campana") or {})
        except Exception:
            logger.exception("Ciclo de clientes: no se pudo leer la cifra QNT de las campañas")
            return ev


# Recálculo tras aprobar o cancelar, agrupado: aprobar 15 tareas una tras otra lanzaba 15 veces
# conteos + evaluación (~9 GB cada vez; 29/10/2026 16:04–16:08, ~30 lecturas de la base en 4 min).
# Ahora se espera CICLO_ESPERA_RECALCULO s sin aprobaciones y se recalcula una sola vez.
CICLO_ESPERA_RECALCULO = 15
_ciclo_recalculo = {"reloj": None}
_ciclo_recalculo_candado = _threading.Lock()


def _ciclo_olvidar_conteos(hoy):
    """Tras aprobar o cancelar: vuelve a contar los clientes libres y a medir en segundo plano
    (~10 s cada uno) cuando pasan CICLO_ESPERA_RECALCULO s sin otra aprobación; mientras tanto la
    página sigue con lo que tenía y no espera. Aprobar no depende de esto: armar excluye en la
    misma consulta a los clientes de las tareas abiertas (ciclo_bq.sql_abiertos)."""
    import ciclo as _ci
    import ciclo_bq as _cb
    import contacto as _ct

    def recalcular():
        try:
            client = get_bigquery_client()
            _ct._guardado(("ciclo_conteos", hoy.isoformat()), 600,
                          lambda: _ci.conteos(client, hoy, _cb.sql_abiertos()), True)
            _ct._guardado(("ciclo_evaluacion", hoy.isoformat()), 600, lambda: _ciclo_medir(hoy), True)
        except Exception:
            logger.exception("Ciclo de clientes: error recalculando conteos")
    with _ciclo_recalculo_candado:
        if _ciclo_recalculo["reloj"]:
            _ciclo_recalculo["reloj"].cancel()
        reloj = _threading.Timer(CICLO_ESPERA_RECALCULO, recalcular)
        reloj.daemon = True
        reloj.name = "ciclo_recalcular"
        _ciclo_recalculo["reloj"] = reloj
        reloj.start()


@app.route("/ciclo")
def ciclo_pagina():
    return render_template("contacto/ciclo.html")


@app.route("/api/ciclo")
def ciclo_datos():
    import ciclo as _ci
    ahora = datetime.now(COLOMBIA_TZ)
    try:
        envio, props, tarde, previas, filas = _ciclo_propuestas(ahora.date(), request.args.get("refrescar") == "1", ahora)
    except Exception as e:
        logger.exception("Ciclo de clientes: error leyendo BigQuery")
        return jsonify({"error": f"No se pudieron leer los datos de BigQuery: {e}"}), 500
    alertas = _ci.priorizar(props + tarde, filas, _ciclo_ajustes())
    try:
        import ciclo_bq as _cb
        cargas = _cb.cargas(get_bigquery_client(), ahora.date(), request.args.get("refrescar") == "1")
    except Exception:
        logger.exception("Ciclo de clientes: error leyendo las cargas")
        cargas = {}
    return jsonify({
        "aviso": _ci.AVISO_SIN_INBOUND if _ci.inbound_caido() else "",
        "cargas": cargas,
        "alertas": alertas, "dias_venta": {a: round(d, 1) for a, (_, d) in _ci.dias_venta(filas, _ciclo_ajustes()).items()},
        "envio": envio.isoformat(), "hoy": ahora.date().isoformat(), "actualizado": ahora.strftime("%d/%m/%Y %H:%M"),
        "etapas": list(_ci.ETAPAS.items()), "etapa_detalle": _ci.ETAPA_DETALLE, "orden_pred": list(_ci.ORDEN_PRED), "propuestas": props,
        "tarde": tarde, "ventana_tarde": _ci.ventana_tarde(ahora), "bloques": _ci.BLOQUES,
        "hora_tarde": _ci.HORA_TARDE.strftime("%H:%M"), "fin_tarde": _ci.FIN_TARDE.strftime("%H:%M"),
        "telefonos": list(_ci.TELEFONOS.items()),
        "banco": {e: [{"id": i, "nombre": n, "detalle": d, "cond": list(c) if isinstance(c, tuple) else c}
                      for i, n, d, c in lista] for e, lista in _ci.BANCO.items()},
        "propias": [{"id": i, "nombre": n, "detalle": d} for i, (n, d) in _ci.PROPIAS.items()],
        "operadores_filtro": _ci.OPERADORES, "todas": [_ci.TODAS, _ci.NOMBRE_TODAS], "orden_todas": list(_ci.ORDEN_TODAS), "solas": list(_ci.SOLAS),
        "tope_manual": _ci.TOPE_MANUAL, "hoy_habil": _ci.dia_habil(ahora.date()),
        "en_medicion": previas, "resumen": _ci.resumen_etapas(filas), "journey": _ci.journey(props, filas),
        "journey_reglas": {"canales": list(_ci.CANALES), "si": _ci.JOURNEY, "no": _ci.NO_VA},
        "ajustes": _ciclo_ajustes(),
        "tamanos": {"pred_min": _ci.PRED_MIN, "pred_ideal": _ci.PRED_IDEAL, "pred_max": _ci.PRED_MAX,
                    "sms_max": _ci.SMS_MAX, "audio_campana": _ci.AUDIO_CAMPANA},
    })


@app.route("/api/ciclo/evaluacion")
def ciclo_evaluacion():
    """Parte 3: por tarea aprobada de los últimos 14 días, lo que se cargó, marcó, contactó, cerró
    y pagó (ciclo_bq.evaluacion, ~7 GB, ~10 s), en caché 10 min."""
    import ciclo_bq as _cb
    import contacto as _ct
    hoy = datetime.now(COLOMBIA_TZ).date()
    try:
        tareas = _ct._guardado(("ciclo_evaluacion", hoy.isoformat()), 600, lambda: _ciclo_medir(hoy),
                               request.args.get("refrescar") == "1")
    except Exception as e:
        logger.exception("Ciclo de clientes: error midiendo tareas")
        return jsonify({"error": f"No se pudo medir en BigQuery: {e}"}), 500
    import ciclo as _ci
    try:   # qué se está probando en las tareas de hoy y del día de envío (aún sin resultados)
        en_curso = _cb.estrategias_en_curso(get_bigquery_client(), hoy)
    except Exception:
        logger.exception("Ciclo de clientes: no se pudo leer las estrategias en curso")
        en_curso = []
    return jsonify({"tareas": tareas, "tablero": _cb.tablero_estrategias(tareas), "en_curso": en_curso,
                    "min_marcados": _ci.MIN_MARCADOS_PRUEBA, "z": _ci.Z_SIGNIFICATIVO})


def _ciclo_aprobar_pedidas(client, hoy, pedidas, opciones, usuario, t0=None, excluir=""):
    """Arma y guarda como tareas aprobadas las propuestas pedidas (ya con su tamaño). La usan
    Aprobar y el agente del marcador; quien llama tiene _CICLO_APROBAR. Devuelve (tareas guardadas,
    nombres de las que quedaron vacías, tiempos para el log). excluir: ver ciclo.armar."""
    import ciclo as _ci
    import ciclo_bq as _cb
    t0 = t0 or time.time()
    nc = _ciclo_no_contactados(hoy) if any(p["franja"] == "PM" for p in pedidas) else {}
    t1 = time.time()
    bases = _ci.armar(client, hoy, pedidas, _cb.sql_abiertos(), opciones, nc, tabla_listas=_cb.tabla("Listas"),
                      usados_sql=_ci.sql_telefonos_usados(_cb.tabla("Clientes"), _cb.tabla("Tareas")),
                      puntajes=_ciclo_tabla_puntajes(client, hoy), excluir=excluir)
    t2 = time.time()
    llenas = {pid for pid, df in bases.items() if not df.empty}
    for p in pedidas:   # Nueva tarea guardada de «todas las etapas»: con las etapas reales de sus clientes
        if p.get("guardada") and p["id"] in llenas:
            p["etapas"] = _ciclo_etapas_reales(p["etapas"], bases[p["id"]])
    vacias = [p["nombre"] for p in pedidas if p["id"] not in llenas]
    nuevas = [{"propuesta_id": p["id"], "fecha_envio": datetime.strptime(p["fecha"], "%Y-%m-%d").date(),
               "franja": p["franja"], "usuario": usuario, "nombre": p["nombre"][:200], "archivo": p["archivo"],
               "grupo": p["grupo"], "etapas": p["etapas"], "estrategia": p["estrategia"][:300], "canal": p["canal"],
               "telefono": opciones.get(p["id"], p.get("tel_def") or "recomendado"),
               **({"origen": "manual", "motivo": p.get("motivo", "")} if p.get("guardada") else {})}
              for p in pedidas if p["id"] in llenas]
    hechas = _cb.guardar(client, nuevas, bases)
    _cb.marcar_usadas(client, [p["tarea_id"] for p in pedidas if p.get("guardada") and p["id"] in llenas])
    tiempos = f"propuestas {t1 - t0:.0f} s, armar {t2 - t1:.0f} s, guardar {time.time() - t2:.0f} s"
    _ciclo_olvidar_conteos(hoy)   # los conteos cuentan los clientes libres: cambiaron
    return hechas, vacias, tiempos


@app.route("/api/ciclo/aprobar", methods=["POST"])
def ciclo_aprobar():
    """{ids: [propuesta_id, ...], telefonos: {propuesta_id: opción de ciclo.TELEFONOS}}: arma las
    bases en BigQuery y las guarda como tareas aprobadas (ciclo_bq)."""
    import ciclo as _ci
    import ciclo_bq as _cb
    datos = request.get_json(silent=True) or {}
    ids = [str(i) for i in datos.get("ids") or []]
    if not ids:
        return jsonify({"error": "No llegó ninguna propuesta para aprobar."}), 400
    opciones = {str(k): str(v) for k, v in (datos.get("telefonos") or {}).items() if str(v) in _ci.TELEFONOS}
    ahora = datetime.now(COLOMBIA_TZ)
    hoy = ahora.date()
    usuario = registro_logs.usuario_sesion()
    t0 = time.time()
    with _CICLO_APROBAR:
        try:
            client = get_bigquery_client()
            # refrescar: otra copia de Omnic pudo aprobar lo mismo hace segundos.
            _cb.abiertas(client, hoy, refrescar=True)
            envio, props, tarde, _, _ = _ciclo_propuestas(hoy, ahora=ahora)
            # Lo de hoy (tarde) se arma primero: un cliente va a una sola tarea y gana la primera.
            pedidas = sorted((p for p in props + tarde if p["id"] in ids and p["estado"] == "Por aprobar"),
                             key=lambda p: p["fecha"])
            if not pedidas:
                if any(p["id"] in ids and p["estado"] == "Plan" for p in props):
                    return jsonify({"error": f"La tarde se arma el mismo día desde las {_ci.HORA_TARDE:%H:%M}, "
                                             "con lo que pasó en la mañana."}), 409
                # Qué pasó con cada una, para que se vea en el aviso y en el log.
                por_id = {p["id"]: p for p in props + tarde}
                motivos = [f"{por_id[i]['nombre']} ({por_id[i]['estado'].lower()})" if i in por_id
                           else f"{i} (ya no está entre las propuestas de hoy)" for i in ids]
                return jsonify({"error": "No se aprobó: " + "; ".join(motivos)[:600] + ". La página se actualiza."}), 409
            # Tamaño elegido en la fila (reemplaza la pestaña Ajustes, jcdelgadillo 28/10/2026: el tamaño
            # depende de la base y del operador): de 1 a lo que la propuesta tiene disponible (SMS hasta
            # SMS_MAX); las pruebas del banco se achican en la misma proporción.
            tamanos = datos.get("tamanos") or {}
            for p in pedidas:
                try:
                    n = int(tamanos.get(p["id"]) or 0)
                except (TypeError, ValueError):
                    n = 0
                tope = max(p["registros"], int(p.get("disponible") or 0))
                if p["canal"] == "SMS":
                    tope = min(tope, _ci.SMS_MAX)
                if 0 < n != p["registros"]:
                    n = min(n, tope)
                    pr = p.get("pruebas") or {}
                    if pr.get("cupo"):
                        p["pruebas"] = {**pr, "cupo": max(0, round(pr["cupo"] * n / p["registros"]))}
                    p["registros"] = n
            hechas, vacias, tiempos = _ciclo_aprobar_pedidas(client, hoy, pedidas, opciones, usuario, t0)
        except Exception as e:
            logger.exception("Ciclo de clientes: error armando o guardando bases")
            return jsonify({"error": f"No se pudieron armar o guardar las bases en BigQuery: {e}"}), 500
    cuando = ", ".join(sorted({f"{t['franja']} {t['fecha_envio']}" for t in hechas}))
    log_task(f"🔁 Ciclo de clientes: {len(hechas)} tarea(s) aprobada(s) ({cuando}) por {usuario or 'sin sesión'} · {tiempos}")
    return jsonify({"aprobadas": hechas, "vacias": vacias})


@app.route("/api/ciclo/nueva/base")
def ciclo_nueva_base():
    """Nueva tarea: clientes de una operación (y etapa; sin etapa, todas: la tabla de estrategias)
    agrupados por lo que mira el banco (ciclo.base_manual, ~8 GB, ~10 s), en caché 5 min. La página
    suma lo de cada estrategia."""
    import ciclo as _ci
    import ciclo_bq as _cb
    import contacto as _ct
    archivo, etapa = request.args.get("archivo", ""), request.args.get("etapa", "")
    if (etapa and etapa not in _ci.BANCO) or not archivo:
        return jsonify({"error": "Falta la operación o la etapa no existe."}), 400
    hoy = datetime.now(COLOMBIA_TZ).date()
    client = get_bigquery_client()
    try:
        filas = _ct._guardado(("ciclo_nueva", hoy.isoformat(), archivo, etapa), 300,
                              lambda: _ci.base_manual(client, hoy, archivo, etapa, _cb.sql_abiertos()),
                              request.args.get("refrescar") == "1")
    except Exception as e:
        logger.exception("Ciclo de clientes: error leyendo la base de Nueva tarea")
        return jsonify({"error": f"No se pudo leer BigQuery: {e}"}), 500
    return jsonify({"filas": filas, "hoy": hoy.isoformat(), "envio": _ci.fecha_envio(hoy).isoformat()})


def _ciclo_campos_intradia(client):
    """Campos del intradía que se pueden filtrar (ciclo.campos_intradia), en caché 1 h."""
    import ciclo as _ci
    import contacto as _ct
    return _ct._guardado(("ciclo_campos",), 3600, lambda: _ci.campos_intradia(client))


@app.route("/api/ciclo/nueva/campos")
def ciclo_nueva_campos():
    """Filtro propio de Nueva tarea: campos del intradía con su tipo (numero, fecha, texto, bool)."""
    try:
        return jsonify({"campos": _ciclo_campos_intradia(get_bigquery_client())})
    except Exception as e:
        logger.exception("Ciclo de clientes: error leyendo los campos del intradía")
        return jsonify({"error": f"No se pudo leer el intradía: {e}"}), 500


@app.route("/api/ciclo/nueva/valores")
def ciclo_nueva_valores():
    """?campo=&archivo=: valores más frecuentes de un campo de texto del intradía en esa operación
    (para elegirlos en el Filtro propio), en caché 10 min."""
    import ciclo as _ci
    import contacto as _ct
    client = get_bigquery_client()
    try:
        campos = {c["campo"]: c for c in _ciclo_campos_intradia(client)}
        c = campos.get(request.args.get("campo", ""))
        if not c or c["tipo"] not in ("texto",):
            return jsonify({"error": "Ese campo no es de texto."}), 400
        archivo = request.args.get("archivo", "")
        hoy = datetime.now(COLOMBIA_TZ).date().isoformat()
        return jsonify(_ct._guardado(("ciclo_valores", hoy, c["campo"], archivo), 600,
                                     lambda: _ci.valores_campo(client, c, archivo)))
    except Exception as e:
        logger.exception("Ciclo de clientes: error leyendo los valores de un campo")
        return jsonify({"error": f"No se pudo leer el intradía: {e}"}), 500


@app.route("/api/ciclo/nueva/excel", methods=["POST"])
def ciclo_nueva_excel():
    """Base propia de Nueva tarea: lee el Excel/CSV (columna Contacto__c), sube sus clientes a
    Omnic_Ciclo_Listas y devuelve {lista, clientes, columna, descartadas}."""
    import ciclo as _ci
    import ciclo_bq as _cb
    archivo = request.files.get("archivo")
    if not archivo or not archivo.filename:
        return jsonify({"error": "Elige el archivo."}), 400
    try:
        ids, columna, descartadas = _ci.leer_excel(archivo.filename, archivo.read())
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    try:
        lista = _cb.subir_lista(get_bigquery_client(), ids, registro_logs.usuario_sesion(), archivo.filename)
    except Exception as e:
        logger.exception("Ciclo de clientes: error subiendo la lista del Excel")
        return jsonify({"error": f"No se pudo subir la lista a BigQuery: {e}"}), 500
    log_task(f"🔁 Ciclo de clientes: Excel de Nueva tarea con {len(ids)} clientes ({registro_logs.usuario_sesion() or 'sin sesión'})")
    return jsonify({"lista": lista, "clientes": len(ids), "columna": columna, "descartadas": descartadas,
                    "nombre": archivo.filename})


@app.route("/api/ciclo/nueva/contar", methods=["POST"])
def ciclo_nueva_contar():
    """{filtros} o {lista}: cuántos clientes libres deja el Filtro propio o la Base propia por
    operación × etapa (ciclo.contar_propia: sin contacto hoy, sin acuerdos ni pagos del mes y con un
    teléfono sin llamada ese día), en caché 5 min."""
    import json as _json
    import ciclo as _ci
    import ciclo_bq as _cb
    import contacto as _ct
    datos = request.get_json(silent=True) or {}
    hoy = datetime.now(COLOMBIA_TZ).date()
    client = get_bigquery_client()
    lista, filtros = str(datos.get("lista") or ""), []
    try:
        if lista:
            if not re.fullmatch(r"[0-9a-f]{32}", lista):
                return jsonify({"error": "Lista no válida: vuelve a subir el Excel."}), 400
        else:
            filtros = _ci.validar_filtros(datos.get("filtros"), _ciclo_campos_intradia(client))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    clave = ("ciclo_propia", hoy.isoformat(), lista, _json.dumps(filtros, default=str, sort_keys=True))
    try:
        filas = _ct._guardado(clave, 300, lambda: _ci.contar_propia(
            client, hoy, filtros, lista, _cb.tabla("Listas"), _ci.sql_telefonos_usados(_cb.tabla("Clientes"), _cb.tabla("Tareas"))))
    except Exception as e:
        logger.exception("Ciclo de clientes: error contando el Filtro propio / Base propia")
        return jsonify({"error": f"No se pudo leer BigQuery: {e}"}), 500
    return jsonify({"filas": filas, "descripcion": _ci.describir_filtros(filtros) if filtros else ""})


def _ciclo_etapas_reales(etapas, df):
    """Etapa «todas» (Filtro propio / Base propia): las etapas reales de los clientes de la base."""
    import ciclo as _ci
    if etapas != [_ci.TODAS]:
        return etapas
    ids = _ci.ETAPA_DE_NOMBRE
    return [e for e in _ci.ORDEN_TODAS if e in {ids.get(x) for x in df["Etapa"].unique()}]


@app.route("/api/ciclo/crear", methods=["POST"])
def ciclo_crear():
    """Nueva tarea (parte 2): {archivos (o archivo), estrategias: [{etapa, estrategia, entidades}],
    filtros, lista, lista_nombre, canal, fecha, franja, registros, telefono, motivo, aprobar}. Una
    tarea por operación, con los mismos registros pedidos en cada una. aprobar (por defecto sí) arma
    las bases (mismas reglas y mismo bloqueo del día que las propuestas) y las guarda como tareas
    aprobadas con origen manual y su motivo; aprobar = false solo las guarda (estado guardada) y
    salen en Aprobar como cualquier propuesta."""
    import uuid as _uuid
    import ciclo as _ci
    import ciclo_bq as _cb
    datos = request.get_json(silent=True) or {}
    ahora = datetime.now(COLOMBIA_TZ)
    hoy = ahora.date()
    usuario = registro_logs.usuario_sesion()
    telefono = str(datos.get("telefono") or "recomendado")
    if telefono not in _ci.TELEFONOS:
        telefono = "recomendado"
    t0 = time.time()
    with _CICLO_APROBAR:
        try:
            client = get_bigquery_client()
            _cb.abiertas(client, hoy, refrescar=True)
            _, _, _, _, filas = _ciclo_propuestas(hoy, ahora=ahora)
            grupo_de = {f["archivo"]: f["grupo"] for f in filas}
            archivos = [str(a) for a in datos.get("archivos") or [datos.get("archivo")] if a]
            if not archivos:
                return jsonify({"error": "Elige al menos una operación."}), 400
            estrs = [str(c.get("estrategia")) for c in datos.get("estrategias") or [] if isinstance(c, dict)] or [datos.get("estrategia")]
            props = []
            try:
                campos = _ciclo_campos_intradia(client) if "filtro" in estrs else []
                for a in dict.fromkeys(archivos):
                    pedido = {**datos, "archivo": a, "clave": _uuid.uuid4().hex[:8], "telefono": telefono}
                    pedido.pop("archivos", None)
                    pedido.pop("aprobar", None)
                    p = _ci.tarea_manual(pedido, hoy, grupo_de, pedido["clave"], campos)
                    p["nombre"], p["pedido"] = _ci.nombre_tarea(p), pedido
                    props.append(p)
            except ValueError as e:
                return jsonify({"error": str(e)}), 400
            comun = lambda p: {"propuesta_id": p["id"], "fecha_envio": datetime.strptime(p["fecha"], "%Y-%m-%d").date(),
                               "franja": p["franja"], "usuario": usuario, "nombre": p["nombre"], "archivo": p["archivo"],
                               "grupo": p["grupo"], "etapas": p["etapas"], "estrategia": p["estrategia"], "canal": p["canal"],
                               "telefono": telefono, "motivo": p["motivo"]}
            if datos.get("aprobar") is False:
                hechas = _cb.guardar_sin_aprobar(client, [{**comun(p), "registros": p["registros"], "pedido": p["pedido"]}
                                                          for p in props])
                log_task(f"🔁 Ciclo de clientes: {len(hechas)} tarea(s) manual(es) guardada(s) sin aprobar "
                         f"({', '.join(p['archivo'] for p in props)}) por {usuario or 'sin sesión'}")
                return jsonify({"guardadas": hechas, "vacias": []})
            bases = _ci.armar(client, hoy, props, _cb.sql_abiertos(), {p["id"]: telefono for p in props},
                              tabla_listas=_cb.tabla("Listas"),
                              usados_sql=_ci.sql_telefonos_usados(_cb.tabla("Clientes"), _cb.tabla("Tareas")),
                              puntajes=_ciclo_tabla_puntajes(client, hoy))
            llenas = [p for p in props if bases.get(p["id"]) is not None and not bases[p["id"]].empty]
            vacias = [p["archivo"] for p in props if p not in llenas]
            if not llenas:
                return jsonify({"error": "Con esa estrategia no quedan clientes libres con ese teléfono."}), 409
            for p in llenas:   # se guarda con las etapas reales de sus clientes
                p["etapas"] = _ciclo_etapas_reales(p["etapas"], bases[p["id"]])
            hechas = _cb.guardar(client, [{**comun(p), "origen": "manual"} for p in llenas], bases)
            _ciclo_olvidar_conteos(hoy)
        except Exception as e:
            logger.exception("Ciclo de clientes: error creando una tarea")
            return jsonify({"error": f"No se pudo armar o guardar la base en BigQuery: {e}"}), 500
    cuales = ", ".join(f"{h['archivo']} {h['registros']}" for h in hechas)
    log_task(f"🔁 Ciclo de clientes: {len(hechas)} tarea(s) manual(es) ({cuales}, pedidos {props[0]['registros']} c/u) "
             f"por {usuario or 'sin sesión'} · {time.time() - t0:.0f} s")
    return jsonify({"tareas": hechas, "pedidos": props[0]["registros"], "vacias": vacias})


@app.route("/api/ciclo/resumen")
def ciclo_resumen():
    """?desde=&hasta=&operacion= (filtro de dashboard_marcador: G:grupo, O:operador, SIN): lo que
    trajeron las campañas del Ciclo (todas las de Omnic_Ciclo_Cargas) en el periodo, con las reglas
    de la cifra QNT (resultados_marcador, como el Inicio), y el total de QNT del mismo periodo y
    operación para la participación (Qué funciona, jcdelgadillo 28/10/2026)."""
    import ciclo_bq as _cb
    import resultados_marcador as _rm
    from concurrent.futures import ThreadPoolExecutor
    hoy = datetime.now(COLOMBIA_TZ).date()
    try:
        desde = datetime.strptime(request.args.get("desde") or hoy.isoformat(), "%Y-%m-%d").date()
        hasta = datetime.strptime(request.args.get("hasta") or hoy.isoformat(), "%Y-%m-%d").date()
    except ValueError:
        return jsonify({"error": "Fechas con formato inválido (AAAA-MM-DD)."}), 400
    hasta = min(hasta, hoy)
    if desde > hasta:
        return jsonify({"error": "La fecha inicial es posterior a la final."}), 400
    if (hasta - desde).days > _rm.MAX_DIAS:
        return jsonify({"error": "El rango máximo es de 3 meses."}), 400
    operacion = request.args.get("operacion") or ""
    client = get_bigquery_client()
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            f_res = pool.submit(_rm.obtener_resultados, client, desde, hasta, hoy, operacion=operacion)
            f_emp = pool.submit(_rm.total_empresa_operacion, client, desde, hasta, hoy, operacion)
            f_ids = pool.submit(_cb.campanas_ciclo, client)
            res = f_res.result()
            por_campana, por_campana_dia = res.get("por_campana") or {}, res.get("por_campana_dia") or []
            empresa, ids = f_emp.result(), f_ids.result()
    except Exception as e:
        logger.exception("Ciclo de clientes: error leyendo el resumen")
        return jsonify({"error": f"No se pudo leer BigQuery: {e}"}), 500
    campos = ("contactos", "nuevos", "acuerdos", "valor_acuerdos", "clientes_recaudo", "recaudo")
    suyas = [c for i, c in por_campana.items() if i in ids]
    ciclo = {k: sum(c.get(k) or 0 for c in suyas) for k in campos}
    # Día por día (las tareas viven en un día): lo del Ciclo ese día contra todo QNT ese día.
    ciclo_dia = {}
    for f in por_campana_dia:
        if f["campana_id"] in ids:
            x = ciclo_dia.setdefault(str(f["fecha"])[:10], {k: 0 for k in campos})
            for k in campos:
                x[k] += f.get(k) or 0
    dias = [{"fecha": e["fecha"], "empresa": {k: e.get(k) or 0 for k in campos},
             "ciclo": ciclo_dia.get(e["fecha"], {k: 0 for k in campos})} for e in empresa.get("por_dia") or []]
    return jsonify({"desde": desde.isoformat(), "hasta": hasta.isoformat(), "operacion": empresa.get("operacion", ""),
                    "ciclo": ciclo, "empresa": {k: empresa.get(k) or 0 for k in campos}, "campanas": len(suyas),
                    "dias": dias, "catalogo": empresa.get("catalogo") or []})


@app.route("/api/ciclo/estados")
def ciclo_estados():
    """?desde=&hasta= (AAAA-MM-DD): estado en EstaQ de las campañas de esos días (En ejecución,
    Pausada, Terminada, Programada…) y su avance, para el calendario de Carga y medición. Lee el
    listado de EstaQ (solo lectura, ~15 s, el mismo caché de 5 min de Campañas EstaQ) esperando su
    turno en la sesión única hasta 20 s; si EstaQ está ocupado responde vacío con aviso."""
    from modo_prueba import es_copia_prueba
    from services.estaq_service import EstaqClient
    try:
        desde, hasta, _ = _ivr_filtros_estaq(request.args)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    if es_copia_prueba():
        return jsonify({"estados": {}, "aviso": "Copia de prueba: no se lee EstaQ."})
    if not _ESTAQ_EN_USO.acquire(timeout=20):
        return jsonify({"estados": {}, "aviso": "EstaQ está ocupado con una carga: el estado de las campañas se lee en un momento."})
    try:
        campanas = _ivr_listado_estaq(EstaqClient(), (desde, hasta, ""))
    except Exception as e:
        logger.exception("Ciclo de clientes: no se pudo leer el listado de EstaQ")
        return jsonify({"estados": {}, "aviso": f"No se pudo leer EstaQ: {e}"})
    finally:
        _ESTAQ_EN_USO.release()
    return jsonify({"estados": {str(c["id"]): {"estado": c.get("estado") or "", "progreso": c.get("progreso")}
                                for c in campanas}, "aviso": ""})


@app.route("/api/ciclo/vincular", methods=["POST"])
def ciclo_vincular():
    """{tarea_id, campana_id}: quien cargó la tarea en EstaQ pone el ID de la campaña. Omnic lee una
    vez la base completa de esa campaña en EstaQ (solo lectura, "Ver Teléfonos", ~10 s) y la compara
    con la tarea: cuántos clientes de la tarea quedaron cargados y cuántos son de otra base. Desde
    ahí la evaluación sigue la campaña por su ID. Lo pueden hacer Admin y Analítica."""
    import ciclo_bq as _cb
    from modo_prueba import es_copia_prueba
    from services.estaq_service import EstaqClient
    datos = request.get_json(silent=True) or {}
    campana_id = re.sub(r"\D", "", str(datos.get("campana_id") or ""))
    if not campana_id or len(campana_id) > 12:
        return jsonify({"error": "Escribe el ID de la campaña de EstaQ (solo números)."}), 400
    client = get_bigquery_client()
    t = _cb.tarea(client, str(datos.get("tarea_id") or ""))
    if t is None or t["estado"] != "aprobada":
        return jsonify({"error": "La tarea no existe o está cancelada."}), 404
    # Una campaña es de UNA tarea (28/10/2026: la 175791 del 29 quedó también en la Satélite 1 AM del 28).
    hoy = datetime.now(COLOMBIA_TZ).date()
    otra = next((tid for tid, cs in _cb.cargas(client, hoy, refrescar=True).items()
                 if tid != t["id"] and any(str(c["campana_id"]) == campana_id for c in cs)), None)
    if otra:
        o = _cb.tarea(client, otra)
        return jsonify({"error": f"La campaña {campana_id} ya está vinculada a «{(o or {}).get('nombre', otra)}» "
                                 f"({(o or {}).get('fecha_envio', '')} {(o or {}).get('franja', '')}). Quítala de esa tarea primero (✕)."}), 409
    registros, aviso = None, ""
    if es_copia_prueba():
        aviso = "Copia de prueba: no se lee EstaQ; el ID quedó guardado sin leer."
    elif not _ESTAQ_EN_USO.acquire(timeout=90):
        aviso = "EstaQ está ocupado con una carga: el ID quedó guardado; usa «Leer otra vez» en un momento."
    else:
        try:
            registros = EstaqClient().registros_campana(campana_id)
        except Exception as e:
            logger.exception(f"Ciclo de clientes: no se pudo leer la campaña {campana_id} en EstaQ")
            aviso = f"No se pudo leer la campaña en EstaQ ({e}): el ID quedó guardado sin leer."
        finally:
            _ESTAQ_EN_USO.release()
        if registros == []:
            registros, aviso = None, ("EstaQ no muestra registros en esa campaña (¿el ID es correcto o la base "
                                      "todavía está subiendo?). Quedó guardado sin leer.")
    hoy = datetime.now(COLOMBIA_TZ).date()
    usuario = registro_logs.usuario_sesion()
    carga = _cb.vincular(client, hoy, t, campana_id, usuario, registros)
    _ciclo_olvidar_conteos(hoy)   # la evaluación cambia: la campaña ya es de la tarea
    log_task(f"🔁 Ciclo de clientes: campaña {campana_id} vinculada a {t['nombre']} por {usuario or 'sin sesión'}"
             + (f" · {carga['clientes']} de {t['registros']} clientes de la tarea, {carga['total']} en la campaña"
                if carga["clientes"] is not None else " · sin leer EstaQ"))
    return jsonify({"carga": carga, "aviso": aviso, "registros_tarea": t["registros"]})


@app.route("/api/ciclo/desvincular", methods=["POST"])
def ciclo_desvincular():
    import ciclo_bq as _cb
    datos = request.get_json(silent=True) or {}
    tarea_id, campana_id = str(datos.get("tarea_id") or ""), str(datos.get("campana_id") or "")
    if not tarea_id or not campana_id:
        return jsonify({"error": "Falta la tarea o la campaña."}), 400
    hoy = datetime.now(COLOMBIA_TZ).date()
    _cb.desvincular(get_bigquery_client(), hoy, tarea_id, campana_id)
    _ciclo_olvidar_conteos(hoy)
    return jsonify({"ok": True})


@app.route("/api/ciclo/tarea/<tarea_id>/excel")
def ciclo_tarea_excel(tarea_id):
    import ciclo as _ci
    import ciclo_bq as _cb
    client = get_bigquery_client()
    t = _cb.tarea(client, tarea_id)
    if t is None:
        return jsonify({"error": "La tarea no existe."}), 404
    f = datetime.strptime(t["fecha_envio"], "%Y-%m-%d")
    filas = _cb.filas(client, t)
    nombre = f"Ciclo_{f:%d-%m}_{t['nombre']}".replace(" · ", "_").replace(" + ", "-").replace(" ", "_")
    parte = request.args.get("parte", type=int)
    if parte:   # una parte de la carga (audio en campañas de hasta 10.000): mismo orden que plan_carga
        partes = {x["parte"]: x for x in _ci.plan_carga(t)["partes"]}
        if parte not in partes:
            return jsonify({"error": "Esa parte no existe."}), 404
        filas = filas[partes[parte]["desde"]:partes[parte]["hasta"]]
        nombre += f"_P{parte}" if len(partes) > 1 else ""
    contenido = _ci.excel({**t, "fecha_envio": f.strftime("%d/%m/%Y")}, filas)
    return send_file(io.BytesIO(contenido), as_attachment=True, download_name=f"{nombre}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.route("/api/ciclo/tarea/<tarea_id>/carga")
def ciclo_tarea_carga(tarea_id):
    """Plan para cargar la tarea desde Marcador › Enviar o SMS › Enviar (?ciclo=<id>&parte=<k>)."""
    import ciclo as _ci
    import ciclo_bq as _cb
    t = _cb.tarea(get_bigquery_client(), tarea_id)
    if t is None:
        return jsonify({"error": "La tarea no existe."}), 404
    if t["estado"] != "aprobada":
        return jsonify({"error": "La tarea está cancelada: no se carga."}), 409
    return jsonify(_ci.plan_carga(t))


@app.route("/api/ciclo/tarea/<tarea_id>/cancelar", methods=["POST"])
def ciclo_tarea_cancelar(tarea_id):
    import ciclo_bq as _cb
    if not _cb.cancelar(get_bigquery_client(), tarea_id, registro_logs.usuario_sesion()):
        return jsonify({"error": "La tarea no existe o ya estaba cancelada."}), 404
    _ciclo_olvidar_conteos(datetime.now(COLOMBIA_TZ).date())
    return jsonify({"ok": True})


@app.route("/api/ciclo/ajustes", methods=["POST"])
def ciclo_guardar_ajustes():
    """Meta de Venta (acuerdos por cada 100 contactados), regla CALENTAR y capacidad del predictivo."""
    import ciclo_bq as _cb
    datos = request.get_json(silent=True) or {}
    reglas = {"meta_venta": (float, 0, 100), "calentar_impactos": (int, 1, 20),
              "calentar_dias": (int, 1, 90), "capacidad_pred": (int, 1, 10),
              "capacidad_tarde": (int, 0, 10), "prueba_pct": (int, 0, 50), "pruebas_por_tarea": (int, 0, 3)}
    actuales = _ciclo_ajustes(refrescar=True)
    cambios = {}
    for clave, (tipo, minimo, maximo) in reglas.items():
        if clave not in datos:
            continue
        try:
            valor = tipo(datos[clave])
        except (TypeError, ValueError):
            return jsonify({"error": f"{clave} no es un número válido."}), 400
        if not minimo <= valor <= maximo:
            return jsonify({"error": f"{clave} debe estar entre {minimo} y {maximo}."}), 400
        if valor != actuales.get(clave):
            cambios[clave] = valor
    _cb.guardar_ajustes(get_bigquery_client(), cambios, registro_logs.usuario_sesion())
    return jsonify({"ajustes": _ciclo_ajustes()})


# ─── Agentes del marcador (agente_marcador.py, jcdelgadillo 03/11/2026) ──────────────────────────
# Estratega (7:00 y tarde): aprueba en el Ciclo el predictivo de hoy de cada operación configurada que
# no lo tenga y lo carga en EstaQ con su skill, horario y líneas, sin los clientes que Comercial ya
# cargó hoy. Vigía (cada hora): alertas de las campañas del agente; el Estratega sube/baja líneas o
# monta un relleno. Comité (7:45): qué funcionó ayer y qué se espera hoy, solo para jcdelgadillo.

_AGENTE_CANDADO = _threading.Lock()          # plan, vigía y comité nunca corren a la vez
_AGENTE_BASES_COMERCIAL = {}                 # (día, campaña, total) → clientes: la base no se relee


def _agente_cfg() -> dict:
    import agente_marcador as _am
    return _am.leer_config(load_config())


def _agente_evento(clase, tipo, texto, **campos):
    from database import AgenteEvento
    ev = AgenteEvento(clase=clase, tipo=tipo, texto=(texto or "")[:4000], **campos)
    db.session.add(ev)
    db.session.commit()
    log_task(f"🤖 Agente del marcador · {tipo}: {(texto or '')[:300]}")
    return ev


def _agente_clientes_comercial(estaq, hoy) -> tuple:
    """({contactos, telefonos} de las campañas de hoy que NO son de Analítica, cuántas campañas): lo
    que Comercial ya cargó no lo vuelve a cargar el agente (jcdelgadillo 03/11/2026). La base de cada
    campaña se lee una vez en EstaQ (Ver Teléfonos) y se guarda mientras su total no cambie."""
    import agente_marcador as _am
    import aviso_campanas as _av
    usuarios = _av.leer_config(load_config())["usuarios"]
    fuera = _am.campanas_de_comercial(
        estaq.campanas_detalle(), lambda c: bool(_av.motivo_analitica(c.get("nombre"), c.get("creador"), usuarios)), hoy)
    total = {"contactos": set(), "telefonos": set()}
    for c in fuera:
        clave = (hoy, c["id"], tuple(c.get("progreso") or ()))
        if clave not in _AGENTE_BASES_COMERCIAL:
            _AGENTE_BASES_COMERCIAL[clave] = _am.clientes_de_registros(estaq.registros_campana(c["id"]))
        for k in total:
            total[k] |= _AGENTE_BASES_COMERCIAL[clave][k]
    for clave in [k for k in _AGENTE_BASES_COMERCIAL if k[0] != hoy]:
        _AGENTE_BASES_COMERCIAL.pop(clave, None)
    return total, len(fuera)


def _agente_excluir_comercial(client, hoy) -> str:
    """Sube a BigQuery los clientes y teléfonos que Comercial tiene hoy en sus campañas, para que el
    Ciclo arme las bases del agente sin ellos y las llene con otros (04/11/2026: se armaban 3.000 y al
    quitar los de Comercial quedaban de 5 a 734). "" en la copia de prueba o si no se pudo leer:
    entonces se quitan después, en _agente_cargar, como antes."""
    import ciclo_bq as _cb
    from modo_prueba import es_copia_prueba
    from services.estaq_service import EstaqClient
    if es_copia_prueba() or not _ESTAQ_EN_USO.acquire(timeout=180):
        return ""
    try:
        estaq = EstaqClient()
        estaq.login()
        comercial, _ = _agente_clientes_comercial(estaq, hoy)
    except Exception:
        logger.exception("Agente del marcador: no se pudieron leer las campañas de Comercial antes de armar")
        return ""
    finally:
        _ESTAQ_EN_USO.release()
    try:
        return _cb.guardar_excluidos(client, "Agente_Comercial", comercial["contactos"] | comercial["telefonos"])
    except Exception:
        logger.exception("Agente del marcador: no se pudo subir a BigQuery lo de Comercial")
        return ""


def _agente_puntajes(client, hoy, tareas_ids=(), refrescar=False) -> dict:
    """{tarea_id: {Contacto__c: probabilidad de contacto}} de las tareas predictivas aprobadas de hoy
    (modelo_contacto.sql_puntuar_dia, una consulta para todas, guardada 1 h). {} si el modelo no está
    encendido en la configuración o no hay modelo entrenado. Una tarea que no estaba se relee."""
    import ciclo as _ci
    import ciclo_bq as _cb
    import contacto as _ct
    import modelo_contacto as _mc
    if not _agente_cfg()["modelo_contacto"]:
        return {}
    guardado = _mc.cargar()
    if guardado is None:
        return {}

    def calcular():
        sql = _mc.sql_puntuar_dia(_ci._sql_grupo("i.Operado_Por__c"), _cb.tabla("Clientes"), _cb.tabla("Tareas"))
        df = _mc.leer(client, sql, {"hoy": hoy})
        if df.empty:
            return {}
        df["p"] = _mc.puntuar(guardado, df)
        out = {}
        for clave, p in zip(df["clave"], df["p"]):
            tid, cli = clave.split("|", 1)
            out.setdefault(tid, {})[cli] = float(p)
        return out
    clave = ("modelo_contacto", hoy.isoformat())
    puntajes = _ct._guardado(clave, 3600, calcular, refrescar)
    if any(t not in puntajes for t in tareas_ids) and not refrescar:
        puntajes = _ct._guardado(clave, 3600, calcular, True)
    return puntajes


INICIO_GRUPOS_MODELO = datetime(2026, 11, 5).date()   # desde aquí hay grupo control y exploración (ciclo.CONTROL_PCT)
HORA_PUNTAJES = (6, 15)   # el Ciclo de la mañana ya escoge con el modelo (antes del plan del agente, 06:45)


def _ciclo_puntuar_libres(forzar=False):
    """Puntúa con el modelo de contacto a los clientes sin contacto en el mes y deja los puntajes en
    Omnic_Ciclo_Puntajes: desde ahí el Ciclo escoge quién entra en Sin contacto, Perdidos y
    Localización (ciclo.armar). Solo si el modelo está encendido (agente_marcador.modelo_contacto) y
    ganó su prueba; ~1,6 GB por día. Si falla, el Ciclo arma en su orden de siempre."""
    import ciclo as _ci
    import ciclo_bq as _cb
    import modelo_contacto as _mc
    hoy = datetime.now(COLOMBIA_TZ).date()
    guardado = _mc.cargar() if _agente_cfg()["modelo_contacto"] else None
    if not guardado or not (guardado.get("reporte") or {}).get("gana") or not _ci.dia_habil(hoy):
        return {"omitido": "modelo apagado, sin ganar su prueba o día no hábil"}
    client = get_bigquery_client()
    if not forzar and _cb.tabla_puntajes(client, hoy):
        return {"omitido": "ya hay puntajes de hoy"}
    t0 = time.time()
    import telefonos_estado as _te
    df = _mc.leer(client, _mc.sql_puntuar_libres(_ci._sql_grupo("i.Operado_Por__c"), _te.tabla_cliente()), {"hoy": hoy})
    if df.empty:
        return {"omitido": "sin clientes para puntuar"}
    df["p_crudo"] = _mc.puntuar(guardado, df, crudo=True)
    df["p"] = _mc.calibrada(df["p_crudo"])   # misma orden; solo corrige los números (modelo_contacto.calibrar)
    n = _cb.guardar_puntajes(client, hoy, df.rename(columns={"cli": "Contacto__c"}))
    log_task(f"🎯 Modelo de contacto: {n:,} clientes puntuados para escoger las bases del Ciclo ({time.time() - t0:.0f} s)")
    return {"puntuados": n}


def _ciclo_puntuar_job():
    try:
        r = _ciclo_puntuar_libres()
        if r.get("omitido") is None:
            logger.info(f"Modelo de contacto: {r}")
    except Exception as exc:
        logger.exception(f"Modelo de contacto: no se pudieron puntuar los clientes; el Ciclo arma en su orden ({exc})")


scheduler.add_job(_ciclo_puntuar_job, trigger=CronTrigger(day_of_week="mon-sat", hour=HORA_PUNTAJES[0], minute=HORA_PUNTAJES[1],
                                                          timezone=COLOMBIA_TZ),
                  id="ciclo_puntajes", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=3600)
# Si Omnic arranca después de las 6:30, puntúa al arrancar (si ya hay puntajes de hoy no hace nada).
scheduler.add_job(_ciclo_puntuar_job, trigger=DateTrigger(run_date=datetime.now(COLOMBIA_TZ) + timedelta(seconds=90)),
                  id="ciclo_puntajes_inicio", replace_existing=True)


def _ciclo_tabla_puntajes(client, hoy) -> str:
    """La tabla de puntajes de hoy para ciclo.armar, o "" (sin modelo: el orden de siempre)."""
    import ciclo_bq as _cb
    try:
        return _cb.tabla_puntajes(client, hoy) if _agente_cfg()["modelo_contacto"] else ""
    except Exception:
        return ""


def _agente_cargar(client, hoy, tareas, cfg, sim, motivo, razon=""):
    """Carga en EstaQ cada tarea predictiva del Ciclo con la skill, el horario y las líneas de su
    operación. Antes quita lo que Comercial ya tiene hoy, la lista negra de tutelas y (salvo en la
    tarde, cuyos no contactados ya se cargaron en la mañana) lo ya cargado hoy o en el marcador. En
    simulación arma todo pero no toca EstaQ. Devuelve las bases para el correo del equipo."""
    import agente_marcador as _am
    import ciclo as _ci
    import ciclo_bq as _cb
    from database import AgenteCampana
    from ivr_validacion import filtrar_registros_ivr
    from services.estaq_service import EstaqClient, construir_filas_estaq, preparar_campos_tipo
    bases = []
    if not tareas:
        return bases
    from modo_prueba import es_copia_prueba
    # La copia de prueba nunca entra a EstaQ, ni a leer: la sesión es una por usuario y le cortaría la
    # suya a la producción (como ciclo_estados). Ahí no se pueden quitar los clientes de Comercial.
    copia = es_copia_prueba()
    if not copia and not _ESTAQ_EN_USO.acquire(timeout=180):
        _agente_evento("decision", "error", "EstaQ estuvo ocupado 3 minutos: no se cargó. Se reintenta en la próxima revisión.",
                       simulada=sim)
        return bases
    try:
        if copia:
            estaq, comercial, n_comercial = None, {"contactos": set(), "telefonos": set()}, "sin leer EstaQ en la copia de prueba: 0"
        else:
            estaq = EstaqClient()
            estaq.login()
            comercial, n_comercial = _agente_clientes_comercial(estaq, hoy)
        if bq_client is None:
            init_bigquery()
        try:
            blacklist = get_blacklist_phones()
            import filtro_cartera as _fc   # siempre: etapas judiciales, asesor, mora -99 y recaudo del mes
            cartera = _fc.cargar_excluidos(bq_client)
        except ErrorTutelas as exc:   # sin la lista de tutelas (o el filtro de cartera) no se carga nada
            _agente_evento("decision", "error", f"No se pudo leer la lista negra de tutelas o el filtro de cartera: "
                           f"no se cargó. {exc}", simulada=sim)
            return bases
        try:   # modelo de contacto (si está encendido): solo las tareas guardadas en el Ciclo tienen puntaje
            puntajes = _agente_puntajes(client, hoy, [t["id"] for t in tareas if not t.get("_filas")])
        except Exception:
            logger.exception("Agente del marcador: no se pudo puntuar con el modelo de contacto; se carga en el orden del Ciclo")
            puntajes = {}
        ya = _ivr_ya_cargados_hoy()
        marcador = _ivr_en_marcador_hoy()
        ya = {k: ya[k] | marcador[k] for k in ya}
        for t in tareas:
            op = cfg["operaciones"][t["archivo"]]
            plan = _ci.plan_carga(t)
            # Simulación sin aprobar: la base viene armada de la propuesta (_filas), no guardada en el Ciclo.
            filas = t.get("_filas") or [dict(zip(_ci.COLUMNAS, f)) for f in _cb.filas(client, t)]
            filas, quitados = _am.quitar_de_comercial(filas, comercial)
            excluir = plan["excluir_ya_cargados"]
            v = (filtrar_registros_ivr(filas, blacklist, ya if excluir else None, excluir, cartera=cartera)
                 if filas else {"registros": []})
            registros = v["registros"]
            prob = puntajes.get(t["id"]) or {}
            if prob and registros:
                import modelo_contacto as _mc
                # solo donde el objetivo es el primer contacto del mes; Venta y Recaudo quedan en su orden
                registros = _mc.reordenar(registros, prob, etapas=set(_ci.nombres_etapa(*_ci.ETAPAS_MODELO)),
                                          fijo=lambda cli: _ci.grupo_modelo(cli, hoy) != "modelo")
            if not registros:
                _agente_evento("decision", "error", f"{t['archivo']}: la tarea {t['nombre']} quedó sin registros después de quitar "
                               f"{quitados} de Comercial y los ya cargados hoy.", archivo=t["archivo"], simulada=sim)
                continue
            filas_e, destinos = construir_filas_estaq(registros, {"Telefono 1": "Telefono"})
            nombre, campana_id, lineas = plan["partes"][0]["nombre"], "", op["lineas_inicio"]
            if not sim:
                campos = _am.horario_operacion(preparar_campos_tipo("predictivo", _am.campos_predictivo(nombre, hoy, op), {}), op)
                filas_e, senuelos = _ivr_con_senuelos(filas_e, destinos)
                try:
                    campana_id, nombre = _ivr_crear_campana_estaq(estaq, campos, {})
                    cargue = estaq.subir_registros(campana_id, filas_e, destinos)
                except Exception as exc:
                    _ivr_guardar_cargue(campana_id or None, campos.get("Nombre"), "predictivo", f"Ciclo: tarea {t['id']}",
                                        filas_e, destinos, "error", str(exc), usuario=_am.USUARIO_AGENTE, avisar=False)
                    _agente_evento("decision", "error", f"{t['archivo']}: no se pudo cargar en EstaQ: {exc}",
                                   archivo=t["archivo"], campana_id=campana_id or None)
                    continue
                _ivr_guardar_cargue(campana_id, nombre, "predictivo", f"Ciclo: tarea {t['id']}", filas_e, destinos,
                                    "cargado", cargue["mensaje"], usuario=_am.USUARIO_AGENTE, avisar=False)
            db.session.add(AgenteCampana(dia=hoy, campana_id=campana_id or None, nombre=nombre, archivo=t["archivo"],
                                         tarea_id=t["id"], motivo=motivo, registros=len(registros),
                                         quitados_comercial=quitados, lineas=lineas, simulada=sim))
            db.session.commit()
            texto = (f"{t['archivo']}: {'simulado, cargaría' if sim else 'cargado'} {_am._n(len(registros))} registros en "
                     f"{nombre}{f' (#{campana_id})' if campana_id else ''}, skill {op['skill']}, {op['hora_inicio']}–{op['hora_fin']}, "
                     f"{lineas} línea(s). Quitados por estar en campañas de Comercial: {_am._n(quitados)} "
                     f"({n_comercial} campañas de Comercial revisadas).")
            if prob:
                esperado = sum(prob.get(str(r.get("Contacto__c") or "").strip(), 0.0) for r in registros)
                texto += f" Ordenada por el modelo de contacto: si se marca toda, se esperan {_am._n(esperado)} contactos."
            _agente_evento("decision", motivo, texto + (f" Motivo: {razon}" if razon else ""), archivo=t["archivo"],
                           campana_id=campana_id or None, simulada=sim)
            bases.append({"archivo": t["archivo"], "campana_id": campana_id, "nombre": nombre, "registros": len(registros),
                          "quitados_comercial": quitados, "estrategia": t.get("estrategia") or "",
                          "motivo": razon or "Predictivo del día del Ciclo de clientes.", "filas": registros})
    finally:
        if not copia:
            _ESTAQ_EN_USO.release()
    return bases


def _agente_correo_equipo(bases, cfg, sim):
    """«Equipo, se ajustaron las siguientes bases» con un Excel por operación. En simulación o en la
    copia de prueba va solo a correo_comite, para revisarlo antes de encenderlo."""
    if not bases:
        return
    import agente_marcador as _am
    import aviso_campanas as _av
    import informe_marcador as _im
    config = load_config()
    gmail = config.get("gmail") or {}
    if sim:
        para, sufijo = cfg["correo_comite"], " (SIMULACIÓN: no se cargó nada)"
    else:
        grupos = {b["archivo"]: _ci_grupo(b["archivo"]) for b in bases}
        para = _am.destinatarios_equipo(cfg, _av.leer_config(config), list(grupos), lambda a: grupos[a])
        sufijo = ""
    ahora = datetime.now(COLOMBIA_TZ)
    por_op = {}
    for b in bases:
        por_op.setdefault(b["archivo"], []).extend(b["filas"])
    adjuntos = [(f"Bases_{a}_{ahora:%d-%m_%H%M}.xlsx", _am.excel_operacion(f)) for a, f in por_op.items()]
    try:
        _am.enviar_correo(gmail, para, f"Bases ajustadas en el marcador · {', '.join(por_op)} · {ahora:%H:%M}{sufijo}",
                          _am.texto_equipo(bases), _am.html_equipo(bases, ahora.strftime("%d/%m/%Y %H:%M")), adjuntos)
        log_task(f"📧 Agente del marcador: bases ajustadas enviadas a {len(para)} correo(s){sufijo}")
    except Exception as exc:
        logger.exception("Agente del marcador: no se pudo enviar el correo del equipo")
        _agente_evento("decision", "error", f"No se pudo enviar el correo de bases ajustadas: {exc}", simulada=sim)


def _ci_grupo(archivo) -> str:
    """Grupo de bitacora.avisos.lideres de una operación del Ciclo (los externos van a SATELITES)."""
    import ciclo as _ci
    return archivo if archivo in _ci.GRUPOS else "SATELITES"


def _agente_plan(franja="AM", forzar=False) -> dict:
    """Estratega: predictivo de hoy (AM a las hora_plan, PM a las hora_tarde) de cada operación
    configurada. Si nadie lo aprobó en el Ciclo lo aprueba (la propuesta del Ciclo, con sus pruebas
    del banco); después carga lo que falte por cargar."""
    import agente_marcador as _am
    import ciclo as _ci
    import ciclo_bq as _cb
    from database import AgenteCampana
    from modo_prueba import es_copia_prueba
    cfg = _agente_cfg()
    ahora = datetime.now(COLOMBIA_TZ)
    hoy = ahora.date()
    if not (cfg["activo"] or forzar):
        return {"omitido": "El agente está apagado."}
    if not _ci.dia_habil(hoy):
        return {"omitido": "Hoy no es día hábil."}
    ops = _am.operaciones_listas(cfg)
    if not ops:
        return {"omitido": "No hay operaciones activas con skill en la tabla del agente."}
    sim = _am.simula(cfg, es_copia_prueba())
    if franja == "AM":   # carga antes de que arranque Comercial: si los puntajes del modelo aún no están, se hacen ya
        try:
            _ciclo_puntuar_libres()
        except Exception:
            logger.exception("Agente del marcador: no se pudo puntuar antes del plan; se arma en el orden del Ciclo")
    with _AGENTE_CANDADO:
        client = get_bigquery_client()
        fuera = _agente_excluir_comercial(client, hoy)   # antes de armar: así la base se llena sin ellos
        es_hoy = lambda t: (t["fecha_envio"] == hoy.isoformat() and t["canal"] == "Predictivo" and t["franja"] == franja
                            and t["archivo"] in ops)
        with _CICLO_APROBAR:
            abiertas = _cb.abiertas(client, hoy, refrescar=True)
            tienen = {t["archivo"] for t in abiertas if es_hoy(t)}
            faltan = [a for a in ops if a not in tienen]
            aprobadas, cand = [], []
            if faltan:
                _, _, tarde, _, filas = _ciclo_propuestas(hoy, refrescar=True, ahora=ahora)
                if franja == "AM":
                    cand = _am.una_por_operacion([p for p in _ci.proponer(filas, hoy, _ciclo_ajustes_valor(hoy), _ciclo_tablero(hoy))
                                                  if p["canal"] == "Predictivo" and p["franja"] == "AM" and p["archivo"] in faltan])
                    for p in cand:
                        p["nombre"] = _ci.nombre_tarea(p)
                else:
                    cand = _am.una_por_operacion([p for p in tarde if p["canal"] == "Predictivo" and p["archivo"] in faltan
                                                  and p["estado"] == "Por aprobar"])
                if cand and not sim:
                    aprobadas, vacias, tiempos = _ciclo_aprobar_pedidas(client, hoy, cand, {}, _am.USUARIO_AGENTE, excluir=fuera)
                    log_task(f"🔁 Ciclo de clientes: {len(aprobadas)} predictivo(s) {franja} de hoy aprobados por el agente · {tiempos}")
                for p in cand:
                    _agente_evento("decision", "aprobar", f"{p['archivo']}: {'simulado, aprobaría' if sim else 'aprobado'} en el Ciclo "
                                   f"«{p['nombre']}» ({_am._n(p['registros'])} registros).", archivo=p["archivo"], simulada=sim)
                sin = sorted(set(faltan) - {p["archivo"] for p in cand})
                if sin:
                    _agente_evento("decision", "error", f"Sin propuesta predictiva {franja} en el Ciclo para: {', '.join(sin)} "
                                   "(no quedan clientes libres o la tarde aún no se arma).", simulada=sim)
            abiertas = _cb.abiertas(client, hoy, refrescar=True)
        ya = set(_cb.cargas(client, hoy, refrescar=True)) | {c.tarea_id for c in AgenteCampana.query.filter_by(dia=hoy).all()}
        # el predictivo de cada operación y franja: si ya se cargó otra tarea (alguien a mano) no carga otra;
        # las tareas del predictivo principal (una por etapa principal) sí se cargan todas
        con_carga = {t["archivo"] for t in abiertas if es_hoy(t) and t["id"] in ya and not _am.es_principal(t)}
        con_carga |= {t["archivo"] for t in abiertas if es_hoy(t) and t["id"] in ya} - {
            t["archivo"] for t in abiertas if es_hoy(t) and _am.es_principal(t)}
        a_cargar = _am.una_por_operacion([t for t in abiertas if es_hoy(t) and t["id"] not in ya and t["archivo"] not in con_carga])
        if sim and faltan and cand:
            # En simulación no se aprueba: la base se arma igual (solo lectura) para saber cuánto cargaría.
            armadas = _ci.armar(client, hoy, cand, _cb.sql_abiertos(), {}, _ciclo_no_contactados(hoy) if franja == "PM" else {},
                                tabla_listas=_cb.tabla("Listas"),
                                usados_sql=_ci.sql_telefonos_usados(_cb.tabla("Clientes"), _cb.tabla("Tareas")),
                                puntajes=_ciclo_tabla_puntajes(client, hoy), excluir=fuera)
            a_cargar += [{"id": p["id"], "propuesta_id": p["id"], "archivo": p["archivo"], "grupo": p["grupo"],
                          "nombre": p["nombre"], "canal": p["canal"], "franja": p["franja"], "registros": len(armadas[p["id"]]),
                          "estrategia": p["estrategia"], "etapas": p["etapas"], "fecha_envio": hoy.isoformat(),
                          "_filas": armadas[p["id"]].astype(str).to_dict("records")}
                         for p in cand if armadas.get(p["id"]) is not None and not armadas[p["id"]].empty]
        bases = _agente_cargar(client, hoy, a_cargar, cfg, sim, "plan" if franja == "AM" else "tarde")
    _agente_correo_equipo(bases, cfg, sim)
    return {"aprobadas": len(aprobadas), "cargadas": len(bases), "simulado": sim}


def _agente_relleno(client, hoy, ahora, archivo, cfg, sim, razon):
    """Base de relleno para una operación cuya campaña se agota: Nueva tarea del Ciclo para hoy con la
    primera etapa del orden del predictivo que tenga clientes libres (toda la etapa), y se carga."""
    import uuid as _uuid
    import agente_marcador as _am
    import ciclo as _ci
    import ciclo_bq as _cb
    fuera = _agente_excluir_comercial(client, hoy)
    with _CICLO_APROBAR:
        _cb.abiertas(client, hoy, refrescar=True)
        _, _, _, _, filas = _ciclo_propuestas(hoy, refrescar=True, ahora=ahora)
        etapa, libres = _am.etapa_relleno(filas, archivo)
        if not etapa:
            return [], f"{archivo}: no quedan {_am.MIN_RELLENO} clientes libres en ninguna etapa para el relleno."
        clave = _uuid.uuid4().hex[:8]
        pedido = {"archivo": archivo, "estrategias": [{"etapa": etapa, "estrategia": "toda"}], "canal": "Predictivo",
                  "fecha": hoy.isoformat(), "franja": "PM" if ahora.time() >= _ci.HORA_TARDE else "AM",
                  "registros": min(_ci.PRED_IDEAL, libres), "telefono": "recomendado",
                  "motivo": f"Agente del marcador: relleno ({razon})"[:300], "clave": clave}
        p = _ci.tarea_manual(pedido, hoy, {f["archivo"]: f["grupo"] for f in filas}, clave)
        p["nombre"] = _ci.nombre_tarea(p)
        if sim:
            return [], f"{archivo}: simulado, montaría relleno «{p['nombre']}» ({_am._n(p['registros'])} registros de {_ci.ETAPAS[etapa]})."
        bases = _ci.armar(client, hoy, [p], _cb.sql_abiertos(), {p["id"]: "recomendado"}, tabla_listas=_cb.tabla("Listas"),
                          usados_sql=_ci.sql_telefonos_usados(_cb.tabla("Clientes"), _cb.tabla("Tareas")),
                          puntajes=_ciclo_tabla_puntajes(client, hoy), excluir=fuera)
        if bases.get(p["id"]) is None or bases[p["id"]].empty:
            return [], f"{archivo}: el relleno de {_ci.ETAPAS[etapa]} quedó vacío al armarlo."
        hechas = _cb.guardar(client, [{"propuesta_id": p["id"], "fecha_envio": hoy, "franja": p["franja"],
                                       "usuario": _am.USUARIO_AGENTE, "nombre": p["nombre"], "archivo": archivo,
                                       "grupo": p["grupo"], "etapas": p["etapas"], "estrategia": p["estrategia"],
                                       "canal": "Predictivo", "telefono": "recomendado", "origen": "manual",
                                       "motivo": p["motivo"]}], bases)
        _ciclo_olvidar_conteos(hoy)
    return _agente_cargar(client, hoy, hechas, cfg, sim, "relleno", razon), ""


def _agente_perimetro(client, hoy, sim) -> list:
    """Campañas que mira el Vigía: las que el agente cargó hoy. En simulación (sombra) también las
    campañas de los predictivos de hoy del Ciclo de las operaciones configuradas que cargó el equipo:
    el agente decide sobre ellas como si fueran suyas, pero nunca las toca."""
    import agente_marcador as _am
    import ciclo_bq as _cb
    from database import AgenteCampana
    cfg = _agente_cfg()
    out = [{"clave": c.campana_id or f"sim-{c.id}", "campana_id": c.campana_id, "archivo": c.archivo, "nombre": c.nombre,
            "lineas": c.lineas, "sombra": bool(c.simulada), "fila": c}
           for c in AgenteCampana.query.filter_by(dia=hoy).all() if c.campana_id]
    if sim:
        ops = _am.operaciones_listas(cfg)
        pred = {t["id"]: t for t in _cb.abiertas(client, hoy) if t["fecha_envio"] == hoy.isoformat()
                and t["canal"] == "Predictivo" and t["archivo"] in ops}
        vistas = {c["campana_id"] for c in out}
        for tid, cs in _cb.cargas(client, hoy).items():
            for c in cs if tid in pred else []:
                cid = str(c["campana_id"])
                if cid not in vistas:
                    vistas.add(cid)
                    out.append({"clave": cid, "campana_id": cid, "archivo": pred[tid]["archivo"], "nombre": c.get("nombre") or "",
                                "lineas": None, "sombra": True, "fila": None})
    return out


def _agente_vigia(forzar=False) -> dict:
    """Vigía + Estratega de la hora: alertas de las campañas del perímetro y lo que se hace con ellas."""
    import agente_marcador as _am
    import informe_marcador as _im
    import ciclo as _ci
    from database import AgenteCampana, AgenteEvento
    from modo_prueba import es_copia_prueba
    from services.estaq_service import EstaqClient
    cfg = _agente_cfg()
    ahora = datetime.now(COLOMBIA_TZ)
    hoy = ahora.date()
    if not (cfg["activo"] or forzar):
        return {"omitido": "El agente está apagado."}
    if not _ci.dia_habil(hoy):
        return {"omitido": "Hoy no es día hábil."}
    sim = _am.simula(cfg, es_copia_prueba())
    with _AGENTE_CANDADO:
        client = get_bigquery_client()
        perimetro = _agente_perimetro(client, hoy, sim)
        if not perimetro:
            return {"campanas": 0}
        informe = _im.obtener_informe(client, hoy, ahora.replace(tzinfo=None))
        por_id = {str(f["campana"]): f for f in informe["filas"]}
        detalle, estaq = {}, None
        if not es_copia_prueba() and _ESTAQ_EN_USO.acquire(timeout=60):   # la copia de prueba no entra a EstaQ
            try:
                estaq = EstaqClient()
                estaq.login()
                detalle = {c["id"]: c for c in estaq.campanas_detalle()}
            except Exception:
                logger.exception("Agente del marcador: no se pudo leer el listado de EstaQ")
            finally:
                _ESTAQ_EN_USO.release()
        desde = ahora.replace(tzinfo=None) - timedelta(minutes=70)
        previas = {}
        for ev in AgenteEvento.query.filter(AgenteEvento.clase == "alerta", AgenteEvento.momento >= desde).all():
            previas.setdefault(ev.campana_id, []).append(ev.tipo)
        nuevas, campanas = [], {}
        for c in perimetro:
            op = cfg["operaciones"].get(c["archivo"]) or _am.leer_operacion({})
            det = detalle.get(str(c["campana_id"]))
            lineas = det.get("lineas") if det else None
            if c["fila"] is not None and lineas is not None:
                c["fila"].lineas = lineas
            campanas[c["clave"]] = {"archivo": c["archivo"], "lineas": lineas}
            for a in _am.alertas_campana(c, por_id.get(str(c["campana_id"])), det, previas.get(c["clave"], []), ahora, op):
                ev = _agente_evento("alerta", a["tipo"], f"{c['archivo']} · {c['nombre']}: {a['texto']}", severidad=a["severidad"],
                                    estado="nueva", archivo=c["archivo"], campana_id=c["clave"], simulada=c["sombra"])
                nuevas.append({"id": ev.id, "campana_id": c["clave"], "tipo": a["tipo"], "severidad": a["severidad"]})
        db.session.commit()
        if not nuevas:
            return {"campanas": len(perimetro), "alertas": 0}
        hoy0 = datetime.combine(hoy, datetime.min.time())
        ultimos = {}
        for ev in AgenteEvento.query.filter(AgenteEvento.clase == "decision", AgenteEvento.tipo.in_(("subir", "bajar")),
                                            AgenteEvento.momento >= hoy0).all():
            ultimos[ev.campana_id] = max(ultimos.get(ev.campana_id, ev.momento), ev.momento)
        rellenos = {}
        for ev in AgenteEvento.query.filter(AgenteEvento.clase == "decision", AgenteEvento.tipo == "relleno",
                                            AgenteEvento.momento >= hoy0).all():
            rellenos[ev.archivo] = rellenos.get(ev.archivo, 0) + 1
        sombra = {c["clave"]: c["sombra"] for c in perimetro}
        bases = []
        for d in _am.decidir(nuevas, campanas, ahora.replace(tzinfo=None), cfg, ultimos, rellenos):
            alerta = db.session.get(AgenteEvento, d["alerta_id"])
            simulada = sim or sombra.get(d["campana_id"], True)
            if d["accion"] == "ninguna":
                alerta.estado = "descartada"
                alerta.texto = f"{alerta.texto} → {d['motivo']}"
                db.session.commit()
                continue
            alerta.estado = "atendida"
            texto = d["motivo"]
            if d["accion"] in ("subir", "bajar") and not simulada:
                det = detalle.get(str(d["campana_id"]))
                try:
                    with _ESTAQ_EN_USO:
                        estaq.accion_campana(det, d["accion"], d["veces"])
                    fila = next((c["fila"] for c in perimetro if c["clave"] == d["campana_id"]), None)
                    if fila is not None and fila.lineas is not None:
                        fila.lineas += d["veces"] if d["accion"] == "subir" else -d["veces"]
                except Exception as exc:
                    texto = f"No se pudo {d['accion']} líneas en EstaQ: {exc}"
            elif d["accion"] == "relleno":
                if simulada and not sim:
                    texto = "Es una campaña del equipo (sombra): el agente no monta relleno sobre ella."
                else:
                    cargadas, motivo = _agente_relleno(client, hoy, ahora, d["archivo"], cfg, sim, alerta.texto[:150])
                    bases += cargadas
                    texto = motivo or f"Relleno cargado: {', '.join(b['nombre'] for b in cargadas)}."
            _agente_evento("decision", d["accion"], f"{('Simulado: ' if simulada else '')}{texto}", archivo=d["archivo"],
                           campana_id=d["campana_id"], alerta_id=d["alerta_id"], simulada=simulada)
    _agente_correo_equipo(bases, cfg, sim)
    return {"campanas": len(perimetro), "alertas": len(nuevas)}


def _agente_comite(enviar=True) -> dict:
    """Comité de las 8:30 (solo para jcdelgadillo): qué cargué ayer y qué funcionó por contacto, qué
    cargo hoy y cuánto espero (agente_marcador.datos_comite)."""
    import agente_marcador as _am
    import ciclo as _ci
    import ciclo_bq as _cb
    import contacto as _ct
    import informe_marcador as _im
    from database import AgenteCampana
    cfg = _agente_cfg()
    hoy = datetime.now(COLOMBIA_TZ).date()
    ayer = _im.dia_cierre(hoy)
    while not _ci.dia_habil(ayer):   # tras un festivo, el último día hábil (dia_cierre solo salta el domingo)
        ayer -= timedelta(days=1)
    client = get_bigquery_client()
    tareas = _cb.tareas(client, hoy - timedelta(days=_cb.DIAS_EVALUACION + 1))
    ev = _ct._guardado(("ciclo_evaluacion", hoy.isoformat()), 600, lambda: _ciclo_medir(hoy))
    nombres = {(e, i): n for e, lista in _ci.BANCO.items() for i, n, _, _ in lista}
    bancos = [{**f, "etapa": _ci.ETAPAS.get(e, e), "estrategia": nombres.get((e, f["estrategia"]), f["estrategia"])}
              for e, lista in _cb.tablero_estrategias(ev).items() for f in lista]
    agente = {}
    for c in AgenteCampana.query.filter(AgenteCampana.dia >= ayer, AgenteCampana.simulada.is_(False)).all():
        agente.setdefault(c.tarea_id, []).append(c.campana_id)
    try:
        suma_prob = {tid: sum(p.values()) for tid, p in _agente_puntajes(client, hoy).items()}
    except Exception:
        logger.exception("Agente del marcador: el comité sigue sin el modelo de contacto")
        suma_prob = {}
    d = _am.datos_comite(hoy, ayer, tareas, ev, float(_ciclo_ajustes().get("meta_venta") or 7), bancos, agente,
                         set(_cb.cargas(client, hoy)), suma_prob)
    d["html"] = _am.html_comite(d)
    if enviar:
        H = d["hoy_total"]
        _am.enviar_correo((load_config().get("gmail") or {}), cfg["correo_comite"],
                          f"Comité {hoy:%d/%m} · ayer {d['ayer_total']['funciono']} funcionaron · hoy se esperan "
                          f"{_am._n(H['esperado_contactos'])} contactos",
                          "Comité 8:30: abre la versión HTML de este correo.", d["html"])
        log_task(f"📧 Agente del marcador: comité enviado a {', '.join(cfg['correo_comite'])}")
    return d


def _agente_job(funcion, *args):
    """Envoltura de los jobs: contexto de la app y ningún error tumba el scheduler."""
    with app.app_context():
        try:
            resultado = funcion(*args)
            if resultado and resultado.get("omitido") is None:
                logger.info(f"Agente del marcador · {funcion.__name__}: {resultado}")
        except Exception as exc:
            logger.exception(f"Agente del marcador · {funcion.__name__}: {exc}")
            try:
                _agente_evento("decision", "error", f"{funcion.__name__} falló: {exc}")
            except Exception:
                db.session.rollback()


def _agente_comite_job():
    if _agente_cfg()["activo"]:
        import ciclo as _ci
        if _ci.dia_habil(datetime.now(COLOMBIA_TZ).date()):
            _agente_comite(enviar=True)
    return {"omitido": ""}


def _agente_reentreno():
    """Domingo: reentrena el modelo de contacto (~15 GB) y el de teléfono (~16 GB) con las últimas semanas;
    cada uno se reemplaza solo si sigue ganando a su regla. Solo con el modelo encendido; la copia de prueba no reentrena."""
    import modelo_contacto as _mc
    from modo_prueba import es_copia_prueba
    if not _agente_cfg()["modelo_contacto"] or es_copia_prueba():
        return {"omitido": ""}
    import modelo_telefono as _mt
    client, hasta = get_bigquery_client(), datetime.now(COLOMBIA_TZ).date() - timedelta(days=1)
    r = _mc.reentrenar(client, hasta)
    _agente_evento("decision", "modelo", r["texto"])
    import ciclo_bq as _cb
    try:   # histórico de puntajes (lo que el modelo esperaba de cada cliente cada día), si ya existe
        client.get_table(_cb.tabla("Puntajes_Hist"))
        hist = _cb.tabla("Puntajes_Hist")
    except Exception:
        hist = ""
    try:   # cuánto sumó de verdad en el mes (grupo control vs modelo) y cuánto esperaba
        desde = max(hasta.replace(day=1), INICIO_GRUPOS_MODELO)
        if desde <= hasta:
            ef = _mc.efecto(client, desde, hasta, _cb.tabla("Clientes"), _cb.tabla("Tareas"), hist)
            _agente_evento("decision", "modelo", ef["texto"])
    except Exception:
        logger.exception("Modelo de contacto: no se pudo medir el efecto real")
    try:   # corregir sus números con lo que salió en las últimas 4 semanas (no cambia a quién escoge)
        desde = max(hasta - timedelta(days=27), INICIO_GRUPOS_MODELO)
        if hist and desde <= hasta:
            cal = _mc.calibrar(client, desde, hasta, _cb.tabla("Clientes"), _cb.tabla("Tareas"), hist)
            _agente_evento("decision", "modelo", cal["texto"])
    except Exception:
        logger.exception("Modelo de contacto: no se pudo calibrar; siguen los números anteriores")
    try:   # el de teléfono va aparte: si falla, el de contacto ya quedó
        rt = _mt.reentrenar(client, hasta)
        _agente_evento("decision", "modelo", rt["texto"])
    except Exception as exc:
        logger.exception(f"Modelo de teléfono: no se pudo reentrenar ({exc}); siguen los coeficientes anteriores")
        rt = {"reemplazado": False}
    return {"reemplazado": r["reemplazado"], "telefono": rt["reemplazado"]}


def _agente_programar_jobs():
    """(Re)programa los jobs con las horas de la configuración. Lunes a sábado; festivos se saltan adentro."""
    cfg = _agente_cfg()
    hm = lambda t: (int(t[:2]), int(t[3:5]))
    trabajos = [("agente_plan_am", hm(cfg["hora_plan"]), (_agente_plan, "AM")),
                ("agente_comite", hm(cfg["hora_comite"]), (_agente_comite_job,))]
    if cfg["hora_tarde"]:
        trabajos.append(("agente_plan_pm", hm(cfg["hora_tarde"]), (_agente_plan, "PM")))
    elif scheduler.get_job("agente_plan_pm"):
        scheduler.remove_job("agente_plan_pm")
    for job_id, (h, m), args in trabajos:
        scheduler.add_job(_agente_job, trigger=CronTrigger(day_of_week="mon-sat", hour=h, minute=m, timezone=COLOMBIA_TZ),
                          args=list(args), id=job_id, replace_existing=True, max_instances=1, coalesce=True,
                          misfire_grace_time=900)
    if cfg["horas_vigia"]:
        scheduler.add_job(_agente_job, trigger=CronTrigger(day_of_week="mon-sat", hour=",".join(map(str, cfg["horas_vigia"])),
                                                           minute=cfg["minuto_vigia"], timezone=COLOMBIA_TZ),
                          args=[_agente_vigia], id="agente_vigia", replace_existing=True, max_instances=1, coalesce=True,
                          misfire_grace_time=600)
    scheduler.add_job(_agente_job, trigger=CronTrigger(day_of_week="sun", hour=5, minute=0, timezone=COLOMBIA_TZ),
                      args=[_agente_reentreno], id="agente_reentreno", replace_existing=True, max_instances=1,
                      coalesce=True, misfire_grace_time=3600)


_agente_programar_jobs()


@app.route("/agente-marcador")
def agente_marcador_pagina():
    return render_template("agente_marcador.html")


@app.route("/api/agente-marcador")
def agente_marcador_datos():
    """Configuración, operaciones posibles, campañas y conversación de hoy de los dos agentes."""
    import agente_marcador as _am
    import ciclo as _ci
    import ciclo_bq as _cb
    from database import AgenteCampana, AgenteEvento
    from modo_prueba import es_copia_prueba
    cfg = _agente_cfg()
    hoy = datetime.now(COLOMBIA_TZ).date()
    try:
        recientes = {t["archivo"] for t in _cb.tareas(get_bigquery_client(), hoy - timedelta(days=15))}
    except Exception:
        logger.exception("Agente del marcador: no se pudieron leer las tareas del Ciclo")
        recientes = set()
    archivos = list(_ci.GRUPOS) + sorted((recientes | set(cfg["operaciones"])) - set(_ci.GRUPOS))
    hoy0 = datetime.combine(hoy, datetime.min.time())
    eventos = AgenteEvento.query.filter(AgenteEvento.momento >= hoy0).order_by(AgenteEvento.momento.desc()).limit(300).all()
    campanas = AgenteCampana.query.filter_by(dia=hoy).order_by(AgenteCampana.creada).all()
    jobs = {j.id: j.next_run_time.strftime("%d/%m %H:%M") if j.next_run_time else "" for j in scheduler.get_jobs()
            if j.id.startswith("agente_")}
    import modelo_contacto as _mc
    try:
        rep = (_mc.cargar() or {}).get("reporte") or {}
    except Exception:
        logger.exception("Agente del marcador: no se pudo leer el modelo de contacto")
        rep = {}
    modelo = {"entrenado": bool(rep), "gana": bool(rep.get("gana")), "generado": rep.get("generado"),
              "desde": rep.get("desde"), "hasta": rep.get("hasta"), "elegido": rep.get("elegido"),
              "auc": (rep.get("prueba") or {}).get("auc_modelo"), "auc_regla": (rep.get("prueba") or {}).get("auc_regla"),
              "lift": ((rep.get("prueba") or {}).get("deciles_modelo") or [{}])[0].get("lift")}
    return jsonify({
        "config": cfg, "copia_prueba": es_copia_prueba(), "simula": _am.simula(cfg, es_copia_prueba()), "modelo": modelo,
        "archivos": archivos, "operacion_defecto": _am.OPERACION_DEFECTO, "proximas": jobs,
        "campanas": [{"campana_id": c.campana_id, "nombre": c.nombre, "archivo": c.archivo, "motivo": c.motivo,
                      "registros": c.registros, "quitados_comercial": c.quitados_comercial, "lineas": c.lineas,
                      "simulada": c.simulada, "creada": c.creada.strftime("%H:%M")} for c in campanas],
        "eventos": [{"momento": e.momento.strftime("%H:%M"), "clase": e.clase, "tipo": e.tipo, "severidad": e.severidad,
                     "estado": e.estado, "archivo": e.archivo, "campana_id": e.campana_id, "texto": e.texto,
                     "simulada": e.simulada} for e in eventos],
    })


@app.route("/api/agente-marcador/config", methods=["POST"])
def agente_marcador_guardar():
    """Guarda la sección agente_marcador de config.json (con los límites de leer_config) y
    reprograma los jobs con las horas nuevas."""
    import agente_marcador as _am
    datos = request.get_json(silent=True) or {}
    from backend import CONFIG_FILE as ruta
    try:
        with ruta.open("r", encoding="utf-8") as f:
            config = json.load(f)
    except FileNotFoundError:
        config = {}
    actual = dict(config.get("agente_marcador") or {})
    for clave in ("activo", "modo", "hora_plan", "hora_tarde", "hora_comite", "horas_vigia", "minuto_vigia",
                  "max_ajustes_hora", "max_rellenos_dia", "correo_equipo", "correo_comite", "operaciones",
                  "modelo_contacto", "meta_contacto"):
        if clave in datos:
            actual[clave] = datos[clave]
    limpio = _am.leer_config({**config, "agente_marcador": actual})
    if limpio["modo"] == "cargar" and not _am.operaciones_listas(limpio):
        return jsonify({"error": "Para cargar de verdad activa al menos una operación con su skill."}), 400
    import modelo_contacto as _mc
    if limpio["modelo_contacto"] and not _mc.ARCHIVO_MODELO.exists():
        return jsonify({"error": "No hay modelo de contacto entrenado en esta copia (python modelo_contacto.py entrenar …)."}), 400
    config["agente_marcador"] = {**actual, "operaciones": limpio["operaciones"], "modo": limpio["modo"]}
    with ruta.open("w", encoding="utf-8") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)
    load_config()
    _agente_programar_jobs()
    log_task(f"🤖 Agente del marcador: configuración guardada por {registro_logs.usuario_sesion() or 'sin sesión'} "
             f"(activo={limpio['activo']}, modo={limpio['modo']}, {len(_am.operaciones_listas(limpio))} operación(es) listas)")
    return jsonify({"config": _agente_cfg()})


@app.route("/api/agente-marcador/correr", methods=["POST"])
def agente_marcador_correr():
    """Corre ya, en segundo plano, el plan de la mañana, la tarde o el Vigía (aunque el agente esté apagado)."""
    que = (request.get_json(silent=True) or {}).get("que")
    tareas = {"plan": (_agente_plan, "AM", True), "tarde": (_agente_plan, "PM", True), "vigia": (_agente_vigia, True)}
    if que not in tareas:
        return jsonify({"error": "Elige plan, tarde o vigía."}), 400
    if _AGENTE_CANDADO.locked():
        return jsonify({"error": "El agente ya está corriendo: espera a que termine."}), 409
    funcion, *args = tareas[que]
    _threading.Thread(target=_agente_job, args=(funcion, *args), daemon=True, name=f"agente_{que}").start()
    return jsonify({"ok": True})


@app.route("/api/agente-marcador/comite")
def agente_marcador_comite():
    """Vista previa del comité (no envía nada); ?enviar=1 lo manda a correo_comite."""
    try:
        d = _agente_comite(enviar=request.args.get("enviar") == "1")
    except Exception as e:
        logger.exception("Agente del marcador: error armando el comité")
        return jsonify({"error": f"No se pudo armar el comité: {e}"}), 500
    return jsonify({"html": d["html"], "ayer_total": d["ayer_total"], "hoy_total": d["hoy_total"]})


def _agente_linea_base_json():
    import linea_base as _lb
    import ciclo as _ci
    punto, reciente = _lb.leer_guardado(_lb.ARCHIVO_PUNTO), _lb.leer_guardado(_lb.ARCHIVO_RECIENTE)
    suma = (punto or {}).get("suma_agente")
    if suma:   # lo que puede sumar el agente en el mes en curso = por día hábil × sus días hábiles
        hoy = datetime.now(COLOMBIA_TZ).date()
        uno = hoy.replace(day=1)
        fin = (uno + timedelta(days=32)).replace(day=1)
        habiles = sum(1 for i in range((fin - uno).days) if _ci.dia_habil(uno + timedelta(days=i)))
        suma = {**suma, "habiles_mes": habiles, "mes": uno.strftime("%Y-%m"),
                **{f"{k}_mes": suma[f"{k}_dia"] * habiles for k in ("total", "min", "max", "rellenos", "ordenar")}}
    return {"punto": punto, "reciente": reciente, "suma": suma, "meta": _agente_cfg()["meta_contacto"],
            "comparacion": _lb.comparar(reciente, punto) if punto and reciente else None}


@app.route("/api/agente-marcador/contacto-mes")
def agente_marcador_contacto_mes():
    """Contacto del mes como Performance › Diario (_contacto_diario → cierre, la misma función y su caché):
    lo que lleva el mes, su proyección y los días hábiles con dato, y cómo cerró el mes anterior. Lo arma
    el servidor (antes eran dos consultas del navegador a /api/contacto/diario y, si una fallaba, la página
    quedaba en «—»)."""
    import contacto as _ct
    ahora = datetime.now(COLOMBIA_TZ)
    mes = _ct.mes_de(ahora.date())
    try:
        client = get_bigquery_client()
        actual = _contacto_diario(client, mes, "", "", ahora)["cierre"]
        previo = _ct.mes_anterior(mes)
        anterior = _contacto_diario(client, previo, "", "", ahora)["cierre"]
    except Exception as e:
        logger.exception("Agente del marcador: no se pudo leer el contacto del mes")
        return jsonify({"error": f"No se pudo leer el contacto del mes de Diario: {e}"}), 500
    return jsonify({"mes": mes, "lleva": actual["contactos_actual"], "proyeccion": actual["contactos_proyeccion"],
                    "dias": sum(1 for d in actual["dias"] if not d.get("proyectado")),
                    "mes_anterior": previo, "cierre_anterior": anterior["contactos_actual"]})


@app.route("/api/agente-marcador/linea-base", methods=["GET", "POST"])
def agente_marcador_linea_base():
    """Punto de partida (paso 2 del recorrido): contactados por día de los predictivos de Analítica
    antes del agente, y la última medición comparada contra él (linea_base.py, ~0,5 GB por 4 semanas).
    POST {que: "comparar"} mide los últimos 7 días hasta ayer; {que: "fijar"} vuelve a fijar el punto
    de partida con las 4 semanas completas (lunes a sábado) antes de esta semana."""
    import linea_base as _lb
    if request.method == "GET":
        return jsonify(_agente_linea_base_json())
    que = (request.get_json(silent=True) or {}).get("que")
    hoy = datetime.now(COLOMBIA_TZ).date()
    if que == "comparar":
        hasta = hoy - timedelta(days=1)
        desde, ruta = hasta - timedelta(days=6), _lb.ARCHIVO_RECIENTE
    elif que == "fijar":
        hasta = hoy - timedelta(days=hoy.weekday() + 2)   # el sábado de la semana pasada
        desde, ruta = hasta - timedelta(days=7 * _lb.SEMANAS_PUNTO - 2), _lb.ARCHIVO_PUNTO
    else:
        return jsonify({"error": "Elige comparar o fijar."}), 400
    try:
        resumen, filas = _lb.medir(get_bigquery_client(), desde, hasta)
    except Exception as e:
        logger.exception("Agente del marcador: no se pudo medir el punto de partida")
        return jsonify({"error": f"No se pudo medir: {e}"}), 500
    resumen["medido"] = datetime.now(COLOMBIA_TZ).strftime("%Y-%m-%d %H:%M")
    _lb.guardar(resumen, filas, ruta)
    return jsonify(_agente_linea_base_json())


@app.route("/acuerdos")
def acuerdos_pagina():
    return render_template("contacto/acuerdos.html")


@app.route("/api/acuerdos")
def acuerdos_datos():
    """?mes=AAAA-MM (vacío = año) &grupo= &operador= &dia= (vacío, semana o sabado: solo Por hora)"""
    import acuerdos as _ac
    mes = (request.args.get("mes") or "").strip()
    if mes and not re.fullmatch(r"\d{4}-\d{2}", mes):
        return jsonify({"error": "Mes con formato inválido (AAAA-MM)"}), 400
    dia = (request.args.get("dia") or "").strip()
    if dia not in _ac.DIAS_FILTRO:
        return jsonify({"error": "Día inválido (semana o sabado)"}), 400
    try:
        client = _acuerdos_cliente()
        A, F, O, modificada = _ac.leer(client)
        if A is None:
            return jsonify({"sin_datos": True, "estado": _ac.estado(),
                            "mensaje": "Todavía no hay datos: pulsa «Actualizar datos»."})
        hoy = datetime.now(COLOMBIA_TZ).date()
        datos = _ac.datos(A, F, O, hoy, mes, (request.args.get("grupo") or "").strip(),
                          (request.args.get("operador") or "").strip(), dia)
    except Exception as e:
        logger.exception("Error leyendo Acuerdos")
        return jsonify({"error": f"No se pudieron leer los acuerdos: {e}"}), 500
    try:  # recaudo por día de la semana (pestaña Por hora y día); si falla, el resto sigue
        recaudo = _ac._py(_ac.recaudo_por_dia(_ac.recaudo_anio(client, hoy), hoy, datos["grupo"],
                                              (request.args.get("operador") or "").strip(), mes, dia))
    except Exception as e:
        logger.warning(f"Acuerdos: no se pudo leer el recaudo: {e}")
        recaudo = {"sin_datos": f"No se pudo leer el recaudo: {e}"}
    datos = {**datos, "recaudo_dia": recaudo, "actualizado": modificada.astimezone(COLOMBIA_TZ).strftime("%Y-%m-%d %H:%M"),
             "estado": _ac.estado()}
    datos["minutos_entre_actualizaciones"] = _ac.MINUTOS_ENTRE_ACTUALIZACIONES
    return jsonify(datos)


@app.route("/api/acuerdos/estado")
def acuerdos_estado():
    import acuerdos as _ac
    return jsonify(_ac.estado())


@app.route("/api/acuerdos/actualizar", methods=["POST"])
def acuerdos_actualizar():
    """Recalcula las tablas de BigQuery en segundo plano (la página consulta /api/acuerdos/estado)."""
    import acuerdos as _ac
    from flask import g
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return jsonify({"success": False, "message": "Copia de prueba: no se escriben las tablas de BigQuery."}), 403
    client = _acuerdos_cliente()
    motivo = _ac.motivo_no_actualizar(client, datetime.now(timezone.utc))
    if motivo:
        return jsonify({"success": False, "message": motivo, "estado": _ac.estado()}), 409
    quien = getattr(getattr(g, "usuario", None), "usuario", "") or "sin usuario"

    def al_terminar(r, error):
        if error:
            log_task(f"❌ Acuerdos: no se pudieron actualizar las tablas ({quien}): {error}", "ERROR")
        else:
            log_task(f"🤝 Acuerdos: tablas actualizadas por {quien} en {r['segundos']} s ({r['gb']} GB leídos)")

    _ac.actualizar_en_segundo_plano(client, datetime.now(COLOMBIA_TZ).date(), al_terminar)
    return jsonify({"success": True, "message": "Actualizando… tarda cerca de medio minuto.", "estado": _ac.estado()})


@app.route("/gastos-wolkvox")
def gastos_wolkvox_pagina():
    from gastos_wolkvox import SERVIDORES
    return render_template("gastos_wolkvox.html", servidores=SERVIDORES,
                           mes_actual=datetime.now(COLOMBIA_TZ).strftime("%Y-%m"))


@app.route("/api/gastos-wolkvox/resumen")
def gastos_wolkvox_resumen():
    import gastos_wolkvox as _gw
    from database import ConsumoWolkvoxDia
    mes = (request.args.get("mes") or datetime.now(COLOMBIA_TZ).strftime("%Y-%m")).strip()
    try:
        datetime.strptime(mes, "%Y-%m")
    except ValueError:
        return jsonify({"success": False, "message": "El mes debe ser AAAA-MM."}), 400
    filas = [f.a_dict() for f in ConsumoWolkvoxDia.query
             .filter(ConsumoWolkvoxDia.fecha.like(f"{mes}-%"))
             .order_by(ConsumoWolkvoxDia.fecha).all()]
    resumen = _gw.resumen_mes(filas)
    hoy = datetime.now(COLOMBIA_TZ).date()
    return jsonify({
        "success": True,
        "mes": mes,
        "resumen": resumen,
        "costos": _gw.calcular_costos(resumen["columnas"]["total"], _tarifas_wolkvox()),
        "dias": filas,
        "dias_esperados": len(_gw.dias_del_mes(mes, hoy - timedelta(days=1))),
        "hoy": hoy.isoformat(),
        "estado": _gastos_estado,
    })


@app.route("/api/gastos-wolkvox/actualizar", methods=["POST"])
def gastos_wolkvox_actualizar():
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return jsonify({"success": False, "message": "Copia de prueba: no se consultan reportes de Wolkvox."}), 403
    datos = request.get_json(silent=True) or {}
    mes = (datos.get("mes") or "").strip()
    try:
        datetime.strptime(mes, "%Y-%m")
    except ValueError:
        return jsonify({"success": False, "message": "El mes debe ser AAAA-MM."}), 400
    incluir_hoy = bool(datos.get("incluir_hoy"))
    if not _lanzar_gastos(mes, incluir_hoy=incluir_hoy, repetir_ayer=incluir_hoy):
        return jsonify({"success": False, "message": "Ya hay una actualización en curso.",
                        "estado": _gastos_estado}), 409
    return jsonify({"success": True, "estado": _gastos_estado})


@app.route("/api/gastos-wolkvox/estado")
def gastos_wolkvox_estado():
    return jsonify({"success": True, "estado": _gastos_estado})


@app.route("/api/gastos-wolkvox/tarifas", methods=["POST"])
def gastos_wolkvox_tarifas():
    from database import TarifaWolkvox
    datos = request.get_json(silent=True) or {}
    try:
        for it in datos.get("items", []):
            tarifa = TarifaWolkvox.query.filter_by(clave=it.get("clave")).first()
            if not tarifa:
                continue
            tarifa.valor = float(it.get("valor"))
            if not tarifa.fuente and it.get("cantidad") is not None:
                tarifa.cantidad = float(it.get("cantidad"))
            if tarifa.valor < 0 or (tarifa.cantidad or 0) < 0:
                raise ValueError("los valores no pueden ser negativos")
        db.session.commit()
    except (TypeError, ValueError) as e:
        db.session.rollback()
        return jsonify({"success": False, "message": f"Valor inválido: {e}"}), 400
    log_gui_action("Gastos Wolkvox: tarifas actualizadas")
    return jsonify({"success": True})


# ==================== GASTOS EMAIL ====================
# Ver gastos_email.py: saldo y campañas de cada cuenta de EnvíaloSimple (QNT,
# Valoro...) leídos en vivo de la API (solo lectura); costo = correos ×
# TarifaEmail. Se guarda en memoria 10 min.

_gastos_email_cache = {"en": None, "cuentas": None}
_gastos_email_lock = _threading.Lock()
_GASTOS_EMAIL_CACHE_SEG = 600


def _tarifa_email():
    """Valor de un correo; la primera vez siembra gastos_email.TARIFA_DEFECTO."""
    from sqlalchemy.exc import IntegrityError
    from database import TarifaEmail
    from gastos_email import TARIFA_DEFECTO
    tarifa = TarifaEmail.query.filter_by(clave="correo").first()
    if not tarifa:
        try:
            tarifa = TarifaEmail(clave="correo", valor=TARIFA_DEFECTO)
            db.session.add(tarifa)
            db.session.commit()
        except IntegrityError:
            # Otra petición la sembró al mismo tiempo: se usa esa.
            db.session.rollback()
            tarifa = TarifaEmail.query.filter_by(clave="correo").first()
    return float(tarifa.valor or 0)


def _datos_email(refrescar=False):
    """
    ([{'nombre', 'campanas', 'perfil', 'error', 'leida_en'}], leído_en) de cada
    cuenta, con caché de 10 minutos. Cada cuenta se intenta dos veces; si aun
    así falla, se muestran sus últimos datos buenos (con el error) y las demás
    cuentas igual.
    """
    import gastos_email as _ge
    with _gastos_email_lock:
        c = _gastos_email_cache
        vigente = c["en"] and (datetime.now(COLOMBIA_TZ) - c["en"]).total_seconds() < _GASTOS_EMAIL_CACHE_SEG
        if refrescar or not vigente:
            cuentas = _ge.cuentas(load_config().get("email", {}))
            if not cuentas:
                raise _ge.ErrorEmail("falta email.api_key en config.json")
            anteriores = {f["nombre"]: f for f in (c["cuentas"] or []) if f.get("leida_en")}
            leidas = []
            for cuenta in cuentas:
                fila = {"nombre": cuenta["nombre"], "campanas": [], "perfil": {"tipo": "", "creditos": None},
                        "error": None, "leida_en": None}
                for intento in (1, 2):
                    try:
                        fila["campanas"] = _ge.leer_campanas(cuenta["api_key"], requests.post)
                        fila["perfil"] = _ge.leer_perfil(cuenta["api_key"], requests.get)
                        fila["error"], fila["leida_en"] = None, datetime.now(COLOMBIA_TZ).strftime("%H:%M")
                        break
                    except Exception as e:
                        fila["error"] = "EnvíaloSimple no respondió" if isinstance(e, requests.exceptions.RequestException) else str(e)
                        logger.warning(f"Gastos Email: intento {intento}, no se pudo leer la cuenta {cuenta['nombre']}: {e}")
                if fila["error"] and cuenta["nombre"] in anteriores:
                    previa = anteriores[cuenta["nombre"]]
                    fila.update(campanas=previa["campanas"], perfil=previa["perfil"], leida_en=previa["leida_en"])
                leidas.append(fila)
            c["cuentas"], c["en"] = leidas, datetime.now(COLOMBIA_TZ)
        return c["cuentas"], c["en"]


@app.route("/gastos-email")
def gastos_email_pagina():
    return render_template("gastos_email.html", mes_actual=datetime.now(COLOMBIA_TZ).strftime("%Y-%m"))


@app.route("/api/gastos-email/resumen")
def gastos_email_resumen():
    import gastos_email as _ge
    mes = (request.args.get("mes") or datetime.now(COLOMBIA_TZ).strftime("%Y-%m")).strip()
    cuenta_elegida = (request.args.get("cuenta") or "").strip()
    try:
        datetime.strptime(mes, "%Y-%m")
    except ValueError:
        return jsonify({"success": False, "message": "El mes debe ser AAAA-MM."}), 400
    try:
        cuentas, leido_en = _datos_email(refrescar=request.args.get("refrescar") == "1")
    except Exception as e:
        logger.exception("Error leyendo EnvíaloSimple para Gastos Email")
        return jsonify({"success": False, "message": f"No se pudo leer la cuenta de email: {e}"}), 502
    tarifa = _tarifa_email()
    hoy = datetime.now(COLOMBIA_TZ).date()
    saldos, env = [], []
    for cu in cuentas:
        propias = _ge.enviadas(cu["campanas"], cu["nombre"])
        saldos.append({"nombre": cu["nombre"], "error": cu["error"], "leida_en": cu["leida_en"],
                       "activa": _ge.activa(propias, hoy),
                       **_ge.saldo(cu["perfil"], tarifa, _ge.ritmo_diario(propias, hoy))})
        if not cuenta_elegida or cu["nombre"] == cuenta_elegida:
            env += propias
    elegidos = [s for s in saldos if not cuenta_elegida or s["nombre"] == cuenta_elegida]
    leidos = [s for s in elegidos if s["creditos"] is not None]
    creditos = sum(s["creditos"] for s in leidos) if leidos else None
    ritmo = sum(s["ritmo"] for s in elegidos)
    total = _ge.saldo({"tipo": " / ".join(sorted({s["tipo"] for s in leidos if s["tipo"]})), "creditos": creditos},
                      tarifa, ritmo)
    total["incompleto"] = len(leidos) < len(elegidos)  # alguna cuenta sin dato: el saldo no es el real
    # Mes anterior hasta el mismo día (el mes elegido va completo si ya cerró).
    dia_corte = hoy.day if mes == hoy.strftime("%Y-%m") else 31
    anterior = _ge.mes_anterior(mes)
    return jsonify({
        "success": True,
        "mes": mes,
        "cuenta": cuenta_elegida,
        "cuentas": saldos,
        "tarifa": tarifa,
        "resumen": _ge.resumen_mes(env, mes, tarifa),
        "anterior": {"mes": anterior, "dia_corte": dia_corte,
                     "correos": _ge.acumulado_hasta_dia(env, anterior, dia_corte)},
        "historia": _ge.historia_meses(env, mes, tarifa),
        "saldo": total,
        "ritmo_diario": ritmo,
        "dias_ritmo": _ge.DIAS_RITMO,
        "hoy": hoy.isoformat(),
        "leido_en": leido_en.strftime("%H:%M"),
    })


@app.route("/api/gastos-email/tarifa", methods=["POST"])
def gastos_email_tarifa():
    from database import TarifaEmail
    datos = request.get_json(silent=True) or {}
    try:
        valor = float(datos.get("valor"))
        if valor < 0:
            raise ValueError("no puede ser negativa")
    except (TypeError, ValueError) as e:
        return jsonify({"success": False, "message": f"Tarifa inválida: {e}"}), 400
    _tarifa_email()
    TarifaEmail.query.filter_by(clave="correo").first().valor = valor
    db.session.commit()
    log_gui_action(f"Gastos Email: tarifa por correo = {valor}")
    return jsonify({"success": True})


# ==================== GASTOS SMS ====================
# Ver gastos_sms.py: saldo de Infobip en vivo (solo lectura) y gasto real por
# SMS (precio × partes) de Temporal.SmsInfobip. Se guarda en memoria 10 min.

_gastos_sms_cache = {}
_gastos_sms_lock = _threading.Lock()
_GASTOS_SMS_CACHE_SEG = 600


def _gastos_sms_leer(clave, leer, refrescar=False):
    """(valor, leído_en) de 'clave' con caché de 10 minutos."""
    with _gastos_sms_lock:
        guardado = _gastos_sms_cache.get(clave)
        if refrescar or not guardado or time.time() - guardado[0] > _GASTOS_SMS_CACHE_SEG:
            guardado = (time.time(), leer(), datetime.now(COLOMBIA_TZ).strftime("%H:%M"))
            _gastos_sms_cache[clave] = guardado
        return guardado[1], guardado[2]


@app.route("/gastos-sms")
def gastos_sms_pagina():
    return render_template("gastos_sms.html", mes_actual=datetime.now(COLOMBIA_TZ).strftime("%Y-%m"))


@app.route("/api/gastos-sms/resumen")
def gastos_sms_resumen():
    import gastos_sms as _gs
    mes = (request.args.get("mes") or datetime.now(COLOMBIA_TZ).strftime("%Y-%m")).strip()
    try:
        datetime.strptime(mes, "%Y-%m")
    except ValueError:
        return jsonify({"success": False, "message": "El mes debe ser AAAA-MM."}), 400
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    refrescar = request.args.get("refrescar") == "1"
    hoy = datetime.now(COLOMBIA_TZ).date()
    desde = (hoy.replace(day=1) - timedelta(days=366)).replace(day=1)
    try:
        dias, leido_en = _gastos_sms_leer("dias", lambda: _gs.leer_dias(bq_client, desde), refrescar)
        del_mes, _ = _gastos_sms_leer(("mes", mes), lambda: _gs.leer_mes(bq_client, mes), refrescar)
    except Exception as e:
        logger.exception("Error leyendo BigQuery para Gastos SMS")
        return jsonify({"success": False, "message": f"No se pudo leer el gasto de SMS: {e}"}), 502
    # El saldo es aparte: si Infobip no responde, el gasto se muestra igual.
    saldo, error_saldo = None, None
    try:
        api_key, base_url = _infobip_config()
        if not api_key or not base_url:
            raise _gs.ErrorSms("falta infobip.api_key / base_url en config.json")
        saldo, _ = _gastos_sms_leer("saldo", lambda: _gs.leer_saldo(api_key, base_url, requests.get), refrescar)
    except Exception as e:
        error_saldo = "Infobip no respondió" if isinstance(e, requests.exceptions.RequestException) else str(e)
        logger.warning(f"Gastos SMS: no se pudo leer el saldo de Infobip: {e}")
    ritmo = _gs.ritmo_diario(dias, hoy)
    # Mes anterior hasta el mismo día (el mes elegido va completo si ya cerró).
    dia_corte = hoy.day if mes == hoy.strftime("%Y-%m") else 31
    anterior = _gs.mes_anterior(mes)
    return jsonify({
        "success": True,
        "mes": mes,
        "resumen": _gs.resumen_mes(dias, mes),
        "envios": del_mes["envios"],
        "operadores": del_mes["operadores"],
        "anterior": {"mes": anterior, "dia_corte": dia_corte, **_gs.acumulado_hasta_dia(dias, anterior, dia_corte)},
        "historia": _gs.historia_meses(dias, mes),
        "primer_dia": min((f["fecha"] for f in dias), default=None),
        "saldo": saldo,
        "error_saldo": error_saldo,
        "ritmo": ritmo,
        "alcanza_dias": _gs.alcanza(saldo["saldo"] if saldo else None, ritmo["costo"]),
        "hoy": hoy.isoformat(),
        "leido_en": leido_en,
    })


# ==================== GASTOS IVR ====================
# Ver gastos_ivr.py: ConsumoTroncalDia arranca con los días del PDF del
# proveedor (gastos_ivr.CONSUMO_PDF, fila = None). Si se conecta la hoja de
# Google Sheets (config.json ivr_gastos.hoja, compartida con la cuenta de
# servicio), se lee a diario (corte: ayer) y sus filas reemplazan esos días.
# Solo lectura de la hoja; nada va a BigQuery.

_gastos_ivr_lock = _threading.Lock()
_gastos_ivr_estado = {"leida_en": None, "ok": None, "mensaje": "", "avisos": []}


def _config_gastos_ivr():
    return load_config().get("ivr_gastos") or {}


def _sembrar_consumo_pdf():
    """Carga los días del PDF (gastos_ivr.CONSUMO_PDF) que no estén en la tabla."""
    import gastos_ivr as _gi
    from database import ConsumoTroncalDia
    hay = {f for (f,) in db.session.query(ConsumoTroncalDia.fecha).all()}
    nuevos = [d for d in _gi.CONSUMO_PDF if d["fecha"] not in hay]
    for d in nuevos:
        db.session.add(ConsumoTroncalDia(**{c: d.get(c) for c in ConsumoTroncalDia.CAMPOS}))
    if nuevos:
        db.session.commit()


def _leer_hoja_ivr(origen="manual"):
    """
    Lee la hoja: borra lo que vino de la hoja antes (fila no vacía) y los días
    del PDF que la hoja traiga, y guarda las filas de la hoja. Sin hoja
    conectada no hace nada. Devuelve el estado.
    """
    import gastos_ivr as _gi
    from database import ConsumoTroncalDia
    from google.oauth2 import service_account
    from google.auth.transport.requests import AuthorizedSession
    conf = _config_gastos_ivr()
    if not (conf.get("hoja") or "").strip():
        return _gastos_ivr_estado
    with _gastos_ivr_lock:
        try:
            clave = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "google_key.json")
            sesion = AuthorizedSession(service_account.Credentials.from_service_account_file(clave, scopes=[_gi.SCOPE]))
            valores = _gi.leer_hoja(sesion, conf["hoja"], conf.get("pestana") or "")
            filas, avisos = _gi.filas_consumo(valores, datetime.now(COLOMBIA_TZ).date())
            fechas = [f["fecha"] for f in filas]
            ConsumoTroncalDia.query.filter(db.or_(ConsumoTroncalDia.fila.isnot(None),
                                                  ConsumoTroncalDia.fecha.in_(fechas))).delete(synchronize_session=False)
            for f in filas:
                db.session.add(ConsumoTroncalDia(**{c: f.get(c) for c in ConsumoTroncalDia.CAMPOS}))
            db.session.commit()
            mensaje = f"{len(filas)} día(s) leídos de la hoja."
            _gastos_ivr_estado.update(ok=True, mensaje=mensaje, avisos=avisos)
            log_task(f"📞 Gastos IVR ({origen}): {mensaje}" + (f" {len(avisos)} aviso(s)." if avisos else ""))
        except Exception as e:
            db.session.rollback()
            logger.warning(f"Gastos IVR ({origen}): no se pudo leer la hoja: {e}")
            _gastos_ivr_estado.update(ok=False, mensaje=f"No se pudo leer la hoja: {e}", avisos=[])
        finally:
            _gastos_ivr_estado["leida_en"] = datetime.now(COLOMBIA_TZ).strftime("%Y-%m-%d %H:%M")
    return _gastos_ivr_estado


def gastos_ivr_diario():
    """Tarea: lee la hoja (ellos la llenan en la mañana con el día anterior)."""
    with app.app_context():
        try:
            _sembrar_consumo_pdf()
            _leer_hoja_ivr("diario")
        finally:
            db.session.remove()


for _id, _trigger in (
    ("gastos_ivr_diario_10", CronTrigger(hour=10, minute=0, timezone=COLOMBIA_TZ)),
    ("gastos_ivr_diario_15", CronTrigger(hour=15, minute=0, timezone=COLOMBIA_TZ)),
    ("gastos_ivr_arranque", DateTrigger(run_date=datetime.now(COLOMBIA_TZ) + timedelta(minutes=3))),
):
    scheduler.add_job(gastos_ivr_diario, trigger=_trigger, id=_id, replace_existing=True,
                      max_instances=1, coalesce=True, misfire_grace_time=3600)


@app.route("/gastos-ivr")
def gastos_ivr_pagina():
    import gastos_ivr as _gi
    import json as _json
    cuenta = ""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "google_key.json"), encoding="utf-8") as f:
            cuenta = _json.load(f).get("client_email", "")
    except Exception:
        pass
    return render_template("gastos_ivr.html", mes_actual=datetime.now(COLOMBIA_TZ).strftime("%Y-%m"),
                           cuenta_servicio=cuenta, hay_hoja=bool((_config_gastos_ivr().get("hoja") or "").strip()))


@app.route("/api/gastos-ivr/resumen")
def gastos_ivr_resumen():
    import gastos_ivr as _gi
    from database import ConsumoTroncalDia
    mes = (request.args.get("mes") or datetime.now(COLOMBIA_TZ).strftime("%Y-%m")).strip()
    try:
        datetime.strptime(mes, "%Y-%m")
    except ValueError:
        return jsonify({"success": False, "message": "El mes debe ser AAAA-MM."}), 400
    _sembrar_consumo_pdf()
    filas = [f.a_dict() for f in ConsumoTroncalDia.query.order_by(ConsumoTroncalDia.fecha).all()]
    hoy = datetime.now(COLOMBIA_TZ).date()
    dia_corte = hoy.day if mes == hoy.strftime("%Y-%m") else 31
    anterior = _gi.mes_anterior(mes)
    return jsonify({
        "success": True,
        "mes": mes,
        "resumen": _gi.resumen_mes(filas, mes),
        "faltan": _gi.dias_sin_cargar(mes, {f["fecha"] for f in filas}, hoy),
        "anterior": {"mes": anterior, "dia_corte": dia_corte,
                     "costo": _gi.acumulado_hasta_dia(filas, anterior, dia_corte)},
        "historia": _gi.historia_meses(filas, mes),
        "saldo": _gi.saldo(filas),
        "dias_ritmo": _gi.DIAS_RITMO,
        "hoy": hoy.isoformat(),
        "estado": _gastos_ivr_estado,
        "hay_hoja": bool((_config_gastos_ivr().get("hoja") or "").strip()),
    })


@app.route("/api/gastos-ivr/leer", methods=["POST"])
def gastos_ivr_leer():
    estado = _leer_hoja_ivr("manual")
    return jsonify({"success": bool(estado["ok"]), "message": estado["mensaje"], "estado": estado})


# ==================== CAMPAÑAS IVR (ESTAQ) ====================
# Flujo: consulta BigQuery -> validación propia del IVR (ivr_validacion.py)
# -> formulario de campaña -> creación en EstaQ -> cargue de registros
# -> historial (ivr_cargues) -> positivos desde Campanas_Marcador (ivr_positivos.py).

def _ivr_ya_cargados_hoy(alcance="general"):
    """
    Contactos y teléfonos ya cargados hoy al IVR (historial ivr_cargues). Con un alcance
    (ivr_validacion.alcance_duplicados) solo los de esas campañas: Predictivo, IVR o unas IDs.
    """
    from database import IvrCargue, IvrCargueRegistro
    from ivr_validacion import cargue_en_alcance
    inicio_dia = datetime.now(COLOMBIA_TZ).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    filas = (db.session.query(IvrCargueRegistro.contacto_id, IvrCargueRegistro.telefono,
                              IvrCargue.tipo_marcado, IvrCargue.campana_id)
             .join(IvrCargue, IvrCargue.id == IvrCargueRegistro.cargue_id)
             .filter(IvrCargue.fecha >= inicio_dia, IvrCargue.estado == "cargado")
             .all())
    filas = [(c, t) for c, t, tipo, campana in filas if cargue_en_alcance(alcance, tipo, campana)]
    return {"contactos": {c for c, _ in filas if c}, "telefonos": {t for _, t in filas if t}}


def _ivr_en_marcador_hoy(alcance="general"):
    """
    Contactos (Info1) y teléfonos (Telefono1) que ya están hoy en alguna campaña del
    marcador (SalesForce.Campanas_Marcador, de cualquier usuario, no solo de la app);
    con un alcance, solo en las campañas Predictivo, IVR o con esas IDs.
    BigQuery va ~30 min atrasado: lo más reciente lo cubre el historial ivr_cargues.
    Si no se puede leer, el cargue se cancela (no se cargan duplicados a ciegas).
    """
    from google.cloud import bigquery
    from ivr_validacion import filtro_marcador_alcance
    condicion, parametros = filtro_marcador_alcance(alcance)
    sql = f"""
        SELECT DISTINCT NULLIF(TRIM(Info1), '') AS contacto,
               RIGHT(REGEXP_REPLACE(IFNULL(Telefono1, ''), r'\\D', ''), 10) AS telefono
        FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
        WHERE Fecha = CURRENT_DATE('America/Bogota') {condicion}
    """
    config = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ArrayQueryParameter(nombre, "STRING", valores) for nombre, valores in parametros.items()])
    try:
        filas = list(bq_client.query(sql, job_config=config).result())
    except Exception as exc:
        raise RuntimeError(f"No se pudo leer Campanas_Marcador para quitar los duplicados del marcador: {exc}")
    return {"contactos": {f["contacto"] for f in filas if f["contacto"]},
            "telefonos": {f["telefono"] for f in filas if f["telefono"] and len(f["telefono"]) == 10}}


def _ivr_alcance_formulario(data, excluir=True):
    """
    Contra qué campañas se quitan los ya cargados hoy, del formulario (alcance_duplicados +
    campanas_duplicados con las IDs). Lanza ValueError si no sirve; si no se excluye nada,
    uno que no sirve queda en general (no estorba).
    """
    from ivr_validacion import ALCANCE_GENERAL, alcance_duplicados
    try:
        return alcance_duplicados(data.get("alcance_duplicados"), data.get("campanas_duplicados"))
    except ValueError:
        if excluir:
            raise
        return ALCANCE_GENERAL


def validar_consulta_ivr(query, excluir_ya_cargados=True, alcance="general", skill=None, excluir_acuerdos_mes=False):
    """
    Corre la consulta y la filtra para el IVR: lista negra de tutelas (si no
    carga, lanza ErrorTutelas y el cargue se cancela), teléfonos de menos de 10
    dígitos, duplicados en la consulta y, si aplica, ya cargados hoy al IVR o ya en el marcador
    (en todas las campañas de hoy o solo en las del alcance). Con skill (ColaDestino), solo los
    operadores que esa skill acepta (filtro_skill.py, p. ej. 9028 = Mantenimiento de siempre).
    Con excluir_acuerdos_mes, también los que firmaron acuerdo este mes (filtro_cartera.acuerdos_mes).
    """
    rows = fetch_data_from_bigquery(query)
    if not rows:
        raise ValueError("La consulta no retornó registros.")
    return validar_registros_ivr(rows, excluir_ya_cargados, alcance, skill=skill,
                                 excluir_acuerdos_mes=excluir_acuerdos_mes)


def _ivr_excluir_acuerdos(data, defecto=False):
    """«Excluir con acuerdo este mes» del formulario (apagado si no viene)."""
    valor = data.get("excluir_acuerdos_mes")
    if valor is None:
        return defecto
    return str(valor).strip().lower() in ("true", "1", "on", "si", "sí")


def _ivr_acuerdos_mes(rows):
    """Contacto__c de la base con acuerdo este mes (filtro_cartera.acuerdos_mes); set() sin Contacto__c.
    Lanza ErrorFiltroCartera (la carga se cancela) si no se pudo leer."""
    import filtro_cartera
    col = filtro_cartera.columna_contacto(rows[0].keys()) if rows else None
    if not col:
        return set()
    if bq_client is None:
        init_bigquery()
    r = filtro_cartera.acuerdos_mes(bq_client, [f.get(col) for f in rows])
    print(f"🤝 Con acuerdo este mes: {len(r)} clientes de la base no se cargan")
    return r


def _filtro_skill_ivr(rows, skill):
    """filtro_skill.filtrar sobre la base del IVR (BigQuery solo si la skill tiene regla).
    Lanza filtro_skill.ErrorFiltroSkill (ValueError): la carga se cancela."""
    import filtro_skill
    if not filtro_skill.operadores_permitidos(skill):
        return filtro_skill.aplicar(rows, skill, {})
    if bq_client is None:
        init_bigquery()
    r = filtro_skill.filtrar(bq_client, rows, skill)
    print(f"🎯 Filtro de skill: {filtro_skill.texto(r, skill)}")
    if r["filas"] == [] and rows:
        raise filtro_skill.ErrorFiltroSkill(f"Ningún cliente de la base es para la skill {skill} "
                                            f"({filtro_skill.texto(r, skill)}).")
    return r


def validar_registros_ivr(rows, excluir_ya_cargados=True, alcance="general", skill=None, excluir_acuerdos_mes=False):
    """Filtros del IVR sobre una base ya leída (consulta o Excel); ver validar_consulta_ivr."""
    import filtro_cartera
    import filtro_skill
    from ivr_validacion import filtrar_registros_ivr, texto_alcance
    total_base = len(rows or [])
    skill_r = _filtro_skill_ivr(rows, skill)
    rows_originales, rows = rows, skill_r["filas"]
    blacklist = get_blacklist_phones()
    cartera = _filtro_cartera_excluidos(rows)
    acuerdos = _ivr_acuerdos_mes(rows) if excluir_acuerdos_mes else None
    ya_cargados = None
    if excluir_ya_cargados:
        # Lo cargado hoy desde la app (al instante) + lo que ya está en el marcador (todo usuario)
        ya_cargados = _ivr_ya_cargados_hoy(alcance)
        marcador = _ivr_en_marcador_hoy(alcance)
        ya_cargados["contactos"] |= marcador["contactos"]
        ya_cargados["telefonos"] |= marcador["telefonos"]
    resultado = filtrar_registros_ivr(rows, blacklist, ya_cargados, excluir_ya_cargados, cartera=cartera,
                                      acuerdos_mes=acuerdos)
    resultado["excluir_acuerdos_mes"] = bool(excluir_acuerdos_mes)
    resultado["acuerdos_mes_aplicado"] = bool(rows) and bool(filtro_cartera.columna_contacto(rows[0].keys()))
    resultado["duplicados"] = resultado["duplicados_consulta"] + resultado["ya_cargados_hoy"]
    resultado["alcance_texto"] = texto_alcance(alcance) if excluir_ya_cargados else ""
    resultado["filtro_cartera_texto"] = _filtro_cartera_texto(resultado)
    # Filtro de skill: los quitados cuentan en el total de la base, no en válidos.
    resultado["rows"] = rows_originales
    resultado["total_consulta"] = total_base
    resultado["filtro_skill"] = skill_r["quitados"]
    resultado["filtro_skill_operadores"] = skill_r["por_operador"]
    resultado["filtro_skill_aplica"] = skill_r["aplica"]
    resultado["filtro_skill_texto"] = filtro_skill.texto(skill_r, skill)
    logger.info(
        f"📊 Validación IVR: total={resultado['total_consulta']}"
        + (f" | filtro de skill={resultado['filtro_skill_texto']}" if skill_r["aplica"] else "")
        + f" | filtro de cartera={resultado['filtro_cartera_texto']} | "
        + (f"con acuerdo este mes={resultado['acuerdo_mes']} | " if excluir_acuerdos_mes else "")
        + f"inválidos={resultado['invalidos']} | "
        f"lista_negra={resultado['lista_negra']} | dup_consulta={resultado['duplicados_consulta']} | "
        f"ya_cargados_hoy={resultado['ya_cargados_hoy']}"
        + (f" (en {resultado['alcance_texto']})" if excluir_ya_cargados else "")
        + f" | a_enviar={resultado['a_enviar']}"
    )
    return resultado


def _ivr_guardar_cargue(campana_id, campana_nombre, tipo_marcado, query, filas, destinos, estado, mensaje,
                        usuario=None, programacion_id=None, avisar_a=None, avisar=True):
    """
    Guarda el cargue y, si quedó cargado, sus registros (para sacar positivos).
    Si no se puede guardar lo deja en el log y devuelve None: el cargue en EstaQ ya pasó
    y su resultado no debe perderse por un error del historial. avisar=False: sin el correo de
    la campaña (el agente del marcador manda uno solo con todas sus bases); la carga se anota
    igual en el Ciclo.
    """
    from database import IvrCargue, IvrCargueRegistro
    from services.estaq_service import DESTINO_CONTACTO
    # logs/envios y la carpeta de quien lo envió (registro_logs).
    registro_logs.registrar_envio(
        "IVR", {"cargado": "ENVIADO", "error": "ERROR"}.get(estado, str(estado or "").upper()),
        usuario=usuario, campana=f"{campana_nombre or ''} (EstaQ {campana_id or 'sin crear'})".strip(),
        consulta=query or "", programacion=programacion_id,
        clientes={"registros": len(filas or [])} if filas else None,
        datos={"Tipo": tipo_marcado, "EstaQ": " ".join(str(mensaje or "").split())[:500] if estado != "error" else None},
        error=" ".join(str(mensaje or "").split())[:1000] if estado == "error" else None,
    )
    cargue = IvrCargue(
        campana_id=str(campana_id) if campana_id else None,
        campana_nombre=campana_nombre,
        tipo_marcado=tipo_marcado,
        enviados=len(filas) if estado == "cargado" else 0,
        consulta_sql=query,
        estado=estado,
        mensaje_estaq=(mensaje or "")[:2000],
        usuario=usuario or None,
        programacion_id=programacion_id,
    )
    db.session.add(cargue)
    if estado == "cargado":
        pos = {d: i + 1 for i, d in enumerate(destinos)}  # +1: la columna 0 es el consecutivo
        for fila in filas:
            def valor(destino):
                return str(fila[pos[destino]]) if destino in pos else None
            cargue.registros.append(IvrCargueRegistro(
                consecutivo=int(fila[0]),
                contacto_id=valor(DESTINO_CONTACTO),
                telefono=valor("Telefono 1"),
                nombre=valor("Nombre del Cliente"),
            ))
    if estado == "cargado":
        _aviso_campana_omnic(campana_id, campana_nombre, tipo_marcado, usuario, destinos, filas, programacion_id,
                             avisar_a, avisar)
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.exception(f"No se pudo guardar el historial del cargue IVR (campaña {campana_id})")
        return None
    if estado in ("cargado", "creada") and campana_id:
        _bitacora_anotar_carga(campana_id, campana_nombre, tipo_marcado, query, len(filas or []), usuario,
                               programacion_id)
    return cargue


# ─── Bitácora de campañas EstaQ: cada carga de Omnic deja su ficha (jtortiz 14/12/2026: «que en Enviar
# pueda escribir la descripción para subirla al Excel sin llenarlo a mano, quién lo subió y la hipótesis
# la pones tú»). Descripción y objetivo: los de Enviar (o los guardados en la programación, "_bitacora");
# hipótesis: hipotesis_bitacora con el historial de este PC; quién: el usuario de Omnic. Va en un hilo:
# la carga ya pasó y no espera a BigQuery. La hoja la toma de ahí (bitacora_sheets).
def _ivr_bitacora_form(form) -> dict:
    """{"descripcion", "objetivo"} del bloque «Para la Bitácora» de Enviar ({} si no vienen)."""
    datos = {"descripcion": str(form.get("bitacora_descripcion") or "").strip()[:2000],
             "objetivo": str(form.get("bitacora_objetivo") or "").strip()[:40]}
    return {k: v for k, v in datos.items() if v}


def _ivr_bitacora_campos(form, guardados=None) -> dict:
    """{"_bitacora": {...}} para los campos de una programación (con "_" no va a EstaQ). Al editar sin
    esos campos en el formulario se conserva lo guardado."""
    if "bitacora_descripcion" in form or "bitacora_objetivo" in form:
        datos = _ivr_bitacora_form(form)
    else:
        datos = (guardados or {}).get("_bitacora") or {}
    return {"_bitacora": datos} if datos else {}


def _bitacora_anotar_carga(campana_id, nombre, tipo_marcado, query, registros, usuario, programacion_id):
    from flask import has_request_context
    from database import ProgramacionIvr
    datos = {}
    try:
        # Abierta con «Cargar» del Ciclo: la descripción es la de su tarea (la pone bitacora_sheets).
        if has_request_context() and request.method == "POST" and not request.form.get("ciclo_tarea"):
            datos = _ivr_bitacora_form(request.form)
        if not datos and programacion_id:
            prog = db.session.get(ProgramacionIvr, programacion_id)
            datos = (json.loads(prog.campos or "{}").get("_bitacora") or {}) if prog else {}
    except Exception:
        logger.exception("Bitácora: no se pudo leer la descripción de la carga")
    usuario = usuario or (registro_logs.usuario_sesion() if has_request_context() else "") or ""

    def anotar():
        import analitica_marcador as _am
        import bitacora_tareas as _bt
        import hipotesis_bitacora as _hb
        from database import IvrCargue
        with app.app_context():
            try:
                if not _ivr_init_bq():
                    return
                ahora = datetime.now(COLOMBIA_TZ)
                hoy = ahora.date()
                hipotesis = ""
                try:
                    hist = _hb.historial(bq_client, hoy)
                    filas = (db.session.query(IvrCargue.campana_id, IvrCargue.consulta_sql, IvrCargue.programacion_id)
                             .filter(IvrCargue.fecha >= datetime.combine(hoy - timedelta(days=_hb.DIAS_HISTORIA + 1),
                                                                         datetime.min.time()),
                                     IvrCargue.estado != "error").all())
                    nueva = {"id": str(campana_id), "nombre": nombre or "", "registros": registros,
                             "tipo": _am.TIPO_DE_OMNIC.get((tipo_marcado or "").lower(), tipo_marcado or ""),
                             "consulta": _hb.clave_consulta(query),
                             "tarea": f"programacion:{programacion_id}" if programacion_id else ""}
                    hipotesis = _hb.sugerir(hist, nueva, _hb.recetas_cargues(filas))["texto"]
                except Exception:
                    logger.exception(f"Bitácora: sin hipótesis para la campaña {campana_id}")
                _bt.guardar_carga(bq_client, str(campana_id), datos, hipotesis, usuario, ahora)
            except Exception:
                logger.exception(f"Bitácora: no se pudo anotar la carga de la campaña {campana_id}")

    _threading.Thread(target=anotar, name=f"bitacora-{campana_id}", daemon=True).start()


def _ivr_avisar_a(form) -> list:
    """Correos marcados en "Correo con los clientes" de Marcador › Enviar (campo avisar_a)."""
    import aviso_campanas as _av
    return _av.correos_validos(form.get("avisar_a") or "")[:20]


def _ivr_avisar_a_operacion(form, operacion) -> list:
    """Marcados para la campaña de una operación en "Varias campañas por operación": un líder
    marcado solo recibe las campañas de sus operaciones; un correo que no es de ningún líder
    (escrito a mano) recibe todas. Vacío = va al líder de esa operación."""
    import aviso_campanas as _av
    import backend as _be
    lideres = _av.leer_config(_be.load_config())["lideres"]
    de_lider = {c.lower() for cs in lideres.values() for c in cs}
    propios = {c.lower() for c in lideres.get((operacion or "").upper(), [])}
    return [c for c in _ivr_avisar_a(form) if c.lower() not in de_lider or c.lower() in propios]


def _aviso_campana_omnic(campana_id, nombre, tipo_marcado, usuario, destinos, filas, programacion_id, avisar_a=None,
                         avisar=True):
    """Correo de la campaña recién cargada desde Omnic (aviso_campanas), en otro hilo:
    el cargue ya pasó y no debe esperar a Gmail ni fallar por él. avisar_a = correos marcados
    en Marcador › Enviar (si no hay, el líder de la operación). avisar=False: solo la anota en
    el Ciclo, sin correo."""
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return
    import backend as _be
    import aviso_campanas as _av
    from flask import has_request_context
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    filas, destinos = list(filas or []), list(destinos or [])
    dia_inicio = request.form.get("DiaInicio") if has_request_context() else None
    # Tarea del Ciclo de donde se abrió esta pantalla (botón «Cargar»).
    tarea_ciclo = (request.form.get("ciclo_tarea") or "").strip() if has_request_context() else ""

    def enviar():
        from services.estaq_service import DESTINO_CONTACTO
        descripcion = None
        if DESTINO_CONTACTO in destinos:
            i = destinos.index(DESTINO_CONTACTO) + 1   # columna 0 = consecutivo
            clientes = [f[i] for f in filas if len(f) > i]
            _ciclo_registrar_carga(campana_id, nombre, usuario, "Omnic", clientes, dia_inicio)
            if avisar and _av.es_analitica(nombre):   # solo estas llevan correo
                descripcion = _ciclo_descripcion_carga(campana_id, nombre, clientes, dia_inicio, tarea_ciclo or None)
        if not avisar:
            return
        try:
            hecho = _av.aviso_omnic(_be.load_config(), campana_id, nombre, tipo_marcado, usuario, destinos, filas,
                                    ahora, programacion_id, avisar_a, descripcion)
            if hecho:
                log_task(f"📧 Analítica: {hecho}")
        except Exception as e:
            logger.exception(f"Aviso de campaña de Analítica {campana_id}: no se pudo enviar: {e}")

    _threading.Thread(target=enviar, daemon=True).start()


# ─── Correo resumen por líder (resumen_lideres.py, jtortiz 18/11/2026) ───────

def _resumen_lider_de(prog, config=None):
    """Líder del correo resumen de esta programación del marcador (por su skill), o None: sin
    líder para el skill, campaña que no es de Analítica o resumen apagado → correo de antes."""
    import aviso_campanas as _av
    import backend as _be
    import resumen_lideres as _rl
    cfg = _rl.leer_config(config or _be.load_config())
    if not cfg["activo"] or not _av.es_analitica(prog.nombre):
        return None
    try:
        skill = json.loads(prog.campos or "{}").get("ColaDestino")
    except ValueError:
        return None
    return _rl.lider_de_skill(cfg, skill)


def _resumen_descripcion(prog) -> str:
    try:
        return str(json.loads(prog.campos or "{}").get("_descripcion_correo") or "").strip()
    except ValueError:
        return ""


def _resumen_pendientes(dia, config):
    """pendientes(turno, lider) para resumen_lideres.listos: programaciones del marcador de ese
    turno de hoy y ese líder que todavía no terminan (pendientes o ejecutando, también las que
    esperan su reintento: su fecha_programada sigue siendo la del turno)."""
    from database import ProgramacionIvr
    from programaciones_intervalo import tiene_intervalo

    def pendientes(turno, clave):
        ids = []
        for p in ProgramacionIvr.query.filter(ProgramacionIvr.estado.in_(("pendiente", "ejecutando"))).all():
            f = p.fecha_programada
            if not f or f.date() != dia or f.strftime("%H:%M") != turno:
                continue
            if p.tipo_programacion == "recurrente" and tiene_intervalo(p):
                continue
            lider = _resumen_lider_de(p, config)
            if lider and lider["clave"] == clave:
                ids.append((p.id, p.nombre))
        return ids
    return pendientes


def resumen_lideres_revisar():
    """Job cada minuto: envía los correos resumen por líder que ya están listos (resumen_lideres)."""
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return
    import backend as _be
    import resumen_lideres as _rl
    try:
        config = _be.load_config()
        ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
        with app.app_context():
            for hecho in _rl.revisar(config, ahora.date(), ahora, _resumen_pendientes(ahora.date(), config)):
                log_task(f"📧 Analítica (resumen por líder): {hecho}")
    except Exception as exc:
        logger.exception(f"Correo resumen por líder: no se pudo enviar ({exc}); se reintenta en un minuto.")


scheduler.add_job(resumen_lideres_revisar, trigger=IntervalTrigger(minutes=1), id="resumen_lideres_revisar",
                  replace_existing=True, max_instances=1, coalesce=True,
                  next_run_time=datetime.now(COLOMBIA_TZ) + timedelta(seconds=40))


def sin_tipificar_correo_revisar():
    """Job cada minuto: correo de clientes Sin tipificar por franja (sin_tipificar_correo.py):
    mañana 07–12 sale a las 12:15, tarde 12–18 sale al otro día a las 07:00."""
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return
    import backend as _be
    import sin_tipificar_correo as _st
    try:
        ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
        if not _st.franjas_listas(ahora, _st.leer_estado()):
            return
        if not _ivr_init_bq():
            logger.warning("Correo Sin tipificar: BigQuery no está disponible; se reintenta en un minuto.")
            return
        for hecho in _st.revisar(bq_client, _be.load_config(), ahora):
            log_task(f"📧 Analítica (Sin tipificar): {hecho}")
    except Exception as exc:
        logger.exception(f"Correo Sin tipificar: error ({exc}).")


scheduler.add_job(sin_tipificar_correo_revisar, trigger=IntervalTrigger(minutes=1), id="sin_tipificar_correo_revisar",
                  replace_existing=True, max_instances=1, coalesce=True,
                  next_run_time=datetime.now(COLOMBIA_TZ) + timedelta(seconds=50))


def _ivr_archivo_base():
    """[(nombre, contenido), ...] de los Excel/CSV de registros que llegaron en el form
    ("archivo", uno o varios), o None."""
    archivos = [(a.filename, a.read()) for a in request.files.getlist("archivo") if a and a.filename]
    return archivos or None


def _ivr_operaciones_archivo():
    """Operación de cada Excel ("operacion_archivo", lista JSON en el orden de los archivos) en
    "Varias campañas por operación"; None si no vino."""
    try:
        ops = json.loads(request.form.get("operacion_archivo") or "null")
    except ValueError:
        return None
    return [str(o or "") for o in ops] if isinstance(ops, list) else None


def _ivr_init_bq():
    global bq_client
    if bq_client is None:
        init_bigquery()
    return bq_client is not None


@app.route("/ivr/campanas", methods=["GET"])
def ivr_campanas():
    from services.estaq_service import (CAMPOS_CAMPANA_DEFAULT, CAMPOS_FIJOS_IVR, DESTINOS_CSV,
                                        DESTINO_CONTACTO, TIPOS_MARCADO, PREFIJO_NOMBRE,
                                        SUGERENCIAS_NOMBRE_AUDIO)
    import backend as _be
    import aviso_campanas as _av
    from voz_ivr import VOCES, VOZ_POR_DEFECTO, MAX_GRUPOS
    hoy = datetime.now(COLOMBIA_TZ).strftime("%Y-%m-%d")
    avisos = _av.leer_config(_be.load_config())
    return render_template(
        "ivr/form.html",
        defaults={**CAMPOS_CAMPANA_DEFAULT, **CAMPOS_FIJOS_IVR, "DiaInicio": hoy, "DiaFinal": hoy},
        destinos=DESTINOS_CSV,
        destino_contacto=DESTINO_CONTACTO,
        tipos_marcado=TIPOS_MARCADO,
        prefijo_nombre=PREFIJO_NOMBRE,
        sugerencias_nombre=SUGERENCIAS_NOMBRE_AUDIO,
        # "Correo con los clientes": líderes por operación y a quién va si no se marca a nadie.
        aviso_analitica={"activo": avisos["activo"], "lideres": avisos["lideres"], "por_defecto": avisos["para"],
                         "enviar_a_lideres": avisos["enviar_a_lideres"], "cco": avisos["cco"],
                         "patron": _av.PATRON_ANALITICA.pattern,
                         "codigos": [[p, op] for p, op in _av.CODIGOS_OPERACION]},
        voces=VOCES, voz_por_defecto=VOZ_POR_DEFECTO, max_grupos_voz=MAX_GRUPOS,
    )


# ---------------------------------------------------------------------------
# Audio generado con voz (voz_ivr.py): en vez de subir el .wav se escribe el
# texto con {{variables}}, la voz y la velocidad. Sin variables es un audio y
# una campaña; con variables, una campaña por mensaje distinto (máx. 30).
# El formulario manda "voces" = JSON {campo de audio: {texto, voz, velocidad}}.
# ---------------------------------------------------------------------------

@app.route("/api/ivr/voz/escuchar", methods=["POST"])
def ivr_voz_escuchar():
    """WAV (telefonía, 8 kHz) del texto con la voz elegida; con 'fila' llena las {{variables}} con esos datos."""
    import voz_ivr
    datos = request.get_json(silent=True) or {}
    try:
        config = voz_ivr.leer_config(datos)
        # Sin fila (base sin validar) las variables quedan vacías: nunca se leen las llaves.
        texto = voz_ivr.llenar(config["texto"], datos.get("fila") or {})
        wav = voz_ivr.generar_wav(texto, config["voz"], config["velocidad"])
    except voz_ivr.ErrorVoz as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    respuesta = send_file(io.BytesIO(wav), mimetype="audio/wav", download_name="vista_previa.wav")
    respuesta.headers["X-Texto"] = re.sub(r"[^\x20-\x7e]", "?", texto)[:300]
    return respuesta


def _ivr_voces_formulario(form):
    """{campo de audio: config} de form["voces"] (solo campos de audio válidos). Lanza ErrorVoz."""
    import voz_ivr
    from services.estaq_service import CAMPOS_AUDIO
    valor = form.get("voces")
    try:
        crudo = valor if isinstance(valor, dict) else json.loads(valor or "{}")
    except (TypeError, ValueError):
        raise voz_ivr.ErrorVoz("Los audios con voz llegaron con formato inválido.")
    return {campo: voz_ivr.leer_config(cfg) for campo, cfg in (crudo or {}).items() if campo in CAMPOS_AUDIO}


def _ivr_audios_con_voz(voces, textos=None):
    """{campo: (nombre, wav)} generados con voz; textos: {campo: texto ya llenado} (si no, el texto tal cual)."""
    import voz_ivr
    return {campo: (voz_ivr.nombre_archivo(campo),
                    voz_ivr.generar_wav((textos or {}).get(campo) or cfg["texto"], cfg["voz"], cfg["velocidad"]))
            for campo, cfg in voces.items()}


def _ivr_voces_con_variables(voces):
    import voz_ivr
    return any(voz_ivr.variables(cfg["texto"]) for cfg in voces.values())


def _ivr_con_senuelos(filas, destinos):
    """
    (filas, cuántos señuelos): agrega a la base de una campaña que se monta los
    señuelos de mensajería (estaq_service.senuelos_estaq; config.json se lee en
    cada cargue, así un cambio de señuelos no necesita reiniciar).
    """
    from services.estaq_service import agregar_senuelos, senuelos_estaq
    return agregar_senuelos(filas, destinos, senuelos_estaq(load_config()))


def _ivr_campana_sin_cargues(campana_id):
    """True si la campaña se creó desde la app sin registros y todavía no se le ha cargado ninguno."""
    from database import IvrCargue
    return IvrCargue.query.filter_by(campana_id=str(campana_id), estado="cargado").first() is None


def _ivr_total_registros(cliente, campana_id):
    """Total de registros de la campaña en EstaQ, o None si no se pudo leer (nunca frena la carga)."""
    try:
        return cliente.total_registros(campana_id)
    except Exception as exc:
        logger.warning(f"IVR EstaQ: no se pudo leer el total de registros de la campaña #{campana_id}: {exc}")
        return None


def _ivr_ultimo_codigo(campana_id):
    """Código de cliente más alto que Omnic le ha subido a la campaña (0 si ninguno)."""
    from database import IvrCargue, IvrCargueRegistro
    try:
        valor = (db.session.query(db.func.max(IvrCargueRegistro.consecutivo))
                 .join(IvrCargue, IvrCargueRegistro.cargue_id == IvrCargue.id)
                 .filter(IvrCargue.campana_id == str(campana_id)).scalar())
        return int(valor or 0)
    except Exception:
        db.session.rollback()
        logger.exception(f"IVR EstaQ: no se pudo leer el último código subido a la campaña #{campana_id}")
        return 0


def _ivr_codigos_siguientes(cliente, campana_id, filas):
    """
    Subida a una campaña que ya existe: (filas con el código de cliente después de los
    que ya tiene, total de EstaQ antes de subir o None). EstaQ no suma un registro cuyo
    código ya está en la campaña (ivr_programaciones.numerar_desde), y cada subida viene
    numerada desde 1.
    """
    from ivr_programaciones import numerar_desde, primer_codigo_libre
    total = _ivr_total_registros(cliente, campana_id)
    inicio = primer_codigo_libre(total, _ivr_ultimo_codigo(campana_id))
    return (numerar_desde(filas, inicio) if inicio > 1 else filas), total


def _ivr_aviso_suma(cliente, campana_id, total_antes, subidos):
    """(total después de subir o None, aviso si EstaQ sumó menos de lo subido o None)."""
    from ivr_programaciones import aviso_suma
    if total_antes is None:
        return None, None
    despues = _ivr_total_registros(cliente, campana_id)
    return despues, aviso_suma(total_antes, despues, subidos)


def _ivr_campana_en_estaq(cliente, campana_id, dia):
    """
    Fila del listado de EstaQ de ese día (AAAA-MM-DD, todos los estados) de la campaña, None si
    no aparece, o False si no se pudo leer el listado (entonces se sube como antes).
    Con la API configurada se lee de Campanna_Listado (JSON, ~1 s: mismo estado y nombre).
    """
    from services import estaq_api
    if estaq_api.configurada():
        try:
            campanas = estaq_api.listado(str(dia), str(dia))
            return next((c for c in campanas if str(c.get("id")) == str(campana_id)), None)
        except estaq_api.EstaqApiError as exc:
            logger.warning(f"IVR EstaQ: el listado por API falló ({exc}); se lee la página.")
    try:
        campanas = cliente.campanas_detalle(dia, dia)
    except Exception as exc:
        logger.warning(f"IVR EstaQ: no se pudo leer el listado para revisar la campaña #{campana_id}: {exc}")
        return False
    return next((c for c in campanas if str(c.get("id")) == str(campana_id)), None)


def _ivr_quitar_ya_en_campana(cliente, campana_id, registros, telefono_col):
    """
    Programación a una campaña existente (campana_fija): quita de la base a quien ya está en esa
    campaña, por Contacto__c o teléfono — su «Ver Teléfonos» de EstaQ más lo que Omnic le cargó
    (IvrCargueRegistro), igual que el puente por consulta. Así no se duplica ni el mismo día ni los
    siguientes. Devuelve (registros que quedan, cuántos ya estaban). Si EstaQ no responde, lanza: sin
    poder revisarlo no se sube (duplicaría).
    """
    import puente_ivr as _pi
    from database import IvrCargue, IvrCargueRegistro
    from ivr_validacion import COLUMNA_CONTACTO
    cargados = (db.session.query(IvrCargueRegistro.contacto_id, IvrCargueRegistro.telefono)
                .join(IvrCargue, IvrCargue.id == IvrCargueRegistro.cargue_id)
                .filter(IvrCargue.campana_id == str(campana_id), IvrCargue.estado == "cargado").all())
    destino = _pi.en_destino(cliente.registros_campana(campana_id), cargados)
    quedan, ya = [], 0
    for fila in registros:
        contacto = str(fila.get(COLUMNA_CONTACTO) or "").strip()
        telefono = _pi.tel10(fila.get(telefono_col))
        if (contacto and contacto in destino["contactos"]) or (telefono and telefono in destino["telefonos"]):
            ya += 1
            continue
        quedan.append(fila)
    return quedan, ya


@app.route("/api/ivr/opciones", methods=["GET"])
def ivr_opciones():
    """Colas destino (skills del Predictivo) y celulares de WhatsApp actuales de EstaQ."""
    from services.estaq_service import EstaqClient
    try:
        opciones = EstaqClient().opciones_formulario()
        return jsonify({"success": True, **opciones})
    except Exception as exc:
        logger.exception("Error leyendo opciones de EstaQ")
        return jsonify({"success": False, "message": str(exc)}), 500


@app.route("/api/ivr/plantillas-wp", methods=["GET"])
def ivr_plantillas_wp():
    """Plantillas de WhatsApp de un celular (triple vía)."""
    from services.estaq_service import EstaqClient
    celular = re.sub(r"\D", "", request.args.get("celular") or "")
    if not celular:
        return jsonify({"success": False, "message": "Falta el celular."}), 400
    try:
        return jsonify({"success": True, "plantillas": EstaqClient().plantillas_whatsapp(celular)})
    except Exception as exc:
        logger.exception("Error leyendo plantillas WhatsApp de EstaQ")
        return jsonify({"success": False, "message": str(exc)}), 500


def _ivr_consulta_lectura(query):
    """Si la consulta es una sola SELECT/WITH (consulta_segura: acepta comentarios
    -- o /* */ al comienzo, como las consultas que se guardan con encabezado)."""
    try:
        validar_consulta_lectura(query)
        return True
    except ConsultaNoPermitida:
        return False


@app.route("/api/ivr/validar", methods=["POST"])
def ivr_validar():
    """
    Valida la base y devuelve estadísticas, columnas y una fila de muestra.
    La base es un Excel/CSV (multipart, campo "archivo") o una consulta (JSON o form, "query").
    """
    from ivr_validacion import COLUMNA_OPERACION_ARCHIVO, leer_bases_archivos
    from services.estaq_service import COLUMNA_CONTACTO
    archivo = _ivr_archivo_base()
    data = request.form if archivo or request.form else (request.get_json(silent=True) or {})
    query = (data.get("query") or "").strip().rstrip(";")
    excluir = str(data.get("excluir_duplicados", True)).lower() not in ("false", "0")
    excluir_acuerdos = _ivr_excluir_acuerdos(data)
    skill = (data.get("skill") or "").strip() or None   # ColaDestino elegida (filtro_skill.py)
    existente = re.sub(r"\D", "", data.get("campana_existente") or "")
    try:
        alcance = _ivr_alcance_formulario(data, excluir)
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    if not archivo:
        if not query:
            return jsonify({"success": False, "message": "Sube un Excel o escribe una consulta SQL."}), 400
        if not _ivr_consulta_lectura(query):
            return jsonify({"success": False, "message": "Solo se permiten consultas SELECT o WITH."}), 400
    # También con Excel: la lista negra de tutelas sale de BigQuery.
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500

    try:
        if existente and not skill:   # a una campaña existente: la skill es la que ya tiene en EstaQ
            skill = _ivr_skill_campana(existente)
        if archivo:
            v = validar_registros_ivr(leer_bases_archivos(archivo, _ivr_operaciones_archivo()), excluir_ya_cargados=excluir,
                                      alcance=alcance, skill=skill, excluir_acuerdos_mes=excluir_acuerdos)
        else:
            v = validar_consulta_ivr(query, excluir_ya_cargados=excluir, alcance=alcance, skill=skill,
                                     excluir_acuerdos_mes=excluir_acuerdos)
        rows = v["rows"]
        muestra = {k: (None if val is None else str(val)) for k, val in rows[0].items()
                   if k != COLUMNA_OPERACION_ARCHIVO}
        # Audio con voz y variables: cuántos mensajes distintos (= campañas) salen.
        grupos_voz, error_voz = None, None
        if data.get("voces"):
            import voz_ivr
            try:
                voces = _ivr_voces_formulario(data)
                if voces and _ivr_voces_con_variables(voces):
                    grupos_voz = [{"etiqueta": g["etiqueta"], "registros": len(g["registros"]), "textos": g["textos"]}
                                  for g in voz_ivr.agrupar(v["registros"], voces)]
            except voz_ivr.ErrorVoz as exc:
                error_voz = str(exc)
        return jsonify({
            "grupos_voz": grupos_voz,
            "error_voz": error_voz,
            "por_operacion": _ivr_resumen_operaciones(v["registros"]),
            "success": True,
            "total_consulta": v["total_consulta"],
            "validos": v["validos"],
            "invalidos": v["invalidos"],
            "duplicados": v["duplicados"],
            "duplicados_consulta": v["duplicados_consulta"],
            "ya_cargados_hoy": v["ya_cargados_hoy"],
            "alcance_texto": v["alcance_texto"],
            "lista_negra": v["lista_negra"],
            "filtro_cartera": v["filtro_cartera"],
            "filtro_cartera_texto": v["filtro_cartera_texto"],
            "filtro_cartera_aplicado": v["filtro_cartera_aplicado"],
            "excluir_acuerdos_mes": v["excluir_acuerdos_mes"],
            "acuerdo_mes": v["acuerdo_mes"],
            "acuerdos_mes_aplicado": v["acuerdos_mes_aplicado"],
            "filtro_skill": v["filtro_skill"],
            "filtro_skill_aplica": v["filtro_skill_aplica"],
            "filtro_skill_texto": v["filtro_skill_texto"],
            "a_enviar": v["a_enviar"],
            "telefono_col": v["telefono_col"],
            "columnas": [c for c in rows[0].keys() if c != COLUMNA_OPERACION_ARCHIVO],
            "muestra": muestra,
            "con_contacto": COLUMNA_CONTACTO in rows[0],
        })
    except ErrorTutelas as exc:
        return jsonify({"success": False, "message": f"No se pudo cargar la lista negra de tutelas: {exc}"}), 500
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        logger.exception("Error validando base IVR")
        return jsonify({"success": False, "message": str(exc)}), 500


def _ivr_datos_campana(campana_id):
    """
    (tipo_marcado, nombre) de una campaña según el primer registro del historial,
    el que la creó (un Predictivo creado sin registros sigue siendo Predictivo
    cuando se le cargan datos). (None, None) si la campaña no se creó desde la app.
    """
    from database import IvrCargue
    origen = (IvrCargue.query.filter_by(campana_id=str(campana_id))
              .order_by(IvrCargue.fecha.asc(), IvrCargue.id.asc()).first())
    return (origen.tipo_marcado, origen.campana_nombre) if origen else (None, None)


_ivr_skills_campanas = {}   # campaña → ColaDestino de EstaQ (la skill de una campaña no cambia)


def _ivr_skill_campana(campana_id):
    """
    ColaDestino (skill) de una campaña EXISTENTE de EstaQ, leída de su formulario de edición (solo GET),
    para el filtro de skill (filtro_skill.py). Antes (hasta 07/12/2026) las cargas y programaciones a una
    campaña existente no pasaban skill y el filtro no corría: una base de Intradia_Mantenimiento cargada a
    una campaña 9028 metía MANTENIMIENTO_DIGITAL y MANTENIMIENTO-QNT. None si la campaña no tiene cola
    (audio). Lanza ValueError si no se pudo leer: la carga se cancela, como cuando el filtro no se puede revisar.
    """
    from services.estaq_service import EstaqClient
    cid = re.sub(r"\D", "", str(campana_id or ""))
    if not cid:
        return None
    if cid not in _ivr_skills_campanas:
        try:
            cliente = EstaqClient()
            cliente.login()
            valores = cliente.formulario_edicion(cid)["valores"]
        except Exception as exc:
            raise ValueError(f"No se pudo leer la skill de la campaña #{cid} en EstaQ para revisar los "
                             f"operadores: {exc}")
        _ivr_skills_campanas[cid] = (valores.get("ColaDestino") or "").strip() or None
    return _ivr_skills_campanas[cid]


def _ivr_crear_campana_estaq(cliente, campos, audios):
    """
    Crea la campaña en EstaQ con el nombre final (mayúsculas, " - DD MES" del día
    de inicio y " 2", " 3"... si ya existe). Devuelve (campana_id, nombre).
    """
    from services.estaq_service import armar_nombre_campana
    existentes = cliente.nombres_campanas(campos["DiaInicio"], campos.get("DiaFinal"))
    campos["Nombre"] = armar_nombre_campana(campos.get("Nombre"), campos["DiaInicio"], existentes)
    return cliente.crear_campana(campos, audios), campos["Nombre"]


def _ivr_crear_sin_registros(tipo_marcado, campos, audios, usuario):
    """Solo crea la campaña en EstaQ; los registros se cargan después como campaña existente."""
    from services.estaq_service import EstaqClient, EstaqError
    campana_id, campana_nombre = None, campos.get("Nombre")
    try:
        cliente = EstaqClient()
        cliente.login()
        campana_id, campana_nombre = _ivr_crear_campana_estaq(cliente, campos, audios)
    except Exception as exc:
        # campos["Nombre"] ya tiene el nombre final si se alcanzó a armar.
        _ivr_guardar_cargue(campana_id, campos.get("Nombre"), tipo_marcado, None, [], [], "error", str(exc),
                            usuario=usuario)
        if isinstance(exc, EstaqError):
            return jsonify({"success": False, "message": str(exc)}), 400
        logger.exception("Error creando campaña IVR EstaQ sin registros")
        return jsonify({"success": False, "message": str(exc)}), 500

    historial = _ivr_guardar_cargue(campana_id, campana_nombre, tipo_marcado, None, [], [],
                                    "creada", "Campaña creada sin registros.", usuario=usuario)
    logger_programacion.info(
        f"IVR EstaQ campaña {campana_id} '{campana_nombre}' ({tipo_marcado}) creada sin registros, "
        f"historial #{historial.id if historial else 'sin historial'}"
    )
    return jsonify({
        "success": True,
        "cargue_id": historial.id if historial else None,
        "campana_id": campana_id,
        "campana_nombre": campana_nombre,
        "campana_creada": True,
        "sin_registros": True,
        "tipo_marcado": tipo_marcado,
        "records_sent": 0,
        "message": f"Campaña #{campana_id} '{campana_nombre}' creada sin registros.",
    })


@app.route("/api/ivr/cargar", methods=["POST"])
@_con_estaq_exclusivo
def ivr_cargar():
    """
    Crea la campaña en EstaQ (o usa una existente), carga los registros del
    Excel o de la consulta y guarda el cargue en el historial. Con solo_crear=true
    solo crea la campaña, sin registros (se cargan después como existente).
    multipart/form-data:
      archivo (Excel/CSV) o query, excluir_duplicados, campana_existente (opcional), solo_crear (opcional),
      tipo_marcado (audio / doble_via / triple_via / predictivo),
      campos (JSON con los campos de Campanna_Nueva.php),
      mapeo (JSON destino EstaQ -> columna de la base),
      AudioInicial / AudioIVR / AudioFinal (archivos .wav; Predictivo no lleva)
    """
    from ivr_validacion import leer_bases_archivos
    from services.estaq_service import (EstaqClient, EstaqError, CAMPOS_AUDIO, TIPOS_MARCADO,
                                        construir_filas_estaq, preparar_campos_tipo)

    form = request.form
    archivo = _ivr_archivo_base()
    query = (form.get("query") or "").strip().rstrip(";")
    excluir = form.get("excluir_duplicados", "true").lower() == "true"
    excluir_acuerdos = _ivr_excluir_acuerdos(form)
    try:
        alcance = _ivr_alcance_formulario(form, excluir)
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    campana_existente = re.sub(r"\D", "", form.get("campana_existente") or "")
    solo_crear = form.get("solo_crear", "false").lower() == "true"
    # Reemplazar: a una campaña existente se le borra la base antes de cargar la nueva.
    reemplazar = form.get("reemplazar", "false").lower() == "true" and bool(campana_existente)
    # A una campaña existente el formulario no manda tipo: se toma del historial (más abajo).
    tipo_marcado = form.get("tipo_marcado") or (None if campana_existente else "audio")
    usuario = registro_logs.usuario_sesion() or (form.get("usuario") or "").strip()
    if tipo_marcado is not None and tipo_marcado not in TIPOS_MARCADO:
        return jsonify({"success": False, "message": f"Tipo de marcado no válido: {tipo_marcado}"}), 400
    if solo_crear and campana_existente:
        return jsonify({"success": False, "message": "Para cargar a una campaña existente sube el Excel o escribe la consulta."}), 400
    try:
        campos = json.loads(form.get("campos") or "{}")
        mapeo = json.loads(form.get("mapeo") or "{}")
    except ValueError:
        return jsonify({"success": False, "message": "Campos o mapeo con formato inválido."}), 400

    if not solo_crear and not archivo and (not query or not _ivr_consulta_lectura(query)):
        return jsonify({"success": False, "message": "Sube el Excel o escribe una consulta SELECT/WITH."}), 400

    audios = {}
    for campo in CAMPOS_AUDIO:
        audio = request.files.get(campo)
        if audio and audio.filename:
            audios[campo] = (audio.filename, audio.read())
    # Audios con voz (voz_ivr.py): sin variables se generan ya; con variables, por grupo (más abajo).
    import voz_ivr
    try:
        voces = {} if campana_existente else _ivr_voces_formulario(form)
        voz_variables = bool(voces) and _ivr_voces_con_variables(voces)
        if voz_variables and solo_crear:
            raise voz_ivr.ErrorVoz("Con variables en el audio la campaña necesita los registros: el audio sale de sus datos.")
        if voces and not voz_variables:
            audios.update(_ivr_audios_con_voz(voces))
    except voz_ivr.ErrorVoz as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    if not campana_existente:
        try:
            # Con variables cada grupo genera su audio después: para revisar los campos basta un marcador.
            marcadores = {campo: ("voz.wav", b"-") for campo in voces} if voz_variables else {}
            campos = preparar_campos_tipo(tipo_marcado, campos, {**audios, **marcadores})
        except EstaqError as exc:
            return jsonify({"success": False, "message": str(exc)}), 400

    if solo_crear:
        return _ivr_crear_sin_registros(tipo_marcado, campos, audios, usuario)

    # También con Excel: la lista negra de tutelas sale de BigQuery.
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500

    try:
        # 1. Base (Excel o consulta) + validación propia del IVR
        # Skill de la campaña nueva (Predictivo) o cola de doble/triple vía: filtro_skill.py
        skill = _ivr_skill_campana(campana_existente) if campana_existente else campos.get("ColaDestino")
        if archivo:
            v = validar_registros_ivr(leer_bases_archivos(archivo), excluir_ya_cargados=excluir, alcance=alcance,
                                      skill=skill, excluir_acuerdos_mes=excluir_acuerdos)
            query = "Excel: " + ", ".join(n for n, _ in archivo)  # el historial guarda de dónde salió la base
        else:
            v = validar_consulta_ivr(query, excluir_ya_cargados=excluir, alcance=alcance, skill=skill,
                                     excluir_acuerdos_mes=excluir_acuerdos)
        registros = v["registros"]
        if not registros:
            return jsonify({"success": False, "message": "No quedan registros para cargar tras la validación."}), 400

        # 2. Formato EstaQ (el Excel puede no traer Contacto__c: ese cargue queda sin positivos)
        filas, destinos = construir_filas_estaq(registros, mapeo, exigir_contacto=not archivo)

        # 2.1 Audio con variables: un mensaje = una campaña con su audio.
        if voz_variables:
            grupos = voz_ivr.agrupar(registros, voces)
            if len(grupos) == 1:
                audios.update(_ivr_audios_con_voz(voces, grupos[0]["textos"]))
            else:
                for g in grupos:
                    g["filas"], g["destinos"] = construir_filas_estaq(g["registros"], mapeo, exigir_contacto=not archivo)
                    g["filas"], g["senuelos"] = _ivr_con_senuelos(g["filas"], g["destinos"])  # cada campaña nueva
                return _ivr_cargar_grupos_voz(grupos, tipo_marcado, campos, audios, voces, query, v, usuario)
    except ErrorTutelas as exc:
        return jsonify({"success": False, "message": f"Cargue cancelado: no se pudo cargar la lista negra de tutelas ({exc})."}), 500
    except (EstaqError, ValueError) as exc:  # incluye voz_ivr.ErrorVoz
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        logger.exception("Error validando cargue IVR")
        return jsonify({"success": False, "message": str(exc)}), 500

    creada = not campana_existente
    campana_id = campana_existente or None
    campana_nombre = None if campana_existente else campos.get("Nombre")
    if campana_existente:
        tipo_marcado, campana_nombre = _ivr_datos_campana(campana_existente)
    # Señuelos cuando se monta la campaña: nueva, base reemplazada o la primera carga de
    # una creada sin registros. Sumar registros a una campaña ya cargada no los repite.
    senuelos = 0
    if creada or reemplazar or _ivr_campana_sin_cargues(campana_existente):
        filas, senuelos = _ivr_con_senuelos(filas, destinos)
    try:
        # 3. Campaña
        cliente = EstaqClient()
        cliente.login()
        if creada:
            campana_id, campana_nombre = _ivr_crear_campana_estaq(cliente, campos, audios)

        # 4. Cargue (con reemplazar, primero se borra la base que tenía la campaña)
        total_antes = None
        if reemplazar:
            cliente.borrar_base(campana_id)
            log_task(f"🗑️ IVR EstaQ: base de la campaña #{campana_id} borrada para cargar una nueva "
                     f"(responsable: {usuario or 'sin nombre'})")
        elif not creada:
            # Sumar a una campaña que ya tiene registros: los códigos siguen después de los suyos
            # (EstaQ no suma un registro cuyo código ya está en la campaña).
            filas, total_antes = _ivr_codigos_siguientes(cliente, campana_id, filas)
        cargue = cliente.subir_registros(campana_id, filas, destinos)
        total = cliente.total_registros(campana_id)
        from ivr_programaciones import aviso_suma as _aviso_suma
        aviso = _aviso_suma(total_antes, total, len(filas))
        if aviso:
            cargue["mensaje"] = " · ".join(x for x in (cargue.get("mensaje"), aviso) if x)
            logger.warning(f"IVR EstaQ campaña {campana_id}: {aviso}")
    except Exception as exc:
        # En campaña nueva, campos["Nombre"] ya tiene el nombre final si se alcanzó a armar.
        _ivr_guardar_cargue(campana_id, campos.get("Nombre") if creada else campana_nombre, tipo_marcado,
                            query, filas, destinos, "error", str(exc), usuario=usuario)
        if isinstance(exc, EstaqError):
            return jsonify({"success": False, "message": str(exc)}), 400
        logger.exception("Error en cargue IVR EstaQ")
        return jsonify({"success": False, "message": str(exc)}), 500

    historial = _ivr_guardar_cargue(campana_id, campana_nombre, tipo_marcado, query, filas, destinos,
                                    "cargado", cargue["mensaje"], usuario=usuario,
                                    avisar_a=_ivr_avisar_a(form))
    enviados = cargue["enviados"] - senuelos  # los señuelos no cuentan como clientes
    logger_programacion.info(
        f"IVR EstaQ campaña {campana_id} ({'nueva' if creada else 'existente'}): "
        f"{enviados} registros enviados (+{senuelos} señuelos), total en campaña={total}, "
        f"cargue #{historial.id if historial else 'sin historial'}"
    )
    return jsonify({
        "success": True,
        "cargue_id": historial.id if historial else None,
        "campana_id": campana_id,
        "campana_creada": creada,
        "tipo_marcado": tipo_marcado,
        "records_fetched": v["total_consulta"],
        "records_sent": enviados,
        "senuelos": senuelos,
        "records_blocked": v["lista_negra"],
        "invalidos": v["invalidos"],
        "duplicados": v["duplicados"],
        "total_en_campana": total,
        "respuesta_estaq": cargue["mensaje"],
        "message": f"Campaña #{campana_id}: {enviados} registros enviados a EstaQ"
                   + (f" (+{senuelos} señuelo{'s' if senuelos != 1 else ''})." if senuelos else ".")
                   + (f" Atención: {aviso}" if aviso else ""),
    })


def _ivr_cargar_grupos_voz(grupos, tipo_marcado, campos, audios, voces, query, v, usuario):
    """
    Audio con variables: una campaña nueva por mensaje distinto (voz_ivr.agrupar),
    con los mismos campos; cambian el nombre (con los valores de sus variables) y
    el audio. Un grupo que falla no frena a los demás.
    """
    import voz_ivr
    from services.estaq_service import EstaqClient, EstaqError
    try:
        cliente = EstaqClient()
        cliente.login()
    except Exception as exc:
        logger.exception("EstaQ: login para cargue con audio por mensaje")
        return jsonify({"success": False, "message": f"No se pudo entrar a EstaQ: {exc}"}), 502

    resultados = []
    for g in grupos:
        campos_g = {**campos, "Nombre": voz_ivr.nombre_grupo(campos.get("Nombre"), g["etiqueta"])}
        res = {"clave": g["etiqueta"], "etiqueta": g["etiqueta"], "registros": len(g["filas"]) - g["senuelos"],
               "senuelos": g["senuelos"], "texto": next(iter(g["textos"].values()), "")}
        campana_id = None
        try:
            audios_g = {**audios, **_ivr_audios_con_voz(voces, g["textos"])}
            campana_id, campana_nombre = _ivr_crear_campana_estaq(cliente, campos_g, audios_g)
            cargue = cliente.subir_registros(campana_id, g["filas"], g["destinos"])
            total = cliente.total_registros(campana_id)
            historial = _ivr_guardar_cargue(campana_id, campana_nombre, tipo_marcado, query, g["filas"], g["destinos"],
                                            "cargado", cargue["mensaje"], usuario=usuario)
            res.update(success=True, campana_id=campana_id, campana_nombre=campana_nombre,
                       enviados=cargue["enviados"] - g["senuelos"], total_en_campana=total,
                       cargue_id=historial.id if historial else None)
        except Exception as exc:
            if not isinstance(exc, (EstaqError, voz_ivr.ErrorVoz)):
                logger.exception(f"Error en cargue IVR con audio por mensaje ({g['etiqueta']})")
            _ivr_guardar_cargue(campana_id, campos_g.get("Nombre"), tipo_marcado, query, g["filas"], g["destinos"],
                                "error", str(exc), usuario=usuario)
            res.update(success=False, campana_id=campana_id, campana_nombre=campos_g.get("Nombre"), message=str(exc))
        resultados.append(res)

    ok = [r for r in resultados if r["success"]]
    log_task(f"🗣️ IVR EstaQ con audio por mensaje: {len(ok)} de {len(resultados)} campañas cargadas "
             f"({sum(r['enviados'] for r in ok)} registros; responsable: {usuario or 'sin nombre'})")
    return jsonify({
        "success": bool(ok),
        "por_mensaje": True,
        "resultados": resultados,
        "records_fetched": v["total_consulta"],
        "records_blocked": v["lista_negra"],
        "invalidos": v["invalidos"],
        "duplicados": v["duplicados"],
        "message": f"{len(ok)} de {len(resultados)} campañas creadas y cargadas (una por mensaje).",
    })


def _ivr_resumen_operaciones(registros):
    """[{clave, etiqueta, operacion, registros: n}] de la base validada para "Una campaña por
    operación"; None si la base no trae Operado_Por__c."""
    import informe_marcador as _im
    from ivr_validacion import COLUMNA_OPERACION_ARCHIVO, columna_operador, separar_por_operacion
    if not registros or not (columna_operador(registros[0].keys()) or COLUMNA_OPERACION_ARCHIVO in registros[0]):
        return None
    try:
        return [{**{k: g[k] for k in ("clave", "etiqueta", "operacion")}, "registros": len(g["registros"])}
                for g in separar_por_operacion(registros, _im.operacion)]
    except Exception:
        logger.exception("IVR: no se pudo separar la base por operación")
        return None


@app.route("/api/ivr/cargar-por-operacion", methods=["POST"])
@_con_estaq_exclusivo
def ivr_cargar_por_operacion():
    """
    Una campaña nueva por operación con una sola consulta (o Excel): la base se valida
    una vez, se parte por Operado_Por__c (ivr_validacion.separar_por_operacion) y a cada
    grupo con skill se le crea su campaña con los mismos campos; cambian el nombre
    (la operación en {OP} o después del prefijo) y la skill/cola destino.
    multipart/form-data: lo mismo que /api/ivr/cargar (sin campana_existente ni solo_crear)
    + skills (JSON {clave del grupo: valor de ColaDestino}; los grupos sin skill no se cargan).
    Un grupo que falla no frena a los demás: la respuesta trae el resultado de cada uno.
    """
    import informe_marcador as _im
    from ivr_validacion import leer_bases_archivos, nombre_por_operacion, separar_por_operacion
    from services.estaq_service import (EstaqClient, EstaqError, CAMPOS_AUDIO, PREFIJO_NOMBRE, TIPOS_MARCADO,
                                        construir_filas_estaq, preparar_campos_tipo)

    form = request.form
    archivo = _ivr_archivo_base()
    query = (form.get("query") or "").strip().rstrip(";")
    excluir = form.get("excluir_duplicados", "true").lower() == "true"
    excluir_acuerdos = _ivr_excluir_acuerdos(form)
    try:
        alcance = _ivr_alcance_formulario(form, excluir)
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    tipo_marcado = form.get("tipo_marcado") or ""
    usuario = registro_logs.usuario_sesion() or (form.get("usuario") or "").strip()
    tipo = TIPOS_MARCADO.get(tipo_marcado)
    if not tipo or "ColaDestino" not in tipo["campos"]:
        return jsonify({"success": False, "message": "Una campaña por operación es para Predictivo, doble vía o triple vía (tipos con skill o cola)."}), 400
    try:
        campos = json.loads(form.get("campos") or "{}")
        mapeo = json.loads(form.get("mapeo") or "{}")
        skills = {str(k): str(v).strip() for k, v in json.loads(form.get("skills") or "{}").items() if str(v).strip()}
    except (ValueError, AttributeError):
        return jsonify({"success": False, "message": "Campos, mapeo o skills con formato inválido."}), 400
    if not skills:
        return jsonify({"success": False, "message": "Elige la skill de al menos una operación."}), 400
    if not archivo and (not query or not _ivr_consulta_lectura(query)):
        return jsonify({"success": False, "message": "Sube el Excel o escribe una consulta SELECT/WITH."}), 400

    audios = {}
    for campo in CAMPOS_AUDIO:
        audio = request.files.get(campo)
        if audio and audio.filename:
            audios[campo] = (audio.filename, audio.read())
    try:
        # Audio con voz: aquí solo texto fijo (cada operación ya es su propia campaña).
        voces = _ivr_voces_formulario(form)
        if voces and _ivr_voces_con_variables(voces):
            return jsonify({"success": False, "message": "Una campaña por operación todavía no admite variables en el "
                            "audio: usa un texto fijo o carga en una sola campaña."}), 400
        audios.update(_ivr_audios_con_voz(voces))
        # Revisa los campos comunes (audios, horario...) antes de leer la base.
        preparar_campos_tipo(tipo_marcado, {**campos, "ColaDestino": next(iter(skills.values()))}, audios)
    except (EstaqError, ValueError) as exc:  # incluye voz_ivr.ErrorVoz
        return jsonify({"success": False, "message": str(exc)}), 400

    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    try:
        if archivo:
            v = validar_registros_ivr(leer_bases_archivos(archivo, _ivr_operaciones_archivo()), excluir_ya_cargados=excluir,
                                      alcance=alcance, excluir_acuerdos_mes=excluir_acuerdos)
            query = "Excel: " + ", ".join(n for n, _ in archivo)
        else:
            v = validar_consulta_ivr(query, excluir_ya_cargados=excluir, alcance=alcance,
                                     excluir_acuerdos_mes=excluir_acuerdos)
        grupos = [g for g in separar_por_operacion(v["registros"], _im.operacion) if skills.get(g["clave"])]
        # Filtro de skill por grupo (p. ej. MANTENIMIENTO → 9028 deja fuera MANTENIMIENTO_DIGITAL)
        import filtro_skill
        if any(filtro_skill.operadores_permitidos(skills[g["clave"]]) for g in grupos):
            if bq_client is None:
                init_bigquery()
            for g in grupos:
                if filtro_skill.operadores_permitidos(skills[g["clave"]]):
                    r = filtro_skill.filtrar(bq_client, g["registros"], skills[g["clave"]])
                    g["registros"] = r["filas"]
                    if r["quitados"]:
                        logger.info(f"🎯 Filtro de skill ({g['clave']}): {filtro_skill.texto(r, skills[g['clave']])}")
            grupos = [g for g in grupos if g["registros"]]
        if not grupos:
            return jsonify({"success": False, "message": "Ninguna operación con skill tiene registros para cargar."}), 400
        for g in grupos:
            g["filas"], g["destinos"] = construir_filas_estaq(g["registros"], mapeo, exigir_contacto=not archivo)
            g["filas"], g["senuelos"] = _ivr_con_senuelos(g["filas"], g["destinos"])  # cada campaña nueva
    except ErrorTutelas as exc:
        return jsonify({"success": False, "message": f"Cargue cancelado: no se pudo cargar la lista negra de tutelas ({exc})."}), 500
    except (EstaqError, ValueError) as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        logger.exception("Error validando cargue IVR por operación")
        return jsonify({"success": False, "message": str(exc)}), 500

    try:
        cliente = EstaqClient()
        cliente.login()
    except Exception as exc:
        logger.exception("EstaQ: login para cargue por operación")
        return jsonify({"success": False, "message": f"No se pudo entrar a EstaQ: {exc}"}), 502

    resultados = []
    for g in grupos:
        campos_g = {**campos, "ColaDestino": skills[g["clave"]],
                    "Nombre": nombre_por_operacion(campos.get("Nombre"), g["etiqueta"], PREFIJO_NOMBRE.values())}
        res = {"clave": g["clave"], "etiqueta": g["etiqueta"], "registros": len(g["filas"]) - g["senuelos"],
               "senuelos": g["senuelos"]}
        campana_id = None
        try:
            campos_g = preparar_campos_tipo(tipo_marcado, campos_g, audios)
            campana_id, campana_nombre = _ivr_crear_campana_estaq(cliente, campos_g, audios)
            cargue = cliente.subir_registros(campana_id, g["filas"], g["destinos"])
            total = cliente.total_registros(campana_id)
            historial = _ivr_guardar_cargue(campana_id, campana_nombre, tipo_marcado, query, g["filas"], g["destinos"],
                                            "cargado", cargue["mensaje"], usuario=usuario,
                                            avisar_a=_ivr_avisar_a_operacion(form, g["operacion"]))
            res.update(success=True, campana_id=campana_id, campana_nombre=campana_nombre,
                       enviados=cargue["enviados"] - g["senuelos"], total_en_campana=total,
                       cargue_id=historial.id if historial else None)
        except Exception as exc:
            if not isinstance(exc, EstaqError):
                logger.exception(f"Error en cargue IVR por operación ({g['clave']})")
            _ivr_guardar_cargue(campana_id, campos_g.get("Nombre"), tipo_marcado, query, g["filas"], g["destinos"],
                                "error", str(exc), usuario=usuario)
            res.update(success=False, campana_id=campana_id, campana_nombre=campos_g.get("Nombre"), message=str(exc))
        resultados.append(res)

    ok = [r for r in resultados if r["success"]]
    log_task(f"📞 IVR EstaQ por operación: {len(ok)} de {len(resultados)} campañas cargadas "
             f"({sum(r['enviados'] for r in ok)} registros; responsable: {usuario or 'sin nombre'})")
    return jsonify({
        "success": bool(ok),
        "resultados": resultados,
        "records_fetched": v["total_consulta"],
        "records_blocked": v["lista_negra"],
        "invalidos": v["invalidos"],
        "duplicados": v["duplicados"],
        "message": f"{len(ok)} de {len(resultados)} campañas creadas y cargadas.",
    })


@app.route("/api/ivr/cargues", methods=["GET"])
def ivr_cargues():
    """Últimos cargues IVR del historial."""
    from database import IvrCargue
    limite = min(request.args.get("limit", 20, type=int), 100)
    cargues = IvrCargue.query.order_by(IvrCargue.fecha.desc()).limit(limite).all()
    return jsonify({"success": True, "cargues": [c.to_dict() for c in cargues]})


@app.route("/api/ivr/cargues/<int:cargue_id>/resultados", methods=["GET"])
def ivr_cargue_resultados(cargue_id):
    """
    Positivos y no positivos de un cargue (cruce por Contacto__c con
    SalesForce.Campanas_Marcador). ?formato=xlsx descarga un Excel con las dos hojas.
    """
    from database import IvrCargue, IvrCargueRegistro
    from ivr_positivos import consultar_positivos_ivr, separar_resultados, MINUTOS_RETRASO_MARCADOR

    cargue = IvrCargue.query.get(cargue_id)
    if not cargue:
        return jsonify({"success": False, "message": "Cargue no encontrado."}), 404
    if cargue.estado != "cargado" or not cargue.campana_id:
        return jsonify({"success": False, "message": "Ese cargue no se completó: no tiene positivos."}), 400
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500

    registros = [{"consecutivo": r.consecutivo, "contacto_id": r.contacto_id,
                  "telefono": r.telefono, "nombre": r.nombre}
                 for r in cargue.registros.order_by(IvrCargueRegistro.consecutivo)]
    try:
        positivos = consultar_positivos_ivr(bq_client, cargue.campana_id, cargue.fecha.date())
    except Exception as exc:
        logger.exception("Error consultando positivos IVR")
        return jsonify({"success": False, "message": str(exc)}), 500
    con_positivo, sin_positivo = separar_resultados(registros, positivos)

    minutos = (datetime.now(COLOMBIA_TZ).replace(tzinfo=None) - cargue.fecha).total_seconds() / 60
    aviso = (f"El cargue tiene {int(minutos)} minutos: las llamadas tardan unos "
             f"{MINUTOS_RETRASO_MARCADOR} minutos en aparecer, los resultados pueden estar incompletos."
             if minutos < MINUTOS_RETRASO_MARCADOR else "")

    if request.args.get("formato") == "xlsx":
        columnas = ["consecutivo", "contacto_id", "telefono", "nombre"]
        bio = io.BytesIO()
        with pd.ExcelWriter(bio, engine="openpyxl") as writer:
            pd.DataFrame(con_positivo, columns=columnas + ["telefono_1", "Operado_Por__c", "Nombre", "positivo", "resultado"]
                         ).to_excel(writer, sheet_name="Positivos", index=False)
            pd.DataFrame(sin_positivo, columns=columnas).to_excel(writer, sheet_name="No positivos", index=False)
        bio.seek(0)
        return send_file(bio, as_attachment=True,
                         download_name=f"ivr_{cargue.campana_id}_cargue_{cargue.id}_positivos.xlsx",
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    return jsonify({
        "success": True,
        "cargue": cargue.to_dict(),
        "total": len(registros),
        "total_positivos": len(con_positivo),
        "total_no_positivos": len(sin_positivo),
        "aviso": aviso,
    })


# ==================== DASHBOARD MARCADOR (ESTAQ) ====================
# Lo enviado por el marcador (SalesForce.Campanas_Marcador). Cálculos en dashboard_marcador.py.

@app.route("/ivr/dashboard", methods=["GET"])
def ivr_dashboard_pagina():
    return render_template("ivr/dashboard.html")


@app.route("/api/ivr/dashboard", methods=["GET"])
def ivr_dashboard_datos():
    from dashboard_marcador import obtener_dashboard
    hoy = datetime.now(COLOMBIA_TZ).date()
    try:
        desde = datetime.strptime(request.args.get("desde") or hoy.replace(day=1).isoformat(), "%Y-%m-%d").date()
        hasta = datetime.strptime(request.args.get("hasta") or hoy.isoformat(), "%Y-%m-%d").date()
    except ValueError:
        return jsonify({"success": False, "message": "Fechas con formato inválido (AAAA-MM-DD)."}), 400
    if desde > hasta:
        return jsonify({"success": False, "message": "La fecha inicial es posterior a la final."}), 400
    if (hasta - desde).days > 92:
        return jsonify({"success": False, "message": "El rango máximo es de 3 meses."}), 400
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    try:
        # buscar: parte del ID o del nombre; campana: ID exacto (detalle de una campaña).
        return jsonify({"success": True, **obtener_dashboard(
            bq_client, desde, hasta, request.args.get("tipo") or "",
            buscar=request.args.get("buscar") or "", campana=request.args.get("campana") or "",
            operacion=request.args.get("operacion") or "",
        )})
    except Exception as exc:
        logger.exception("Error en el dashboard del marcador")
        return jsonify({"success": False, "message": str(exc)}), 500


# ─── Marcador › Analítica (jtortiz 14/12/2026: «una sección con las campañas solas de Analítica, con
# el flujo completo de cada campaña, si realmente están siendo útiles, comparadas con las de los
# gerentes»). La página usa /api/ivr/dashboard y /api/ivr/resultados (las cifras del Tablero) y estas
# dos: la operación de cada campaña y la cadena del puente (ver analitica_marcador.py).

@app.route("/ivr/analitica", methods=["GET"])
def ivr_analitica_pagina():
    return render_template("ivr/analitica.html")


@app.route("/api/ivr/analitica/operaciones", methods=["GET"])
def ivr_analitica_operaciones():
    """{campana_id: {operacion, pct, clientes}} del periodo (la operación de la mayoría de sus clientes)
    y {campana_id: creador} de EstaQ (caché de la Bitácora), con el equipo y lo que se excluye."""
    from analitica_marcador import EQUIPO, EXCLUIR, cargadas_omnic, creadores_campanas, operaciones_campanas
    from database import IvrCargue
    hoy = datetime.now(COLOMBIA_TZ).date()
    try:
        desde = datetime.strptime(request.args.get("desde") or hoy.replace(day=1).isoformat(), "%Y-%m-%d").date()
        hasta = datetime.strptime(request.args.get("hasta") or hoy.isoformat(), "%Y-%m-%d").date()
    except ValueError:
        return jsonify({"success": False, "message": "Fechas con formato inválido (AAAA-MM-DD)."}), 400
    if desde > hasta or (hasta - desde).days > 92:
        return jsonify({"success": False, "message": "El rango debe ir de una fecha a otra posterior, máximo 3 meses."}), 400
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    try:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_ops = pool.submit(operaciones_campanas, bq_client, desde, hasta, hoy)
            f_cre = pool.submit(creadores_campanas, desde, hasta)
            ops, (creadores, aviso) = f_ops.result(), f_cre.result()
        # Lo cargado desde Omnic en este PC (una campaña puede marcar días después de cargarse).
        omnic = cargadas_omnic(db.session.query(IvrCargue.campana_id, IvrCargue.campana_nombre, IvrCargue.tipo_marcado)
                               .filter(IvrCargue.fecha >= datetime.combine(desde - timedelta(days=15), datetime.min.time()),
                                       IvrCargue.estado != "error").all())
        # Vigencia en EstaQ (inicio y fin programados): la de la caché de la Bitácora y, encima, la del
        # último listado de En vivo (más fresca si alguien le cambió las fechas hoy).
        import bitacora
        vigencia = dict(bitacora.vigencias_estaq())
        for g in list(_ivr_listado_cache.values()):
            for c in (g[1] if len(g) > 1 else None) or []:
                if c.get("id") and c.get("inicio"):
                    vigencia[str(c["id"])] = [c["inicio"], c.get("fin") or c["inicio"]]
        return jsonify({"success": True, "operaciones": ops, "creadores": creadores, "aviso_creadores": aviso, "omnic": omnic,
                        "vigencia": vigencia, "equipo": list(EQUIPO), "excluir": EXCLUIR.pattern})
    except Exception as exc:
        logger.exception("Analítica: no se pudo leer la operación de las campañas")
        return jsonify({"success": False, "message": str(exc)}), 500


@app.route("/api/ivr/analitica/cadena/<campana_id>", methods=["GET"])
def ivr_analitica_cadena(campana_id):
    """Lo que el puente en vivo mandó DESDE esta campaña (salen) y lo que le llegó (llegan), por
    campaña, con el resultado que lo hizo positivo. De puentes_ivr_enviados de este PC."""
    from database import PuenteIvr, PuenteIvrEnviado
    from sqlalchemy import func
    if not re.fullmatch(r"\d{1,20}", campana_id or ""):
        return jsonify({"success": False, "message": "ID de campaña inválido."}), 400
    nombres = {p.id: p.nombre for p in PuenteIvr.query.all()}
    E = PuenteIvrEnviado

    def leer(col_filtro, col_otra):
        filas = (db.session.query(E.puente_id, col_otra, E.estado, func.count(), func.min(E.dia), func.max(E.dia))
                 .filter(col_filtro == campana_id).group_by(E.puente_id, col_otra, E.estado).all())
        salida = {}
        for pid, otra, estado, n, d0, d1 in filas:
            x = salida.setdefault((pid, otra), {"puente": nombres.get(pid) or f"Puente #{pid}", "campana": otra or "",
                                                "enviados": 0, "por_resultado": {}, "desde": d0.isoformat(), "hasta": d1.isoformat()})
            x["enviados"] += n
            x["por_resultado"][estado or "—"] = x["por_resultado"].get(estado or "—", 0) + n
            x["desde"], x["hasta"] = min(x["desde"], d0.isoformat()), max(x["hasta"], d1.isoformat())
        return sorted(salida.values(), key=lambda x: -x["enviados"])

    return jsonify({"success": True, "salen": leer(E.campana_origen, E.campana_destino),
                    "llegan": leer(E.campana_destino, E.campana_origen)})


@app.route("/api/ivr/ritmo", methods=["GET"])
def ivr_ritmo_datos():
    """Agentes de un día (hoy por defecto) con los filtros del tablero: agentes con
    llamadas, llamadas a agentes por minuto / 15 / 30 / 60 min y por hora, hoy
    contra lo normal de cada hora. Lo usan el Tablero y En vivo (ver
    dashboard_marcador.calcular_agentes)."""
    from dashboard_marcador import obtener_ritmo
    ahora = datetime.now(COLOMBIA_TZ)
    try:
        dia = datetime.strptime(request.args.get("dia") or ahora.date().isoformat(), "%Y-%m-%d").date()
    except ValueError:
        return jsonify({"success": False, "message": "Fecha con formato inválido (AAAA-MM-DD)."}), 400
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    try:
        return jsonify({"success": True, **obtener_ritmo(
            bq_client, dia, ahora.hour * 60 + ahora.minute, dia == ahora.date(),
            request.args.get("tipo") or "", buscar=request.args.get("buscar") or "",
            campana=request.args.get("campana") or "", operacion=request.args.get("operacion") or "",
        )})
    except Exception as exc:
        logger.exception("Error leyendo el ritmo del marcador")
        return jsonify({"success": False, "message": str(exc)}), 500


@app.route("/api/ivr/resultados", methods=["GET"])
def ivr_resultados_datos():
    """Resultado de negocio de las campañas del marcador (contactos, nuevos localizados,
    acuerdos, clientes con recaudo y recaudo) junto al total de la empresa con las fuentes
    del Inicio, con los filtros del tablero. Lo usan el Tablero y En vivo (ver
    resultados_marcador.py)."""
    from resultados_marcador import MAX_DIAS, obtener_resultados
    hoy = datetime.now(COLOMBIA_TZ).date()
    try:
        desde = datetime.strptime(request.args.get("desde") or hoy.replace(day=1).isoformat(), "%Y-%m-%d").date()
        hasta = datetime.strptime(request.args.get("hasta") or hoy.isoformat(), "%Y-%m-%d").date()
    except ValueError:
        return jsonify({"success": False, "message": "Fechas con formato inválido (AAAA-MM-DD)."}), 400
    hasta = min(hasta, hoy)  # lo que no ha pasado no tiene resultados
    if desde > hasta:
        return jsonify({"success": False, "message": "Ese periodo todavía no tiene resultados."}), 400
    if (hasta - desde).days > MAX_DIAS:
        return jsonify({"success": False, "message": "El rango máximo es de 3 meses."}), 400
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    try:
        return jsonify({"success": True, **obtener_resultados(
            bq_client, desde, hasta, hoy, request.args.get("tipo") or "",
            buscar=request.args.get("buscar") or "", campana=request.args.get("campana") or "",
            operacion=request.args.get("operacion") or "",
        )})
    except Exception as exc:
        logger.exception("Error leyendo el resultado de negocio del marcador")
        return jsonify({"success": False, "message": str(exc)}), 500


def _tipificacion_parametros(con_tipificacion=False):
    """(datos, None) con alcance, desde, hasta, hoy (y resultado, estado, sin_tipificar) del
    request, o (None, respuesta de error). Ver tipificacion_marcador.py.

    Alcance: campana=<ID> (una), campanas=<ID,ID,…> (las que se ven en En vivo) o todas=1 (todas
    las del filtro del Tablero: tipo, buscar y operacion como /api/ivr/dashboard)."""
    from tipificacion_marcador import MAX_DIAS, Alcance
    campana = (request.args.get("campana") or "").strip()
    lista = [c for c in (request.args.get("campanas") or "").split(",") if c.strip()]
    if campana:
        lista = [campana]
    if not lista and request.args.get("todas") != "1":
        return None, (jsonify({"success": False, "message": "Falta el ID de la campaña (solo números)."}), 400)
    try:
        alcance = Alcance(lista, tipo=(request.args.get("tipo") or "").strip(),
                          buscar=request.args.get("buscar") or "", operacion=request.args.get("operacion") or "")
    except ValueError as exc:
        return None, (jsonify({"success": False, "message": str(exc)}), 400)
    hoy = datetime.now(COLOMBIA_TZ).date()
    try:
        desde = datetime.strptime(request.args.get("desde") or hoy.isoformat(), "%Y-%m-%d").date()
        hasta = datetime.strptime(request.args.get("hasta") or desde.isoformat(), "%Y-%m-%d").date()
    except ValueError:
        return None, (jsonify({"success": False, "message": "Fechas con formato inválido (AAAA-MM-DD)."}), 400)
    hasta = min(hasta, hoy)  # lo que no ha pasado no tiene llamadas
    if desde > hasta:
        return None, (jsonify({"success": False, "message": "Ese periodo todavía no tiene llamadas."}), 400)
    if (hasta - desde).days > MAX_DIAS:
        return None, (jsonify({"success": False, "message": "El rango máximo es de 3 meses."}), 400)
    datos = {"alcance": alcance, "desde": desde, "hasta": hasta, "hoy": hoy}
    if con_tipificacion:
        sin = request.args.get("sin") == "1"
        resultado = (request.args.get("resultado") or "").strip()[:200]
        estado = (request.args.get("estado") or "").strip()[:200]
        if not sin and not resultado:
            return None, (jsonify({"success": False, "message": "Falta la tipificación."}), 400)
        datos.update(resultado=resultado, estado=estado, sin_tipificar=sin)
    if not _ivr_init_bq():
        return None, (jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500)
    return datos, None


@app.route("/api/ivr/tipificacion", methods=["GET"])
def ivr_tipificacion_datos():
    """Tipificación de una campaña del marcador (o de varias, o de todas las del filtro): todos
    sus resultados y la gestión que siguió a cada llamada que pasó a asesor, con el tiempo
    hablado. La usan En vivo (botón «Tipificación» y «Tipificación de estas campañas») y el
    Tablero (ventana de la campaña y botón «Tipificación») (ver tipificacion_marcador.py)."""
    from tipificacion_marcador import obtener_tipificacion
    p, error = _tipificacion_parametros()
    if error:
        return error
    try:
        return jsonify({"success": True, **obtener_tipificacion(
            bq_client, p["alcance"], p["desde"], p["hasta"], p["hoy"], refrescar=request.args.get("refrescar") == "1")})
    except Exception as exc:
        logger.exception("Error leyendo la tipificación de %s", p["alcance"].describir())
        return jsonify({"success": False, "message": str(exc)}), 500


@app.route("/api/ivr/tipificacion/consulta", methods=["GET"])
def ivr_tipificacion_consulta():
    """La consulta de BigQuery con los clientes de una tipificación (Contacto__c, tel1, tel2),
    para copiarla o para «Cargar en un Predictivo» (Marcador › Enviar la pide con ?tipificacion=1).
    No corre nada en BigQuery: solo arma el texto."""
    import tipificacion_marcador as tm
    p, error = _tipificacion_parametros(con_tipificacion=True)
    if error:
        return error
    args = (p["alcance"], p["desde"], p["hasta"], p["resultado"], p["estado"], p["sin_tipificar"])
    return jsonify({"success": True, "sql": tm.sql_clientes(*args), "alcance": p["alcance"].describir(),
                    "tipificacion": tm.nombre_tipificacion(p["resultado"], p["estado"], p["sin_tipificar"]),
                    "nombre": tm.nombre_campana_sugerido(p["alcance"], p["resultado"], p["estado"], p["sin_tipificar"], p["hasta"])})


@app.route("/api/ivr/tipificacion/clientes.xlsx", methods=["GET"])
def ivr_tipificacion_excel():
    """Excel con los clientes de una tipificación, listo para Marcador › Enviar (sin tutela ni lista negra)."""
    import tipificacion_marcador as tm
    p, error = _tipificacion_parametros(con_tipificacion=True)
    if error:
        return error
    args = (p["alcance"], p["desde"], p["hasta"], p["resultado"], p["estado"], p["sin_tipificar"])
    try:
        datos = tm.leer_clientes(bq_client, *args)
        contenido = tm.excel_clientes(datos, *args)
    except Exception as exc:
        logger.exception("Error armando el Excel de la tipificación de %s", p["alcance"].describir())
        return jsonify({"success": False, "message": str(exc)}), 500
    log_activity(f"📥 Excel de tipificación ({p['alcance'].describir()[:80]}) descargado")
    nombre = tm.nombre_archivo(p["alcance"], p["resultado"], p["sin_tipificar"], p["hasta"])
    return send_file(io.BytesIO(contenido), as_attachment=True, download_name=nombre,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.route("/api/ivr/tipificacion/completo.xlsx", methods=["GET"])
def ivr_tipificacion_excel_completo():
    """Excel con TODAS las tipificaciones del alcance (bcrodriguez 23/11/2026): cada llamada que
    pasó a asesor con su tipificación, detalle, estado, asesor y hora, los resúmenes y todos los
    resultados del marcador; las de tercero con la observación del asesor (bcrodriguez 24/11/2026,
    teléfonos bloqueados tapados) y el número marcado de cada llamada (tapado si tiene tutela o lista negra)."""
    import tipificacion_marcador as tm
    p, error = _tipificacion_parametros()
    if error:
        return error
    try:
        datos = tm.leer_completo(bq_client, p["alcance"], p["desde"], p["hasta"])
        contenido = tm.excel_completo(datos, p["alcance"], p["desde"], p["hasta"])
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        logger.exception("Error armando el Excel completo de tipificación de %s", p["alcance"].describir())
        return jsonify({"success": False, "message": str(exc)}), 500
    log_activity(f"📥 Excel completo de tipificación ({p['alcance'].describir()[:80]}) descargado: "
                 f"{len(datos['llamadas'])} llamadas a asesor")
    return send_file(io.BytesIO(contenido), as_attachment=True,
                     download_name=tm.nombre_archivo_completo(p["alcance"], p["desde"], p["hasta"]),
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ==================== DASHBOARD EMAIL ====================
# Mensajeria.Email_Envios_Temporal (email_tabla_bigquery.py) + respuestas del Excel
# consolidado. Cálculos y reglas de negocio en dashboard_email.py.

def _email_dashboard_filtros():
    """(desde, hasta, filtros) del request, o (None, None, respuesta de error)."""
    hoy = datetime.now(COLOMBIA_TZ).date()
    try:
        desde = datetime.strptime(request.args.get("desde") or hoy.replace(day=1).isoformat(), "%Y-%m-%d").date()
        hasta = datetime.strptime(request.args.get("hasta") or hoy.isoformat(), "%Y-%m-%d").date()
    except ValueError:
        return None, None, (jsonify({"success": False, "message": "Fechas con formato inválido (AAAA-MM-DD)."}), 400)
    if desde > hasta:
        return None, None, (jsonify({"success": False, "message": "La fecha inicial es posterior a la final."}), 400)
    if (hasta - desde).days > 366:
        return None, None, (jsonify({"success": False, "message": "El rango máximo es de un año."}), 400)
    if not _ivr_init_bq():
        return None, None, (jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500)
    return desde, hasta, {"campana": request.args.get("campana") or "", "buscar": request.args.get("buscar") or "",
                          "operacion": request.args.get("operacion") or ""}


@app.route("/email/dashboard", methods=["GET"])
def email_dashboard_pagina():
    return render_template("email_dashboard.html")


@app.route("/api/email/dashboard", methods=["GET"])
def email_dashboard_datos():
    from dashboard_email import obtener_dashboard
    desde, hasta, filtros = _email_dashboard_filtros()
    if desde is None:
        return filtros
    try:
        return jsonify({"success": True, **obtener_dashboard(bq_client, desde, hasta, **filtros)})
    except Exception as exc:
        logger.exception("Error en el dashboard de email")
        return jsonify({"success": False, "message": str(exc)}), 500


@app.route("/email/positivos", methods=["GET"])
def email_positivos_pagina():
    hoy = datetime.now(COLOMBIA_TZ).date()
    return render_template("email_positivos.html", desde=hoy.replace(day=1).isoformat(), hasta=hoy.isoformat())


@app.route("/api/email/positivos", methods=["GET"])
def email_positivos_datos():
    """Respuestas positivas de email y su seguimiento (mismas reglas que el tablero)."""
    from dashboard_email import positivos
    desde, hasta, filtros = _email_dashboard_filtros()
    if desde is None:
        return filtros
    try:
        return jsonify({"success": True, **positivos(bq_client, desde, hasta, **filtros)})
    except Exception as exc:
        logger.exception("Error leyendo los positivos de email")
        return jsonify({"success": False, "message": str(exc)}), 500


@app.route("/email/programaciones", methods=["GET"])
def email_programaciones_pagina():
    return render_template("email_programaciones.html")


@app.route("/api/email/dashboard/positivos.xlsx", methods=["GET"])
def email_dashboard_positivos_excel():
    """Respuestas positivas (leads) y todas las respuestas del filtro, con su seguimiento."""
    from dashboard_email import excel_positivos
    desde, hasta, filtros = _email_dashboard_filtros()
    if desde is None:
        return filtros
    try:
        contenido, nombre = excel_positivos(bq_client, desde, hasta, **filtros)
    except Exception as exc:
        logger.exception("Error generando el Excel de positivos de email")
        return jsonify({"success": False, "message": str(exc)}), 500
    log_activity(f"📥 Excel de positivos de email {desde} a {hasta} descargado")
    return send_file(io.BytesIO(contenido), as_attachment=True, download_name=nombre,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.route("/api/ivr/dashboard/positivos.xlsx", methods=["GET"])
def ivr_dashboard_positivos_excel():
    """Excel de positivos IVR y transferidos con los mismos filtros del dashboard."""
    from dashboard_marcador import excel_positivos
    try:
        desde = datetime.strptime(request.args.get("desde") or "", "%Y-%m-%d").date()
        hasta = datetime.strptime(request.args.get("hasta") or "", "%Y-%m-%d").date()
    except ValueError:
        return jsonify({"success": False, "message": "Fechas con formato inválido (AAAA-MM-DD)."}), 400
    if desde > hasta or (hasta - desde).days > 92:
        return jsonify({"success": False, "message": "Rango de fechas inválido (máximo 3 meses)."}), 400
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    try:
        contenido, nombre = excel_positivos(
            bq_client, desde, hasta, request.args.get("tipo") or "", buscar=request.args.get("buscar") or "",
            campana=request.args.get("campana") or "", operacion=request.args.get("operacion") or "")
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        logger.exception("Error generando el Excel de positivos del marcador")
        return jsonify({"success": False, "message": str(exc)}), 500
    log_activity(f"📥 Excel de positivos del marcador {desde} a {hasta} descargado")
    return send_file(io.BytesIO(contenido), as_attachment=True, download_name=nombre,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ==================== PUENTE EN VIVO (IVR → CAMPAÑA, API ESTAQ) ====================
# Marcador › Puente en vivo (puente_ivr.py / puente_ivr_web.py): cada N minutos lee los positivos
# de las campañas IVR directo de EstaQ y los agrega a una campaña destino con Solati_MarcadorAdd.
# Fuente «consulta generadora» (jtortiz 30/11/2026): la vuelta corre una consulta con los filtros
# de Enviar (tutelas, lista negra, inválidos, duplicados; sin «ya cargados hoy»: el puente quita
# solo a los que ya están en la campaña destino).
def _puente_leer_consulta(sql):
    rows = fetch_data_from_bigquery(sql)
    return validar_registros_ivr(rows, excluir_ya_cargados=False) if rows else None


def _puente_estimar_consulta(sql):
    """GB que lee la consulta (dry run). Lanza si no es una consulta de solo lectura."""
    from google.cloud import bigquery as _bq
    from consulta_segura import verificar_consulta_lectura
    from auto_campaign_executor import bq_client as _cliente
    texto = verificar_consulta_lectura(_cliente, sql)
    job = _cliente.query(texto, job_config=_bq.QueryJobConfig(dry_run=True, use_query_cache=False))
    return (job.total_bytes_processed or 0) / 1e9


import puente_ivr_web
puente_ivr_web.instalar(app, otro_pc=_otro_pc_la_corre, leer_consulta=_puente_leer_consulta,
                        estimar_consulta=_puente_estimar_consulta,
                        # Puentes de los otros PCs (puentes_bq.py) y órdenes entre PCs (03/12/2026).
                        copia=lambda: _copia_nombre(), bq=lambda: bq_client or get_bigquery_client())


# ==================== PROGRAMACIONES IVR (ESTAQ) ====================
# Mismo patrón que las programaciones de SMS y los correos programados:
# un job por programación (ivr_programado_<id>, DateTrigger). Al ejecutarse se
# vuelve a correr la consulta (datos del momento), se crea la campaña con el
# nombre armado ese día y se suben los registros. Si falla EstaQ se reintenta
# a los 10 minutos (máximo 2 intentos, como las programaciones de Wolkvox).
# Las recurrentes (todos los días, ivr_programaciones.py) al terminar el día,
# bien o mal, quedan agendadas para el siguiente día con horario.

IVR_CARPETA_AUDIOS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "uploads", "ivr")
IVR_MAX_INTENTOS = 2
IVR_ESPERA_REINTENTO = timedelta(minutes=10)
# El job arranca este tiempo antes de la hora programada y crea la campaña con la hora
# programada como HoraInicio: consulta + validación + crear en EstaQ toman 1-2 minutos
# (10/11/2026: programada 15:50, lista 15:51:49 con HoraInicio 15:50 ya pasada → no marcaba).
# 10 minutos (jtortiz 18/11/2026): corren de a una (EstaQ exclusivo) y cada una toma ~1 min;
# con 5 las de las 07:00 terminaban hasta las 07:06. Así quedan cargadas antes de su hora.
IVR_ANTICIPO = timedelta(minutes=10)


class _IvrSinReintento(Exception):
    """Error de la programación que no se arregla reintentando (horario, datos, configuración)."""


def _ivr_job_id(prog_id):
    return f"ivr_programado_{prog_id}"


def agendar_programacion_ivr(prog, run_date=None, reenvio=None):
    """
    Registra (o reemplaza) el job de una programación IVR pendiente. reenvio: turnos que
    no salieron hoy (Reenviar), para que su cargue quede con esos turnos.
    """
    job_id = _ivr_job_id(prog.id)
    try:
        scheduler.remove_job(job_id)
    except Exception:
        pass
    if prog.estado != "pendiente":
        return
    fecha = run_date or prog.fecha_programada
    if fecha.tzinfo is None:
        fecha = COLOMBIA_TZ.localize(fecha)
    if run_date is None:
        fecha -= IVR_ANTICIPO   # a su hora (no reintento ni Iniciar ahora): se prepara antes
    ahora = datetime.now(COLOMBIA_TZ)
    if fecha <= ahora:
        fecha = ahora + timedelta(seconds=5)
    scheduler.add_job(
        ejecutar_programacion_ivr,
        trigger=DateTrigger(run_date=fecha),
        args=[prog.id],
        kwargs={"reenvio": list(reenvio)} if reenvio else None,
        id=job_id,
        replace_existing=True,
        misfire_grace_time=3600,
    )
    logger_programacion.info(f"🗓️ Programación IVR #{prog.id} agendada para {fecha:%Y-%m-%d %H:%M}")


def _ivr_pasar_al_siguiente_dia(prog, resultado):
    """
    Recurrente: cierra el día (resultado = completado / fallido) y la deja
    pendiente para el siguiente día con horario, o completada si no queda
    ninguno. Devuelve la próxima fecha o None.
    """
    from ivr_programaciones import proxima_ejecucion
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    if not _ivr_cargo_hoy(prog, ahora):  # Reintentar el mismo día no suma otro día
        prog.ejecuciones = (prog.ejecuciones or 0) + 1
    prog.ultima_ejecucion = ahora
    prog.ultimo_resultado = resultado
    prog.intentos = 0
    prog.campana_id = None  # cada día crea su campaña
    manana = datetime.combine(ahora.date() + timedelta(days=1), datetime.min.time())
    siguiente = proxima_ejecucion(prog.hora_inicio, prog.fecha_inicio, prog.fecha_fin, manana)
    if siguiente is None:
        prog.estado = "completado"
    else:
        prog.estado = "pendiente"
        prog.fecha_programada = siguiente
    db.session.commit()
    if siguiente:
        agendar_programacion_ivr(prog)
    return siguiente


def _ivr_siguiente_vuelta(prog, resultado):
    """
    Recurrente cada N minutos: después de una vuelta (completado / fallido) la
    agenda para la siguiente. Si la siguiente es otro día, cierra el día como
    _ivr_pasar_al_siguiente_dia (esa vuelta crea la campaña del nuevo día); si
    no queda ninguna, queda completada. Devuelve la próxima fecha o None.
    """
    from programaciones_intervalo import siguiente_vuelta
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    prog.ultimo_resultado = resultado
    prog.intentos = 0
    # La vuelta corre adelantada (IVR_ANTICIPO): la siguiente va después de la hora de esta, no de ahora.
    desde = max(ahora, prog.fecha_programada) if prog.fecha_programada else ahora
    siguiente = siguiente_vuelta(prog, desde, prog.fecha_fin)
    if siguiente is None or siguiente.date() != ahora.date():
        prog.ejecuciones = (prog.ejecuciones or 0) + 1
        prog.ultima_ejecucion = ahora
        prog.campana_id = None  # cada día crea su campaña
    if siguiente is None:
        prog.estado = "completado"
    else:
        prog.estado = "pendiente"
        prog.fecha_programada = siguiente
    db.session.commit()
    if siguiente:
        agendar_programacion_ivr(prog)
    return siguiente


def _ivr_audios_de_programacion(campos):
    """Lee del disco los audios guardados al programar: {"AudioInicial": (nombre, bytes)}."""
    audios = {}
    for campo, ruta in (campos.get("_audios") or {}).items():
        if not os.path.isfile(ruta):
            raise _IvrSinReintento(f"No se encontró el audio guardado {ruta}.")
        with open(ruta, "rb") as fh:
            audios[campo] = (os.path.basename(ruta), fh.read())
    return audios


@_job_programacion("marcador")
@_con_estaq_exclusivo
def ejecutar_programacion_ivr(prog_id, reenvio=None):
    """
    Ejecuta una programación IVR (lo llama el job ivr_programado_<id>).
    reenvio: turnos 'HH:MM' de hoy que no salieron (Reenviar en Programaciones › General).
    """
    from database import ProgramacionIvr
    from modo_prueba import es_copia_prueba
    from horario_contacto import motivo_fuera_de_horario
    from services.estaq_service import (EstaqClient, EstaqError, construir_filas_estaq,
                                        preparar_campos_tipo, armar_nombre_campana)
    from programaciones_intervalo import tiene_intervalo, es_primera_vuelta_del_dia, empezar_vuelta, terminar_vuelta
    from ivr_validacion import COLUMNA_CONTACTO

    with app.app_context():
        prog = db.session.get(ProgramacionIvr, prog_id)
        if not prog or prog.estado != "pendiente":
            return
        etiqueta = f"Programación IVR #{prog.id} '{prog.nombre}'"

        if es_copia_prueba():
            prog.estado = "bloqueado_copia"
            prog.ultimo_error = "Copia de prueba (WOLKVOX_COPIA_PRUEBA=1): no se carga a EstaQ."
            db.session.commit()
            log_activity(f"🧪 {etiqueta}: saltada en la copia de prueba (no se carga a EstaQ).", "WARNING")
            return

        filas, destinos = [], []
        ahora = datetime.now(COLOMBIA_TZ)
        # Hora con la que arranca la campaña: la programada si el job corre adelantado
        # (IVR_ANTICIPO); en un reintento o con Iniciar ahora, la del momento.
        inicio = ahora
        if prog.fecha_programada:
            programada = COLOMBIA_TZ.localize(prog.fecha_programada.replace(second=0, microsecond=0))
            if ahora < programada <= ahora + IVR_ANTICIPO + timedelta(minutes=1):
                inicio = programada
        hoy = inicio.strftime("%Y-%m-%d")
        por_vueltas = prog.tipo_programacion == "recurrente" and tiene_intervalo(prog)
        # Horario de contacto: si a esa hora aún no abre (p. ej. lo acortaron en Programaciones ›
        # Horarios después de agendarla), corre a la hora en que abre. Si ese día ya no hay
        # horario, sigue abajo y queda como no corrida (motivo_fuera_de_horario).
        if not por_vueltas:
            from horario_contacto import hora_de_carga_efectiva
            efectiva = hora_de_carga_efectiva(inicio.date(), inicio.strftime("%H:%M"))
            if efectiva and efectiva > inicio.strftime("%H:%M"):
                prog.fecha_programada = datetime.combine(inicio.date(), datetime.strptime(efectiva, "%H:%M").time())
                db.session.commit()
                agendar_programacion_ivr(prog)
                log_activity(f"🕐 {etiqueta}: el horario de contacto abre a las {efectiva}; carga a esa hora.")
                return
        # Cada N minutos: un intento por vuelta. La primera del día crea la campaña;
        # las siguientes suben a esa misma campaña solo los clientes nuevos.
        vuelta = None
        if por_vueltas:
            vuelta = (prog.fecha_programada or ahora).strftime("%H:%M")
            if es_primera_vuelta_del_dia(prog, ahora):
                prog.campana_id = None
            empezar_vuelta(prog, vuelta, ahora)
            etiqueta += f" (vuelta {vuelta}" + (", reenvío" if reenvio else "") + ")"
        # Su turno de hoy en el registro de envíos (Programaciones › General): la vuelta, los
        # turnos de un reenvío o la hora de una diaria (no la de Iniciar ahora, que no es turno).
        programada_hoy = prog.fecha_programada and prog.fecha_programada.date() == inicio.date()
        registro_logs.fijar_turno(", ".join(reenvio) if reenvio else vuelta
                                  or (prog.fecha_programada.strftime("%H:%M") if programada_hoy else None))
        # Correo resumen por líder (resumen_lideres): solo la carga diaria a su turno (no vueltas
        # ni Reenviar) de un skill con líder y si el correo de ese turno aún no salió.
        turno_resumen, lider_resumen = None, None
        if programada_hoy and not vuelta and not reenvio:
            try:
                import resumen_lideres as _rl
                turno_resumen = prog.fecha_programada.strftime("%H:%M")
                lider_resumen = _resumen_lider_de(prog)
                if lider_resumen and _rl.ya_enviado(inicio.date(), turno_resumen, lider_resumen):
                    lider_resumen = None
            except Exception:
                logger.exception(f"{etiqueta}: no se pudo revisar el correo resumen del líder; va el correo de antes.")
                lider_resumen = None
        prog.estado = "ejecutando"
        prog.intentos = (prog.intentos or 0) + 1
        db.session.commit()
        log_activity(f"📞 {etiqueta}: " + ("en curso" if vuelta else f"intento {prog.intentos} de {IVR_MAX_INTENTOS}"))

        claves, nuevos, repetidos, senuelos_prog = set(), 0, 0, 0
        total_antes = total_despues = aviso_suma = aviso_campana = None
        try:
            # 1. Horario de contacto
            motivo = motivo_fuera_de_horario(inicio)
            if motivo:
                raise _IvrSinReintento(motivo)
            # 1b. Un solo PC: si esta misma programación está en otro PC que hoy la corre, aquí no.
            otro = _otro_pc_la_corre("marcador", prog.id, prog.nombre, prog.consulta_sql)
            if otro:
                raise _IvrSinReintento(_motivo_otro_pc(otro))

            # 2. Consulta con datos del momento + validación del IVR
            if not _ivr_init_bq():
                raise RuntimeError("No se pudo inicializar BigQuery.")
            try:
                v = validar_consulta_ivr(prog.consulta_sql, excluir_ya_cargados=prog.excluir_duplicados,
                                         alcance=prog.alcance_duplicados or "general",
                                         skill=(json.loads(prog.campos or "{}").get("ColaDestino")
                                                or _ivr_skill_campana(getattr(prog, "campana_fija", None))),
                                         excluir_acuerdos_mes=bool(getattr(prog, "excluir_acuerdos_mes", False)))
            except ValueError as exc:  # sin registros, sin columna de teléfono...
                if vuelta and str(exc).startswith("La consulta no retornó registros"):
                    raise SinClientesNuevos(f"Vuelta {vuelta}: la consulta no trae registros.")
                raise _IvrSinReintento(str(exc))
            registros = v["registros"]
            if vuelta:
                registros, claves_nuevas, repetidos = _vuelta_filtrar(
                    "ivr", prog, registros, lambda f: f.get(COLUMNA_CONTACTO) or f.get(v["telefono_col"]), ahora.date())
                nuevos = len(registros)
                if not registros:
                    raise SinClientesNuevos(f"Vuelta {vuelta}: sin clientes nuevos ({repetidos} ya se cargaron hoy).")
                claves = _vuelta_guardar_enviados("ivr", prog, ahora.date(), claves_nuevas)
            if not registros:
                raise _IvrSinReintento("No quedan registros para cargar tras la validación.")
            # 2b. A una campaña existente (campana_fija): debe seguir viva en EstaQ (esta programación
            # nunca crea otra) y solo van los clientes que todavía no están en ella.
            fija = re.sub(r"\D", "", getattr(prog, "campana_fija", None) or "")
            cliente, fila_estaq = None, None
            if fija:
                from ivr_programaciones import campana_para_vuelta
                cliente = EstaqClient()
                cliente.login()
                fila_estaq = _ivr_campana_en_estaq(cliente, fija, None)   # hoy y las vigentes
                if fila_estaq is not False:
                    accion, aviso_campana = campana_para_vuelta(fila_estaq)
                    if accion == "crear":
                        raise _IvrSinReintento(
                            f"No se cargó: {aviso_campana} (#{fija}). Esta programación carga a esa campaña y no "
                            f"crea otra: alárgale las fechas (Campañas EstaQ › lápiz) o cambia el ID.")
                registros, ya_en_campana = _ivr_quitar_ya_en_campana(cliente, fija, registros, v["telefono_col"])
                if ya_en_campana:
                    aviso_campana = " · ".join(x for x in (aviso_campana, f"{ya_en_campana} ya estaban en la campaña") if x)
                if not registros:
                    texto = f"los clientes de la consulta ya están en la campaña #{fija} ({ya_en_campana})"
                    if vuelta:
                        raise SinClientesNuevos(f"Vuelta {vuelta}: {texto}.")
                    raise _IvrSinReintento(f"No quedan registros para cargar: {texto}.")
            try:
                filas, destinos = construir_filas_estaq(registros, json.loads(prog.mapeo or "{}"))
                campos = json.loads(prog.campos or "{}")
                audios = {} if fija else _ivr_audios_de_programacion(campos)
                campos = {k: val for k, val in campos.items() if not k.startswith("_")}
                campos.update(DiaInicio=hoy, DiaFinal=hoy, HoraInicio=inicio.strftime("%H:%M"))
                if not fija:
                    campos = preparar_campos_tipo(prog.tipo_marcado, campos, audios)
            except EstaqError as exc:
                raise _IvrSinReintento(str(exc))

            # 3. Campaña (si un intento anterior o una vuelta anterior ya la creó, se reutiliza) y cargue.
            if cliente is None:
                cliente = EstaqClient()
                cliente.login()
            nombre = prog.nombre
            if fija:
                prog.campana_id = fija
                if fila_estaq:
                    nombre = fila_estaq.get("nombre") or nombre
            elif vuelta and prog.campana_id:
                # Vueltas siguientes: la campaña del día debe seguir viva en EstaQ. Si la borraron o
                # terminó, lo que se le suba no se marca: se crea otra para el resto del día.
                from ivr_programaciones import campana_para_vuelta
                fila_estaq = _ivr_campana_en_estaq(cliente, prog.campana_id, hoy)
                if fila_estaq is not False:
                    accion, aviso_campana = campana_para_vuelta(fila_estaq)
                    if accion == "crear":
                        aviso_campana = f"{aviso_campana} (#{prog.campana_id}): se creó otra para el resto del día"
                        log_activity(f"🔁 {etiqueta}: {aviso_campana}.", "WARNING")
                        prog.campana_id = None
                        db.session.commit()
                    elif fila_estaq:
                        nombre = fila_estaq.get("nombre") or nombre
            # Señuelos cuando se monta la campaña: nueva, o una que un intento anterior creó y no
            # alcanzó a cargar. Sumar clientes a una campaña ya cargada no los repite.
            existente = bool(prog.campana_id)
            if not existente or _ivr_campana_sin_cargues(prog.campana_id):
                filas, senuelos_prog = _ivr_con_senuelos(filas, destinos)
            if existente:
                # Los códigos de cliente siguen después de los que la campaña ya tiene: EstaQ no
                # suma un registro cuyo código ya está (la 2.ª vuelta perdía a sus nuevos).
                filas, total_antes = _ivr_codigos_siguientes(cliente, prog.campana_id, filas)
            else:
                existentes = cliente.nombres_campanas(hoy)
                try:
                    nombre = armar_nombre_campana(prog.nombre, hoy, existentes)
                except EstaqError as exc:
                    raise _IvrSinReintento(str(exc))
                campos["Nombre"] = nombre
                # HoraInicio que todavía no haya pasado cuando la campaña quede creada.
                from ivr_programaciones import hora_inicio_campana
                from horario_contacto import ventana_del_dia
                try:
                    ventana = ventana_del_dia(inicio.date())
                except Exception:   # sin festivos: el horario ya se revisó en el paso 1
                    ventana = None
                campos["HoraInicio"] = hora_inicio_campana(inicio, datetime.now(COLOMBIA_TZ),
                                                           ventana[1] if ventana else None)
                prog.campana_id = cliente.crear_campana(campos, audios)
                db.session.commit()
            cargue = cliente.subir_registros(prog.campana_id, filas, destinos)
            total_despues, aviso_suma = _ivr_aviso_suma(cliente, prog.campana_id, total_antes, len(filas))
            if aviso_suma:
                cargue["mensaje"] = " · ".join(x for x in (cargue.get("mensaje"), aviso_suma) if x)
            if aviso_campana:
                cargue["mensaje"] = " · ".join(x for x in (cargue.get("mensaje"), aviso_campana) if x)
        except SinClientesNuevos as exc:
            # Vuelta sin clientes nuevos: no se tocó EstaQ, sigue la próxima vuelta.
            prog = db.session.get(ProgramacionIvr, prog_id)
            _registrar_sin_clientes("IVR", prog, prog.nombre, str(exc).split(": ", 1)[-1],
                                    clientes={"nuevos": nuevos, "ya cargados hoy": repetidos}, vuelta=vuelta)
            terminar_vuelta(prog, vuelta, 0, nuevos, repetidos)
            prog.ultimo_error = None
            siguiente = _ivr_siguiente_vuelta(prog, "completado")
            logger_programacion.info(f"{etiqueta}: {exc} Siguiente: {siguiente or 'ninguna'}")
            return
        except Exception as exc:
            db.session.rollback()
            prog = db.session.get(ProgramacionIvr, prog_id)
            mensaje = str(exc)
            if vuelta:
                _vuelta_quitar_enviados("ivr", prog.id, ahora.date(), claves)
            # A una campaña existente el ID viene de antes: si no se llegó a armar filas, no hubo cargue.
            if filas or (prog.campana_id and not getattr(prog, "campana_fija", None)):
                _ivr_guardar_cargue(prog.campana_id, prog.nombre, prog.tipo_marcado, prog.consulta_sql,
                                    filas, destinos, "error", mensaje,
                                    usuario=prog.usuario, programacion_id=prog.id)
            elif isinstance(exc, _IvrSinReintento) and mensaje.startswith(
                    ("La consulta no retornó registros", "No quedan registros para cargar")):
                _registrar_sin_clientes("IVR", prog, prog.nombre, mensaje)
            elif isinstance(exc, _IvrSinReintento):
                # No llegó a EstaQ (horario, consulta inválida...): queda en el historial de
                # Programaciones › General como no corrida, con su motivo.
                registro_logs.registrar_envio("IVR", "NO CORRIÓ", usuario=prog.usuario, campana=prog.nombre,
                                              consulta=prog.consulta_sql or "", programacion=prog.id,
                                              error=" ".join(mensaje.split())[:1000])
            prog.ultimo_error = f"Vuelta {vuelta}: {mensaje}" if vuelta else mensaje
            if vuelta:
                # Sin reintento de 10 minutos: la siguiente vuelta vuelve a correr la consulta.
                terminar_vuelta(prog, vuelta, error=mensaje)
                siguiente = _ivr_siguiente_vuelta(prog, "fallido")
                log_activity(f"❌ {etiqueta}: falló ({mensaje}). "
                             + (f"Sigue el {siguiente:%Y-%m-%d %H:%M}." if siguiente else "No quedan más vueltas."),
                             "ERROR")
                logger_programacion.warning(f"IVR programado #{prog_id} vuelta {vuelta}: {mensaje}")
                return
            reintentar = not isinstance(exc, _IvrSinReintento) and prog.intentos < IVR_MAX_INTENTOS
            if reintentar:
                prog.estado = "pendiente"
                db.session.commit()
                agendar_programacion_ivr(prog, run_date=datetime.now(COLOMBIA_TZ) + IVR_ESPERA_REINTENTO)
                log_activity(f"⚠️ {etiqueta}: falló ({mensaje}). Reintento en 10 minutos.", "WARNING")
            elif prog.tipo_programacion == "recurrente":
                siguiente = _ivr_pasar_al_siguiente_dia(prog, "fallido")
                log_activity(f"❌ {etiqueta}: falló hoy ({mensaje}). "
                             + (f"Sigue el {siguiente:%Y-%m-%d %H:%M}." if siguiente else "No quedan más días."),
                             "ERROR")
            else:
                prog.estado = "fallido"
                db.session.commit()
                log_activity(f"❌ {etiqueta}: fallida. {mensaje}", "ERROR")
            if isinstance(exc, _IvrSinReintento):
                logger_programacion.warning(f"IVR programado #{prog_id}: {mensaje}")
            else:
                logger_programacion.exception(f"IVR programado #{prog_id} falló")
            # Sin más intentos hoy: va en la alerta a Analítica, no al líder (si la corre
            # otro PC, ese PC la pone en el suyo).
            if lider_resumen and not reintentar and not mensaje.startswith("Esta misma programación"):
                try:
                    import resumen_lideres as _rl
                    _rl.registrar_falla(inicio.date(), turno_resumen, lider_resumen, prog.id, prog.nombre, mensaje)
                except Exception:
                    logger.exception(f"{etiqueta}: no se pudo anotar la falla en el correo resumen del líder.")
            return

        enviados = cargue.get("enviados", 0) - senuelos_prog  # los señuelos no cuentan como clientes
        if lider_resumen:
            try:
                import aviso_campanas as _av
                import resumen_lideres as _rl
                encabezados, clientes_excel = _av.solo_con_datos(*_av.columnas_cargadas(destinos, filas))
                _rl.registrar_carga(inicio.date(), turno_resumen, lider_resumen, prog.id, nombre, prog.campana_id,
                                    _resumen_descripcion(prog), enviados,
                                    _av.excel_clientes(encabezados, clientes_excel, nombre))
                log_task(f"📧 {etiqueta}: va en el correo de las {turno_resumen} a {', '.join(lider_resumen['correos'])}.")
                # Ya avisada: que la revisión de EstaQ (cada minuto) no la tome como "Directo en
                # EstaQ" y le mande además el correo de antes (pasó el 19/11/2026).
                _av.marcar(inicio.date(), {str(prog.campana_id): f"{inicio:%H:%M} resumen {turno_resumen}"})
            except Exception:
                logger.exception(f"{etiqueta}: no se pudo anotar en el correo resumen del líder; va el correo de antes.")
                lider_resumen = None
        historial = _ivr_guardar_cargue(prog.campana_id, nombre, prog.tipo_marcado, prog.consulta_sql,
                                        filas, destinos, "cargado", cargue["mensaje"],
                                        usuario=prog.usuario, programacion_id=prog.id, avisar=not lider_resumen)
        prog = db.session.get(ProgramacionIvr, prog_id)
        campana_id = prog.campana_id
        prog.ultimo_error = None
        prog.cargue_id = historial.id if historial else None
        siguiente = None
        if vuelta:
            terminar_vuelta(prog, vuelta, enviados, nuevos, repetidos)
            siguiente = _ivr_siguiente_vuelta(prog, "completado")
        elif prog.tipo_programacion == "recurrente":
            siguiente = _ivr_pasar_al_siguiente_dia(prog, "completado")
        else:
            prog.estado = "completado"
            db.session.commit()
        log_activity(f"✅ {etiqueta}: campaña #{campana_id} '{nombre}' con {enviados} registros"
                     + (f" (+{senuelos_prog} señuelos)." if senuelos_prog else ".")
                     + (f" Total en la campaña: {total_despues}." if total_despues is not None else "")
                     + (f" Siguiente: {siguiente:%Y-%m-%d %H:%M}." if siguiente else ""))
        if aviso_suma:
            log_activity(f"⚠️ {etiqueta}: {aviso_suma} Revisa la campaña #{campana_id} en EstaQ.", "WARNING")


def cargar_programaciones_ivr_al_iniciar():
    """
    Al arrancar la app: las que quedaron 'ejecutando' por un reinicio pasan a
    fallido, y las pendientes se vuelven a agendar.
    """
    from database import ProgramacionIvr
    with app.app_context():
        try:
            from ivr_programaciones import proxima_ejecucion
            from programaciones_intervalo import tiene_intervalo, vuelta_pendiente, siguiente_vuelta, leer_hora
            for prog in ProgramacionIvr.query.filter_by(estado="ejecutando").all():
                prog.ultimo_error = "La app se reinició durante la ejecución"
                if prog.tipo_programacion == "recurrente" and tiene_intervalo(prog):
                    _ivr_siguiente_vuelta(prog, "fallido")
                elif prog.tipo_programacion == "recurrente":
                    _ivr_pasar_al_siguiente_dia(prog, "fallido")
                else:
                    prog.estado = "fallido"
            db.session.commit()
            # Recurrentes que quedaron en un día anterior (la app estuvo apagada): al próximo día con horario.
            ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
            for prog in ProgramacionIvr.query.filter_by(estado="pendiente", tipo_programacion="recurrente").all():
                if tiene_intervalo(prog):
                    # Por vueltas no se recuperan las perdidas: la vuelta en curso (si hay) o la siguiente.
                    if prog.fecha_programada and prog.fecha_programada < ahora:
                        en_curso = vuelta_pendiente(prog, ahora)
                        prog.fecha_programada = (datetime.combine(ahora.date(), leer_hora(en_curso)) if en_curso
                                                 else siguiente_vuelta(prog, ahora, prog.fecha_fin))
                        if prog.fecha_programada is None:
                            prog.estado = "completado"
                    continue
                if prog.fecha_programada and prog.fecha_programada.date() < ahora.date():
                    siguiente = proxima_ejecucion(prog.hora_inicio, prog.fecha_inicio, prog.fecha_fin, ahora)
                    if siguiente is None:
                        prog.estado = "completado"
                    else:
                        prog.fecha_programada = siguiente
            db.session.commit()
            pendientes = ProgramacionIvr.query.filter_by(estado="pendiente").all()
            logger_programacion.info(f"🔁 Re-agendando {len(pendientes)} programaciones IVR pendientes")
            for prog in pendientes:
                agendar_programacion_ivr(prog)
        except Exception as exc:
            db.session.rollback()
            logger_programacion.exception(f"Error cargando programaciones IVR: {exc}")


@app.route("/api/ivr/programar", methods=["POST"])
def ivr_programar():
    """
    Programa un cargue IVR en una campaña nueva. Mismo formulario que /api/ivr/cargar
    más repetir: 'una' (fecha_programada AAAA-MM-DDTHH:MM, hora Colombia) o
    'diaria' (hora_inicio HH:MM, fecha_inicio y fecha_fin AAAA-MM-DD, fin opcional).
    Sin hora de terminar: la campaña termina a las 19:00. Los audios se guardan
    en uploads/ivr/<id>/.
    """
    from database import ProgramacionIvr
    from ivr_programaciones import aviso_sabados
    from services.estaq_service import EstaqError, CAMPOS_AUDIO, TIPOS_MARCADO, preparar_campos_tipo

    form = request.form
    query = (form.get("query") or "").strip().rstrip(";")
    # A una campaña que ya existe (campana_existente): cada corrida sube a ese ID y nunca crea otra.
    fija = re.sub(r"\D", "", form.get("campana_existente") or "")
    if fija and form.get("reemplazar", "false").lower() == "true":
        return jsonify({"success": False, "message": "Programar no reemplaza la base: apaga «Reemplazar la base» "
                        "(cada corrida agrega solo los clientes que todavía no están en la campaña)."}), 400
    tipo_marcado = form.get("tipo_marcado") or "audio"
    if fija:
        tipo_historial, nombre_historial = _ivr_datos_campana(fija)
        tipo_marcado = tipo_historial or form.get("tipo_marcado") or "predictivo"
    if not query or not _ivr_consulta_lectura(query):
        return jsonify({"success": False, "message": "Consulta SQL SELECT/WITH requerida."}), 400
    if tipo_marcado not in TIPOS_MARCADO:
        return jsonify({"success": False, "message": f"Tipo de marcado no válido: {tipo_marcado}"}), 400
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    try:
        campos = json.loads(form.get("campos") or "{}")
        mapeo = json.loads(form.get("mapeo") or "{}")
    except ValueError:
        return jsonify({"success": False, "message": "Campos o mapeo con formato inválido."}), 400
    if fija:
        # Los datos de la campaña son los que ya tiene en EstaQ: aquí solo el nombre, para listas y logs.
        campos = {"Nombre": nombre_historial or f"CAMPAÑA EXISTENTE #{fija}"}
    if not mapeo.get("Telefono 1"):
        return jsonify({"success": False, "message": "Asigna la columna de Telefono 1."}), 400
    excluir = form.get("excluir_duplicados", "true").lower() == "true"
    excluir_acuerdos = _ivr_excluir_acuerdos(form)
    try:
        alcance = _ivr_alcance_formulario(form, excluir)
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    cuando, motivo = _ivr_cuando_programacion(form, ahora)
    if motivo:
        return jsonify({"success": False, "message": motivo}), 400
    recurrente = cuando["tipo_programacion"] == "recurrente"
    fecha = cuando["fecha_programada"]
    motivo = ((None if fija else _ivr_motivo_nombre(campos.get("Nombre"), fecha))
              or _ivr_motivo_consulta_programada(query, mapeo))
    if motivo:
        return jsonify({"success": False, "message": motivo}), 400

    audios = {}
    if not fija:
        for campo in CAMPOS_AUDIO:
            archivo = request.files.get(campo)
            if archivo and archivo.filename:
                audios[campo] = (archivo.filename, archivo.read())
        # Audio con voz: al programar solo texto fijo (se genera ahora y se guarda como los subidos).
        try:
            voces = _ivr_voces_formulario(form)
            if voces and _ivr_voces_con_variables(voces):
                return jsonify({"success": False, "message": "Programar todavía no admite variables en el audio: "
                                "usa un texto fijo o carga ahora."}), 400
            audios.update(_ivr_audios_con_voz(voces))
        except ValueError as exc:  # voz_ivr.ErrorVoz
            return jsonify({"success": False, "message": str(exc)}), 400
        # Misma revisión que al cargar, con la fecha y hora de la programación.
        dia = fecha.strftime("%Y-%m-%d")
        try:
            preparar_campos_tipo(tipo_marcado, {**campos, "DiaInicio": dia, "DiaFinal": dia,
                                                "HoraInicio": fecha.strftime("%H:%M")}, audios)
        except EstaqError as exc:
            return jsonify({"success": False, "message": str(exc)}), 400

    campos = {k: v for k, v in campos.items() if k not in ("DiaInicio", "DiaFinal", "HoraInicio")}
    prog = ProgramacionIvr(
        nombre=re.sub(r"\s+", " ", campos.get("Nombre") or "").strip().upper(),
        tipo_marcado=tipo_marcado,
        consulta_sql=query,
        mapeo=json.dumps(mapeo, ensure_ascii=False),
        excluir_duplicados=excluir,
        alcance_duplicados=alcance,
        excluir_acuerdos_mes=excluir_acuerdos,
        campana_fija=fija or None,
        usuario=registro_logs.usuario_sesion() or (form.get("usuario") or "").strip() or None,
        **cuando,
    )
    db.session.add(prog)
    db.session.flush()  # para tener el id y la carpeta de los audios
    carpeta = os.path.join(IVR_CARPETA_AUDIOS, str(prog.id))
    os.makedirs(carpeta, exist_ok=True)
    rutas = {}
    for campo, (nombre_archivo, contenido) in audios.items():
        ruta = os.path.join(carpeta, f"{campo}{os.path.splitext(nombre_archivo)[1] or '.wav'}")
        with open(ruta, "wb") as fh:
            fh.write(contenido)
        rutas[campo] = ruta
    prog.campos = json.dumps({**campos, "_audios": rutas, **_ivr_descripcion_correo(form), **_ivr_bitacora_campos(form)},
                             ensure_ascii=False)
    db.session.commit()
    agendar_programacion_ivr(prog)
    log_activity(f"🗓️ Programación IVR #{prog.id} '{prog.nombre}': {_ivr_texto_cuando(prog)}")
    mensaje = (f"Programación #{prog.id}: {_ivr_texto_cuando(prog)}. Primera carga el {fecha:%Y-%m-%d %H:%M}." if recurrente
               else f"Programación #{prog.id} agendada para {fecha:%Y-%m-%d %H:%M}.")
    aviso = aviso_sabados(prog.hora_inicio) if recurrente else None
    return jsonify({"success": True, "programacion": prog.to_dict(),
                    "message": mensaje + (f" {aviso}" if aviso else "")})


def _ivr_descripcion_correo(form) -> dict:
    """{"_descripcion_correo": texto} del formulario (vacío = {}): la línea de la campaña en el
    correo resumen del líder (resumen_lideres). Con "_" no va a EstaQ."""
    texto = " ".join(str(form.get("descripcion_correo") or "").split())[:300]
    return {"_descripcion_correo": texto} if texto else {}


def _ivr_cuando_programacion(form, ahora, prog=None):
    """
    Cuándo corre una programación IVR según el formulario (paso 4 de Enviar o
    Editar en Programaciones): repetir 'una' (fecha_programada AAAA-MM-DDTHH:MM,
    hora Colombia) o 'diaria' (hora_inicio, fecha_inicio y fecha_fin opcional,
    y opcional cada N minutos). prog = la que se edita: si su fecha de una vez
    no cambia no se exige que sea futura (una fallida se arregla y se
    reintenta) y una diaria que ya cargó hoy sigue mañana.
    Devuelve (columnas de ProgramacionIvr, None) o (None, motivo).
    """
    from horario_contacto import motivo_fuera_de_horario
    from ivr_programaciones import motivo_recurrente_invalida, proxima_ejecucion
    from programaciones_intervalo import leer_formulario, siguiente_vuelta
    recurrente = (form.get("repetir") or "una") == "diaria"
    hora_inicio = (form.get("hora_inicio") or "").strip()[:5]
    fecha_inicio = (form.get("fecha_inicio") or "").strip()[:10] or None
    fecha_fin = (form.get("fecha_fin") or "").strip()[:10] or None
    # Cada N minutos (solo "Todos los días"): la primera vuelta del día crea la
    # campaña y las siguientes le suben los clientes nuevos.
    intervalo, error_intervalo = leer_formulario(form) if recurrente else ({}, None)
    if error_intervalo:
        return None, error_intervalo
    if intervalo.get("horas_vueltas"):
        # A horas fijas: la hora de inicio es la primera de la lista (la de la pantalla no manda).
        hora_inicio = intervalo["horas_vueltas"].split(",")[0]
    if recurrente:
        motivo = motivo_recurrente_invalida(hora_inicio, fecha_inicio, fecha_fin, ahora)
        if motivo:
            return None, motivo
        desde = ahora
        if prog is not None and _ivr_cargo_hoy(prog, ahora):
            desde = datetime.combine(ahora.date() + timedelta(days=1), datetime.min.time())
        fecha = proxima_ejecucion(hora_inicio, fecha_inicio, fecha_fin, desde)
        if intervalo:
            # Primera vuelta: la que está en curso ahora (si empezó hace menos de N minutos) o la
            # siguiente. Al editar, la siguiente: la de ahora ya se hizo.
            from types import SimpleNamespace
            from programaciones_intervalo import GRACIA_HORAS_FIJAS, HORAS_FIJAS
            gracia = GRACIA_HORAS_FIJAS if intervalo["cada_minutos"] == HORAS_FIJAS else intervalo["cada_minutos"]
            desde = ahora if prog is not None else ahora - timedelta(minutes=gracia)
            if fecha_inicio and fecha_inicio > ahora.strftime("%Y-%m-%d"):
                desde = datetime.strptime(fecha_inicio, "%Y-%m-%d") - timedelta(minutes=1)
            fecha = siguiente_vuelta(SimpleNamespace(hora_inicio=hora_inicio, **intervalo), desde, fecha_fin)
            if fecha is None:
                return None, "Entre esas fechas no queda ninguna vuelta en horario de contacto."
        if fecha is None:
            return None, "Hoy ya cargó y entre esas fechas no queda otro día con horario de contacto a esa hora."
    else:
        try:
            fecha = datetime.strptime((form.get("fecha_programada") or "")[:16], "%Y-%m-%dT%H:%M")
        except ValueError:
            return None, "Fecha con formato inválido."
        igual = (prog is not None and prog.tipo_programacion != "recurrente" and prog.fecha_programada is not None
                 and fecha == prog.fecha_programada.replace(second=0, microsecond=0))
        if not igual:
            if fecha <= ahora:
                return None, "La fecha programada ya pasó."
            motivo = motivo_fuera_de_horario(fecha)
            if motivo:
                return None, motivo
    return {
        "tipo_programacion": "recurrente" if recurrente else "simple",
        "fecha_programada": fecha,
        "hora_inicio": hora_inicio if recurrente else None,
        "fecha_inicio": (fecha_inicio or ahora.strftime("%Y-%m-%d")) if recurrente else None,
        "fecha_fin": fecha_fin if recurrente else None,
        **{c: intervalo.get(c) for c in ("cada_minutos", "hora_fin", "descanso_inicio", "descanso_fin", "horas_vueltas")},
    }, None


def _ivr_texto_cuando(prog):
    """'Todos los días 07:00 desde … hasta …' / 'Cada 30 min de … , desde …' / 'Una vez …'."""
    from ivr_programaciones import descripcion
    from programaciones_intervalo import descripcion as descripcion_intervalo
    a_fija = f" → a la campaña existente #{prog.campana_fija}" if getattr(prog, "campana_fija", None) else ""
    if prog.cada_minutos:
        return (f"{descripcion_intervalo(prog)}, desde {prog.fecha_inicio}"
                + (f" hasta {prog.fecha_fin}" if prog.fecha_fin else " (sin fecha final)") + a_fija)
    return descripcion(prog.tipo_programacion, prog.fecha_programada, prog.hora_inicio, prog.fecha_inicio,
                       prog.fecha_fin) + a_fija


def _ivr_motivo_nombre(nombre, fecha):
    """El nombre con la fecha del día debe caber en EstaQ (45): si no, fallaría a la hora de cargar."""
    from services.estaq_service import EstaqError, armar_nombre_campana
    try:
        armar_nombre_campana(nombre or "", fecha.strftime("%Y-%m-%d"))
    except EstaqError as exc:
        return str(exc)
    return None


def _ivr_motivo_consulta_programada(query, mapeo):
    """
    Al programar o editar: la consulta debe traer Contacto__c y las columnas
    elegidas en el mapeo. Antes solo se veía a la hora de cargar (#1 ESTRATEGIA
    JUD, 11/11/2026: falló a las 07:00 sin Contacto__c). Se revisa con un dry
    run de BigQuery, que devuelve las columnas sin leer datos. Motivo o None.
    """
    from google.cloud import bigquery
    from services.estaq_service import COLUMNA_CONTACTO
    if not _ivr_init_bq():
        return "No se pudo inicializar BigQuery para revisar la consulta."
    try:
        job = bq_client.query(query, job_config=bigquery.QueryJobConfig(dry_run=True, use_query_cache=False))
        columnas = [campo.name for campo in (job.schema or [])]
    except Exception as exc:
        return f"BigQuery no acepta la consulta: {' '.join(str(exc).split())[:400]}"
    if not columnas:
        return None  # sin columnas en el dry run: se revisa al cargar, como antes
    if COLUMNA_CONTACTO not in columnas:
        return (f"La consulta debe traer la columna {COLUMNA_CONTACTO}: sin ella no se puede cargar "
                f"ni sacar los positivos del IVR. Agrégala al SELECT (SELECT {COLUMNA_CONTACTO}, ...).")
    faltan = sorted({col for col in mapeo.values() if col and col not in columnas})
    if faltan:
        return f"La consulta no trae {', '.join(faltan)} (columnas elegidas para EstaQ)."
    return None


def _ivr_cargo_hoy(prog, ahora):
    """¿Una diaria ya hizo hoy su carga? (bien o mal: el día ya se cerró)."""
    return bool(prog.ultima_ejecucion and prog.ultima_ejecucion.date() == ahora.date())


def _ivr_reintentable(prog, ahora):
    """¿Falló su última carga y se puede volver a cargar ya? (botón Reintentar)."""
    if prog.estado == "fallido":
        return True
    if prog.tipo_programacion != "recurrente" or prog.estado not in ("pendiente", "pausado"):
        return False
    ultima = prog.ultima_vuelta if prog.cada_minutos else prog.ultima_ejecucion
    return prog.ultimo_resultado == "fallido" and bool(ultima and ultima.date() == ahora.date())


def _ivr_motivo_no_iniciar(prog, ahora):
    """Por qué no se puede cargar ya (Iniciar ahora / Reintentar), o None. El horario se revisa aparte."""
    if prog.estado == "ejecutando":
        return "Ya se está cargando."
    if prog.estado not in ("pendiente", "pausado", "fallido"):
        return f"Está {prog.estado}: ya no carga."
    if (prog.tipo_programacion == "recurrente" and not prog.cada_minutos and _ivr_cargo_hoy(prog, ahora)
            and prog.ultimo_resultado == "completado"):
        return f"Hoy ya cargó su campaña. La próxima carga es el {prog.fecha_programada:%Y-%m-%d %H:%M}."
    return None


def _ivr_quitar_job(prog_id):
    try:
        scheduler.remove_job(_ivr_job_id(prog_id))
    except Exception:
        pass


def _ivr_motivo_no_editar(prog):
    """Por qué no se puede editar ni eliminar ahora (está cargando), o None. Los demás estados sí."""
    if prog.estado == "ejecutando" or ("marcador", str(prog.id)) in _EN_MARCHA:
        return "Está cargando ahora: espera a que termine."
    return None


@app.route("/ivr/programaciones", methods=["GET"])
def ivr_programaciones_pagina():
    from services.estaq_service import DESTINOS_CSV, DESTINO_CONTACTO, TIPOS_MARCADO
    return render_template("ivr/programaciones.html", tipos_marcado=TIPOS_MARCADO,
                           destinos=DESTINOS_CSV, destino_contacto=DESTINO_CONTACTO)


@app.route("/api/ivr/programaciones", methods=["GET"])
def ivr_programaciones_lista():
    from database import ProgramacionIvr, IvrCargue
    progs = ProgramacionIvr.query.order_by(ProgramacionIvr.fecha_programada.desc()).limit(200).all()
    cargues = {c.id: c for c in IvrCargue.query.filter(
        IvrCargue.id.in_([p.cargue_id for p in progs if p.cargue_id])).all()}
    from ivr_programaciones import descripcion
    from programaciones_intervalo import descripcion as descripcion_intervalo

    def _campana(p):
        # Las recurrentes vacían campana_id al pasar al día siguiente (cada día crea la
        # suya): se muestra la campaña del último cargue que hizo la programación.
        cargue = cargues.get(p.cargue_id)
        if p.campana_id:
            return {"campana_id": p.campana_id,
                    "campana_nombre": cargue.campana_nombre if cargue and cargue.campana_id == p.campana_id else ""}
        if cargue and cargue.campana_id:
            return {"campana_id": cargue.campana_id, "campana_nombre": cargue.campana_nombre or ""}
        return {"campana_id": "", "campana_nombre": ""}

    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    datos = [{**p.to_dict(), **_campana(p),
              "enviados": cargues[p.cargue_id].enviados if p.cargue_id in cargues else None,
              "cuando": (descripcion_intervalo(p) + (f" · hasta {p.fecha_fin}" if p.fecha_fin else "")
                         if p.cada_minutos else
                         descripcion(p.tipo_programacion, p.fecha_programada, p.hora_inicio, p.fecha_inicio, p.fecha_fin)),
              # Botones de la fila: Iniciar ahora / Reintentar, Pausar / Reanudar y Editar.
              "reintentable": _ivr_reintentable(p, ahora),
              "motivo_no_iniciar": _ivr_motivo_no_iniciar(p, ahora) or "",
              "editable": not _ivr_motivo_no_editar(p),
              "eliminable": not _ivr_motivo_no_editar(p)}
             for p in progs]
    return jsonify({"success": True, "programaciones": datos})


@app.route("/api/ivr/programaciones/<int:prog_id>", methods=["GET"])
def ivr_programacion_detalle(prog_id):
    """Todo lo de una programación para Editar: campaña, consulta, columnas, audios guardados y cuándo."""
    from database import ProgramacionIvr
    prog = db.session.get(ProgramacionIvr, prog_id)
    if not prog:
        return jsonify({"success": False, "message": "Programación no encontrada."}), 404
    return jsonify({"success": True, "programacion": _ivr_detalle_dict(prog)})


def _ivr_detalle_dict(prog):
    """Lo que lee Editar del Marcador (también lo sube Programaciones › General para editarla desde otro PC)."""
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    campos = json.loads(prog.campos or "{}")
    audios = {campo: os.path.basename(ruta) for campo, ruta in (campos.pop("_audios", None) or {}).items()
              if os.path.isfile(ruta)}
    return {
        **prog.to_dict(),
        "consulta_sql": prog.consulta_sql,
        "mapeo": json.loads(prog.mapeo or "{}"),
        "campos": campos,
        "audios": audios,
        "excluir_duplicados": bool(prog.excluir_duplicados),
        "alcance_duplicados": prog.alcance_duplicados or "general",
        "excluir_acuerdos_mes": bool(getattr(prog, "excluir_acuerdos_mes", False)),
        "reintentable": _ivr_reintentable(prog, ahora),
        "motivo_no_iniciar": _ivr_motivo_no_iniciar(prog, ahora) or "",
    }


@app.route("/api/ivr/programaciones/<int:prog_id>/audio/<campo>", methods=["GET"])
def ivr_programacion_audio(prog_id, campo):
    """Audio guardado de la programación, para oírlo en Editar."""
    from database import ProgramacionIvr
    prog = db.session.get(ProgramacionIvr, prog_id)
    ruta = (json.loads(prog.campos or "{}").get("_audios") or {}).get(campo) if prog else None
    if not ruta or not os.path.isfile(ruta):
        return jsonify({"success": False, "message": "Audio no encontrado."}), 404
    return send_file(ruta, mimetype="audio/wav")


@app.route("/api/ivr/programaciones/<int:prog_id>/editar", methods=["POST"])
def ivr_programacion_editar(prog_id):
    """
    Cambia una programación (cualquiera que no esté cargando en este momento) con
    los mismos campos que /api/ivr/programar (multipart): campos de la campaña
    (nombre, líneas, reintentos, cola...), tipo de marcado, consulta, mapeo,
    excluir ya cargados y cuándo. Los audios que no se suben siguen los
    guardados. La consulta se revisa con un dry run (Contacto__c y columnas del
    mapeo). Una pausada sigue pausada; una fallida, cancelada o completada con
    una próxima carga por delante vuelve a quedar pendiente (se reactiva).
    """
    from database import ProgramacionIvr
    from services.estaq_service import EstaqError, CAMPOS_AUDIO, TIPOS_MARCADO, preparar_campos_tipo
    prog = db.session.get(ProgramacionIvr, prog_id)
    if not prog:
        return jsonify({"success": False, "message": "Programación no encontrada."}), 404
    motivo = _ivr_motivo_no_editar(prog)
    if motivo:
        return jsonify({"success": False, "message": motivo}), 409

    form = request.form
    query = (form.get("query") or "").strip().rstrip(";")
    tipo_marcado = form.get("tipo_marcado") or prog.tipo_marcado
    if not query or not _ivr_consulta_lectura(query):
        return jsonify({"success": False, "message": "Consulta SQL SELECT/WITH requerida."}), 400
    if tipo_marcado not in TIPOS_MARCADO:
        return jsonify({"success": False, "message": f"Tipo de marcado no válido: {tipo_marcado}"}), 400
    try:
        guardados = json.loads(prog.campos or "{}")
        campos = json.loads(form.get("campos") or "{}")
        mapeo = json.loads(form.get("mapeo") or "{}")
    except ValueError:
        return jsonify({"success": False, "message": "Campos o mapeo con formato inválido."}), 400
    if not mapeo.get("Telefono 1"):
        return jsonify({"success": False, "message": "Asigna la columna de Telefono 1."}), 400
    excluir = form.get("excluir_duplicados", "true").lower() == "true"
    excluir_acuerdos = _ivr_excluir_acuerdos(form, bool(getattr(prog, 'excluir_acuerdos_mes', False)))
    try:
        # Un formulario sin el campo nuevo (página abierta antes del cambio) deja el alcance guardado.
        alcance = (_ivr_alcance_formulario(form, excluir) if "alcance_duplicados" in form
                   else prog.alcance_duplicados or "general")
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    cuando, motivo = _ivr_cuando_programacion(form, ahora, prog)
    if motivo:
        return jsonify({"success": False, "message": motivo}), 400
    fecha = cuando["fecha_programada"]
    fija = re.sub(r"\D", "", getattr(prog, "campana_fija", None) or "")
    if fija:
        # A una campaña existente: sus datos (nombre, cola, audios…) son los que ya tiene en EstaQ.
        tipo_marcado = prog.tipo_marcado
        campos = {k: v for k, v in guardados.items() if not k.startswith("_")}
    motivo = ((None if fija else _ivr_motivo_nombre(campos.get("Nombre"), fecha))
              or _ivr_motivo_consulta_programada(query, mapeo))
    if motivo:
        return jsonify({"success": False, "message": motivo}), 400

    # Audios: los subidos reemplazan a los guardados; solo quedan los que usa el tipo.
    usa = TIPOS_MARCADO[tipo_marcado]["audios"]
    rutas = {c: r for c, r in (guardados.get("_audios") or {}).items() if os.path.isfile(r)}
    nuevos = {}
    for campo in CAMPOS_AUDIO:
        archivo = request.files.get(campo)
        if archivo and archivo.filename:
            nuevos[campo] = (archivo.filename, archivo.read())
    # Los demás campos guardados que el formulario no trae siguen igual.
    campos = {**{k: v for k, v in guardados.items() if not k.startswith("_")},
              **{k: v for k, v in campos.items() if k not in ("DiaInicio", "DiaFinal", "HoraInicio")}}
    dia = fecha.strftime("%Y-%m-%d")
    if fija:
        nuevos = {}   # una campaña existente usa sus propios audios de EstaQ
    else:
        try:
            preparar_campos_tipo(tipo_marcado, {**campos, "DiaInicio": dia, "DiaFinal": dia,
                                                "HoraInicio": fecha.strftime("%H:%M")},
                                 {**{c: True for c in rutas}, **nuevos})
        except EstaqError as exc:
            return jsonify({"success": False, "message": str(exc)}), 400

    carpeta = os.path.join(IVR_CARPETA_AUDIOS, str(prog.id))
    os.makedirs(carpeta, exist_ok=True)
    for campo, (nombre_archivo, contenido) in nuevos.items():
        ruta = os.path.join(carpeta, f"{campo}{os.path.splitext(nombre_archivo)[1] or '.wav'}")
        with open(ruta, "wb") as fh:
            fh.write(contenido)
        vieja = rutas.get(campo)
        if vieja and os.path.abspath(vieja) != os.path.abspath(ruta) and os.path.isfile(vieja):
            os.remove(vieja)
        rutas[campo] = ruta
    rutas = {c: r for c, r in rutas.items() if c in usa}

    prog.nombre = re.sub(r"\s+", " ", campos.get("Nombre") or "").strip().upper()
    campos["Nombre"] = prog.nombre
    prog.tipo_marcado = tipo_marcado
    prog.consulta_sql = query
    prog.mapeo = json.dumps(mapeo, ensure_ascii=False)
    prog.excluir_duplicados = excluir
    prog.alcance_duplicados = alcance
    prog.excluir_acuerdos_mes = excluir_acuerdos
    # Descripción para el correo: la del formulario; si no la trae, sigue la guardada.
    descripcion = (_ivr_descripcion_correo(form) if "descripcion_correo" in form
                   else {k: v for k, v in guardados.items() if k == "_descripcion_correo"})
    prog.campos = json.dumps({**campos, "_audios": rutas, **descripcion, **_ivr_bitacora_campos(form, guardados)},
                             ensure_ascii=False)
    for columna, valor in cuando.items():
        setattr(prog, columna, valor)
    antes = prog.estado
    # Fallida, cancelada o completada con una carga por delante: vuelve a quedar pendiente.
    if prog.estado not in ("pendiente", "pausado") and fecha > ahora:
        prog.estado, prog.intentos, prog.ultimo_error = "pendiente", 0, None
    db.session.commit()
    agendar_programacion_ivr(prog)  # quita el job anterior; lo vuelve a crear si sigue pendiente
    log_activity(f"✏️ Programación IVR #{prog.id} '{prog.nombre}' editada"
                 + (f" (estaba {antes}, vuelve a quedar pendiente)" if antes != prog.estado else "")
                 + f": {_ivr_texto_cuando(prog)}")
    como = {"cancelado": "cancelada", "completado": "completada", "fallido": "fallida",
            "bloqueado_copia": "bloqueada (copia de prueba)"}
    sigue = {"pendiente": f"Próxima carga el {fecha:%Y-%m-%d %H:%M}.",
             "pausado": "Sigue pausada: no carga hasta que la reanudes.",
             "fallido": "Usa «Reintentar» para cargarla ya."}.get(
        prog.estado, f"Sigue {como.get(prog.estado, prog.estado)}: ponle una fecha futura para que vuelva a cargar.")
    if antes != prog.estado:
        sigue = f"Estaba {como.get(antes, antes)} y vuelve a quedar pendiente. " + sigue
    if (prog.estado == "pendiente" and prog.tipo_programacion == "recurrente" and not prog.cada_minutos
            and fecha.date() > ahora.date() and not _ivr_cargo_hoy(prog, ahora)):
        sigue += " Hoy no carga (ya pasó la hora): usa «Iniciar ahora» si la quieres hoy."
    return jsonify({"success": True, "programacion": prog.to_dict(),
                    "message": f"Programación #{prog.id} guardada. {sigue}".strip()})


@app.route("/api/ivr/programaciones/<int:prog_id>/iniciar", methods=["POST"])
def ivr_programacion_iniciar(prog_id):
    """
    Carga ya, sin esperar la hora de inicio (Iniciar ahora), o vuelve a cargar
    hoy la que falló (Reintentar). Corre igual que a su hora
    (ejecutar_programacion_ivr: vuelve a correr la consulta, crea la campaña de
    hoy y le sube los registros, con el reintento a los 10 minutos). Una diaria
    sigue después en su próximo día; una pausada arranca igual.
    """
    from database import ProgramacionIvr
    from horario_contacto import motivo_fuera_de_horario
    from modo_prueba import es_copia_prueba
    prog = db.session.get(ProgramacionIvr, prog_id)
    if not prog:
        return jsonify({"success": False, "message": "Programación no encontrada."}), 404
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    motivo = (_ivr_motivo_no_iniciar(prog, ahora) or motivo_fuera_de_horario(ahora)
              or ("Copia de prueba (WOLKVOX_COPIA_PRUEBA=1): no se carga a EstaQ." if es_copia_prueba() else None))
    if motivo:
        return jsonify({"success": False, "message": motivo}), 400
    reintento = _ivr_reintentable(prog, ahora)
    prog.estado = "pendiente"
    prog.intentos = 0
    prog.ultimo_error = None
    if prog.tipo_programacion != "recurrente" or prog.cada_minutos:
        # Una vez: queda con la hora en que cargó. Cada N minutos: es la vuelta de ahora.
        prog.fecha_programada = ahora.replace(second=0, microsecond=0)
    db.session.commit()
    agendar_programacion_ivr(prog, run_date=datetime.now(COLOMBIA_TZ))
    log_activity(f"▶️ Programación IVR #{prog.id} '{prog.nombre}': {'reintento' if reintento else 'carga'} ya, a pedido")
    sigue = " Después sigue en su próxima carga." if prog.tipo_programacion == "recurrente" else ""
    return jsonify({"success": True,
                    "message": f"Programación #{prog.id}: arranca en unos segundos (vuelve a correr la consulta "
                               f"y crea la campaña de hoy en EstaQ).{sigue}"})


@app.route("/api/ivr/programaciones/<int:prog_id>/pausar", methods=["POST"])
def ivr_programacion_pausar(prog_id):
    """Pausa una pendiente: no carga a su hora (ni al reiniciar la app) hasta que se reanude."""
    from database import ProgramacionIvr
    prog = db.session.get(ProgramacionIvr, prog_id)
    if not prog:
        return jsonify({"success": False, "message": "Programación no encontrada."}), 404
    if prog.estado != "pendiente":
        return jsonify({"success": False, "message": f"Solo se pausan las pendientes (está {prog.estado})."}), 400
    prog.estado = "pausado"
    db.session.commit()
    _ivr_quitar_job(prog.id)
    log_activity(f"⏸️ Programación IVR #{prog.id} '{prog.nombre}' pausada")
    return jsonify({"success": True, "message": f"Programación #{prog.id} pausada: no carga hasta que la reanudes."})


@app.route("/api/ivr/programaciones/<int:prog_id>/reanudar", methods=["POST"])
def ivr_programacion_reanudar(prog_id):
    """
    Vuelve a agendar una pausada en su próxima carga. Una diaria cuya hora pasó
    mientras estaba pausada sigue en el próximo día (o vuelta) con horario; una
    de una vez cuya hora pasó no arranca sola: Iniciar ahora o Editar la fecha.
    """
    from database import ProgramacionIvr
    from ivr_programaciones import proxima_ejecucion
    from programaciones_intervalo import siguiente_vuelta
    prog = db.session.get(ProgramacionIvr, prog_id)
    if not prog:
        return jsonify({"success": False, "message": "Programación no encontrada."}), 404
    if prog.estado != "pausado":
        return jsonify({"success": False, "message": f"Solo se reanudan las pausadas (está {prog.estado})."}), 400
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    siguiente = prog.fecha_programada
    if prog.tipo_programacion != "recurrente":
        if siguiente <= ahora:
            return jsonify({"success": False, "message": f"Su hora ({siguiente:%Y-%m-%d %H:%M}) ya pasó: "
                            "usa «Iniciar ahora» o cámbiale la fecha en «Editar»."}), 400
    elif siguiente <= ahora:
        if prog.cada_minutos:
            siguiente = siguiente_vuelta(prog, ahora, prog.fecha_fin)
        else:
            desde = (datetime.combine(ahora.date() + timedelta(days=1), datetime.min.time())
                     if _ivr_cargo_hoy(prog, ahora) else ahora)
            siguiente = proxima_ejecucion(prog.hora_inicio, prog.fecha_inicio, prog.fecha_fin, desde)
    if siguiente is None:
        prog.estado = "completado"
        db.session.commit()
        log_activity(f"🏁 Programación IVR #{prog.id} '{prog.nombre}' reanudada sin días por delante: completada")
        return jsonify({"success": True, "message": f"Programación #{prog.id}: ya no le quedan días con horario, quedó completada."})
    prog.estado = "pendiente"
    prog.fecha_programada = siguiente
    db.session.commit()
    agendar_programacion_ivr(prog)
    log_activity(f"▶️ Programación IVR #{prog.id} '{prog.nombre}' reanudada: próxima carga {siguiente:%Y-%m-%d %H:%M}")
    return jsonify({"success": True, "message": f"Programación #{prog.id} reanudada: próxima carga el {siguiente:%Y-%m-%d %H:%M}."})


@app.route("/api/ivr/programaciones/<int:prog_id>/cancelar", methods=["POST"])
def ivr_programacion_cancelar(prog_id):
    from database import ProgramacionIvr
    prog = db.session.get(ProgramacionIvr, prog_id)
    if not prog:
        return jsonify({"success": False, "message": "Programación no encontrada."}), 404
    if prog.estado not in ("pendiente", "pausado"):
        return jsonify({"success": False, "message": f"Solo se cancelan las pendientes o pausadas (está {prog.estado})."}), 400
    prog.estado = "cancelado"
    db.session.commit()
    _ivr_quitar_job(prog.id)
    log_activity(f"🚫 Programación IVR #{prog.id} '{prog.nombre}' cancelada")
    return jsonify({"success": True, "message": f"Programación #{prog.id} cancelada."})


@app.route("/api/ivr/programaciones/<int:prog_id>/eliminar", methods=["POST"])
def ivr_programacion_eliminar(prog_id):
    """
    Borra la programación (cualquier estado menos mientras carga): quita su job, sus
    clientes de las vueltas y sus audios guardados. Las campañas que ya cargó en EstaQ
    no se tocan (el cierre del horario las sigue pausando) y sus cargues y su registro
    en logs/envios quedan.
    """
    import shutil
    from database import ProgramacionIvr
    prog = db.session.get(ProgramacionIvr, prog_id)
    if not prog:
        return jsonify({"success": False, "message": "Programación no encontrada."}), 404
    motivo = _ivr_motivo_no_editar(prog)
    if motivo:
        return jsonify({"success": False, "message": motivo}), 409
    nombre = prog.nombre
    try:
        _vuelta_olvidar_programacion("ivr", prog.id)
        db.session.delete(prog)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.exception(f"No se pudo eliminar la programación IVR #{prog_id}")
        return jsonify({"success": False, "message": f"No se pudo eliminar: {exc}"}), 500
    _ivr_quitar_job(prog_id)
    shutil.rmtree(os.path.join(IVR_CARPETA_AUDIOS, str(int(prog_id))), ignore_errors=True)
    log_activity(f"🗑️ Programación IVR #{prog_id} '{nombre}' eliminada")
    return jsonify({"success": True, "message": f"Programación #{prog_id} eliminada."})


# ---------------------------------------------------------------------------
# Programaciones › General y Horarios (bcrodriguez 17/11/2026). General: las
# programaciones de todos los canales de esta copia con su historial día a día
# (historial_programaciones.py, desde logs/envios). Horarios: el horario de contacto
# ajustable (horario_contacto.py; ajustes compartidos por todas las copias en
# BigQuery, horario_bq.py), que solo acorta el máximo legal. Al cierre de cada día se
# detiene Wolkvox y se pausan las campañas de EstaQ que cargó Omnic.
# ---------------------------------------------------------------------------
_HORARIO_SYNC = {"fallo": False}
_CIERRE_HORARIO = {"hechos": set(), "arranque": True}
DIAS_CARGAS_OMNIC = 7   # campañas de EstaQ cargadas desde Omnic que el cierre revisa


def horario_contacto_sync():
    """Job cada minuto: lee los ajustes del horario (sin consulta si la tabla no cambió)
    y, si cambiaron, recalcula la próxima carga de las diarias del Marcador."""
    import horario_bq
    try:
        client = bq_client or get_bigquery_client()
        if client is None:
            return
        cambio = horario_bq.sincronizar(client)
        if _HORARIO_SYNC["fallo"]:
            log_task("🕐 Horario de contacto: se volvieron a leer los ajustes.")
        _HORARIO_SYNC["fallo"] = False
        if cambio:
            log_task("🕐 Horario de contacto: cambiaron los ajustes; se reacomodan las programaciones del Marcador.")
            _ivr_reacomodar_por_horario()
    except Exception as exc:
        if not _HORARIO_SYNC["fallo"]:   # una sola advertencia hasta que vuelva a leer
            logger.warning(f"Horario de contacto: no se pudieron leer los ajustes ({exc}); sigue el último leído.")
        _HORARIO_SYNC["fallo"] = True


def _ivr_reacomodar_por_horario():
    """
    Diarias del Marcador pendientes (una vez al día): su próxima carga con el horario
    nuevo (hoy si aún toca; desde mañana si ya cargaron hoy). No toca las que están en
    reintento ni las que ya debían arrancar; las de una vez y las de vueltas miran el
    horario al correr.
    """
    from database import ProgramacionIvr
    from ivr_programaciones import proxima_ejecucion
    from programaciones_intervalo import tiene_intervalo
    with app.app_context():
        ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
        cambiadas = []
        for prog in ProgramacionIvr.query.filter_by(estado="pendiente", tipo_programacion="recurrente").all():
            if tiene_intervalo(prog) or prog.intentos or (prog.fecha_programada and prog.fecha_programada <= ahora):
                continue
            desde = (datetime.combine(ahora.date() + timedelta(days=1), datetime.min.time())
                     if _ivr_cargo_hoy(prog, ahora) else ahora)
            siguiente = proxima_ejecucion(prog.hora_inicio, prog.fecha_inicio, prog.fecha_fin, desde)
            if siguiente == prog.fecha_programada:
                continue
            if siguiente is None:
                prog.estado = "completado"
            else:
                prog.fecha_programada = siguiente
            cambiadas.append(prog)
        db.session.commit()
        for prog in cambiadas:
            agendar_programacion_ivr(prog)
            log_activity(f"🕐 Programación IVR #{prog.id} '{prog.nombre}': con el horario nuevo, "
                         + (f"próxima carga el {prog.fecha_programada:%Y-%m-%d %H:%M}." if prog.estado == "pendiente"
                            else "no le queda ningún día con horario: queda completada."))


def cierre_horario_contacto():
    """
    Job cada minuto: al cerrar el horario de contacto de hoy (o si hoy se cierra en
    Horarios) detiene y limpia Wolkvox y pausa en EstaQ las campañas que cargó Omnic y
    siguen marcando. Una vez por cierre. Si Omnic arranca más de una hora después del
    cierre no lo repite (ya lo hizo la copia prendida o lo hace la limpieza de las 20:00).
    """
    from horario_contacto import cierre_del_dia
    from backend import limpiar_campanas_wolkvox_diario
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    arranque, _CIERRE_HORARIO["arranque"] = _CIERRE_HORARIO["arranque"], False
    cierre = cierre_del_dia(ahora)
    if not cierre or (ahora.date(), cierre) in _CIERRE_HORARIO["hechos"]:
        return
    _CIERRE_HORARIO["hechos"].add((ahora.date(), cierre))
    if arranque and cierre != "cerrado" and \
            ahora - datetime.combine(ahora.date(), datetime.strptime(cierre, "%H:%M").time()) > timedelta(hours=1):
        return
    texto = "hoy está cerrado en Programaciones › Horarios" if cierre == "cerrado" else f"cerró a las {cierre}"
    log_task(f"🕐 Horario de contacto: {texto}. Se detiene Wolkvox y se pausan las campañas de EstaQ cargadas desde Omnic.")
    try:
        limpiar_campanas_wolkvox_diario()
    except Exception:
        logger.exception("Cierre del horario de contacto: falló la limpieza de Wolkvox")
    try:
        _estaq_pausar_de_omnic(ahora.date())
    except Exception:
        logger.exception("Cierre del horario de contacto: no se pudieron pausar las campañas de EstaQ")


def _estaq_pausar_de_omnic(hoy):
    """
    Pausa en EstaQ las campañas cargadas desde esta copia de Omnic (IvrCargue de los
    últimos DIAS_CARGAS_OMNIC días: Enviar, programaciones, Ciclo, agente del marcador)
    que están marcando. Las que empiezan otro día (p. ej. la AM de mañana) no se tocan.
    """
    from database import IvrCargue
    from modo_prueba import es_copia_prueba
    from services.estaq_service import EstaqClient
    if es_copia_prueba():
        return
    with app.app_context():
        desde = datetime.combine(hoy - timedelta(days=DIAS_CARGAS_OMNIC), datetime.min.time())
        ids = {str(c.campana_id) for c in IvrCargue.query.filter(
            IvrCargue.fecha >= desde, IvrCargue.estado == "cargado", IvrCargue.campana_id.isnot(None)).all()}
    if not ids:
        return
    pausadas, errores = [], []
    with _ESTAQ_EN_USO:
        cliente = EstaqClient()
        for c in cliente.campanas_detalle():
            acciones = c.get("acciones") or {}
            if c["id"] not in ids or not acciones.get("pausa") or acciones.get("pausa_titulo") != "Pausar" \
                    or (c.get("inicio") or "") > hoy.isoformat():
                continue
            try:
                cliente.accion_campana(c, "pausa")
                pausadas.append(f"#{c['id']} {c['nombre']}")
            except Exception as exc:
                errores.append(f"#{c['id']}: {exc}")
    if pausadas or errores:
        log_task(f"⏸️ Cierre del horario de contacto: {len(pausadas)} campaña(s) de EstaQ pausada(s)"
                 + (f" ({', '.join(pausadas)})" if pausadas else "")
                 + (f" · no se pudieron pausar: {'; '.join(errores)}" if errores else ""),
                 "WARNING" if errores else "INFO")


scheduler.add_job(horario_contacto_sync, trigger=IntervalTrigger(minutes=1), id="horario_contacto_sync",
                  replace_existing=True, max_instances=1, coalesce=True,
                  next_run_time=datetime.now(COLOMBIA_TZ) + timedelta(seconds=3))
# Después de la primera lectura de los ajustes, para cerrar con el horario de hoy.
scheduler.add_job(cierre_horario_contacto, trigger=IntervalTrigger(minutes=1), id="cierre_horario_contacto",
                  replace_existing=True, max_instances=1, coalesce=True,
                  next_run_time=datetime.now(COLOMBIA_TZ) + timedelta(seconds=40))


@app.route("/programaciones/general")
def programaciones_general_pagina():
    """Programaciones › General: todas las programaciones de todos los canales con su historial."""
    return render_template("programaciones_general.html", pestana="general")


@app.route("/programaciones/horarios")
def programaciones_horarios_pagina():
    """Programaciones › Horarios: el horario de contacto (máximo legal y ajustes de Omnic)."""
    return render_template("programaciones_general.html", pestana="horarios")


_PG_EMAIL_UNA_VEZ = {"cuando": 0.0, "filas": []}
# Estados en que una programación sigue viva (le pueden tocar días). pausado: solo el Marcador.
_PG_VIVAS = ("pendiente", "pausado", "en_curso", "ejecutando", "enviando")


def _pg_fecha(valor, utc=False):
    """datetime (naive; utc=True si se guardó en UTC) → 'AAAA-MM-DD HH:MM' en hora de Colombia."""
    if not valor:
        return ""
    if utc:
        valor = pytz.utc.localize(valor).astimezone(COLOMBIA_TZ).replace(tzinfo=None)
    return valor.strftime("%Y-%m-%d %H:%M")


def _pg_dia(valor):
    """'AAAA-MM-DD…' / date / datetime → date, o None."""
    if not valor:
        return None
    if isinstance(valor, datetime):
        return valor.date()
    try:
        return datetime.strptime(str(valor)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _pg_fila(canal, prog_id, **campos):
    """Fila de Programaciones › General con todas las claves (las que falten, vacías)."""
    fila = {"canal": canal, "id": str(prog_id), "nombre": "", "tipo": "una_vez", "cuando": "", "horario": "",
            "vigencia": "", "hora": "", "desde": None, "hasta": None, "estado": "", "activa": False, "proxima": "",
            "ultima": "", "total": None, "destino": "", "mensaje": "", "consulta": "", "usuario": "", "creada": "",
            "ultimo_error": "", "enlace": "", "editar": "", "acciones": [], "horas_hoy": [], "hoy_motivo": "",
            "hechas": None, "corriendo": _EN_MARCHA.get((canal, str(prog_id)))}
    fila.update(campos)
    if not fila["activa"]:
        fila["activa"] = fila["estado"] in _PG_VIVAS or (fila["tipo"] != "una_vez" and fila["estado"] == "enviado")
    return fila


def _pg_tipo(prog):
    from programaciones_intervalo import tiene_intervalo
    if (prog.tipo_programacion or "simple") != "recurrente":
        return "una_vez"
    return "vueltas" if tiene_intervalo(prog) else "diaria"


def _pg_cuando(prog, tipo, fecha_una_vez=None):
    from programaciones_intervalo import descripcion as descripcion_intervalo
    if tipo == "una_vez":
        return f"Una vez {fecha_una_vez:%Y-%m-%d %H:%M}" if fecha_una_vez else "Una vez"
    texto = descripcion_intervalo(prog) if tipo == "vueltas" else f"Todos los días {prog.hora_inicio or ''}"
    inicio = getattr(prog, "fecha_inicio", None)
    return texto + (f" desde {inicio}" if inicio else "") + (f" hasta {prog.fecha_fin}" if prog.fecha_fin else " (sin fecha final)")


def _pg_horario(prog, tipo, fecha_una_vez=None):
    """(horario corto, vigencia): ('Todos los días 07:00', 'Del 11/11 al 30/11')."""
    from programaciones_intervalo import descripcion as descripcion_intervalo
    if tipo == "una_vez":
        return (f"Una vez · {fecha_una_vez:%d/%m %H:%M}" if fecha_una_vez else "Una vez"), ""
    horario = descripcion_intervalo(prog) if tipo == "vueltas" else f"Todos los días {prog.hora_inicio or ''}"
    inicio, fin = _pg_dia(getattr(prog, "fecha_inicio", None)), _pg_dia(prog.fecha_fin)
    vigencia = ((f"Del {inicio:%d/%m}" if inicio else "") + (f" al {fin:%d/%m/%Y}" if fin else " · sin fecha final")).strip(" ·")
    return horario, vigencia[0].upper() + vigencia[1:] if vigencia else ""


def _pg_hoy(prog, tipo, hoy, estado, fecha_una_vez=None, desde=None, hasta=None):
    """
    (horas 'HH:MM' que le tocan hoy, por qué hoy no le toca, vueltas que ya empezó hoy)
    de una programación, con el horario de contacto de hoy (la hora antes de que abra
    pasa a la apertura, como al correr).
    """
    import horario_contacto as hc
    from programaciones_intervalo import vueltas_del_dia
    if tipo == "una_vez":
        if not fecha_una_vez or fecha_una_vez.date() != hoy or estado in ("cancelado", "bloqueado_copia"):
            return [], "", None
        hora = fecha_una_vez.strftime("%H:%M")
        try:
            efectiva = hc.hora_de_carga_efectiva(hoy, hora)
        except hc.ErrorFestivos:
            efectiva = hora
        return [efectiva or hora], "" if efectiva else "Su hora cae fuera del horario de contacto de hoy: no sale.", None
    if estado == "pausado":
        return [], "Pausada: hoy no corre hasta que la reanuden.", None
    if estado not in _PG_VIVAS and estado != "enviado":
        return [], "", None
    if desde and hoy < desde:
        return [], f"Empieza el {desde:%d/%m/%Y}.", None
    if hasta and hoy > hasta:
        return [], f"Terminó el {hasta:%d/%m/%Y}.", None
    if not prog.hora_inicio:
        return [], "No tiene hora de inicio.", None
    try:
        if hc.ventana_legal(hoy) is None:
            return [], ("Hoy es domingo" if hoy.weekday() == 6 else "Hoy es festivo") + ": no corre.", None
        ventana = hc.ventana_del_dia(hoy)
        if ventana is None:
            return [], "Hoy está cerrado en Programaciones › Horarios.", None
        if tipo == "vueltas":
            horas = vueltas_del_dia(prog, hoy)
            ultima = getattr(prog, "ultima_vuelta", None)
            hechas = ((getattr(prog, "vueltas_hoy", 0) or 0, ultima.strftime("%H:%M"))
                      if ultima and ultima.date() == hoy else None)
            return horas, "" if horas else "Ninguna de sus vueltas cae hoy dentro del horario de contacto.", hechas
        efectiva = hc.hora_de_carga_efectiva(hoy, prog.hora_inicio)
    except hc.ErrorFestivos as exc:
        return [], str(exc), None
    if not efectiva:
        return [], f"A las {prog.hora_inicio} ya cerró el horario de contacto de hoy ({ventana[1]:%H:%M}).", None
    return [efectiva], "", None


def _pg_accion(accion, texto, url, pregunta, peligro=False, metodo="POST"):
    return {"accion": accion, "texto": texto, "url": url, "pregunta": pregunta, "peligro": peligro, "metodo": metodo}


def _pg_desde_creada(f, ejecuciones):
    """
    Solo las ejecuciones desde que se creó la programación: SQLite puede volver a dar el id
    de una eliminada a la próxima que se cree, y esa no debe heredar su historial.
    """
    try:
        creada = datetime.strptime(f.get("creada") or "", "%Y-%m-%d %H:%M") - timedelta(minutes=1)
    except ValueError:
        return ejecuciones
    return [e for e in ejecuciones if e["fecha"] >= creada]


def _pg_eliminar(url, que, metodo="POST", extra=""):
    """Botón Eliminar de Programaciones › General (borra la programación de este PC)."""
    return _pg_accion("eliminar", "Eliminar", url,
                      f"¿Eliminar {que}? Se borra para siempre (no corre más y sale de la lista); "
                      f"lo que ya envió queda en su registro.{extra}", True, metodo)


def _pg_robot(ahora):
    from database import ProgramacionCampana
    from programaciones_intervalo import siguiente_vuelta
    from wolkvox_programaciones import estado_para_mostrar, ESTADO_EN_CURSO
    filas, hoy = [], ahora.date()
    for p in ProgramacionCampana.query.order_by(ProgramacionCampana.id.desc()).all():
        tipo, estado = _pg_tipo(p), estado_para_mostrar(p)
        desde, hasta = _pg_dia(p.fecha_inicio) or _pg_dia(p.fecha_creacion), _pg_dia(p.fecha_fin)
        horas, motivo, hechas = _pg_hoy(p, tipo, hoy, estado, p.fecha_programada, desde, hasta)
        horario, vigencia = _pg_horario(p, tipo, p.fecha_programada)
        proxima = (_pg_fecha(p.fecha_programada) if tipo == "una_vez" and estado == "pendiente"
                   else _pg_fecha(siguiente_vuelta(p, ahora, p.fecha_fin)) if tipo == "vueltas" and estado in _PG_VIVAS
                   else "")
        acciones = ([_pg_accion("cancelar", "Cancelar", f"/auto-campaigns/programaciones/{p.id}/cancelar",
                                "¿Cancelar esta programación del Robot? Si ya cargó su campaña, se detiene y se limpia en Wolkvox.",
                                True)] if p.estado in ("pendiente", "enviado") else [])
        # Como en Robot › Programaciones: una «en curso» se cancela primero (eso limpia Wolkvox).
        if (p.estado in ("pendiente", "completado", "fallido", "cancelado") and estado != ESTADO_EN_CURSO
                and p.id not in _programaciones_cargando):
            acciones.append(_pg_eliminar(f"/auto-campaigns/programaciones/{p.id}", "esta programación del Robot",
                                         "DELETE"))
        filas.append(_pg_fila(
            "robot", p.id, nombre=p.nombre, tipo=tipo, cuando=_pg_cuando(p, tipo, p.fecha_programada),
            horario=horario, vigencia=vigencia, hora=p.hora_inicio or "", desde=desde, hasta=hasta, estado=estado,
            proxima=proxima, ultima=_pg_fecha(p.fecha_ejecucion), total=p.total_destinatarios,
            destino=f"Wolkvox {p.server_name} · campaña {p.wolkvox_campaign_id}", consulta=p.bigquery_query or "",
            usuario=p.usuario or "", creada=_pg_fecha(p.fecha_creacion), ultimo_error=p.ultimo_error or "",
            enlace="/auto-campaigns/ver_programaciones", editar=f"/auto-campaigns/ver_programaciones?editar={p.id}",
            acciones=acciones, horas_hoy=horas, hoy_motivo=motivo, hechas=hechas,
            corriendo=True if p.id in _programaciones_cargando else None))
    return filas


def _pg_marcador(ahora):
    from database import ProgramacionIvr
    from services.estaq_service import TIPOS_MARCADO
    filas, hoy = [], ahora.date()
    for p in ProgramacionIvr.query.order_by(ProgramacionIvr.id.desc()).all():
        tipo = _pg_tipo(p)
        etiqueta = (TIPOS_MARCADO.get(p.tipo_marcado) or {}).get("etiqueta") or p.tipo_marcado
        desde = _pg_dia(p.fecha_inicio) or _pg_dia(p.fecha_programada) or _pg_dia(p.fecha_creacion)
        hasta = _pg_dia(p.fecha_fin) if tipo != "una_vez" else _pg_dia(p.fecha_programada)
        horas, motivo, hechas = _pg_hoy(p, tipo, hoy, p.estado, p.fecha_programada, desde, hasta)
        horario, vigencia = _pg_horario(p, tipo, p.fecha_programada)
        url = f"/api/ivr/programaciones/{p.id}"
        acciones = []
        if p.estado == "pendiente":
            acciones.append(_pg_accion("pausar", "Pausar", url + "/pausar",
                                       "¿Pausar esta programación del Marcador? No carga a su hora hasta que la reanudes."))
        if p.estado == "pausado":
            acciones.append(_pg_accion("reanudar", "Reanudar", url + "/reanudar",
                                       "¿Reanudar esta programación? Vuelve a cargar en su horario."))
        if p.estado in ("pendiente", "pausado"):
            acciones.append(_pg_accion("cancelar", "Cancelar", url + "/cancelar",
                                       "¿Cancelar esta programación del Marcador? No vuelve a cargar ningún día.", True))
        se_toca = not _ivr_motivo_no_editar(p)
        if se_toca:
            acciones.append(_pg_eliminar(url + "/eliminar", "esta programación del Marcador",
                                         extra=" Las campañas que ya cargó en EstaQ no se tocan."))
        filas.append(_pg_fila(
            "marcador", p.id, nombre=p.nombre, tipo=tipo, cuando=_ivr_texto_cuando(p), horario=horario,
            vigencia=vigencia, hora=p.hora_inicio or "", desde=desde, hasta=hasta, estado=p.estado,
            proxima=_pg_fecha(p.fecha_programada) if p.estado in ("pendiente", "pausado") else "",
            ultima=_pg_fecha(p.ultima_ejecucion), destino=f"EstaQ · {etiqueta}", mensaje=etiqueta,
            consulta=p.consulta_sql or "", usuario=p.usuario or "", creada=_pg_fecha(p.fecha_creacion),
            ultimo_error=p.ultimo_error or "", enlace="/ivr/programaciones",
            editar=f"/ivr/programaciones?editar={p.id}" if se_toca else "",
            acciones=acciones, horas_hoy=horas, hoy_motivo=motivo, hechas=hechas))
    return filas


def _pg_sms(ahora):
    from database import ProgramacionSms
    from programaciones_intervalo import siguiente_vuelta
    filas, hoy = [], ahora.date()
    for p in ProgramacionSms.query.order_by(ProgramacionSms.id.desc()).all():
        tipo = _pg_tipo(p)
        desde, hasta = _pg_dia(p.fecha_programada) or _pg_dia(p.fecha_creacion), _pg_dia(p.fecha_fin)
        horas, motivo, hechas = _pg_hoy(p, tipo, hoy, p.estado, p.fecha_programada, desde, hasta)
        horario, vigencia = _pg_horario(p, tipo, p.fecha_programada)
        proxima = (_pg_fecha(p.fecha_programada) if tipo == "una_vez" and p.estado == "pendiente"
                   else _pg_fecha(siguiente_vuelta(p, ahora, p.fecha_fin)) if tipo == "vueltas" and p.estado == "pendiente"
                   else "")
        url = f"/api/sms/programaciones/{p.id}"
        agotada = tipo != "una_vez" and p.estado == "pendiente" and p.ultimo_error and (p.intentos_hoy or 0) >= 2
        acciones = []
        if p.estado == "fallido" or agotada:
            acciones.append(_pg_accion("reintentar", "Reintentar", url + "/reejecutar",
                                       "¿Reintentar este SMS? Vuelve a correr la consulta y envía ya "
                                       "(los que ya recibieron hoy se excluyen solos)."))
        if p.estado == "pendiente":
            acciones.append(_pg_accion("cancelar", "Cancelar", url + "/cancelar",
                                       "¿Cancelar esta programación de SMS? No se envía más.", True))
        if (p.estado in ("pendiente", "completado", "fallido", "cancelado")
                and ("sms", str(p.id)) not in _EN_MARCHA):
            acciones.append(_pg_eliminar(url, "esta programación de SMS", "DELETE"))
        filas.append(_pg_fila(
            "sms", p.id, nombre=p.campana or "", tipo=tipo, cuando=_pg_cuando(p, tipo, p.fecha_programada),
            horario=horario, vigencia=vigencia, hora=p.hora_inicio or "", desde=desde, hasta=hasta, estado=p.estado,
            proxima=proxima, ultima=_pg_fecha(p.fecha_ejecucion, utc=True), total=p.total_destinatarios,
            destino=("SMS por Raptor · " if (p.proveedor or "cocom") == "raptor" else "SMS · ")
                    + " ".join((p.plantilla or "").split())[:120],
            mensaje=" ".join((p.plantilla or "").split())[:1000],
            consulta=p.consulta_sql or ("Base de Excel (sin consulta)" if p.filas_excel else ""),
            usuario=p.usuario or "", creada=_pg_fecha(p.fecha_creacion, utc=True), ultimo_error=p.ultimo_error or "",
            enlace="/api/sms/ver_programaciones", editar=f"/api/sms/ver_programaciones?editar={p.id}",
            acciones=acciones, horas_hoy=horas, hoy_motivo=motivo, hechas=hechas,
            # Raptor envía en segundo plano (el job ya terminó): su turno sale «corriendo», no «no corrió».
            **({"corriendo": True} if p.estado == "enviando" else {})))
    return filas


def _pg_email_recurrentes(ahora):
    from database import ProgramacionEmailRecurrente
    from programaciones_intervalo import siguiente_vuelta
    filas, hoy = [], ahora.date()
    for p in ProgramacionEmailRecurrente.query.order_by(ProgramacionEmailRecurrente.id.desc()).all():
        tipo = "vueltas" if p.cada_minutos else "diaria"
        desde, hasta = _pg_dia(p.fecha_inicio) or _pg_dia(p.fecha_creacion), _pg_dia(p.fecha_fin)
        horas, motivo, hechas = _pg_hoy(p, tipo, hoy, p.estado, None, desde, hasta)
        horario, vigencia = _pg_horario(p, tipo)
        acciones = ([_pg_accion("cancelar", "Cancelar", f"/api/email/programaciones-recurrentes/{p.id}/cancelar",
                                "¿Cancelar este email recurrente? No se envía más.", True)]
                    if p.estado == "pendiente" else [])
        if ("email", str(p.id)) not in _EN_MARCHA:
            acciones.append(_pg_eliminar(f"/api/email/programaciones-recurrentes/{p.id}/eliminar",
                                         "este email recurrente"))
        filas.append(_pg_fila(
            "email", p.id, nombre=p.campana or "", tipo=tipo, cuando=_pg_cuando(p, tipo), horario=horario,
            vigencia=vigencia, hora=p.hora_inicio or "", desde=desde, hasta=hasta, estado=p.estado,
            proxima=_pg_fecha(siguiente_vuelta(p, ahora, p.fecha_fin)) if tipo == "vueltas" and p.estado == "pendiente" else "",
            ultima=_pg_fecha(p.fecha_ejecucion), total=p.total_destinatarios, destino=f"Email · {p.asunto or ''}",
            mensaje=p.asunto or "", consulta=p.consulta_sql or "", usuario=p.usuario or "",
            creada=_pg_fecha(p.fecha_creacion), ultimo_error=p.ultimo_error or "", enlace="/email/programaciones",
            acciones=acciones, horas_hoy=horas, hoy_motivo=motivo, hechas=hechas))
    return filas


def _pg_email_una_vez(ahora):
    """Emails de una vez (en BigQuery, compartidos por las copias); memoria de 60 s."""
    if time.time() - _PG_EMAIL_UNA_VEZ["cuando"] >= 60:
        client = bq_client or get_bigquery_client()
        if client is None:
            raise RuntimeError("No se pudo conectar a BigQuery.")
        _PG_EMAIL_UNA_VEZ.update(cuando=time.time(), filas=[dict(r.items()) for r in client.query(
            f"""SELECT id, fecha_programada, consulta_sql, asunto, campana, usuario, estado, fecha_creacion
                FROM `{PROGRAMACION_EMAIL_TABLE}` ORDER BY fecha_programada DESC LIMIT 200""").result()])
    filas, hoy = [], ahora.date()
    for r in _PG_EMAIL_UNA_VEZ["filas"]:
        # Se guardó la hora de Colombia como si fuera UTC: se toma tal cual.
        fecha = r["fecha_programada"].replace(tzinfo=None) if r["fecha_programada"] else None
        estado = r["estado"] or ""
        horas, motivo, _ = _pg_hoy(None, "una_vez", hoy, estado, fecha)
        acciones = ([_pg_accion("cancelar", "Cancelar", f"/api/email/cancelar/{r['id']}",
                                "¿Cancelar este email programado? El correo no se envía.", True)]
                    if estado == "pendiente" else [])
        filas.append(_pg_fila(
            "email", r["id"], nombre=r["campana"] or "", tipo="una_vez",
            cuando=f"Una vez {fecha:%Y-%m-%d %H:%M}" if fecha else "Una vez",
            horario=f"Una vez · {fecha:%d/%m %H:%M}" if fecha else "Una vez",
            desde=_pg_dia(fecha), hasta=_pg_dia(fecha), estado=estado,
            proxima=_pg_fecha(fecha) if estado == "pendiente" else "", destino=f"Email · {r['asunto'] or ''}",
            mensaje=r["asunto"] or "", consulta=r["consulta_sql"] or "", usuario=r["usuario"] or "",
            creada=_pg_fecha(r["fecha_creacion"].replace(tzinfo=None) if r["fecha_creacion"] else None),
            enlace="/email/programaciones", acciones=acciones, horas_hoy=horas, hoy_motivo=motivo))
    return filas


def _pg_ejecucion(b):
    return {"fecha": b["fecha"].strftime("%Y-%m-%d %H:%M:%S"), "estado": b["estado"], "resultado": b["resultado"],
            "total": b["total"], "clientes": b["clientes"], "campana": b["campana"], "error": b["error"],
            "motivo": b["datos"].get("Motivo", ""), "duracion": b["duracion"], "origen": b["origen"],
            "usuario": b["usuario"], "datos": b["datos"]}


def _copia_nombre():
    """Nombre de este PC en las programaciones compartidas (config.json copia.nombre o el del equipo)."""
    import programaciones_bq
    return programaciones_bq.nombre_copia(CONFIG or load_config())


_PROG_BQ = {"fallo": False}
_PUENTES_BQ = {"fallo": False}


def _puentes_bq_sync(client, ahora):
    """Sube los puentes en vivo de este PC que cambiaron (puentes_bq.py): si falla, las programaciones siguen."""
    try:
        subidos = puente_ivr_web.sincronizar_bq(client, _copia_nombre(), ahora)
        if _PUENTES_BQ["fallo"]:
            log_task("☁️ Puentes en vivo: se volvieron a subir a BigQuery.")
        _PUENTES_BQ["fallo"] = False
        if subidos:
            logger.info(f"☁️ Puentes en vivo en BigQuery: {subidos} cambios.")
    except Exception as exc:
        if not _PUENTES_BQ["fallo"]:   # una sola advertencia hasta que vuelva a subir
            logger.warning(f"Puentes en vivo: no se pudieron subir a BigQuery ({exc}); se reintenta cada minuto.")
        _PUENTES_BQ["fallo"] = True


def programaciones_bq_sync():
    """
    Job cada minuto: sube a BigQuery las programaciones de ESTE PC que cambiaron y sus
    ejecuciones nuevas (programaciones_bq.py), para verlas en Programaciones › General de
    los otros PCs. No cambia cómo se ejecutan: cada PC sigue corriendo solo las suyas.
    """
    import historial_programaciones as hp
    import programaciones_bq as pbq
    try:
        client = bq_client or get_bigquery_client()
        if client is None:
            return
        ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
        filas = []
        with app.app_context():
            for leer in (_pg_robot, _pg_marcador, _pg_sms, _pg_email_recurrentes):
                filas.extend(leer(ahora))
            for f in filas:   # lo que lee la ventana de Editar: para editarla desde otro PC
                f["registro"] = _pg_registro(f["canal"], f["id"]) if f["editar"] else None
        # Al arrancar, las ejecuciones de los últimos días que falten; después, las de hoy y ayer.
        desde = ahora.date() - timedelta(days=1 if pbq.iniciado() else pbq.DIAS_EJECUCIONES)
        bloques = [b for b in hp.leer_carpeta(registro_logs.CARPETA / "envios", desde=desde)
                   if b["programacion"] is not None]
        subido = pbq.sincronizar(client, _copia_nombre(), filas, bloques, ahora)
        _puentes_bq_sync(client, ahora)
        if _PROG_BQ["fallo"]:
            log_task("☁️ Programaciones: se volvieron a subir a BigQuery.")
        _PROG_BQ["fallo"] = False
        if subido["programaciones"] or subido["ejecuciones"]:
            logger.info(f"☁️ Programaciones en BigQuery: {subido['programaciones']} cambios, "
                        f"{subido['ejecuciones']} ejecuciones nuevas.")
    except Exception as exc:
        if not _PROG_BQ["fallo"]:   # una sola advertencia hasta que vuelva a subir
            logger.warning(f"Programaciones: no se pudieron subir a BigQuery ({exc}); se reintenta cada minuto.")
        _PROG_BQ["fallo"] = True


scheduler.add_job(programaciones_bq_sync, trigger=IntervalTrigger(minutes=1), id="programaciones_bq_sync",
                  replace_existing=True, max_instances=1, coalesce=True,
                  next_run_time=datetime.now(COLOMBIA_TZ) + timedelta(seconds=50))


# ---------------------------------------------------------------------------
# Cambios a programaciones de otro PC (programaciones_remoto.py, bcrodriguez 18/11/2026):
# quien mira deja una orden en BigQuery con la misma petición que haría su página; el PC
# dueño la corre cada minuto contra sus propias rutas (mismas validaciones) y anota cómo le fue.
# ---------------------------------------------------------------------------
_PROG_ORDENES = {"fallo": False}


def _pg_registro(canal, prog_id):
    """Lo que lee la ventana de Editar de su canal (para editarla desde otro PC), o None."""
    from database import ProgramacionCampana, ProgramacionIvr, ProgramacionSms
    modelo, armar = {"robot": (ProgramacionCampana, _robot_programacion_dict),
                     "marcador": (ProgramacionIvr, _ivr_detalle_dict),
                     "sms": (ProgramacionSms, _sms_programacion_dict)}.get(canal, (None, None))
    if modelo is None:
        return None
    try:
        prog = db.session.get(modelo, int(prog_id))
        return json.loads(json.dumps(armar(prog), default=str)) if prog else None
    except Exception:
        logger.exception(f"Programaciones: no se pudo armar lo de Editar de {canal} #{prog_id}")
        return None


def _pg_despachar(metodo, ruta, cuerpo=None, tipo="json", usuario=""):
    """
    Corre una petición contra las rutas de ESTE PC sin pasar por la red (orden de otro PC):
    las mismas validaciones que si la hiciera su página. Devuelve (ok, mensaje, estado HTTP).
    """
    from types import SimpleNamespace
    from flask import g
    opciones = {"method": metodo.upper()}
    if cuerpo is not None:
        if tipo == "form":
            opciones["data"] = {k: "" if v is None else str(v) for k, v in cuerpo.items()}
        else:
            opciones["json"] = cuerpo
    with app.test_request_context(ruta, **opciones):
        g.usuario = SimpleNamespace(usuario=usuario or "orden de otro PC", perfil="admin", id=None,
                                    nombre=usuario or "", activo=True)
        try:
            if request.url_rule is None:
                return False, f"Ruta desconocida en este PC: {ruta}", 404
            respuesta = app.make_response(app.view_functions[request.url_rule.endpoint](**(request.view_args or {})))
        except Exception as exc:
            db.session.rollback()
            logger.exception(f"Orden de otro PC: falló {metodo} {ruta}")
            return False, f"Error en este PC: {exc}", 500
        datos = respuesta.get_json(silent=True) or {}
        # Unas rutas responden success y otras ok (las del Puente en vivo): false en cualquiera = falló.
        ok = (respuesta.status_code < 400 and datos.get("success", True) is not False
              and datos.get("ok", True) is not False)
        mensaje = datos.get("message") or datos.get("error") or ("Listo." if ok else f"HTTP {respuesta.status_code}")
        return ok, str(mensaje), respuesta.status_code


def programaciones_ordenes():
    """Job cada minuto: aplica los cambios que otros PCs pidieron a las programaciones de ESTE PC."""
    import programaciones_remoto as pr
    try:
        client = bq_client or get_bigquery_client()
        if client is None:
            return
        ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)

        def correr(o):
            ok, mensaje, http = _pg_despachar(o["metodo"], o["ruta"], pr.cuerpo_de(o), o.get("tipo") or "json",
                                              o.get("pedido_por") or "")
            registro_logs.registrar_accion(
                usuario=o.get("pedido_por") or "orden de otro PC", perfil="desde otro PC", metodo=o["metodo"],
                ruta=o["ruta"], canal=o["canal"], estado_http=http, resultado=mensaje[:300],
                accion=f"{o.get('accion') or o['metodo']} programación {o['canal']} #{o['id']} "
                       f"(pedido desde {o.get('desde_copia') or 'otro PC'})", campana=o.get("nombre") or "")
            return ok, mensaje

        with app.app_context():
            hechas = pr.aplicar_pendientes(client, _copia_nombre(), ahora, correr)
        for o, estado, mensaje in hechas:
            log_activity(f"🛰️ Programación {o['canal']} #{o['id']} '{o.get('nombre') or ''}': "
                         f"{o.get('accion') or o['metodo']} pedido desde {o.get('desde_copia') or 'otro PC'} por "
                         f"{o.get('pedido_por') or '?'} → {estado}: {mensaje}",
                         "INFO" if estado == "hecha" else "WARNING")
        if hechas:
            programaciones_bq_sync()   # que los demás PCs vean ya cómo quedó
        _PROG_ORDENES["fallo"] = False
    except Exception as exc:
        if not _PROG_ORDENES["fallo"]:
            logger.warning(f"Programaciones: no se pudieron leer los cambios pedidos desde otros PCs ({exc}); "
                           "se reintenta cada minuto.")
        _PROG_ORDENES["fallo"] = True


scheduler.add_job(programaciones_ordenes, trigger=IntervalTrigger(minutes=1), id="programaciones_ordenes",
                  replace_existing=True, max_instances=1, coalesce=True,
                  next_run_time=datetime.now(COLOMBIA_TZ) + timedelta(seconds=40))


@app.route("/api/programaciones/general", methods=["GET"])
def programaciones_general_datos():
    """
    Programaciones de TODOS los PCs con Omnic (Robot, Marcador, SMS, Email): las de este
    PC de su app.db y logs/envios; las de los otros, de BigQuery (programaciones_bq.py,
    las sube cada PC cada minuto). Cada una dice en qué PC corre (copia, propia).
      - turnos: lo de hoy (cada hora que le toca, con corrió / sin clientes / falló /
        no corrió / pendiente y el motivo); hoy_motivo cuando hoy no le toca;
      - dias: en las recurrentes, cada día de los últimos ?dias= (14; de 7 a 180) con su
        resultado y motivo; ejecuciones: las de ese periodo;
      - reciente: activa o con algo en el periodo (las viejas terminadas no salen por defecto);
      - copias: cada PC y su último reporte (sin_reportar si pasó más de 25 minutos).
    """
    import historial_programaciones as hp
    import horario_contacto as hc
    import programaciones_bq as pbq
    import programaciones_remoto as pr
    from urllib.parse import quote
    from ivr_programaciones import proxima_ejecucion
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    hoy = ahora.date()
    dias = min(max(request.args.get("dias", 14, type=int), 7), 180)
    desde = hoy - timedelta(days=dias - 1)
    copia = _copia_nombre()
    por_prog = hp.por_programacion(hp.leer_carpeta(registro_logs.CARPETA / "envios", desde=desde))
    filas, avisos = [], []
    for nombre, leer in (("Robot", _pg_robot), ("Marcador", _pg_marcador), ("SMS", _pg_sms),
                         ("Email diarios", _pg_email_recurrentes), ("Email de una vez", _pg_email_una_vez)):
        try:
            leidas = leer(ahora)
        except Exception as exc:
            logger.exception(f"Programaciones › General: no se pudieron leer las de {nombre}")
            avisos.append(f"No se pudieron leer las de {nombre}: {exc}")
            continue
        compartida = leer is _pg_email_una_vez   # ya vive en BigQuery: es de todos los PCs
        for f in leidas:
            f.update(copia="" if compartida else copia, propia=True, compartida=compartida,
                     clave=f"{f['canal']}:{f['id']}", reportado="")
        filas.extend(leidas)

    # Lo de los otros PCs (BigQuery). Si falla, la página sigue con lo de este PC.
    otras = {"filas": [], "ejecuciones": {}, "copias": []}
    try:
        client = bq_client or get_bigquery_client()
        if client is not None:
            otras = pbq.leer_otras(client, copia, desde)
    except Exception as exc:
        logger.warning(f"Programaciones › General: no se pudieron leer las de los otros PCs ({exc})")
        avisos.append(f"No se pudieron leer las programaciones de los otros PCs: {exc}")
    for f in otras["filas"]:
        f = dict(f)
        f.pop("registro", None)   # lo de Editar se pide aparte (/api/programaciones/remoto/registro)
        # Su PC acepta cambios pedidos desde aquí (programaciones_remoto.py): sus acciones y su Editar
        # se piden como orden y ese PC las aplica en menos de un minuto.
        remota = bool(f.get("remota"))
        acciones = [a for a in f.get("acciones") or [] if isinstance(a, dict) and pr.ruta_permitida(
            f["canal"], f["id"], a.get("metodo") or "POST", a.get("url") or "")] if remota else []
        editar = (f"{pr.PAGINAS[f['canal']]}?editar={f['id']}&copia={quote(f['copia'], safe='')}"
                  if remota and f.get("editar") and f["canal"] in pr.PAGINAS else "")
        f.update(propia=False, compartida=False, clave=f"{f['copia']}|{f['canal']}:{f['id']}",
                 enlace="", editar=editar, acciones=acciones, remota=remota)
        if f.get("activa") and f.get("dia") != hoy.isoformat():
            f["horas_hoy"], f["hechas"] = [], None
            f["hoy_motivo"] = f"{f['copia']} no ha reportado hoy: si Omnic está apagado en ese PC, hoy no corre."
        f.pop("dia", None)
        filas.append(f)
    por_otra = {}   # (canal, id) → ejecuciones de los otros PCs (para el email de una vez, que es de todos)
    for (_, canal, pid), bloques in otras["ejecuciones"].items():
        por_otra.setdefault((canal, pid), []).extend(bloques)

    for f in filas:
        if f["propia"]:
            ejecuciones = por_prog.get((f["canal"], f["id"]), [])
            if not f["compartida"]:
                ejecuciones = _pg_desde_creada(f, ejecuciones)
            else:
                ejecuciones = sorted(ejecuciones + por_otra.get((f["canal"], f["id"]), []),
                                     key=lambda b: b["fecha"], reverse=True)
        else:
            ejecuciones = otras["ejecuciones"].get((f["copia"], f["canal"], f["id"]), [])
        ejecuciones = ejecuciones[:300]
        hasta = min(hoy, f["hasta"] or hoy)
        f["dias"] = (hp.dias_recurrente(f["hora"], max(f["desde"] or desde, desde), hasta, ejecuciones,
                                        f["canal"], ahora, max_dias=dias)
                     if f["tipo"] != "una_vez" and f["hora"] else [])
        horas, hechas, corriendo = f.pop("horas_hoy"), f.pop("hechas"), f.pop("corriendo", None)
        corrio_hoy = any(e["fecha"].date() == hoy for e in ejecuciones)
        f["turnos"] = (hp.turnos_del_dia(hoy, horas, ejecuciones, ahora, hechas, corriendo)
                       if horas or corrio_hoy else [])
        f["reenviar"] = _pg_reenviar(f)
        if f["tipo"] == "diaria" and not f["proxima"] and f["estado"] in ("pendiente", "enviado", "en_curso"):
            ya_hoy = any(e["fecha"].date() == hoy and e["resultado"] != "no_corrio" for e in ejecuciones)
            siguiente = proxima_ejecucion(f["hora"], f["desde"].isoformat() if f["desde"] else None,
                                          f["hasta"].isoformat() if f["hasta"] else None,
                                          datetime.combine(hoy + timedelta(days=1), datetime.min.time())
                                          if ya_hoy else ahora)
            f["proxima"] = _pg_fecha(siguiente)
        f["ejecuciones"] = [_pg_ejecucion(e) for e in ejecuciones]
        if ejecuciones:
            f["ultima"] = ejecuciones[0]["fecha"].strftime("%Y-%m-%d %H:%M")
            if ejecuciones[0]["total"] is not None:
                f["total"] = ejecuciones[0]["total"]
        referencia = f["hasta"] or f["desde"]
        f["reciente"] = bool(f["activa"] or ejecuciones or f["turnos"] or (referencia and referencia >= desde))
        f["desde"] = f["desde"].isoformat() if f["desde"] else ""
        f["hasta"] = f["hasta"].isoformat() if f["hasta"] else ""

    # Cambios pedidos entre PCs de los últimos días: pendiente (esperando a su PC), hecha, falló…
    ordenes = {}
    try:
        client = bq_client or get_bigquery_client()
        if client is not None:
            ordenes = pr.leer_recientes(client, ahora)
    except Exception as exc:
        logger.warning(f"Programaciones › General: no se pudieron leer los cambios pedidos entre PCs ({exc})")
    for f in filas:
        f["ordenes"] = [] if f["compartida"] else [
            {k: o.get(k) or "" for k in ("accion", "estado", "mensaje", "pedido_por", "desde_copia",
                                         "pedido_en", "aplicada_en")}
            for o in ordenes.get((f["copia"], f["canal"], str(f["id"])), [])[:5]]

    copias = []
    for c in otras["copias"]:
        cuando = c["actualizado"]
        propia = c["copia"] == copia
        sin_reportar = not propia and bool(cuando) and ahora - cuando > pbq.SIN_REPORTAR
        copias.append({"copia": c["copia"], "propia": propia, "sin_reportar": sin_reportar,
                       "actualizado": cuando.strftime("%Y-%m-%d %H:%M") if cuando else "",
                       "programaciones": c["programaciones"]})
        activas = sum(1 for f in filas if not f["propia"] and f["copia"] == c["copia"] and f["activa"])
        if sin_reportar and activas:
            cuales = ("su programación activa no está corriendo" if activas == 1
                      else f"sus {activas} programaciones activas no están corriendo")
            avisos.append(f"{c['copia']} no reporta desde el {cuando:%d/%m a las %H:%M}: si Omnic está apagado "
                          f"en ese PC, {cuales}.")
    if not any(c["propia"] for c in copias):
        copias.insert(0, {"copia": copia, "propia": True, "sin_reportar": False, "actualizado": "",
                          "programaciones": sum(1 for f in filas if f["propia"] and f["activa"])})
    try:
        ventana = hc.ventana_del_dia(hoy)
        cerrado_ahora = hc.motivo_fuera_de_horario(ahora) or ""
    except hc.ErrorFestivos as exc:
        ventana, cerrado_ahora = None, str(exc)
    return jsonify({"success": True, "programaciones": filas, "avisos": avisos, "desde": desde.isoformat(),
                    "dias": dias, "ahora": ahora.strftime("%Y-%m-%d %H:%M"), "copia": copia, "copias": copias,
                    "hoy": {"fecha": hoy.isoformat(), "nombre": hc._NOMBRES_DIA[hoy.weekday()],
                            "ventana": [ventana[0].strftime("%H:%M"), ventana[1].strftime("%H:%M")] if ventana else None,
                            "cerrado_ahora": cerrado_ahora}})


# ── Cambiar una programación de otro PC (programaciones_remoto.py, bcrodriguez 18/11/2026) ──

def _pg_fila_remota(copia, canal, prog_id):
    """(fila de Programaciones › General de esa programación de otro PC, motivo si no se puede, lo leído)."""
    import programaciones_bq as pbq
    if not copia or copia == _copia_nombre():
        return None, "Esa programación es de este PC: cámbiala aquí mismo.", None
    client = bq_client or get_bigquery_client()
    if client is None:
        return None, "No se pudo conectar a BigQuery.", None
    hoy = datetime.now(COLOMBIA_TZ).date()
    otras = pbq.leer_otras(client, _copia_nombre(), hoy - timedelta(days=13))   # lo mismo que lee General
    fila = next((f for f in otras["filas"] if f["copia"] == copia and f["canal"] == canal
                 and str(f["id"]) == str(prog_id)), None)
    if fila is None:
        return None, f"La programación #{prog_id} de {canal} ya no está en {copia} (¿la borraron?): actualiza la página.", otras
    if not fila.get("remota"):
        return None, (f"{copia} tiene una versión de Omnic que todavía no recibe cambios desde otro PC: que "
                      "actualice (git pull de develop) y reinicie Omnic, o cámbiala en ese PC."), otras
    return fila, None, otras


def _pg_pedir(fila, otras, accion, metodo, ruta, cuerpo=None, tipo=""):
    """Deja la orden en BigQuery para el PC de la fila y responde a la página."""
    import programaciones_bq as pbq
    import programaciones_remoto as pr
    from flask import g
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    copia = fila["copia"]
    g.registro_accion = f"Pedir «{accion}» a {copia}: programación {fila['canal']} #{fila['id']}"
    try:
        pr.pedir(bq_client or get_bigquery_client(), copia=copia, canal=fila["canal"], prog_id=fila["id"],
                 accion=accion, metodo=metodo, ruta=ruta, cuerpo=cuerpo, tipo=tipo, nombre=fila.get("nombre") or "",
                 pedido_por=registro_logs.usuario_sesion() or "", desde_copia=_copia_nombre(), ahora=ahora)
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        logger.exception("Programaciones: no se pudo dejar el pedido para otro PC")
        return jsonify({"success": False, "message": f"No se pudo dejar el pedido en BigQuery: {exc}"}), 500
    latido = next((c["actualizado"] for c in (otras or {}).get("copias", []) if c["copia"] == copia), None)
    if latido and ahora - latido > pbq.SIN_REPORTAR:
        cuando = (f"{copia} no reporta desde el {latido:%d/%m a las %H:%M} (¿Omnic apagado?): lo aplica cuando "
                  f"vuelva a abrir Omnic, si es antes de {pr.HORAS_VIGENCIA} horas.")
    else:
        cuando = f"{copia} lo aplica en menos de un minuto."
    return jsonify({"success": True, "message": f"Pedido enviado. {cuando} Cómo quedó se ve en Programaciones › General."})


@app.route("/api/programaciones/remoto/registro", methods=["GET"])
def programaciones_remoto_registro():
    """Lo que lee la ventana de Editar de su canal, de una programación de otro PC (lo subió ese PC)."""
    canal, pid = request.args.get("canal", ""), request.args.get("id", "")
    try:
        fila, motivo, _ = _pg_fila_remota(request.args.get("copia", ""), canal, pid)
    except Exception as exc:
        return jsonify({"success": False, "message": f"No se pudo leer de BigQuery: {exc}"}), 500
    if motivo:
        return jsonify({"success": False, "message": motivo}), 409
    if not fila.get("editar") or not fila.get("registro"):
        return jsonify({"success": False, "message": "Ahora no se puede editar (está corriendo o su PC no "
                        "subió sus datos): espera un minuto y vuelve a intentar."}), 409
    return jsonify({"success": True, "registro": fila["registro"], "copia": fila["copia"],
                    "estado": fila.get("estado") or "", "reportado": fila.get("reportado") or ""})


@app.route("/api/programaciones/remoto/accion", methods=["POST"])
def programaciones_remoto_accion():
    """Pausar, Reanudar, Cancelar, Eliminar, Reintentar o Reenviar una programación de otro PC (orden)."""
    datos = request.get_json(silent=True) or {}
    canal, pid, accion = str(datos.get("canal") or ""), str(datos.get("id") or ""), str(datos.get("accion") or "")
    try:
        fila, motivo, otras = _pg_fila_remota(str(datos.get("copia") or ""), canal, pid)
    except Exception as exc:
        return jsonify({"success": False, "message": f"No se pudo leer de BigQuery: {exc}"}), 500
    if motivo:
        return jsonify({"success": False, "message": motivo}), 409
    if accion == "reenviar":
        metodo, ruta = "POST", f"/api/programaciones/general/reenviar/{canal}/{pid}"
    else:
        a = next((a for a in fila.get("acciones") or [] if isinstance(a, dict) and a.get("accion") == accion), None)
        if a is None:
            return jsonify({"success": False, "message": "Esa acción ya no está disponible (su estado cambió): "
                            "actualiza la página."}), 409
        metodo, ruta = a.get("metodo") or "POST", a.get("url") or ""
    return _pg_pedir(fila, otras, accion, metodo, ruta)


@app.route("/api/programaciones/remoto/editar", methods=["POST"])
def programaciones_remoto_editar():
    """Guardar de la ventana de Editar de su canal, para una programación de otro PC (orden)."""
    import programaciones_remoto as pr
    datos = request.get_json(silent=True) or {}
    canal, pid, cuerpo = str(datos.get("canal") or ""), str(datos.get("id") or ""), datos.get("cuerpo")
    destino = pr.ruta_editar(canal, pid)
    if destino is None or not isinstance(cuerpo, dict):
        return jsonify({"success": False, "message": "Pedido de edición inválido."}), 400
    if len(json.dumps(cuerpo, ensure_ascii=False)) > 200_000:
        return jsonify({"success": False, "message": "El cambio es demasiado grande para enviarlo a otro PC."}), 400
    try:
        fila, motivo, otras = _pg_fila_remota(str(datos.get("copia") or ""), canal, pid)
    except Exception as exc:
        return jsonify({"success": False, "message": f"No se pudo leer de BigQuery: {exc}"}), 500
    if motivo:
        return jsonify({"success": False, "message": motivo}), 409
    if not fila.get("editar"):
        return jsonify({"success": False, "message": "Ahora no se puede editar (está corriendo): espera a que termine."}), 409
    metodo, ruta, tipo = destino
    if tipo == "form":
        cuerpo = {str(k): "" if v is None else str(v) for k, v in cuerpo.items()}
    return _pg_pedir(fila, otras, "editar", metodo, ruta, cuerpo, tipo)


# ── Vigía de las programaciones y Reenviar (bcrodriguez 17/11/2026) ──
# vigia_programaciones.py: cada minuto mira los turnos de hoy de las programaciones de ESTE PC;
# uno que pasó sin arrancar queda en logs/envios como «NO CORRIÓ» con su turno y el motivo
# (Omnic apagado o suspendido, tarea perdida en el scheduler, error...), y si su tarea se perdió
# la vuelve a agendar para el próximo turno. En Programaciones › General, «Reenviar» corre ya lo
# que no salió (Marcador, SMS y Email; el Robot se reintenta en Robot › Programaciones).

_ARRANQUE = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
_VIGIA = {"latido": None, "huecos": []}
_VIGIA_LATIDO = registro_logs.CARPETA / "vigia" / "latido.txt"
_REENVIAR_CANALES = ("marcador", "sms", "email")
_CANAL_LOG = {"robot": "WOLKVOX", "marcador": "IVR", "sms": "SMS", "email": "EMAIL"}


def _vigia_apagado_anterior():
    """El último latido del Omnic anterior (logs/vigia/latido.txt): de ahí al arranque estuvo apagado."""
    try:
        anterior = datetime.strptime(_VIGIA_LATIDO.read_text(encoding="utf-8").strip()[:19], "%Y-%m-%d %H:%M:%S")
    except (OSError, ValueError):
        return
    if anterior < _ARRANQUE:
        _VIGIA["huecos"].append((anterior, _ARRANQUE))


_vigia_apagado_anterior()


def _vigia_tarea(f):
    """(tarea en el scheduler como la pide vigia_programaciones.diagnosticar, ¿se puede volver a agendar?)."""
    pid, canal = f["id"], f["canal"]
    job_id = {"marcador": _ivr_job_id(pid), "email": _email_recurrente_job_id(pid),
              "sms": f"sms_{'recurrente' if f['tipo'] != 'una_vez' else 'simple'}_{pid}",
              "robot": "wolkvox_schedule_scanner"}[canal]
    job = scheduler.get_job(job_id)
    info = None
    if job is not None:
        proxima = job.next_run_time.astimezone(COLOMBIA_TZ).replace(tzinfo=None) if job.next_run_time else None
        info = {"proxima": proxima, "fecha_fija": isinstance(job.trigger, DateTrigger)}
    # Una de una vez no se vuelve a agendar sola: su hora ya pasó y correría ya (eso es Reenviar).
    return info, canal != "robot" and f["tipo"] != "una_vez" and f["estado"] == "pendiente"


def _vigia_rearmar(canal, pid, ahora):
    """Vuelve a agendar la tarea perdida de una programación, para su PRÓXIMO turno."""
    from database import ProgramacionIvr, ProgramacionSms, ProgramacionEmailRecurrente
    if canal == "marcador":
        from ivr_programaciones import proxima_ejecucion
        from programaciones_intervalo import siguiente_vuelta, tiene_intervalo
        prog = db.session.get(ProgramacionIvr, int(pid))
        if not prog or prog.estado != "pendiente":
            return
        if prog.fecha_programada and prog.fecha_programada < ahora:
            prog.fecha_programada = (siguiente_vuelta(prog, ahora, prog.fecha_fin) if tiene_intervalo(prog) else
                                     proxima_ejecucion(prog.hora_inicio, prog.fecha_inicio, prog.fecha_fin,
                                                       datetime.combine(ahora.date() + timedelta(days=1),
                                                                        datetime.min.time())))
            if prog.fecha_programada is None:
                prog.estado = "completado"
            db.session.commit()
        agendar_programacion_ivr(prog)
    elif canal == "sms":
        prog = db.session.get(ProgramacionSms, int(pid))
        if prog:
            agendar_programacion_sms(prog)
    elif canal == "email":
        prog = db.session.get(ProgramacionEmailRecurrente, int(pid))
        if prog:
            agendar_email_recurrente(prog)
    log_activity(f"🛠️ Vigía: la tarea de la programación {canal} #{pid} no estaba en el scheduler; se volvió a agendar.",
                 "WARNING")


def vigia_programaciones():
    """
    Job cada minuto: latido (para saber cuándo Omnic estuvo apagado o suspendido) y los
    turnos de hoy que no corrieron, cada uno con su motivo en logs/envios («NO CORRIÓ»).
    """
    import historial_programaciones as hp
    import vigia_programaciones as vp
    from modo_prueba import es_copia_prueba
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    vp.anotar_latido(_VIGIA["huecos"], _VIGIA["latido"], ahora)
    _VIGIA["latido"] = ahora
    _VIGIA["huecos"] = [h for h in _VIGIA["huecos"] if h[1] >= ahora - timedelta(days=2)]
    try:
        _VIGIA_LATIDO.parent.mkdir(parents=True, exist_ok=True)
        _VIGIA_LATIDO.write_text(ahora.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
    except OSError:
        pass
    hoy = ahora.date()
    try:
        with app.app_context():
            filas = []
            for leer in (_pg_robot, _pg_marcador, _pg_sms, _pg_email_recurrentes):
                filas.extend(f for f in leer(ahora) if f["horas_hoy"])
            por_prog, errores = None, None
            for f in filas:
                if por_prog is None:
                    por_prog = hp.por_programacion(hp.leer_carpeta(registro_logs.CARPETA / "envios", desde=hoy))
                turnos = hp.turnos_del_dia(hoy, f["horas_hoy"],
                                           _pg_desde_creada(f, por_prog.get((f["canal"], f["id"]), [])), ahora,
                                           f["hechas"], f["corriendo"])
                perdidos = [t for t in turnos if t["estado"] == "no_corrio" and not t["ejecuciones"] and not t["extra"]]
                if not perdidos:
                    continue
                if errores is None:
                    try:
                        errores = (registro_logs.CARPETA / "errores" / f"errores_{hoy:%Y-%m-%d}.txt").read_text(
                            encoding="utf-8", errors="replace")
                    except OSError:
                        errores = ""
                tarea, se_puede = _vigia_tarea(f)
                rearmada = False
                for t in perdidos:
                    turno = datetime.combine(hoy, datetime.strptime(t["hora"], "%H:%M").time())
                    motivo, rearmar = vp.diagnosticar(
                        turno, ahora, arranque=_ARRANQUE, huecos=_VIGIA["huecos"], job=tarea,
                        copia_prueba=es_copia_prueba(), se_puede_rearmar=se_puede and not rearmada,
                        error=vp.buscar_error(errores, f["canal"], f["id"], turno - timedelta(minutes=10), ahora),
                        a_medias=f["estado"] in ("ejecutando", "enviando") and not f["corriendo"])
                    registro_logs.registrar_envio(_CANAL_LOG[f["canal"]], "NO CORRIÓ", usuario=f["usuario"],
                                                  campana=f["nombre"], programacion=f["id"],
                                                  datos={"Turno": t["hora"]}, error=motivo)
                    log_activity(f"⚠️ Vigía: {f['canal']} #{f['id']} '{f['nombre']}' no corrió el turno de las "
                                 f"{t['hora']}. {motivo}", "WARNING")
                    if rearmar:
                        _vigia_rearmar(f["canal"], f["id"], ahora)
                        rearmada = True
    except Exception:
        logger.exception("Vigía de programaciones: falló esta revisión (sigue en un minuto)")


# A los 90 s del arranque: después de que se re-agendan las programaciones (SMS a los 20 s).
scheduler.add_job(vigia_programaciones, trigger=IntervalTrigger(minutes=1), id="vigia_programaciones",
                  replace_existing=True, max_instances=1, coalesce=True,
                  next_run_time=datetime.now(COLOMBIA_TZ) + timedelta(seconds=90))


def _pg_perdidos(turnos):
    """'HH:MM' de los turnos de hoy que no salieron (no corrieron o fallaron)."""
    return [t["hora"] for t in turnos if t["estado"] in ("no_corrio", "fallo") and not t["extra"]]


def _pg_reenviar(f):
    """
    {url, turnos, vueltas} si hoy tiene turnos que no salieron y se pueden reenviar desde aquí, o
    None. Una de otro PC (remota) también: se le pide a ese PC como orden y él la reenvía.
    """
    if not (f.get("propia") or f.get("remota")) or f.get("compartida") or f["canal"] not in _REENVIAR_CANALES:
        return None
    if f["estado"] in ("cancelado", "bloqueado_copia", "pausado"):
        return None
    perdidos = _pg_perdidos(f["turnos"])
    return ({"url": f"/api/programaciones/general/reenviar/{f['canal']}/{f['id']}", "turnos": perdidos,
             "vueltas": f["tipo"] == "vueltas"} if perdidos else None)


@app.route("/api/programaciones/general/reenviar/<canal>/<prog_id>", methods=["POST"])
def programaciones_general_reenviar(canal, prog_id):
    """
    Reenviar (Programaciones › General): corre YA lo que no salió hoy en los turnos que no
    corrieron o fallaron. Vuelve a correr la consulta; en una cada N minutos sale solo a quien
    hoy no recibió por esta programación, y el resultado queda en esos turnos («Turno:»).
    """
    import historial_programaciones as hp
    from database import ProgramacionIvr, ProgramacionSms, ProgramacionEmailRecurrente
    from horario_contacto import motivo_fuera_de_horario
    from modo_prueba import es_copia_prueba
    from programaciones_intervalo import tiene_intervalo
    from wolkvox_programaciones import reiniciar_intentos
    if canal not in _REENVIAR_CANALES:
        return jsonify({"success": False, "message": "Reenviar es para Marcador, SMS y Email: el Robot se "
                                                     "reintenta en Robot › Programaciones."}), 400
    if not str(prog_id).isdigit():
        return jsonify({"success": False, "message": "Programación no encontrada."}), 404
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    motivo = ("Copia de prueba (WOLKVOX_COPIA_PRUEBA=1): aquí no se envía ni se carga." if es_copia_prueba()
              else motivo_fuera_de_horario(ahora))
    if motivo:
        return jsonify({"success": False, "message": motivo}), 400
    if (canal, str(prog_id)) in _EN_MARCHA:
        return jsonify({"success": False, "message": "Está corriendo ahora: espera a que termine."}), 409
    leer = {"marcador": _pg_marcador, "sms": _pg_sms, "email": _pg_email_recurrentes}[canal]
    fila = next((f for f in leer(ahora) if f["id"] == str(prog_id)), None)
    if fila is None:
        return jsonify({"success": False, "message": "Programación no encontrada."}), 404
    hoy = ahora.date()
    ejecuciones = _pg_desde_creada(fila, hp.por_programacion(hp.leer_carpeta(
        registro_logs.CARPETA / "envios", desde=hoy)).get((canal, str(prog_id)), []))
    perdidos = _pg_perdidos(hp.turnos_del_dia(hoy, fila["horas_hoy"], ejecuciones, ahora, fila["hechas"],
                                              fila["corriendo"]))
    if not perdidos:
        return jsonify({"success": False, "message": "Hoy no tiene turnos sin enviar."}), 400
    # Con la misma consulta que usa su job (en la fila, un SMS de Excel dice «Base de Excel»).
    registro = db.session.get({"marcador": ProgramacionIvr, "sms": ProgramacionSms,
                               "email": ProgramacionEmailRecurrente}[canal], int(prog_id))
    otro = _otro_pc_la_corre(canal, prog_id, fila["nombre"], getattr(registro, "consulta_sql", "") or "")
    if otro:
        return jsonify({"success": False, "message": _motivo_otro_pc(otro)}), 409
    pid, en_seguida = int(prog_id), datetime.now(COLOMBIA_TZ) + timedelta(seconds=3)

    if canal == "marcador":
        prog = db.session.get(ProgramacionIvr, pid)
        motivo = _ivr_motivo_no_iniciar(prog, ahora)
        if motivo:
            return jsonify({"success": False, "message": motivo}), 400
        por_vueltas = prog.tipo_programacion == "recurrente" and tiene_intervalo(prog)
        prog.estado, prog.intentos, prog.ultimo_error = "pendiente", 0, None
        if por_vueltas:   # corre como la vuelta perdida (la siguiente se agenda después, como siempre)
            prog.fecha_programada = datetime.combine(hoy, datetime.strptime(perdidos[-1], "%H:%M").time())
        elif prog.tipo_programacion != "recurrente":
            prog.fecha_programada = ahora.replace(second=0, microsecond=0)
        db.session.commit()
        agendar_programacion_ivr(prog, run_date=en_seguida, reenvio=perdidos)
        que = "vuelve a correr la consulta y carga en EstaQ" + (" solo los clientes que hoy no se cargaron"
                                                                 if por_vueltas else "")
    else:
        modelo = ProgramacionSms if canal == "sms" else ProgramacionEmailRecurrente
        prog = db.session.get(modelo, pid)
        # El email de aquí siempre es recurrente (el de una vez vive en BigQuery y no se reenvía).
        recurrente = canal == "email" or (prog.tipo_programacion or "simple") == "recurrente"
        por_vueltas = recurrente and tiene_intervalo(prog)
        if prog.estado == "enviando":   # SMS por Raptor en curso: reenviar repetiría SMS
            return jsonify({"success": False, "message": SMS_RAPTOR_ENVIANDO}), 409
        if recurrente and prog.estado != "pendiente":
            return jsonify({"success": False, "message": f"Está {prog.estado}: ya no envía."}), 400
        if not por_vueltas:   # diaria o de una vez: como Reintentar (vuelve a permitir los intentos de hoy)
            prog.estado, prog.ultimo_error, prog.fecha_ejecucion = "pendiente", None, None
            reiniciar_intentos(prog)
            if not recurrente:
                prog.fecha_programada = ahora.replace(second=0, microsecond=0)
        db.session.commit()
        if canal == "sms":
            agendar_programacion_sms(prog)   # la de una vez sale ya con su job (fecha_programada = ahora)
            funcion, args = execute_sms_schedule, [str(pid)]
        else:
            agendar_email_recurrente(prog)
            funcion, args = execute_email_recurrente, [pid]
        if recurrente:
            scheduler.add_job(funcion, trigger=DateTrigger(run_date=en_seguida), args=args,
                              kwargs={"reenvio": perdidos} if por_vueltas else None,
                              id=f"{canal}_reenvio_{pid}", replace_existing=True, misfire_grace_time=600)
        que = "vuelve a correr la consulta y envía" + (" solo a quienes hoy no recibieron" if por_vueltas else
                                                        " (los que ya recibieron hoy se excluyen solos)")
    texto = ", ".join(perdidos)
    log_activity(f"🔁 Reenviar: {canal} #{pid} '{fila['nombre']}', turnos {texto} (a pedido)")
    return jsonify({"success": True, "turnos": perdidos,
                    "message": f"Reenviando lo de {texto}: arranca en unos segundos, {que}."})


def _horario_texto(v):
    return [v[0].strftime("%H:%M"), v[1].strftime("%H:%M")] if v else None


@app.route("/api/horario-contacto", methods=["GET"])
def horario_contacto_datos():
    """Horario de contacto: máximo legal, ajustes por día y por fecha, los próximos 14 días e historial de cambios."""
    import horario_bq
    import horario_contacto as hc
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    aj, est = hc.ajustes(), horario_bq.estado()
    detalle = est["detalle"]
    semana = hc.semana()
    for d in semana:
        d.update(detalle.get(horario_bq.clave_dia(d["dia"]), {}))
    fechas = []
    for dia, v in sorted(aj["fechas"].items()):
        if dia < ahora.date() - timedelta(days=7):
            continue
        fechas.append({"fecha": dia.isoformat(), "nombre": hc._NOMBRES_DIA[dia.weekday()], "cerrado": v is None,
                       "propia": _horario_texto(v), "legal": _horario_texto(hc.ventana_legal(dia)),
                       "efectiva": _horario_texto(hc.ventana_del_dia(dia)), "pasada": dia < ahora.date(),
                       **detalle.get(horario_bq.clave_fecha(dia), {})})
    proximos = []
    for i in range(14):
        dia = ahora.date() + timedelta(days=i)
        legal = hc.ventana_legal(dia)
        origen = ("fecha" if dia in aj["fechas"] else "dia" if dia.weekday() in aj["semana"] else "legal")
        motivo = ("Domingo" if dia.weekday() == 6 else "Festivo") if legal is None else ""
        proximos.append({"fecha": dia.isoformat(), "nombre": hc._NOMBRES_DIA[dia.weekday()],
                         "efectiva": _horario_texto(hc.ventana_del_dia(dia)), "legal": _horario_texto(legal),
                         "origen": origen if legal else "", "motivo": motivo})
    historial, aviso = [], ""
    try:
        client = bq_client or get_bigquery_client()
        historial = horario_bq.historial(client, 100) if client else []
    except Exception as exc:
        aviso = f"No se pudo leer el historial de cambios: {exc}"
    return jsonify({"success": True, "semana": semana, "fechas": fechas, "proximos": proximos,
                    "historial": historial, "leido": est["leido"], "aviso": aviso,
                    "ahora": {"motivo": hc.motivo_fuera_de_horario(ahora) or "",
                              "ventana": _horario_texto(hc.ventana_del_dia(ahora.date()))}})


@app.route("/api/horario-contacto", methods=["POST"])
def horario_contacto_guardar():
    """
    Guarda ajustes del horario (Admin, como toda escritura). JSON {cambios: [{tipo: 'dia' |
    'fecha', dia (0-5) | fecha (AAAA-MM-DD), inicio, fin ('HH:MM'), cerrado, quitar, nota}]}.
    quitar = vuelve al máximo legal. Nunca más amplio que el máximo legal.
    """
    import horario_bq
    import horario_contacto as hc
    datos = request.get_json(silent=True) or {}
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    cambios, textos = [], []
    for c in datos.get("cambios") or []:
        quitar, cerrado = bool(c.get("quitar")), bool(c.get("cerrado"))
        inicio, fin = hc.leer_hora(c.get("inicio")), hc.leer_hora(c.get("fin"))
        if c.get("tipo") == "dia":
            try:
                dia_semana = int(c.get("dia"))
            except (TypeError, ValueError):
                dia_semana = -1
            if not 0 <= dia_semana <= 5:
                return jsonify({"success": False, "message": "Día de la semana no válido (lunes a sábado)."}), 400
            clave, nombre = horario_bq.clave_dia(dia_semana), hc._NOMBRES_DIA[dia_semana]
        elif c.get("tipo") == "fecha":
            dia = _pg_dia(c.get("fecha"))
            if dia is None:
                return jsonify({"success": False, "message": "Fecha no válida."}), 400
            if dia < ahora.date() and not quitar:
                return jsonify({"success": False, "message": f"El {dia:%Y-%m-%d} ya pasó."}), 400
            if not quitar and hc.ventana_legal(dia) is None:
                return jsonify({"success": False, "message": f"El {dia:%Y-%m-%d} es domingo o festivo: ese día no se carga."}), 400
            dia_semana, clave, nombre = dia.weekday(), horario_bq.clave_fecha(dia), f"el {dia:%Y-%m-%d}"
        else:
            return jsonify({"success": False, "message": "Cada cambio es de un día de la semana o de una fecha."}), 400
        if not quitar:
            motivo = hc.motivo_ajuste(dia_semana, inicio, fin, cerrado)
            if motivo:
                return jsonify({"success": False, "message": f"{nombre.capitalize()}: {motivo}"}), 400
        cambios.append({"clave": clave, "inicio": None if quitar or cerrado else inicio.strftime("%H:%M"),
                        "fin": None if quitar or cerrado else fin.strftime("%H:%M"), "cerrado": cerrado and not quitar,
                        "quitado": quitar, "nota": " ".join(str(c.get("nota") or "").split())[:300]})
        textos.append(f"{nombre}: " + ("horario legal" if quitar else "cerrado" if cerrado
                                       else f"{inicio:%H:%M}–{fin:%H:%M}"))
    if not cambios:
        return jsonify({"success": False, "message": "No hay cambios."}), 400
    client = bq_client or get_bigquery_client()
    if client is None:
        return jsonify({"success": False, "message": "No se pudo conectar a BigQuery."}), 500
    usuario = registro_logs.usuario_sesion() or ""
    try:
        horario_bq.guardar(client, cambios, usuario)
    except Exception as exc:
        logger.exception("No se pudo guardar el horario de contacto")
        return jsonify({"success": False, "message": f"No se pudo guardar: {exc}"}), 500
    _ivr_reacomodar_por_horario()
    log_activity(f"🕐 Horario de contacto ajustado ({usuario or 'sin sesión'}): {'; '.join(textos)}")
    return jsonify({"success": True, "message": "Horario guardado: " + "; ".join(textos) + "."})


# ---------------------------------------------------------------------------
# Campañas EstaQ: todas las campañas del marcador (de cualquier usuario, no solo
# las cargadas desde aquí), con subir/bajar líneas, pausar/reanudar y borrar.
# ---------------------------------------------------------------------------
IVR_ACCIONES_ESTAQ = {"subir": "subir líneas", "bajar": "bajar líneas", "pausa": None, "borrar": "borrar"}
# Aviso cuando las campañas en ejecución suman más líneas simultáneas que esto.
IVR_LIMITE_LINEAS = 300
IVR_MAX_LINEAS_POR_CLIC = 50


_ivr_operacion_cache = {}  # {ID de campaña: (monotonic, operación)}


def _ivr_operacion_campanas(campanas):
    """Operación de las campañas sin calificación de hoy (pausadas, terminadas o de días
    anteriores): la del Operado_Por__c de la mayoría de los clientes que marcó desde su
    inicio (Campanas_Marcador × intradía, ~0,1 GB). Se guarda 30 minutos."""
    import time as _time
    import informe_marcador as _im
    from google.cloud import bigquery
    ahora = _time.monotonic()
    # Las de tipo Agente (logueo de asesores) no marcan: no tienen filas en Campanas_Marcador y su
    # operación es LOGUEO (_ivr_operacion_por_nombre). Se dejan fuera: su inicio, de hace meses,
    # ensanchaba @desde y la consulta leía 4,9 GB en vez de ~0,1 GB cada 30 min (29/10/2026).
    faltan = [c for c in campanas if c.get("tipo") != "Agente" and not (
        c["id"] in _ivr_operacion_cache and ahora - _ivr_operacion_cache[c["id"]][0] < 1800)]
    if faltan and _ivr_init_bq():
        desde = min((c["inicio"] for c in faltan if c.get("inicio")), default=None) or datetime.now(COLOMBIA_TZ).date().isoformat()
        sql = f"""WITH x AS (
          SELECT m.CodCampanna c, ci.Operado_Por__c o, COUNT(DISTINCT m.Info1) n
          FROM `{PROJECT_ID}.SalesForce.Campanas_Marcador` m
          JOIN `{PROJECT_ID}.Campanas.Campanas_intradia` ci ON ci.Contacto__c = m.Info1
          WHERE m.Fecha BETWEEN @desde AND CURRENT_DATE('America/Bogota') AND m.CodCampanna IN UNNEST(@ids)
          GROUP BY 1, 2)
        SELECT c, ARRAY_AGG(o ORDER BY n DESC LIMIT 1)[OFFSET(0)] o FROM x GROUP BY c"""
        try:
            filas = bq_client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=[
                bigquery.ScalarQueryParameter("desde", "DATE", desde),
                bigquery.ArrayQueryParameter("ids", "STRING", [c["id"] for c in faltan])])).result()
            encontradas = {str(f["c"]): _im.operacion(f["o"]) for f in filas}
            for c in faltan:  # las que no marcaron quedan sin datos (y se vuelven a buscar en 30 min)
                _ivr_operacion_cache[c["id"]] = (ahora, encontradas.get(c["id"]))
        except Exception:
            logger.exception("Campañas EstaQ: no se pudo buscar la operación de las campañas")
    return {c["id"]: (_ivr_operacion_cache.get(c["id"]) or (0, None))[1] for c in campanas}


def _ivr_operacion_por_nombre(c):
    """Última opción (campañas que no han marcado): la operación por la cola destino y el
    nombre. Las de tipo Agente son de logueo de asesores, no marcan: van aparte."""
    import informe_marcador as _im
    if c.get("tipo") == "Agente":
        return "LOGUEO"
    texto = f" {c.get('destino') or ''} {c.get('nombre') or ''} ".upper()
    for palabra, op in (("RBK", "RBK"), ("JUD", "JURIDICO"), ("JURID", "JURIDICO"), ("DIGITAL", "DIGITAL"),
                        ("MANT", "MANTENIMIENTO"), ("RECAUDO", "RECAUDO"), ("MORACERO", "OTROS")):
        if palabra in texto:
            return op
    # "LOCALIZACION SATELITE 3" o la cola "SATÉLITES GENERAL" sin llamadas aún en BigQuery
    # quedaban en SIN DATOS y no salían en la pestaña Satélites (jtortiz 19/11/2026).
    import unicodedata
    if "SATELITE" in unicodedata.normalize("NFD", texto).encode("ascii", "ignore").decode():
        return "SATELITES"
    for operador in _im.SATELITES:
        if operador.replace("_", " ") in texto.replace("_", " ") or operador.replace("_", "") in texto.replace(" ", ""):
            return "SATELITES"
    return None


def _ivr_dia_estaq(filtros):
    """Día que califica En vivo: el último día del filtro si ya pasó (con "ayer" se
    califica ayer, no hoy); sin fechas, o con un día que no ha llegado, hoy."""
    hoy = datetime.now(COLOMBIA_TZ).date()
    desde, hasta, _ = filtros
    fecha = hasta or desde
    return min(datetime.strptime(fecha, "%Y-%m-%d").date(), hoy) if fecha else hoy


def _ivr_calificacion_estaq(dia=None):
    """{ID de campaña: calificación del día} con las reglas del informe del marcador
    (informe_marcador: cada campaña contra las de su tipo; operación = la de la mayoría
    de sus clientes). dia: hoy si no se pasa. Si BigQuery falla devuelve ({}, mensaje)."""
    import informe_marcador as _im
    if not _ivr_init_bq():
        return {}, "No se pudo conectar a BigQuery: sin calificación ni operación."
    ahora = datetime.now(COLOMBIA_TZ)
    try:
        d = _im.obtener_informe(bq_client, dia or ahora.date(), ahora)
    except Exception as exc:
        logger.exception("Campañas EstaQ: no se pudo leer la calificación del marcador")
        return {}, f"Sin calificación del marcador: {exc}"
    salida = {}
    for f in d["filas"]:
        contacto = f["mide"] == "Contacto"
        valor = f["contactabilidad"] if contacto else (f["pct_contestacion"] / 100 if f["pct_contestacion"] is not None else None)
        ref = f["referencia"] if contacto else (f["pct_contestacion_tipo"] / 100 if f["pct_contestacion_tipo"] else None)
        salida[str(f["campana"])] = {
            "operacion": f["operacion"], "grupo": f["tipo"], "mide": f["mide"], "accion": f["accion"],
            "seccion": f["seccion"], "que_hacer": f["que_hacer"], "valor": valor, "referencia": ref,
            "marcados": f["marcados"], "efectivos": f["efectivos"], "acuerdos": f["acuerdos"],
            "positivos_ivr": f["positivos_ivr"], "transferidos": f.get("transferidos") or 0, "activa": f["activa"],
            "llamadas": f.get("llamadas") or 0, "desde": f["desde"], "ultima": f["ultima"],
            "sin_cliente": f.get("sin_cliente", False)}
    return salida, ""
# EstaQ tarda ~15 s en dar el listado: la acción toma los enlaces del último
# listado leído con esos filtros (5 min). Un enlace viejo no hace daño: Pausa=N
# lleva el estado final, no alterna.
IVR_LISTADO_SEGUNDOS = 300
_ivr_listado_cache = {}   # filtros → (monotonic, campañas, hora HH:MM de la lectura)
# En vivo no espera la sesión de EstaQ ocupada (un cargue, el puente, una programación) más de
# esto si tiene un listado de esos filtros de los últimos IVR_LISTADO_VIEJO_SEGUNDOS: usa ese y
# dice de qué hora es (bcrodriguez 24/11/2026: «que cargue más rápido»).
IVR_ESPERA_ESTAQ_SEGUNDOS = 8
IVR_LISTADO_VIEJO_SEGUNDOS = 900
# Última respuesta de En vivo por filtros: la página la pinta al abrir mientras llega la nueva.
IVR_ENVIVO_GUARDADO_SEGUNDOS = 600
_ivr_envivo_guardado = {}  # filtros → (time.time(), respuesta)


def _ivr_listado_estaq(cliente, filtros, usar_cache=True):
    import time as _time
    guardado = _ivr_listado_cache.get(filtros)
    if usar_cache and guardado and _time.monotonic() - guardado[0] < IVR_LISTADO_SEGUNDOS:
        return guardado[1]
    campanas = cliente.campanas_detalle(*filtros)
    _ivr_listado_cache[filtros] = (_time.monotonic(), campanas, datetime.now(COLOMBIA_TZ).strftime("%H:%M"))
    return campanas


def _ivr_listado_en_vivo(filtros):
    """(campañas, hora del listado guardado o None si es de ahora) para En vivo. Toma la sesión de
    EstaQ solo para leer el listado; si está ocupada más de IVR_ESPERA_ESTAQ_SEGUNDOS y hay uno de
    esos filtros de los últimos 15 min, devuelve ese. Sin listado guardado espera como siempre."""
    import time as _time
    from services.estaq_service import EstaqClient
    if not _ESTAQ_EN_USO.acquire(timeout=IVR_ESPERA_ESTAQ_SEGUNDOS):
        guardado = _ivr_listado_cache.get(filtros)
        if guardado and len(guardado) > 2 and _time.monotonic() - guardado[0] < IVR_LISTADO_VIEJO_SEGUNDOS:
            return guardado[1], guardado[2]
        _ESTAQ_EN_USO.acquire()
    try:
        return _ivr_listado_estaq(EstaqClient(), filtros, usar_cache=False), None
    finally:
        _ESTAQ_EN_USO.release()


# ─── Revisión de los predictivos (bcrodriguez 01/12/2026: «que en En vivo aparezca una alerta si algo
# se llega a cargar mal: vueltas siempre 4, remarcado cada 5 minutos y estos estados, para los
# predictivos; solo después de 15 minutos de haber cargado la base»). Reglas en revision_predictivos.py.
# Las vueltas salen del listado; el remarcado y los estados, de la página de edición de EstaQ (~4,5 s
# cada una): se leen en un hilo aparte, una campaña a la vez y soltando la sesión de EstaQ entre una y
# otra (En vivo, las cargas y el resumen de cada campaña pasan en medio). Se guardan: las bien 30 min,
# las mal 2 min (para quitar la alerta poco después de corregirla en EstaQ).
_PRED_CONFIG = {}          # ID → (time.time(), configuración o None, error)
_PRED_VISTOS = {}          # ID → primera vez que En vivo lo vio con registros (None: ya estaba)
_PRED_ULTIMA = {"t": None}  # última lectura del listado de hoy sin filtros
_PRED_HILO = _threading.Lock()
_PRED_MAX_POR_VUELTA = 25


def _pred_leer_configuraciones(ids):
    """Lee de EstaQ la configuración de esos predictivos (solo abre su página de edición; nunca guarda)."""
    import time as _time
    from services.estaq_service import EstaqClient, EstaqError
    if not _PRED_HILO.acquire(blocking=False):
        return
    try:
        cliente = EstaqClient()
        for cid in ids[:_PRED_MAX_POR_VUELTA]:
            if not _ESTAQ_EN_USO.acquire(timeout=10):
                break   # una carga u otra lectura larga: sigue en el próximo refresco de En vivo
            try:
                try:
                    cfg = cliente.configuracion_campana(cid)
                except EstaqError:
                    # Otro login con el mismo usuario cerró esta sesión entre dos campañas: entra de nuevo.
                    cliente.logged_in = False
                    cfg = cliente.configuracion_campana(cid)
                _PRED_CONFIG[cid] = (_time.time(), cfg, "")
            except Exception as exc:
                logger.warning(f"EstaQ: no se pudo leer la configuración del predictivo {cid}: {exc}")
                _PRED_CONFIG[cid] = (_time.time(), None, str(exc))
            finally:
                _ESTAQ_EN_USO.release()
            _time.sleep(1)   # deja pasar a quien espera la sesión
    finally:
        _PRED_HILO.release()


def _pred_revision(campanas, listado_nuevo, sin_filtros):
    """Pone «revision» (revision_predictivos.revisar) en cada predictivo de hoy de la lista, arranca la
    lectura de las configuraciones que falten y devuelve el resumen para En vivo:
    {"reglas", "revisados", "leyendo", "mal": [los que ya deben alertar]}."""
    import time as _time
    import revision_predictivos as _rp
    from database import IvrCargue
    from sqlalchemy import func
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None, microsecond=0)
    hoy = ahora.date().isoformat()
    if len(_PRED_VISTOS) > 5000:
        _PRED_VISTOS.clear()
    if len(_PRED_CONFIG) > 5000:
        _PRED_CONFIG.clear()
    if listado_nuevo and sin_filtros:
        _PRED_ULTIMA["t"] = _rp.anotar_vistos(_PRED_VISTOS, _PRED_ULTIMA["t"], campanas, ahora, hoy)
    revisar = [c for c in campanas if _rp.se_revisa(c, hoy)]
    salida = {"reglas": _rp.reglas(), "revisados": len(revisar), "leyendo": 0, "mal": []}
    if not revisar:
        return salida
    ids = [c["id"] for c in revisar]
    # La base se cargó: el primer cargue de hoy desde este Omnic (IvrCargue, hora Colombia sin zona).
    cargues = dict(db.session.query(IvrCargue.campana_id, func.min(IvrCargue.fecha))
                   .filter(IvrCargue.campana_id.in_(ids), IvrCargue.estado == "cargado",
                           IvrCargue.fecha >= datetime.combine(ahora.date(), datetime.min.time()))
                   .group_by(IvrCargue.campana_id).all())
    for c in revisar:
        leida = _PRED_CONFIG.get(c["id"])
        r = _rp.revisar(c, leida[1] if leida else None, ahora, cargues.get(c["id"]), _PRED_VISTOS.get(c["id"]))
        c["revision"] = r
        salida["leyendo"] += r["estado"] == "leyendo"
        if r["alerta"]:
            salida["mal"].append({**r, "id": c["id"], "nombre": c.get("nombre"), "creador": c.get("creador"),
                                  "estado": c.get("estado"), "operacion": c.get("operacion")})
    faltan = _rp.por_leer(revisar, hoy, _PRED_CONFIG, _time.time())
    if faltan and not _PRED_HILO.locked():
        _threading.Thread(target=_pred_leer_configuraciones, args=(faltan,), daemon=True,
                          name="revision_predictivos").start()
    return salida


def _ivr_filtros_estaq(datos):
    """desde, hasta (AAAA-MM-DD) y estado del listado; ValueError si no sirven."""
    from services.estaq_service import ESTADOS_LISTADO
    desde = (datos.get("desde") or "").strip()
    hasta = (datos.get("hasta") or "").strip() or desde
    estado = str(datos.get("estado") or "").strip()
    for fecha in (desde, hasta):
        if fecha and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fecha):
            raise ValueError("Fechas con formato inválido (AAAA-MM-DD).")
    if desde and hasta < desde:
        raise ValueError("La fecha final es anterior a la inicial.")
    if estado and estado not in ESTADOS_LISTADO:
        raise ValueError(f"Estado no válido: {estado}")
    return desde or None, hasta or None, estado


@app.route("/ivr/campanas-estaq", methods=["GET"])
def ivr_campanas_estaq_pagina():
    from services.estaq_service import ESTADOS_LISTADO
    return render_template("ivr/campanas_estaq.html", estados=ESTADOS_LISTADO)


@app.route("/api/ivr/estaq/campanas", methods=["GET"])
def ivr_estaq_campanas():
    """Listado de EstaQ con detalle; marca las campañas creadas desde el aplicativo.

    Para que cargue rápido (bcrodriguez 24/11/2026):
      - ?guardado=1 devuelve al instante la última respuesta de esos filtros (≤ 10 min) para
        pintar mientras llega la nueva ({"guardado": null} si no hay).
      - La calificación (BigQuery, ~5 s) se lee mientras EstaQ da el listado (~15 s), no después.
      - La sesión de EstaQ se toma solo para el listado (antes, todo el pedido): ver
        _ivr_listado_en_vivo."""
    import time as _time
    from concurrent.futures import ThreadPoolExecutor
    from database import IvrCargue
    from services.estaq_service import EstaqClient, EstaqError, estimar_fin
    try:
        filtros = _ivr_filtros_estaq(request.args)
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    if request.args.get("guardado") == "1":
        g = _ivr_envivo_guardado.get(filtros)
        return jsonify({"success": True, "guardado": g[1] if g and _time.time() - g[0] < IVR_ENVIVO_GUARDADO_SEGUNDOS else None})
    dia = _ivr_dia_estaq(filtros)
    pool = ThreadPoolExecutor(max_workers=1)
    f_cal = pool.submit(_ivr_calificacion_estaq, dia)
    pool.shutdown(wait=False)
    try:
        campanas, hora_listado = _ivr_listado_en_vivo(filtros)
    except EstaqError as exc:
        return jsonify({"success": False, "message": str(exc)}), 502
    except Exception as exc:
        logger.exception("Error leyendo el listado de campañas de EstaQ")
        return jsonify({"success": False, "message": str(exc)}), 500
    ids = [c["id"] for c in campanas]
    del_app = {str(i) for (i,) in db.session.query(IvrCargue.campana_id)
               .filter(IvrCargue.campana_id.in_(ids)).distinct()} if ids else set()
    ahora = datetime.now(COLOMBIA_TZ)
    es_hoy = dia == ahora.date()
    calificacion, aviso = f_cal.result()
    # Sin calificación o cargadas sin Contacto__c (su operación del informe es OTROS
    # por defecto): la operación sale de los clientes marcados o del nombre.
    sin_cal = [c for c in campanas if c["id"] not in calificacion or calificacion[c["id"]]["sin_cliente"]]
    operacion = _ivr_operacion_campanas(sin_cal) if sin_cal else {}
    salida = []
    for c in campanas:
        cal = calificacion.get(c["id"])
        # El pronóstico de fin es del ritmo de hoy: un día pasado no lo lleva.
        fin = estimar_fin(c, (cal or {}).get("marcados") or 0, (cal or {}).get("desde"), (cal or {}).get("ultima"),
                          ahora) if es_hoy else None
        salida.append({**c, "aplicativo": c["id"] in del_app, "calificacion": cal, "fin_estimado": fin,
                       "operacion": (((cal or {}).get("operacion") if not (cal or {}).get("sin_cliente") else None)
                                     or operacion.get(c["id"]) or _ivr_operacion_por_nombre(c)
                                     or (cal or {}).get("operacion") or "SIN DATOS")})
    lineas = sum(c["lineas"] or 0 for c in campanas if c["estado"] == "En ejecución")
    # Predictivos mal configurados (vueltas, remarcado, estados): solo el día de hoy.
    predictivos = None
    if es_hoy:
        try:
            predictivos = _pred_revision(salida, hora_listado is None, not filtros[0] and not filtros[2])
        except Exception:
            logger.exception("En vivo: no se pudo revisar la configuración de los predictivos")
    respuesta = {"success": True, "campanas": salida, "total": len(salida), "aviso_calificacion": aviso,
                 "predictivos": predictivos,
                 "aviso_listado": (f"EstaQ está ocupado (un cargue o el puente): es el listado de las {hora_listado}; "
                                   "se actualiza en el próximo minuto.") if hora_listado else "",
                 "dia": dia.isoformat(), "es_hoy": es_hoy, "hora": hora_listado or ahora.strftime("%H:%M"),
                 "lineas_ejecucion": lineas, "limite_lineas": IVR_LIMITE_LINEAS,
                 "max_lineas_clic": IVR_MAX_LINEAS_POR_CLIC, "estaq_url": EstaqClient().base}
    _ivr_envivo_guardado[filtros] = (_time.time(), respuesta)
    return jsonify(respuesta)


# ─── Alarma de campañas por terminar (jtortiz 11/12/2026: «que donde sea que yo esté, en Ciclo de
# cliente, En vivo o Enviar, me salga una alerta a los 20 o 30 min de que se van a terminar»).
# Sale del mismo pronóstico de En vivo («Termina ~HH:MM», estaq_service.estimar_fin). La alarma de
# todas las páginas (static/omnic/alerta-fin-campanas.js) lee lo último que En vivo calculó sin
# filtros (hoy, todos los estados); si tiene más de IVR_FIN_ALERTA_SEGUNDOS lo vuelve a calcular en
# un hilo aparte (uno a la vez, solo en horario de contacto) y responde ya con lo que hay. Con En vivo
# abierto (relee cada minuto) no agrega lecturas a EstaQ.
IVR_FIN_ALERTA_SEGUNDOS = 180
IVR_FIN_ALERTA_VIEJO_SEGUNDOS = 1800   # un pronóstico más viejo que esto no se muestra
_IVR_FIN_HILO = _threading.Lock()


def _ivr_fin_refrescar():
    """Recalcula En vivo de hoy sin filtros (lo deja en _ivr_envivo_guardado, como si lo abriera la página)."""
    if not _IVR_FIN_HILO.acquire(blocking=False):
        return
    try:
        with app.test_request_context("/api/ivr/estaq/campanas"):
            ivr_estaq_campanas()
    except Exception:
        logger.exception("Alarma de campañas por terminar: no se pudo recalcular En vivo")
    finally:
        _IVR_FIN_HILO.release()


def campanas_por_terminar(respuesta, ahora):
    """Campañas en ejecución con pronóstico de terminar hoy, de la más cercana a la más lejana:
    [{id, nombre, operacion, creador, hora, minutos (desde ahora; negativo = ya debió terminar),
    faltan, lineas}]. respuesta: la de /api/ivr/estaq/campanas."""
    salida = []
    for c in (respuesta or {}).get("campanas") or []:
        f = c.get("fin_estimado") or {}
        hora = str(f.get("hora") or "")
        if f.get("estado") != "hoy" or c.get("estado") != "En ejecución" or not re.fullmatch(r"\d{2}:\d{2}", hora):
            continue
        h, m = int(hora[:2]), int(hora[3:])
        salida.append({"id": str(c.get("id")), "nombre": c.get("nombre") or "", "operacion": c.get("operacion") or "",
                       "creador": c.get("creador") or "", "hora": hora,
                       "minutos": h * 60 + m - (ahora.hour * 60 + ahora.minute),
                       "faltan": f.get("faltan"), "lineas": c.get("lineas") or 0})
    return sorted(salida, key=lambda x: (x["minutos"], x["nombre"]))


@app.route("/api/ivr/estaq/fin-alertas", methods=["GET"])
def ivr_estaq_fin_alertas():
    """Para la alarma de todas las páginas: campañas de hoy con pronóstico de terminar (campanas_por_terminar)."""
    import time as _time
    import horario_contacto as hc
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None)
    try:
        fuera = hc.motivo_fuera_de_horario(ahora) or ""
    except Exception as exc:
        fuera = str(exc)
    guardado = _ivr_envivo_guardado.get((None, None, ""))
    edad = _time.time() - guardado[0] if guardado else None
    viejo = edad is None or edad > IVR_FIN_ALERTA_SEGUNDOS
    if viejo and not fuera and not _IVR_FIN_HILO.locked():
        _threading.Thread(target=_ivr_fin_refrescar, daemon=True, name="alarma_fin_campanas").start()
    respuesta = guardado[1] if guardado and edad <= IVR_FIN_ALERTA_VIEJO_SEGUNDOS else None
    if respuesta and respuesta.get("dia") != ahora.date().isoformat():
        respuesta = None
    return jsonify({"success": True, "campanas": campanas_por_terminar(respuesta, ahora),
                    "hora": (respuesta or {}).get("hora") or "", "actualizando": viejo and not fuera,
                    "fuera_de_horario": fuera, "ahora": ahora.strftime("%H:%M")})


# ---------------------------------------------------------------------------
# Marcador › Positivos: positivos IVR de todas las campañas por operación, como
# Robot › Positivos (ivr_positivos.consultar_positivos_dia). Descargar registra
# los contactos en PositivoIvrEntregado para "Solo no entregados".
# ---------------------------------------------------------------------------

def _ivr_pos_filtros():
    """Filtros de la petición (ValueError si no sirven)."""
    from positivos import normalizar_filtros
    import ivr_positivos as _ip
    hoy = datetime.now(COLOMBIA_TZ).date().isoformat()
    desde = (request.args.get("fecha_desde") or "").strip() or hoy
    hasta = (request.args.get("fecha_hasta") or "").strip() or desde
    desde, hasta, h_desde, h_hasta = normalizar_filtros(desde, hasta, (request.args.get("hora_desde") or "").strip(),
                                                        (request.args.get("hora_hasta") or "").strip())
    tipo = (request.args.get("tipo") or "").strip()
    if tipo and tipo not in _ip.TIPOS_IVR:
        raise ValueError(f"Tipo no válido: {tipo}")
    return {"fecha_desde": desde, "fecha_hasta": hasta, "hora_desde": h_desde, "hora_hasta": h_hasta,
            "campana": re.sub(r"\D", "", request.args.get("campana") or ""),
            "operacion": (request.args.get("operacion") or "").strip(), "tipo": tipo}


def _ivr_pos_entregados(desde, hasta):
    from database import PositivoIvrEntregado
    filas = (db.session.query(PositivoIvrEntregado.fecha_dia, PositivoIvrEntregado.contacto)
             .filter(PositivoIvrEntregado.fecha_dia.between(desde, hasta)).all())
    return {(f, c) for f, c in filas}


def _ivr_pos_ultima_entrega(desde, hasta):
    from database import PositivoIvrEntregado
    from sqlalchemy import func
    q = db.session.query(PositivoIvrEntregado).filter(PositivoIvrEntregado.fecha_dia.between(desde, hasta))
    total = q.count()
    if not total:
        return {"total": 0}
    ultima = q.with_entities(func.max(PositivoIvrEntregado.entregado_en)).scalar()
    return {"total": total, "hora": ultima.strftime("%Y-%m-%d %H:%M") if ultima else "",
            "positivos": q.filter(PositivoIvrEntregado.entregado_en == ultima).count()}


def _ivr_pos_registrar(filas, archivo):
    from database import PositivoIvrEntregado
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert
    if not filas:
        return 0
    ahora = datetime.now(COLOMBIA_TZ).replace(tzinfo=None, microsecond=0)
    for fila in filas:
        fila.update(archivo=archivo, entregado_en=ahora)
    nuevos = 0
    for i in range(0, len(filas), 500):
        res = db.session.execute(sqlite_insert(PositivoIvrEntregado).values(filas[i:i + 500])
                                 .on_conflict_do_nothing(index_elements=["fecha_dia", "contacto"]))
        nuevos += res.rowcount
    db.session.commit()
    return nuevos


# ─── Marcador › Censo (bcrodriguez 30/11/2026: «una pestaña que me diga en tiempo real un censo
# general de todas las campañas y de cómo están quedando tipificadas, solo de Mantenimiento») ─────
# No lee nada nuevo: junta lo que En vivo ya lee. El listado de EstaQ es el último que guardó En vivo
# (o el censo) si tiene menos de CENSO_LISTADO_SEGUNDOS: EstaQ tiene UNA sesión y cada listado la
# ocupa ~15 s, así que dos páginas abiertas no leen dos veces. La calificación de cada campaña viene
# en ese listado (BigQuery, ~30 min de retraso); el resultado de negocio de hoy y los agentes son las
# mismas consultas de En vivo (mismas claves de caché: resultados 5 min, agentes 3 min), y el
# «Resumen de la marcación» de EstaQ va si ya está guardado (_RESUMEN_ESTAQ). La página
# (templates/ivr/censo.html) suma, pide el resumen que falte con /api/ivr/estaq/campanas/<id>/resumen
# (una campaña a la vez, como En vivo) y la tipificación con /api/ivr/tipificacion?campanas=….
CENSO_LISTADO_SEGUNDOS = 55          # hoy: el listado se reusa hasta 55 s
CENSO_LISTADO_PASADO_SEGUNDOS = 600  # un día que ya pasó casi no cambia
CENSO_ESPERA_BQ_SEGUNDOS = 25   # resultados y agentes: si tardan más, salen en el siguiente minuto
CENSO_OPERACIONES = ("MANTENIMIENTO", "DIGITAL", "SATELITES", "RBK", "JURIDICO", "RECAUDO", "OTROS", "SIN DATOS")
CENSO_TODAS = "TODAS"
_CENSO_LISTADO = _threading.Lock()


def _censo_listado(filtros, segundos):
    """(listado de En vivo de esos filtros, aviso). El guardado si tiene menos de `segundos`; si no,
    se lee como En vivo y queda guardado también para En vivo. Dos pedidos del censo nunca leen
    EstaQ a la vez."""
    import time as _time

    def guardado(edad):
        g = _ivr_envivo_guardado.get(filtros)
        return g[1] if g and _time.time() - g[0] < edad else None

    data = guardado(segundos)
    if data:
        return data, ""
    with _CENSO_LISTADO:
        data = guardado(segundos)
        if data:
            return data, ""
        # Las mismas reglas de En vivo (calificación, operación, pronóstico). Lee los mismos
        # desde/hasta de la petición del censo (sin ellos, hoy), así que la clave es la de En vivo.
        resp = ivr_estaq_campanas()
        resp = resp[0] if isinstance(resp, tuple) else resp
        nuevo = resp.get_json(silent=True) or {}
    if nuevo.get("success"):
        return nuevo, ""
    viejo = guardado(IVR_ENVIVO_GUARDADO_SEGUNDOS)
    if viejo:
        return viejo, (f"No se pudo leer EstaQ ahora ({nuevo.get('message') or 'sin respuesta'}): "
                       f"es el listado de las {viejo.get('hora') or '–'}.")
    raise RuntimeError(nuevo.get("message") or "No se pudo leer el listado de EstaQ.")


@app.route("/ivr/censo")
def ivr_censo_pagina():
    return render_template("ivr/censo.html", operacion="MANTENIMIENTO",
                           hoy=datetime.now(COLOMBIA_TZ).date().isoformat())


@app.route("/api/ivr/censo")
def ivr_censo_datos():
    """Las campañas de un día (hoy si no trae desde/hasta, que van como en En vivo) de una operación
    (Mantenimiento por defecto, TODAS = todas menos los logueos) con lo que En vivo sabe de cada una:
    listado y calificación, resultado de negocio, agentes y resumen de EstaQ guardado."""
    import time as _time
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as _Espera
    from campanas_destacadas import familia as _familia
    from dashboard_marcador import obtener_ritmo
    from resultados_marcador import obtener_resultados
    operacion = (request.args.get("operacion") or "MANTENIMIENTO").strip().upper()
    if operacion not in CENSO_OPERACIONES + (CENSO_TODAS,):
        return jsonify({"success": False, "message": f"Operación no válida: {operacion}"}), 400
    try:
        filtros = _ivr_filtros_estaq(request.args)
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    ahora = datetime.now(COLOMBIA_TZ)
    hoy = ahora.date()
    if filtros[0] and filtros[0] != filtros[1]:
        return jsonify({"success": False, "message": "El censo es de un solo día."}), 400
    if filtros[0] and filtros[0] > hoy.isoformat():
        return jsonify({"success": False, "message": "El censo es de hoy o de un día que ya pasó."}), 400
    dia = _ivr_dia_estaq(filtros)
    es_hoy = dia == hoy
    # Resultados y agentes se piden mientras EstaQ da el listado (como En vivo), sin esperarlo.
    f_res = f_rit = None
    if _ivr_init_bq():
        pool = ThreadPoolExecutor(max_workers=2)
        f_res = pool.submit(obtener_resultados, bq_client, dia, dia, hoy, "")
        f_rit = pool.submit(obtener_ritmo, bq_client, dia, ahora.hour * 60 + ahora.minute, es_hoy)
        pool.shutdown(wait=False)
    try:
        listado, aviso_listado = _censo_listado(filtros, CENSO_LISTADO_SEGUNDOS if es_hoy else CENSO_LISTADO_PASADO_SEGUNDOS)
    except Exception as exc:
        logger.warning(f"Censo: no se pudo leer el listado de EstaQ: {exc}")
        return jsonify({"success": False, "message": str(exc)}), 502

    def esperar(futuro, que):
        if futuro is None:
            return None, f"No se pudo inicializar BigQuery para {que}."
        try:
            return futuro.result(timeout=CENSO_ESPERA_BQ_SEGUNDOS), ""
        except _Espera:   # sigue calculando en su hilo y queda en caché para el siguiente minuto
            return None, f"Calculando {que}: sale en el próximo minuto."
        except Exception as exc:
            logger.warning(f"Censo: no se pudo leer {que}: {exc}")
            return None, f"No se pudieron leer {que}: {exc}"

    res, aviso_res = esperar(f_res, "contactos y acuerdos")
    rit, aviso_rit = esperar(f_rit, "los agentes")
    por_campana = (res or {}).get("por_campana") or {}
    agentes = {str(x.get("campana_id")): x for x in ((rit or {}).get("por_campana") or [])}
    campos_r = ("contactos", "recontactos", "nuevos", "acuerdos", "valor_acuerdos", "clientes_recaudo", "recaudo")
    campos_q = ("llamadas", "marcados", "transferidos", "positivos_ivr", "efectivos", "acuerdos", "valor",
                "referencia", "mide", "accion", "grupo", "activa", "sin_cliente")
    campos_c = ("id", "nombre", "tipo", "modo", "destino", "estado", "duracion", "horario", "inicio", "fin",
                "lineas", "reintentos", "progreso", "fin_estimado", "creador", "aplicativo")
    campanas, conteo = [], {}
    for c in listado.get("campanas") or []:
        op = c.get("operacion") or "SIN DATOS"
        if op == "LOGUEO":
            continue
        # Las que En vivo muestra: con llamadas del día en BigQuery u (hoy) marcando ahora.
        if c.get("calificacion") or (es_hoy and c.get("estado") == "En ejecución"):
            conteo[op] = conteo.get(op, 0) + 1
        if operacion != CENSO_TODAS and op != operacion:
            continue
        cid = str(c.get("id"))
        q, r, z, a = c.get("calificacion"), por_campana.get(cid), _RESUMEN_ESTAQ.get(cid), agentes.get(cid)
        campanas.append({
            **{k: c.get(k) for k in campos_c}, "operacion": op, "familia": _familia(c.get("nombre") or ""),
            "calificacion": {k: q.get(k) for k in campos_q} if q else None,
            # Con los resultados leídos, la campaña que no aparece no trajo nada (ceros, como En vivo).
            "resultado": {k: (r or {}).get(k) or 0 for k in campos_r} if res is not None else None,
            # El resumen de EstaQ es el estado de AHORA de cada registro: solo vale para hoy.
            "resumen": {**z[1], "hora": z[2], "edad_seg": round(_time.time() - z[0])} if es_hoy and z and z[1] else None,
            "agentes": {"agentes": a.get("agentes") or 0, "agentes_30": a.get("agentes_30") or 0} if a else None,
        })
    total_empresa = (res or {}).get("empresa") or {}
    empresa = ({k: v for k, v in total_empresa.items() if k != "por_operacion"} if operacion == CENSO_TODAS
               else (total_empresa.get("por_operacion") or {}).get(operacion)) or None
    return jsonify({
        "success": True, "operacion": operacion, "dia": dia.isoformat(), "es_hoy": es_hoy,
        "hora": ahora.strftime("%H:%M"), "conteo_operaciones": conteo,
        "hora_listado": listado.get("hora"), "aviso_listado": aviso_listado or listado.get("aviso_listado") or "",
        "aviso_calificacion": listado.get("aviso_calificacion") or "",
        "resultados_listos": res is not None, "aviso_resultados": aviso_res,
        "agentes_listos": rit is not None, "aviso_agentes": aviso_rit,
        "empresa": empresa, "campanas": campanas,
    })


# ─── Marcador › Seguimiento de procesos (seguimiento_procesos.py, jtortiz 03/12/2026) ─────────────
# Tres gráficas hora a hora: clics de SMS (Omnic_SMS), «Efectiva Audio 1» del IVR por fecha × hora y
# contacto / acuerdo / cierre (recaudo) por agente × hora. Las campañas salen del listado de En vivo
# con sus mismos filtros (el guardado si es reciente, como el Censo: EstaQ tiene UNA sesión); la página
# filtra tipo, calificación, creada por y búsqueda y manda los IDs. Agentes lee ~2 GB: solo al buscar.

def _seguimiento_periodo():
    """(desde, hasta, hoy) de los filtros de En vivo (sin fechas = hoy) o ValueError."""
    import seguimiento_procesos as _sp
    hoy = datetime.now(COLOMBIA_TZ).date()
    desde, hasta, _ = _ivr_filtros_estaq(request.args)
    desde = datetime.strptime(desde, "%Y-%m-%d").date() if desde else hoy
    hasta = min(datetime.strptime(hasta, "%Y-%m-%d").date() if hasta else desde, hoy)
    _sp.validar_periodo(desde, hasta, hoy)
    return desde, hasta, hoy


def _seguimiento_alcance():
    from tipificacion_marcador import Alcance
    lista = [c for c in (request.args.get("campanas") or "").split(",") if c.strip()]
    return Alcance(lista)


@app.route("/ivr/seguimiento")
def ivr_seguimiento_pagina():
    from services.estaq_service import ESTADOS_LISTADO
    return render_template("ivr/seguimiento.html", estados=ESTADOS_LISTADO)


@app.route("/api/ivr/seguimiento/campanas")
def ivr_seguimiento_campanas():
    """Las campañas de En vivo con esos filtros (día, estado), solo lo que la página necesita."""
    try:
        filtros = _ivr_filtros_estaq(request.args)
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    es_hoy = _ivr_dia_estaq(filtros) == datetime.now(COLOMBIA_TZ).date()
    try:
        listado, aviso = _censo_listado(filtros, CENSO_LISTADO_SEGUNDOS if es_hoy else CENSO_LISTADO_PASADO_SEGUNDOS)
    except Exception as exc:
        logger.warning(f"Seguimiento: no se pudo leer el listado de EstaQ: {exc}")
        return jsonify({"success": False, "message": str(exc)}), 502
    campos = ("id", "nombre", "tipo", "creador", "operacion", "estado")
    campanas = [{k: c.get(k) for k in campos}
                for c in listado.get("campanas") or [] if c.get("operacion") != "LOGUEO"]
    return jsonify({"success": True, "campanas": campanas, "dia": listado.get("dia"), "es_hoy": listado.get("es_hoy"),
                    "hora": listado.get("hora"), "aviso": aviso or listado.get("aviso_listado") or ""})


def _seguimiento_responder(nombre, leer):
    try:
        desde, hasta, hoy = _seguimiento_periodo()
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    try:
        return jsonify({"success": True, **leer(desde, hasta, hoy, request.args.get("refrescar") == "1")})
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        logger.exception(f"Seguimiento: error leyendo {nombre}")
        return jsonify({"success": False, "message": str(exc)}), 500


@app.route("/api/ivr/seguimiento/sms")
def ivr_seguimiento_sms():
    import seguimiento_procesos as _sp
    return _seguimiento_responder("los clics de SMS", lambda d, h, hoy, r: _sp.obtener_sms(
        bq_client, d, h, hoy, buscar=request.args.get("buscar") or "", refrescar=r))


@app.route("/api/ivr/seguimiento/ivr")
def ivr_seguimiento_ivr():
    import seguimiento_procesos as _sp
    return _seguimiento_responder("el IVR", lambda d, h, hoy, r: _sp.obtener_ivr(
        bq_client, _seguimiento_alcance(), d, h, hoy, refrescar=r))


@app.route("/api/ivr/seguimiento/agentes")
def ivr_seguimiento_agentes():
    import seguimiento_procesos as _sp
    return _seguimiento_responder("los agentes", lambda d, h, hoy, r: _sp.obtener_agentes(
        bq_client, _seguimiento_alcance(), d, h, hoy, refrescar=r))


@app.route("/api/ivr/seguimiento/agentes/excel")
def ivr_seguimiento_agentes_excel():
    """Excel de Agentes (jtortiz 09/12/2026): los mismos datos de la página (misma lectura guardada, no
    vuelve a leer BigQuery si ya se leyó), con resumen por agente, agente × hora y detalle."""
    import seguimiento_procesos as _sp
    try:
        desde, hasta, hoy = _seguimiento_periodo()
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    alcance = _seguimiento_alcance()
    # Un Excel por parte de la página: «agentes» (contacto, acuerdo y cierre) u «hora» (Agente × hora).
    parte = request.args.get("parte") or "agentes"
    if parte not in _sp.PARTES_EXCEL:
        return jsonify({"success": False, "message": f"Parte de Excel no válida: {parte}"}), 400
    try:
        datos = _sp.obtener_agentes(bq_client, alcance, desde, hasta, hoy)
        contenido = _sp.excel_agentes(datos, [c for c in (request.args.get("campanas") or "").split(",") if c.strip()],
                                      parte=parte, metrica=request.args.get("metrica") or "contactos")
    except Exception as exc:
        logger.exception("Seguimiento: error armando el Excel de agentes")
        return jsonify({"success": False, "message": str(exc)}), 500
    periodo = desde.strftime("%d-%m") + ("" if hasta == desde else "_a_" + hasta.strftime("%d-%m"))
    nombre = "Agentes_contacto_acuerdo_cierre" if parte == "agentes" else "Agente_x_hora"
    return send_file(io.BytesIO(contenido), as_attachment=True, download_name=f"{nombre}_{periodo}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# Reimpacto (jtortiz 09/12/2026): bases que salen de lo que se ve en Seguimiento (acuerdo sin pago,
# Efectiva Audio 1 sin asesor, clic en SMS sin contacto) y van a Marcador › Enviar ya armadas
# (/ivr/campanas?reimpacto=<tipo>&…, como «Cargar en un Predictivo» de Tipificación). ~1,2 GB cada una:
# solo con el botón. Ver seguimiento_procesos.REIMPACTOS.
@app.route("/api/ivr/seguimiento/reimpacto")
def ivr_seguimiento_reimpacto():
    """Cuántos clientes quedan en ese reimpacto y por qué salieron los demás."""
    import seguimiento_procesos as _sp
    return _seguimiento_responder("el reimpacto", lambda d, h, hoy, r: _sp.obtener_reimpacto(
        bq_client, request.args.get("tipo") or "", _seguimiento_alcance(), d, h, hoy,
        buscar=request.args.get("buscar") or "", refrescar=r))


@app.route("/api/ivr/seguimiento/reimpacto/consulta")
def ivr_seguimiento_reimpacto_consulta():
    """La consulta del reimpacto para Marcador › Enviar (Contacto__c, tel1, tel2 de los que quedan).
    Solo arma el texto (acuerdo sin pago usa la lectura de agentes ya guardada)."""
    import seguimiento_procesos as _sp

    def armar(desde, hasta, hoy, _refrescar):
        tipo = request.args.get("tipo") or ""
        sql = _sp.sql_reimpacto(bq_client, tipo, _seguimiento_alcance(), desde, hasta, hoy,
                                buscar=request.args.get("buscar") or "")
        log_activity(f"🔁 Reimpacto «{_sp.REIMPACTOS[tipo]['titulo']}» llevado a Enviar")
        return {"sql": _sp.sql_reimpacto_enviar(sql), "nombre": _sp._nombre_reimpacto(tipo, hasta),
                "titulo": _sp.REIMPACTOS[tipo]["titulo"]}
    return _seguimiento_responder("la consulta del reimpacto", armar)


@app.route("/api/ivr/seguimiento/reimpacto/excel")
def ivr_seguimiento_reimpacto_excel():
    """Excel del reimpacto (jtortiz 09/12/2026): los clientes con su operación (listos y los que salieron,
    con el motivo). Usa la misma lectura guardada del «Contar clientes»: no vuelve a leer BigQuery."""
    import seguimiento_procesos as _sp
    try:
        desde, hasta, hoy = _seguimiento_periodo()
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    tipo = request.args.get("tipo") or ""
    if tipo not in _sp.REIMPACTOS:
        return jsonify({"success": False, "message": f"Reimpacto no válido: {tipo}"}), 400
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    periodo = desde.strftime("%d-%m") + ("" if hasta == desde else "_a_" + hasta.strftime("%d-%m"))
    try:
        leido = _sp._filas_reimpacto(bq_client, tipo, _seguimiento_alcance(), desde, hasta, hoy,
                                     buscar=request.args.get("buscar") or "")
        contenido = _sp.excel_reimpacto(tipo, leido["filas"], periodo.replace("_", " ").replace("-", "/"),
                                        leido["leido"])
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        logger.exception("Seguimiento: error armando el Excel del reimpacto")
        return jsonify({"success": False, "message": str(exc)}), 500
    nombre = _sp.REIMPACTOS[tipo]["nombre"].replace(" ", "_")
    return send_file(io.BytesIO(contenido), as_attachment=True, download_name=f"{nombre}_{periodo}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ─── Marcador › Destacadas (campanas_destacadas.py, bcrodriguez 27/11/2026) ───────────────────
# El archivo de las campañas del marcador día por día (qué trajo cada una, sus clientes, el tiempo
# hablado y las tipificaciones) para comparar estrategias. Lee Temporal.Omnic_Campanas_Destacadas;
# guardar un rango es POST (solo Admin, como toda escritura nueva).

def _destacadas_fechas():
    hoy = datetime.now(COLOMBIA_TZ).date()
    try:
        hasta = datetime.strptime(request.args.get("hasta") or "", "%Y-%m-%d").date()
    except ValueError:
        hasta = hoy
    try:
        desde = datetime.strptime(request.args.get("desde") or "", "%Y-%m-%d").date()
    except ValueError:
        desde = hasta - timedelta(days=13)
    return desde, hasta, hoy


@app.route("/ivr/destacadas")
def destacadas_pagina():
    return render_template("ivr/destacadas.html", hoy=datetime.now(COLOMBIA_TZ).date().isoformat())


@app.route("/api/ivr/destacadas")
def destacadas_datos():
    import campanas_destacadas as _cd
    desde, hasta, hoy = _destacadas_fechas()
    if hasta < desde:
        return jsonify({"success": False, "message": "La fecha final es anterior a la inicial."}), 400
    if (hasta - desde).days + 1 > _cd.MAX_DIAS_LEER:
        return jsonify({"success": False, "message": f"Máximo {_cd.MAX_DIAS_LEER} días."}), 400
    try:
        filas = _cd.leer(get_bigquery_client(), desde, hasta)
    except Exception as e:
        logger.exception("Destacadas: no se pudieron leer las campañas guardadas")
        return jsonify({"success": False, "message": f"No se pudieron leer las campañas guardadas: {e}"}), 500
    operacion = (request.args.get("operacion") or "").strip().upper()
    vista = [f for f in filas if not operacion or f.get("operacion") == operacion]
    return jsonify({"success": True, "desde": desde.isoformat(), "hasta": hasta.isoformat(), "operacion": operacion,
                    "operaciones": sorted({f.get("operacion") or "OTROS" for f in filas}),
                    "dias_guardados": sorted({f["fecha"] for f in filas}, reverse=True),
                    "campanas": [_cd.sin_segmentos(f) for f in vista], "podio": _cd.podio(vista),
                    "familias": _cd.familias(vista), "total": _cd.sumar(vista),
                    "promedio_operacion": _cd.promedio_operacion(filas),
                    "min_registros": _cd.MIN_REGISTROS_PODIO, "estado": _cd.ESTADO})


def _destacadas_filtros_clientes():
    """Periodo, filtros de la lista de campañas y condiciones (cond_<dimensión>=valor) para la tabla
    de clientes de Destacadas."""
    import campanas_destacadas as _cd
    desde, hasta, hoy = _destacadas_fechas()
    if hasta < desde or (hasta - desde).days + 1 > _cd.MAX_DIAS_LEER:
        raise ValueError("Rango de fechas inválido.")
    filtros = {"desde": desde, "hasta": hasta, "buscar": (request.args.get("buscar") or "").strip(),
               "operacion": (request.args.get("operacion") or "").strip().upper(),
               **{k: (request.args.get(k) or "").strip() for k in ("tipo", "familia", "fecha", "campana_id")}}
    try:
        filtros["minimo"] = max(0, int(request.args.get("minimo") or 0))
    except ValueError:
        filtros["minimo"] = 0
    condiciones = {d: request.args.get("cond_" + d) for d in _cd.DIMENSIONES if request.args.get("cond_" + d)}
    return filtros, condiciones


@app.route("/api/ivr/destacadas/detalle")
def destacadas_detalle():
    """Entrar en un grupo: los clientes que cumplen las condiciones (p. ej. saldo 5–10 M) repartidos
    por cada característica con lo que pasó con ellos. Con una campaña, también el mismo grupo en
    toda su operación ese día (para comparar)."""
    import campanas_destacadas as _cd
    try:
        filtros, condiciones = _destacadas_filtros_clientes()
        client = get_bigquery_client()
        if request.args.get("por_campana"):
            return jsonify({"success": True, "condiciones": condiciones,
                            "campanas": _cd.campanas_clientes(client, filtros, condiciones)})
        datos = _cd.detalle_clientes(client, filtros, condiciones)
        ref = None
        if filtros.get("campana_id") and filtros.get("fecha") and request.args.get("operacion_ref"):
            f_ref = {"desde": filtros["desde"], "hasta": filtros["hasta"], "fecha": filtros["fecha"],
                     "operacion": request.args.get("operacion_ref").strip().upper()}
            ref = _cd.detalle_clientes(client, f_ref, condiciones)["segmentos"]
    except ValueError as e:
        return jsonify({"success": False, "message": str(e)}), 400
    except Exception as e:
        logger.exception("Destacadas: no se pudo leer el detalle de clientes")
        return jsonify({"success": False, "message": f"No se pudo leer el detalle: {e}"}), 500
    return jsonify({"success": True, "condiciones": condiciones, **datos, "referencia": ref})


@app.route("/api/ivr/destacadas/clientes.csv")
def destacadas_clientes_csv():
    """Los clientes del grupo elegido (CSV ; con BOM) para armar una base; se registra como descarga."""
    import csv
    import campanas_destacadas as _cd
    try:
        filtros, condiciones = _destacadas_filtros_clientes()
        filas = _cd.clientes_descarga(get_bigquery_client(), filtros, condiciones, (request.args.get("resultado") or "").strip())
    except ValueError as e:
        return jsonify({"success": False, "message": str(e)}), 400
    except Exception as e:
        logger.exception("Destacadas: no se pudo descargar los clientes")
        return jsonify({"success": False, "message": f"No se pudo descargar: {e}"}), 500
    salida = io.StringIO()
    salida.write("\ufeff")
    escritor = csv.writer(salida, delimiter=";")
    escritor.writerow([t for _, t in _cd.COLUMNAS_DESCARGA])
    for f in filas:
        escritor.writerow([f.get(c) if f.get(c) is not None else "" for c, _ in _cd.COLUMNAS_DESCARGA])
    nombre = "destacadas_clientes_" + "_".join(str(v) for v in [filtros.get("campana_id") or filtros.get("operacion") or "todas",
                                                                  *condiciones.values()])
    nombre = re.sub(r"[^\w\-]+", "_", nombre)[:120] + ".csv"
    return send_file(io.BytesIO(salida.getvalue().encode("utf-8")), as_attachment=True, download_name=nombre, mimetype="text/csv")


@app.route("/api/ivr/destacadas/guardar", methods=["POST"])
def destacadas_guardar():
    import campanas_destacadas as _cd
    datos = request.get_json(silent=True) or {}
    try:
        desde = datetime.strptime(datos.get("desde") or "", "%Y-%m-%d").date()
        hasta = datetime.strptime(datos.get("hasta") or datos.get("desde") or "", "%Y-%m-%d").date()
    except ValueError:
        return jsonify({"success": False, "message": "Fechas inválidas (AAAA-MM-DD)."}), 400
    from flask import g
    usuario = getattr(getattr(g, "usuario", None), "usuario", "") or ""
    try:
        estado = _cd.guardar_rango(get_bigquery_client(), desde, hasta, datetime.now(COLOMBIA_TZ).date(), usuario)
    except (ValueError, RuntimeError) as e:
        return jsonify({"success": False, "message": str(e)}), 400
    log_task(f"⭐ Destacadas: guardando {len(estado['faltan'])} día(s) del {desde:%d/%m} al {hasta:%d/%m} ({usuario})")
    return jsonify({"success": True, "estado": estado})


@app.route("/api/ivr/destacadas/estado")
def destacadas_estado():
    import campanas_destacadas as _cd
    return jsonify({"success": True, "estado": _cd.ESTADO})


def _destacadas_programado(cual: str):
    """19:45 guarda el día en curso; 07:15 rehace el día hábil anterior (gestiones y pagos tardíos).
    Solo si config.json campanas_destacadas.activo (una sola copia de Omnic: cada día pesa ~8 GB)."""
    if not ((CONFIG or load_config()).get("campanas_destacadas") or {}).get("activo"):
        return
    import campanas_destacadas as _cd
    hoy = datetime.now(COLOMBIA_TZ).date()
    dia = hoy if cual == "hoy" else _cd.dia_anterior_habil(hoy)
    try:
        t0 = time.time()
        n = _cd.guardar_dia(get_bigquery_client(), dia, hoy, "automático")
        log_task(f"⭐ Destacadas: {n} campañas del {dia:%d/%m} guardadas ({time.time() - t0:.0f} s)")
    except Exception as e:
        logger.exception(f"Destacadas: no se pudo guardar el {dia}: {e}")


scheduler.add_job(_destacadas_programado, args=["hoy"],
                  trigger=CronTrigger(day_of_week="mon-sat", hour=19, minute=45, timezone=COLOMBIA_TZ),
                  id="destacadas_hoy", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=3600)
scheduler.add_job(_destacadas_programado, args=["ayer"],
                  trigger=CronTrigger(day_of_week="mon-sat", hour=7, minute=15, timezone=COLOMBIA_TZ),
                  id="destacadas_ayer", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=3600)


# ─── Performance › Retención del contacto (retencion_contacto.py, bcrodriguez 29/11/2026) ─────────
# De los clientes contactados en un mes, cuántos volvieron a tener contacto cada mes siguiente y qué
# pasó con los que no (salió de la cartera, operador no gestionable, tercero, no contesta, solo
# marcado, nadie lo intentó). Lee Temporal.Omnic_Retencion_Contacto; el mes en curso se rehace en
# segundo plano si tiene más de 1 hora (nunca en la copia de prueba).

@app.route("/contacto/retencion")
def contacto_retencion_pagina():
    return render_template("contacto/retencion.html")


def _retencion_args():
    return {k: (request.args.get(k) or "").strip() for k in ("grupo", "operador", "estado")}


@app.route("/api/contacto/retencion")
def contacto_retencion_datos():
    import retencion_contacto as _rc
    hoy = datetime.now(COLOMBIA_TZ).date()
    try:
        client = get_bigquery_client()
        estado = _rc.actualizar(client, hoy)
        if request.args.get("refrescar"):
            _rc._CACHE.clear()
        datos = _rc.matriz(client, hoy, (request.args.get("operador") or "").strip())
        guardados = _rc.meses_guardados(client)
    except Exception as e:
        logger.exception("Retención del contacto: no se pudo leer")
        return jsonify({"success": False, "message": f"No se pudo leer la retención: {e}"}), 500
    return jsonify({"success": True, "hoy": hoy.isoformat(), "mes_actual": _rc.ct.mes_de(hoy), **datos,
                    "estados": list(_rc.ESTADOS), "nombre_estado": _rc.NOMBRE_ESTADO, "gestionables": list(_rc.GESTIONABLES),
                    "dimensiones": {k: v[0] for k, v in _rc.DIMENSIONES.items()},
                    "guardados": {m: g.strftime("%d/%m %H:%M") for m, g in guardados.items()},
                    "estado": {k: estado.get(k) for k in ("corriendo", "faltan", "hechos", "error", "inicio")}})


@app.route("/api/contacto/retencion/celda")
def contacto_retencion_celda():
    """Una celda origen → destino partida por cada característica y lo que pasó con los clientes."""
    import retencion_contacto as _rc
    a = _retencion_args()
    try:
        origen, destino = request.args["origen"], request.args["destino"]
        datos = _rc.celda(get_bigquery_client(), origen, destino, a["grupo"], a["operador"], a["estado"])
    except (KeyError, ValueError) as e:
        return jsonify({"success": False, "message": f"Parámetros inválidos: {e}"}), 400
    except Exception as e:
        logger.exception("Retención del contacto: no se pudo leer la celda")
        return jsonify({"success": False, "message": f"No se pudo leer el detalle: {e}"}), 500
    return jsonify({"success": True, "origen": origen, "destino": destino, "dimensiones": datos})


@app.route("/api/contacto/retencion/clientes.xlsx")
def contacto_retencion_excel():
    """Los clientes de una celda (con su última tipificación, gestiones, barridos, acuerdo y pago) en
    Excel; se registra como descarga. Sin teléfonos."""
    import retencion_contacto as _rc
    a = _retencion_args()
    try:
        origen, destino = request.args["origen"], request.args["destino"]
        contenido = _rc.descarga(get_bigquery_client(), origen, destino, a["grupo"], a["operador"], a["estado"])
    except (KeyError, ValueError) as e:
        return jsonify({"success": False, "message": f"Parámetros inválidos: {e}"}), 400
    except Exception as e:
        logger.exception("Retención del contacto: no se pudo descargar")
        return jsonify({"success": False, "message": f"No se pudo descargar: {e}"}), 500
    nombre = re.sub(r"[^\w\-]+", "_", "_".join(x for x in ["retencion", origen, "a", destino, a["grupo"], a["operador"], a["estado"]] if x))
    return send_file(io.BytesIO(contenido), as_attachment=True, download_name=nombre[:120] + ".xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.route("/ivr/positivos")
def ivr_positivos_pagina():
    import ivr_positivos as _ip
    return render_template("ivr/positivos.html", grupos=_ip.grupos_ivr(), tipos=_ip.TIPOS_IVR,
                           fecha_hoy=datetime.now(COLOMBIA_TZ).date().isoformat(),
                           max_campanas=_ip.MAX_CAMPANAS_COLOR)


@app.route("/api/ivr/positivos/campanas")
def ivr_positivos_campanas():
    import ivr_positivos as _ip
    try:
        f = _ivr_pos_filtros()
        if not _ivr_init_bq():
            raise RuntimeError("No se pudo conectar a BigQuery.")
        return jsonify({"success": True, "campanas": _ip.listar_campanas_dia(bq_client, f["fecha_desde"], f["fecha_hasta"])})
    except ValueError as e:
        return jsonify({"success": False, "message": str(e)}), 400
    except Exception as e:
        logger.exception("Positivos IVR: no se pudieron listar las campañas")
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/ivr/positivos/resumen")
def ivr_positivos_resumen():
    import ivr_positivos as _ip
    try:
        f = _ivr_pos_filtros()
    except ValueError as e:
        return jsonify({"success": False, "message": str(e)}), 400
    try:
        if not _ivr_init_bq():
            raise RuntimeError("No se pudo conectar a BigQuery.")
        df = _ip.consultar_positivos_dia(bq_client, usar_cache=request.args.get("refrescar") != "1", **f)
        # Las operaciones del filtro salen de todos los positivos del rango (sin el filtro de operación).
        todos = df if not f["operacion"] else _ip.consultar_positivos_dia(bq_client, **{**f, "operacion": ""})
        ocultos = 0
        if request.args.get("solo_nuevos") == "1":
            df, ocultos = _ip.quitar_entregados_ivr(df, _ivr_pos_entregados(f["fecha_desde"], f["fecha_hasta"]))
        return jsonify({
            "success": True, "total": int(len(df)), "ocultos": ocultos,
            "interactuo": int((df["Positivo"] == _ip.dm.INTERACTUO).sum()) if len(df) else 0,
            "ultima_entrega": _ivr_pos_ultima_entrega(f["fecha_desde"], f["fecha_hasta"]),
            "grupos": _ip.resumen_por_grupo_ivr(df), "por_campana": _ip.resumen_por_campana(df),
            "operaciones": _ip.operaciones_de(todos), "sin_operacion": _ip.SIN_OPERACION,
            "ultima_llamada": _ip.ultima_llamada_ivr(bq_client, f["fecha_hasta"]),
            "fecha_hasta": f["fecha_hasta"], "consultado": datetime.now(COLOMBIA_TZ).strftime("%H:%M:%S"),
        })
    except Exception as e:
        logger.exception("Positivos IVR: error consultando")
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/ivr/positivos/descargar")
def ivr_positivos_descargar():
    import ivr_positivos as _ip
    try:
        f = _ivr_pos_filtros()
    except ValueError as e:
        return jsonify({"success": False, "message": str(e)}), 400
    grupo = (request.args.get("grupo") or "TODOS").strip().upper()
    if grupo != "TODOS" and grupo not in _ip.grupos_ivr():
        return jsonify({"success": False, "message": f"Grupo no válido: {grupo}"}), 400
    solo_nuevos = request.args.get("solo_nuevos") == "1"
    etiqueta = _ip.etiqueta_archivo_ivr(f["fecha_desde"], f["fecha_hasta"], f["hora_desde"], f["hora_hasta"],
                                        f["campana"], f["operacion"], f["tipo"]) + ("_nuevos" if solo_nuevos else "")
    archivo = f"Positivos_IVR_{etiqueta}.zip" if grupo == "TODOS" else _ip.nombre_archivo_ivr(etiqueta, grupo)
    try:
        if not _ivr_init_bq():
            raise RuntimeError("No se pudo conectar a BigQuery.")
        df = _ip.consultar_positivos_dia(bq_client, **f)
        if solo_nuevos:
            df, _ = _ip.quitar_entregados_ivr(df, _ivr_pos_entregados(f["fecha_desde"], f["fecha_hasta"]))
        # Descargar es entregar: quedan registrados para no repetirlos.
        nuevos = _ivr_pos_registrar(_ip.filas_entrega_ivr(df, grupo), archivo)
        log_task(f"📤 Positivos IVR: descargado {archivo} ({nuevos} contactos marcados como entregados)")
    except Exception as e:
        db.session.rollback()
        logger.exception("Positivos IVR: error descargando")
        return jsonify({"success": False, "message": str(e)}), 500
    if grupo == "TODOS":
        return send_file(_ip.zip_grupos_ivr(df, etiqueta), as_attachment=True, download_name=archivo,
                         mimetype="application/zip")
    return send_file(_ip.excel_grupo_ivr(df, grupo), as_attachment=True, download_name=archivo,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# «Resumen de la marcación» de EstaQ por campaña para En vivo (jtortiz 18/11/2026): se reusa
# este tiempo; la página pide una campaña a la vez y solo las que están marcando.
_RESUMEN_ESTAQ = {}
_RESUMEN_ESTAQ_SEGUNDOS = 120


@app.route("/api/ivr/estaq/campanas/<campana_id>/resumen", methods=["GET"])
def ivr_estaq_campana_resumen(campana_id):
    """Procesado, contestado, no contestado, no marcado, contactabilidad (contestado ÷
    procesado) y desglose por estado de una campaña, en vivo desde EstaQ
    (estaq_service.leer_resumen_marcacion). Si EstaQ está ocupado (una carga o una
    programación), responde ocupado y la página vuelve a intentar en el siguiente ciclo."""
    from services.estaq_service import EstaqClient
    campana_id = re.sub(r"\D", "", campana_id or "")
    if not campana_id:
        return jsonify({"success": False, "message": "Campaña no válida."}), 400
    guardado = _RESUMEN_ESTAQ.get(campana_id)
    if guardado and time.time() - guardado[0] < _RESUMEN_ESTAQ_SEGUNDOS:
        return jsonify({"success": True, "resumen": guardado[1], "hora": guardado[2]})
    if not _ESTAQ_EN_USO.acquire(timeout=20):
        return jsonify({"success": False, "ocupado": True,
                        "message": "EstaQ está ocupado con una carga; se vuelve a intentar."}), 503
    try:
        resumen = EstaqClient().resumen_marcacion(campana_id)
    except Exception as exc:
        logger.warning(f"EstaQ: no se pudo leer el resumen de la campaña {campana_id}: {exc}")
        return jsonify({"success": False, "message": str(exc)}), 502
    finally:
        _ESTAQ_EN_USO.release()
    hora = datetime.now(COLOMBIA_TZ).strftime("%H:%M")
    _RESUMEN_ESTAQ[campana_id] = (time.time(), resumen, hora)
    return jsonify({"success": True, "resumen": resumen, "hora": hora})


@app.route("/api/ivr/estaq/campanas/<campana_id>/positivos", methods=["GET"])
def ivr_estaq_campana_positivos(campana_id):
    """Excel con los positivos de una campaña de EstaQ (de cualquier usuario), leídos de
    SalesForce.Campanas_Marcador desde ?desde=AAAA-MM-DD (el inicio de la campaña)."""
    from ivr_positivos import consultar_positivos_ivr
    campana_id = re.sub(r"\D", "", campana_id or "")
    try:
        desde = datetime.strptime(request.args.get("desde") or "", "%Y-%m-%d").date()
    except ValueError:
        desde = datetime.now(COLOMBIA_TZ).date()
    if not campana_id:
        return jsonify({"success": False, "message": "Campaña no válida."}), 400
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    try:
        positivos = consultar_positivos_ivr(bq_client, campana_id, desde)
    except Exception as exc:
        logger.exception("Error consultando positivos de una campaña EstaQ")
        return jsonify({"success": False, "message": str(exc)}), 500
    columnas = ["Contacto__c", "telefono_1", "Nombre", "Operado_Por__c", "positivo", "resultado"]
    bio = io.BytesIO()
    with pd.ExcelWriter(bio, engine="openpyxl") as writer:
        pd.DataFrame(positivos, columns=columnas).to_excel(writer, sheet_name="Positivos", index=False)
    bio.seek(0)
    nombre = _safe_filename(request.args.get("nombre") or "")[:60]
    log_task(f"📥 EstaQ: positivos de la campaña #{campana_id} descargados ({len(positivos)} registros)")
    return send_file(bio, as_attachment=True,
                     download_name=f"positivos_{campana_id}{'_' + nombre if nombre else ''}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _ivr_lineas_api(campana_id):
    """Líneas de la campaña ahora mismo por la API de EstaQ (LlamadasSimultaneas = Factor del listado,
    ~0,5 s, sin sesión), o None si la API no está configurada o falla."""
    from services import estaq_api
    if not estaq_api.configurada():
        return None
    try:
        estado = estaq_api.estado_campana(campana_id)
        return estado["lineas"] if estado else None
    except estaq_api.EstaqApiError as exc:
        logger.warning(f"EstaQ: no se pudieron leer las líneas de la campaña #{campana_id} por la API: {exc}")
        return None


@app.route("/api/ivr/estaq/campanas/<campana_id>/accion", methods=["POST"])
@_con_estaq_exclusivo
def ivr_estaq_campana_accion(campana_id):
    """
    JSON: accion (subir / bajar / pausa / borrar), cantidad (líneas a subir o bajar,
    1 por defecto), desde / hasta / estado (los filtros con que se ve la campaña en el
    listado), usuario y, para borrar, confirmar_id igual al ID de la campaña.
    """
    from modo_prueba import es_copia_prueba
    from services.estaq_service import EstaqClient, EstaqError
    datos = request.get_json(silent=True) or {}
    accion = datos.get("accion") or ""
    usuario = registro_logs.usuario_sesion() or " ".join(str(datos.get("usuario") or "").split())[:80]
    campana_id = re.sub(r"\D", "", campana_id or "")
    if accion not in IVR_ACCIONES_ESTAQ or not campana_id:
        return jsonify({"success": False, "message": "Acción o campaña no válida."}), 400
    try:
        cantidad = int(datos.get("cantidad") or 1)
    except (TypeError, ValueError):
        cantidad = 0
    if accion in ("subir", "bajar") and not 1 <= cantidad <= IVR_MAX_LINEAS_POR_CLIC:
        return jsonify({"success": False,
                        "message": f"La cantidad de líneas debe ser de 1 a {IVR_MAX_LINEAS_POR_CLIC}."}), 400
    if accion == "borrar":
        if re.sub(r"\D", "", str(datos.get("confirmar_id") or "")) != campana_id:
            return jsonify({"success": False, "message": "Para borrar escribe el ID de la campaña."}), 400
        if not usuario:
            return jsonify({"success": False, "message": "Inicia sesión para borrar."}), 400
    if es_copia_prueba():
        return jsonify({"success": False,
                        "message": "Copia de prueba (WOLKVOX_COPIA_PRUEBA=1): no se cambian campañas de EstaQ."}), 403
    try:
        filtros = _ivr_filtros_estaq(datos)
        cliente = EstaqClient()
        campana = next((c for c in _ivr_listado_estaq(cliente, filtros) if c["id"] == campana_id), None)
        if campana is None:
            return jsonify({"success": False, "message": f"La campaña #{campana_id} no está en el listado "
                                                         f"de EstaQ con esos filtros. Refresca."}), 404
        texto = IVR_ACCIONES_ESTAQ[accion] or campana["acciones"]["pausa_titulo"].lower() or "pausar/reanudar"
        # Líneas: antes y después por la API (~0,5 s, en vivo) en vez de releer el listado (~15 s);
        # la acción sigue siendo el enlace de la página (la API no cambia líneas). Sin API, como antes.
        lineas_antes = campana["lineas"]
        por_api = _ivr_lineas_api(campana_id) if accion in ("subir", "bajar") else None
        if por_api is not None:
            lineas_antes = por_api
        mensaje_estaq = cliente.accion_campana(campana, accion, cantidad)
        despues = None
        if por_api is not None:
            lineas_despues = _ivr_lineas_api(campana_id)
            if lineas_despues is not None:
                campana["lineas"] = lineas_despues   # el listado guardado (5 min) queda al día
                despues = campana
        if despues is None:
            despues = next((c for c in _ivr_listado_estaq(cliente, filtros, usar_cache=False)
                            if c["id"] == campana_id), None)
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except EstaqError as exc:
        return jsonify({"success": False, "message": str(exc)}), 502
    except Exception as exc:
        logger.exception(f"Error en la acción {accion} sobre la campaña EstaQ {campana_id}")
        return jsonify({"success": False, "message": str(exc)}), 500

    etiqueta = f"campaña #{campana_id} '{campana['nombre']}'"
    if accion == "borrar":
        ok = despues is None
        mensaje = f"Campaña #{campana_id} '{campana['nombre']}' borrada." if ok else \
            f"EstaQ no borró la {etiqueta}" + (f": {mensaje_estaq}" if mensaje_estaq else ".")
    elif despues is None:
        ok, mensaje = True, f"Hecho ({texto}), pero la {etiqueta} ya no aparece con esos filtros."
    elif accion in ("subir", "bajar"):
        ok = despues["lineas"] != lineas_antes
        esperado = (lineas_antes or 0) + (cantidad if accion == "subir" else -cantidad)
        mensaje = (f"Líneas de la {etiqueta}: {lineas_antes} → {despues['lineas']}"
                   + ("." if despues["lineas"] == esperado else f" (se pidieron {cantidad}; EstaQ dejó {despues['lineas']}).")
                   if ok else
                   f"EstaQ dejó la {etiqueta} en {despues['lineas']} líneas"
                   + (f": {mensaje_estaq}" if mensaje_estaq else " (puede estar en su mínimo o máximo)."))
    else:
        ok = despues["estado"] != campana["estado"]
        mensaje = (f"La {etiqueta} pasó de {campana['estado']} a {despues['estado']}." if ok else
                   f"EstaQ dejó la {etiqueta} en {despues['estado']}" + (f": {mensaje_estaq}" if mensaje_estaq else "."))
    # En execution_log.txt: queda quién subió/bajó líneas, pausó o borró.
    log_task(f"{'📞' if ok else '⚠️'} EstaQ {texto}: {mensaje} (responsable: {usuario or 'sin nombre'})",
             "INFO" if ok else "WARNING")
    return jsonify({"success": ok, "message": mensaje, "campana": despues, "campana_nombre": campana["nombre"],
                    "accion": texto}), (200 if ok else 409)


@app.route("/api/ivr/estaq/campanas/<campana_id>/fechas", methods=["POST"])
@_con_estaq_exclusivo
def ivr_estaq_campana_fechas(campana_id):
    """
    Cambia la duración de una campaña de EstaQ (jtortiz 07/12/2026: «crear un editar para cambiar la
    duración de la campaña», p. ej. dejar hasta el 31/12 el destino de un puente). JSON: dia_inicio,
    dia_final (AAAA-MM-DD), hora_inicio, hora_final (HH:MM), campana (nombre, para el mensaje), usuario.
    Solo cambian esos cuatro campos: EstaqClient.cambiar_fechas reenvía el formulario de edición tal
    cual y lo vuelve a leer para comprobar que nada más cambió. Campañas con WhatsApp: se editan en EstaQ.
    """
    from modo_prueba import es_copia_prueba
    from services.estaq_service import EstaqClient, EstaqError
    datos = request.get_json(silent=True) or {}
    usuario = registro_logs.usuario_sesion() or " ".join(str(datos.get("usuario") or "").split())[:80]
    campana_id = re.sub(r"\D", "", campana_id or "")
    nombre = " ".join(str(datos.get("campana") or "").split())[:120]
    if not campana_id:
        return jsonify({"success": False, "message": "Campaña no válida."}), 400
    if es_copia_prueba():
        return jsonify({"success": False,
                        "message": "Copia de prueba (WOLKVOX_COPIA_PRUEBA=1): no se cambian campañas de EstaQ."}), 403
    try:
        r = EstaqClient().cambiar_fechas(campana_id, datos.get("dia_inicio"), datos.get("dia_final"),
                                         datos.get("hora_inicio"), datos.get("hora_final"))
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except EstaqError as exc:
        log_task(f"⚠️ EstaQ cambiar fechas de la campaña #{campana_id}: {exc} (responsable: {usuario or 'sin nombre'})",
                 "WARNING")
        return jsonify({"success": False, "message": str(exc)}), 502
    except Exception as exc:
        logger.exception(f"Error cambiando las fechas de la campaña EstaQ {campana_id}")
        return jsonify({"success": False, "message": str(exc)}), 500
    a, d = r["antes"], r["despues"]
    corta = lambda h: (h or "")[:5]
    mensaje = (f"Campaña #{campana_id}{f' {nombre}' if nombre else ''}: "
               f"{a['DiaInicio']} a {a['DiaFinal']} {corta(a['HoraInicio'])}–{corta(a['HoraFinal'])} → "
               f"{d['DiaInicio']} a {d['DiaFinal']} {corta(d['HoraInicio'])}–{corta(d['HoraFinal'])}.")
    if r["otros_cambios"]:
        mensaje += " Ojo, EstaQ también cambió: " + ", ".join(f"{n} ({x!r} → {y!r})" for n, x, y in r["otros_cambios"][:5])
    log_task(f"{'⚠️' if r['otros_cambios'] else '📞'} EstaQ cambiar fechas: {mensaje} "
             f"(responsable: {usuario or 'sin nombre'})", "WARNING" if r["otros_cambios"] else "INFO")
    return jsonify({"success": True, "message": mensaje, **r})


cargar_programaciones_ivr_al_iniciar()


#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
SISTEMA DE ENVÍO DE SMS + DASHBOARD DE REPORTES
Con paginación completa, filtros y descarga de reportes.
"""

import os
import json
import time
import csv
import requests
import logging
from io import StringIO
from datetime import datetime, timedelta
from flask import Flask, request, jsonify, render_template, Response
from google.cloud import bigquery

# ==================================================
# ⚙️ CONFIGURACIÓN
# ==================================================


# Archivos de estado
BULK_IDS_FILE = "bulk_ids_registrados.txt"
CACHE_FILE = "dashboard_cache.json"
NOTIFICACIONES_FILE = "notificaciones.txt"

# Tablas de BigQuery
SMS_LOG_TABLE = "capable-arbor-209819.Temporal.SmsLog"
SMS_BULK_IDS_TABLE = "capable-arbor-209819.Temporal.SmsBulkIds"


# ==================================================
# 🧠 FUNCIONES AUXILIARES
# ==================================================

def leer_bulkids_guardados():
    """
    Lee el archivo bulk_ids_registrados.txt y devuelve una lista
    con todos los bulkIds guardados.
    """
    try:
        if not os.path.exists(BULK_IDS_FILE):
            logger.warning(f"📂 Archivo no encontrado: {BULK_IDS_FILE}")
            return []
        
        with open(BULK_IDS_FILE, "r", encoding="utf-8") as f:
            lineas = f.readlines()
        
        bulkids = []
        for linea in lineas:
            linea = linea.strip()
            if not linea:
                continue
            
            datos = {}
            partes = linea.split(" | ")
            for parte in partes:
                if ": " in parte:
                    clave, valor = parte.split(": ", 1)
                    datos[clave.strip()] = valor.strip()
            
            if "BULK_ID" in datos:
                bulkids.append({
                    "bulk_id": datos.get("BULK_ID", ""),
                    "campana": datos.get("CAMPAÑA", ""),
                    "usuario": datos.get("USUARIO", ""),
                    "total": int(datos.get("TOTAL", 0) or 0),
                    "fecha_envio": datos.get("FECHA_ENVIO", ""),
                    "estado": datos.get("ESTADO", "PENDIENTE")
                })
        
        logger.info(f"📦 {len(bulkids)} bulkIds leídos del archivo")
        return bulkids
        
    except FileNotFoundError:
        return []
    except Exception as e:
        logger.error(f"Error leyendo archivo bulkIds: {e}")
        return []


def actualizar_estado_bulkid(bulk_id, nuevo_estado):
    """Actualiza el estado de un bulkId en el archivo .txt"""
    try:
        if not os.path.exists(BULK_IDS_FILE):
            return
        
        with open(BULK_IDS_FILE, "r", encoding="utf-8") as f:
            lineas = f.readlines()
        
        for i, linea in enumerate(lineas):
            if f"BULK_ID: {bulk_id}" in linea:
                if "| ESTADO:" in linea:
                    partes = linea.split("| ESTADO:")
                    lineas[i] = partes[0] + f"| ESTADO: {nuevo_estado}\n"
                else:
                    lineas[i] = linea.strip() + f" | ESTADO: {nuevo_estado}\n"
                break
        
        with open(BULK_IDS_FILE, "w", encoding="utf-8") as f:
            f.writelines(lineas)
            
    except Exception as e:
        logger.error(f"Error actualizando estado: {e}")


def eliminar_bulkid(bulk_id):
    """Elimina un bulkId del archivo"""
    try:
        if not os.path.exists(BULK_IDS_FILE):
            return False
        
        with open(BULK_IDS_FILE, "r", encoding="utf-8") as f:
            lineas = f.readlines()
        
        nuevas_lineas = [l for l in lineas if f"BULK_ID: {bulk_id}" not in l]
        
        with open(BULK_IDS_FILE, "w", encoding="utf-8") as f:
            f.writelines(nuevas_lineas)
        
        logger.info(f"🗑️ BulkId eliminado: {bulk_id}")
        return True
        
    except Exception as e:
        logger.error(f"Error eliminando bulkId: {e}")
        return False


def guardar_cache(datos):
    """Guarda los datos del dashboard en caché"""
    try:
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump({
                "timestamp": datetime.now().isoformat(),
                "data": datos
            }, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error(f"Error guardando cache: {e}")


def cargar_cache():
    """Carga los datos del dashboard desde caché"""
    try:
        if os.path.exists(CACHE_FILE):
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                cache = json.load(f)
            return cache.get("data"), cache.get("timestamp")
    except Exception as e:
        logger.error(f"Error cargando cache: {e}")
    return None, None


def cargar_notificaciones():
    """Lee las notificaciones guardadas"""
    try:
        if os.path.exists(NOTIFICACIONES_FILE):
            with open(NOTIFICACIONES_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        return []
    except Exception as e:
        logger.error(f"Error cargando notificaciones: {e}")
        return []


def guardar_notificaciones(notificaciones):
    """Guarda las notificaciones"""
    try:
        with open(NOTIFICACIONES_FILE, "w", encoding="utf-8") as f:
            json.dump(notificaciones, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error(f"Error guardando notificaciones: {e}")


# ==================================================
# 🔌 CONSULTA A INFOBIP (CON PAGINACIÓN COMPLETA)
# ==================================================

def consultar_reporte_infobip(bulk_id, api_key, base_url):
    """
    Consulta TODOS los datos de un bulkId manejando la paginación.
    El endpoint /sms/2/reports solo devuelve 1000 registros por petición.
    
    Args:
        bulk_id: ID del lote
        api_key: API key de Infobip
        base_url: URL base de Infobip
    
    Returns:
        Lista con TODOS los resultados (puede ser +1000)
    """
    todos_los_resultados = []
    offset = 0
    limite = 1000  # Máximo permitido por Infobip
    max_paginas = 50  # Límite de seguridad (50,000 registros máximo)
    pagina = 0
    
    while pagina < max_paginas:
        url = f"{base_url}/sms/3/reports"
        headers = {
            "Authorization": f"App {api_key}",
            "Accept": "application/json"
        }
        params = {
            "bulkId": bulk_id,
            "limit": limite,
            "offset": offset
        }
        
        try:
            response = requests.get(url, headers=headers, params=params, timeout=30)
            
            if response.status_code != 200:
                logger.error(f"❌ Error {response.status_code} consultando {bulk_id}: {response.text[:200]}")
                break
            
            data = response.json()
            resultados = data.get("results", [])
            
            if not resultados:
                break
            
            todos_los_resultados.extend(resultados)
            
            # Si obtuvimos menos del límite, ya no hay más
            if len(resultados) < limite:
                break
            
            offset += limite
            pagina += 1
            
        except Exception as e:
            logger.error(f"❌ Error en paginación de {bulk_id}: {e}")
            break
    
    logger.info(f"📊 {bulk_id}: {len(todos_los_resultados)} registros obtenidos")
    return todos_los_resultados

# ==================================================
# 📊 ENDPOINT PRINCIPAL DEL DASHBOARD
# ==================================================

@app.route("/dashboards", methods=["GET"])
def dashboards_page():
    """Página del dashboard"""
    return render_template("dashboard.html")


def _infobip_config():
    infobip = (CONFIG or load_config()).get("infobip", {})
    return infobip.get("api_key", "").strip(), infobip.get("base_url", "").strip()


@app.route("/api/dashboards", methods=["GET"])
def get_dashboards():
    """
    Dashboard de SMS (cálculos en dashboard_sms.py).
    Fuente por defecto: todos los SMS de la cuenta de Infobip, copiados a
    BigQuery (Temporal.SmsInfobip) por el job sms_infobip_sync, con
    ?periodo=hoy|ayer|48h|7d o ?desde=AAAA-MM-DD&hasta=AAAA-MM-DD.
    ?fuente=smslog: solo lo enviado desde la app (SmsLog, histórico), con ?horas=N o fechas.
    """
    import dashboard_sms
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    desde, hasta = request.args.get("desde") or None, request.args.get("hasta") or None
    campana = request.args.get("campana") or ""
    try:
        if request.args.get("fuente") != "smslog":
            datos = dashboard_sms.obtener_dashboard_infobip(
                bq_client, request.args.get("periodo") or "hoy", desde, hasta, campana)
            return jsonify({"success": True, **datos})
        horas = request.args.get("horas", type=int)
        if horas is not None and not 1 <= horas <= 24 * 31:
            return jsonify({"success": False, "message": "Horas entre 1 y 744."}), 400
        datos = dashboard_sms.obtener_dashboard(bq_client, horas=horas, desde=desde, hasta=hasta, campana=campana)
        return jsonify({"success": True, **datos})
    except ValueError:
        return jsonify({"success": False, "message": "Fechas con formato inválido (AAAA-MM-DD)."}), 400
    except Exception as exc:
        logger.exception("Error en el dashboard de SMS")
        return jsonify({"success": False, "message": str(exc)}), 500


def _filtros_detalle_infobip():
    a = request.args
    return dict(periodo=a.get("periodo") or "hoy", desde=a.get("desde") or None, hasta=a.get("hasta") or None,
                bulk_id=a.get("bulk_id") or "", estado=a.get("estado") or "", operador=a.get("operador") or "",
                error=a.get("error") or "", buscar=a.get("buscar") or "")


@app.route("/api/dashboards/mensajes", methods=["GET"])
def dashboards_mensajes():
    """SMS de Infobip (tabla SmsInfobip) filtrados (bulk_id, estado, operador, error, buscar), de a 500 por página."""
    import dashboard_sms
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    try:
        datos = dashboard_sms.detalle_infobip(bq_client, **_filtros_detalle_infobip(),
                                              pagina=request.args.get("pagina", 1, type=int))
        return jsonify({"success": True, **datos})
    except ValueError:
        return jsonify({"success": False, "message": "Fechas con formato inválido (AAAA-MM-DD)."}), 400


@app.route("/api/dashboards/exportar", methods=["GET"])
def dashboards_exportar():
    """CSV (;) con los SMS de Infobip (tabla SmsInfobip) que cumplen los filtros (máximo 300.000)."""
    import csv
    import dashboard_sms
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    datos = dashboard_sms.detalle_infobip(bq_client, **_filtros_detalle_infobip(), todo=True)
    columnas = ["enviado", "entregado", "demora_seg", "bulk_id", "destino", "sender", "operador", "estado",
                "nombre_estado", "error", "descripcion_error", "accion", "precio", "texto", "message_id"]
    salida = io.StringIO()
    salida.write("\ufeff")
    escritor = csv.DictWriter(salida, fieldnames=columnas, delimiter=";", extrasaction="ignore")
    escritor.writeheader()
    escritor.writerows(datos["filas"])
    nombre = f"sms_infobip_{request.args.get('bulk_id') or request.args.get('periodo') or 'hoy'}.csv"
    return send_file(io.BytesIO(salida.getvalue().encode("utf-8")), as_attachment=True,
                     download_name=nombre, mimetype="text/csv")


# ==================== REPORTES SMS ====================
# Ver reportes_sms.py: resumen diario, detalle de mensajes y embudo por cliente.
# Una sola pestaña (?tipo=); la pantalla muestra una vista previa y la descarga
# es un CSV que se arma por partes (un día puede tener más de 500 mil SMS).

def _reporte_sms_filtros():
    """(tipo, desde, hasta, campaña, solo_clic) validados o ValueError."""
    import reportes_sms
    a = request.args
    tipo = a.get("tipo") or "resumen"
    desde, hasta = reportes_sms.validar_rango(tipo, a.get("desde") or "", a.get("hasta") or "",
                                              datetime.now(COLOMBIA_TZ).date())
    return tipo, desde, hasta, (a.get("campana") or "").strip(), a.get("solo_clic") == "1"


@app.route("/sms/reportes", methods=["GET"])
def sms_reportes_pagina():
    import reportes_sms
    tipo = request.args.get("tipo") or "resumen"
    hoy = datetime.now(COLOMBIA_TZ).date()
    return render_template("sms_reportes.html", tipo=tipo if tipo in reportes_sms.REPORTES else "resumen",
                           reportes=reportes_sms.REPORTES, hoy=hoy.isoformat(), inicio_mes=hoy.replace(day=1).isoformat())


@app.route("/api/sms/reportes/vista", methods=["GET"])
def sms_reportes_vista():
    """Total de filas del reporte y las primeras 200 (el resumen diario va completo)."""
    import reportes_sms
    try:
        tipo, desde, hasta, campana, solo_clic = _reporte_sms_filtros()
    except ValueError as e:
        return jsonify({"success": False, "message": str(e)}), 400
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    try:
        datos = reportes_sms.vista(bq_client, tipo, desde, hasta, datetime.now(COLOMBIA_TZ).date(), campana, solo_clic)
    except Exception as e:
        logger.exception("Error en la vista de reportes SMS")
        return jsonify({"success": False, "message": str(e)}), 500
    return jsonify({"success": True, "max_filas": reportes_sms.MAX_FILAS_CSV, **datos})


@app.route("/api/sms/reportes/descargar", methods=["GET"])
def sms_reportes_descargar():
    """CSV (; y BOM) del reporte, armado por partes (máximo reportes_sms.MAX_FILAS_CSV filas)."""
    from itertools import chain
    import reportes_sms
    try:
        tipo, desde, hasta, campana, solo_clic = _reporte_sms_filtros()
    except ValueError as e:
        return jsonify({"success": False, "message": str(e)}), 400
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    partes = reportes_sms.csv_por_partes(bq_client, tipo, desde, hasta, datetime.now(COLOMBIA_TZ).date(),
                                         campana, solo_clic)
    try:
        primera = next(partes)  # corre la consulta: si falla, se responde el error y no un archivo roto
    except Exception as e:
        logger.exception("Error generando el reporte SMS")
        return jsonify({"success": False, "message": str(e)}), 500
    nombre = f"sms_{tipo}{'_clics' if tipo == 'embudo' and solo_clic else ''}_{desde:%Y%m%d}_{hasta:%Y%m%d}.csv"
    log_activity(f"📥 Reporte SMS {reportes_sms.REPORTES[tipo]['titulo']} {desde} a {hasta} descargado")
    return Response((p.encode("utf-8") for p in chain([primera], partes)), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{nombre}"'})


# ── SMS › Positivos (#55): clic, inbound, WhatsApp y pago después del SMS (positivos_sms.py) ──
@app.route("/sms/positivos", methods=["GET"])
def sms_positivos_pagina():
    hoy = datetime.now(COLOMBIA_TZ).date()
    return render_template("sms_positivos.html", desde=hoy.replace(day=1).isoformat(), hasta=hoy.isoformat())


def _sms_positivos_filtros():
    desde = datetime.strptime(request.args.get("desde") or "", "%Y-%m-%d").date()
    hasta = datetime.strptime(request.args.get("hasta") or "", "%Y-%m-%d").date()
    return desde, hasta, (request.args.get("operacion") or "").strip(), (request.args.get("campana") or "").strip()


@app.route("/api/sms/positivos", methods=["GET"])
def sms_positivos_datos():
    import positivos_sms
    try:
        desde, hasta, operacion, campana = _sms_positivos_filtros()
        positivos_sms.validar_fechas(desde, hasta)
    except ValueError as e:
        return jsonify({"success": False, "message": str(e) if isinstance(e, positivos_sms.FiltroInvalido)
                        else "Fechas inválidas."}), 400
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    try:
        datos = positivos_sms.resumen(bq_client, desde, hasta, operacion, campana,
                                      refrescar=request.args.get("refrescar") == "1")
    except Exception as e:
        logger.exception("Error leyendo los positivos de SMS")
        return jsonify({"success": False, "message": str(e)}), 500
    return jsonify({"success": True, **datos})


@app.route("/api/sms/positivos/descargar", methods=["GET"])
def sms_positivos_descargar():
    """Excel de positivos SMS (todo el filtro o una operación)."""
    import positivos_sms
    try:
        desde, hasta, operacion, campana = _sms_positivos_filtros()
        positivos_sms.validar_fechas(desde, hasta)
    except ValueError as e:
        return jsonify({"success": False, "message": str(e) if isinstance(e, positivos_sms.FiltroInvalido)
                        else "Fechas inválidas."}), 400
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    try:
        contenido, nombre = positivos_sms.excel(bq_client, desde, hasta, operacion, campana)
    except Exception as e:
        logger.exception("Error generando el Excel de positivos SMS")
        return jsonify({"success": False, "message": str(e)}), 500
    log_activity(f"📥 Excel de positivos SMS {desde} a {hasta} descargado")
    return send_file(io.BytesIO(contenido), as_attachment=True, download_name=nombre,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ── Inbound: llamadas de la línea (inbound_qnt skill 9057 opción 1) × gestión (inbound.py) ──
@app.route("/inbound/tablero", methods=["GET"])
def inbound_tablero_pagina():
    hoy = datetime.now(COLOMBIA_TZ).date()
    return render_template("inbound_tablero.html", desde=hoy.replace(day=1).isoformat(), hasta=hoy.isoformat())


@app.route("/inbound/positivos", methods=["GET"])
def inbound_positivos_pagina():
    hoy = datetime.now(COLOMBIA_TZ).date()
    return render_template("inbound_positivos.html", desde=hoy.replace(day=1).isoformat(), hasta=hoy.isoformat())


def _inbound_filtros():
    """(desde, hasta, operacion, campana, tipo de atención) validados, o una respuesta de error."""
    import inbound
    try:
        desde = datetime.strptime(request.args.get("desde") or "", "%Y-%m-%d").date()
        hasta = datetime.strptime(request.args.get("hasta") or "", "%Y-%m-%d").date()
        inbound.validar_fechas(desde, hasta)
    except ValueError as e:
        return None, (jsonify({"success": False, "message": str(e) if isinstance(e, inbound.FiltroInvalido)
                               else "Fechas inválidas."}), 400)
    if not _ivr_init_bq():
        return None, (jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500)
    try:
        tipo = inbound.tipo_valido(request.args.get("tipo") or "")
    except ValueError as e:
        return None, (jsonify({"success": False, "message": str(e)}), 400)
    return (desde, hasta, (request.args.get("operacion") or "").strip(),
            (request.args.get("campana") or "").strip()[:200], tipo), None


@app.route("/api/inbound/tablero", methods=["GET"])
def inbound_tablero_datos():
    import inbound
    filtros, error = _inbound_filtros()
    if error:
        return error
    try:
        datos = inbound.tablero(bq_client, *filtros, refrescar=request.args.get("refrescar") == "1")
    except Exception as e:
        logger.exception("Error leyendo el tablero inbound")
        return jsonify({"success": False, "message": str(e)}), 500
    return jsonify({"success": True, **datos})


@app.route("/api/inbound/positivos", methods=["GET"])
def inbound_positivos_datos():
    import inbound
    filtros, error = _inbound_filtros()
    if error:
        return error
    try:
        datos = inbound.positivos(bq_client, *filtros, refrescar=request.args.get("refrescar") == "1")
    except Exception as e:
        logger.exception("Error leyendo los positivos inbound")
        return jsonify({"success": False, "message": str(e)}), 500
    return jsonify({"success": True, **datos})


@app.route("/api/inbound/descargar", methods=["GET"])
def inbound_descargar():
    """Excel de inbound: clientes (con segmento) y detalle de cada llamada."""
    import inbound
    filtros, error = _inbound_filtros()
    if error:
        return error
    segmento = (request.args.get("segmento") or "").strip()
    if segmento and segmento not in inbound.SEGMENTOS:
        return jsonify({"success": False, "message": "Segmento inválido."}), 400
    try:
        contenido, nombre = inbound.excel(bq_client, *filtros, segmento=segmento,
                                          lista=(request.args.get("lista") or "").strip(),
                                          grupo=(request.args.get("grupo") or "").strip()[:200])
    except inbound.FiltroInvalido as e:
        return jsonify({"success": False, "message": str(e)}), 400
    except Exception as e:
        logger.exception("Error generando el Excel inbound")
        return jsonify({"success": False, "message": str(e)}), 500
    log_activity(f"📥 Excel inbound {filtros[0]} a {filtros[1]} descargado")
    return send_file(io.BytesIO(contenido), as_attachment=True, download_name=nombre,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ── Inbound › Reportes (reportes_inbound.py): misma estructura que SMS › Reportes ──
def _reporte_inbound_filtros():
    """(tipo, desde, hasta, operación, tipo de atención) validados o ValueError."""
    import inbound
    import reportes_inbound
    a = request.args
    tipo = a.get("tipo") or "resumen"
    desde, hasta = reportes_inbound.validar_rango(tipo, a.get("desde") or "", a.get("hasta") or "",
                                                  datetime.now(COLOMBIA_TZ).date())
    return tipo, desde, hasta, (a.get("operacion") or "").strip(), inbound.tipo_valido(a.get("atencion") or "")


@app.route("/inbound/reportes", methods=["GET"])
def inbound_reportes_pagina():
    import reportes_inbound
    tipo = request.args.get("tipo") or "resumen"
    hoy = datetime.now(COLOMBIA_TZ).date()
    return render_template("inbound_reportes.html", tipo=tipo if tipo in reportes_inbound.REPORTES else "resumen",
                           reportes=reportes_inbound.REPORTES, hoy=hoy.isoformat(), inicio_mes=hoy.replace(day=1).isoformat())


@app.route("/api/inbound/reportes/vista", methods=["GET"])
def inbound_reportes_vista():
    """Total de renglones del reporte y los primeros 200 (el resumen diario va completo)."""
    import inbound
    import reportes_inbound
    try:
        tipo, desde, hasta, operacion, atencion = _reporte_inbound_filtros()
    except ValueError as e:
        return jsonify({"success": False, "message": str(e)}), 400
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    try:
        datos = reportes_inbound.vista(bq_client, tipo, desde, hasta, operacion, atencion)
        catalogo = inbound.catalogo_operaciones(inbound.llamadas(bq_client, desde, hasta)["actual"])
    except Exception as e:
        logger.exception("Error en la vista de reportes inbound")
        return jsonify({"success": False, "message": str(e)}), 500
    tipos = [{"clave": k, "nombre": v[0]} for k, v in inbound.TIPOS.items()] + [{"clave": "todos", "nombre": "Todos los tipos"}]
    return jsonify({"success": True, "operaciones": catalogo, "operacion": operacion, "atencion": atencion,
                    "tipos_atencion": tipos, **datos})


@app.route("/api/inbound/reportes/descargar", methods=["GET"])
def inbound_reportes_descargar():
    """CSV (; y BOM) del reporte."""
    from itertools import chain
    import reportes_inbound
    try:
        tipo, desde, hasta, operacion, atencion = _reporte_inbound_filtros()
    except ValueError as e:
        return jsonify({"success": False, "message": str(e)}), 400
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    partes = reportes_inbound.csv_por_partes(bq_client, tipo, desde, hasta, operacion, atencion)
    try:
        primera = next(partes)  # corre la consulta: si falla, se responde el error y no un archivo roto
    except Exception as e:
        logger.exception("Error generando el reporte inbound")
        return jsonify({"success": False, "message": str(e)}), 500
    nombre = f"inbound_{tipo}_{atencion}_{desde:%Y%m%d}_{hasta:%Y%m%d}.csv"
    log_activity(f"📥 Reporte inbound {reportes_inbound.REPORTES[tipo]['titulo']} {desde} a {hasta} descargado")
    return Response((p.encode("utf-8") for p in chain([primera], partes)), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{nombre}"'})


_sms_infobip_primera_sync = True


def _sincronizar_sms_infobip(horas=2, dia_anterior=False):
    """
    Jobs sms_infobip_sync (cada 5 min, últimas 2 horas: los SMS que todavía
    cambian de estado) y sms_infobip_sync_dia (03:00, el día anterior completo
    con sus estados finales): copian los SMS de Infobip a Temporal.SmsInfobip.
    La primera corrida tras arrancar la app copia desde las 00:00 (cubre el
    tiempo que la app estuvo apagada). En la copia de prueba no corren (escriben en BigQuery).
    """
    global _sms_infobip_primera_sync
    import infobip_sync
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return
    api_key, base_url = _infobip_config()
    if not api_key or not base_url or not _ivr_init_bq():
        return
    ahora = datetime.now(COLOMBIA_TZ)
    hoy = ahora.replace(hour=0, minute=0, second=0, microsecond=0)
    if dia_anterior:
        desde, hasta = hoy - timedelta(days=1), hoy
    elif _sms_infobip_primera_sync:
        desde, hasta = min(hoy, ahora - timedelta(hours=horas)), ahora
    else:
        desde, hasta = ahora - timedelta(hours=horas), ahora
    try:
        resumen = infobip_sync.sincronizar(bq_client, api_key, base_url, desde, hasta)
        if not dia_anterior:
            _sms_infobip_primera_sync = False
        if resumen["ventanas_con_error"]:
            log_activity(f"⚠️ SMS Infobip: {len(resumen['ventanas_con_error'])} tramos sin sincronizar "
                         f"({', '.join(resumen['ventanas_con_error'][:5])}); se reintentan en la próxima corrida.", "WARNING")
        elif dia_anterior:
            log_activity(f"📨 SMS Infobip: día {desde:%Y-%m-%d} sincronizado ({resumen['sms']:,} SMS).")
    except Exception as exc:
        logger.exception(f"Error sincronizando SMS de Infobip: {exc}")


scheduler.add_job(_sincronizar_sms_infobip, trigger=IntervalTrigger(minutes=5), id="sms_infobip_sync",
                  replace_existing=True, max_instances=1, coalesce=True,
                  next_run_time=datetime.now(COLOMBIA_TZ) + timedelta(seconds=30))
scheduler.add_job(_sincronizar_sms_infobip, trigger=CronTrigger(hour=3, minute=0), kwargs={"dia_anterior": True},
                  id="sms_infobip_sync_dia", replace_existing=True, max_instances=1, coalesce=True)


@app.route("/api/dashboards/actualizar-estados", methods=["POST"])
def dashboards_actualizar_estados():
    """Consulta ya a Infobip el estado de los SMS de las últimas 48 h (lo mismo que el polling)."""
    from modo_prueba import es_copia_prueba
    from services.sms_service import actualizar_estados_pendientes
    if es_copia_prueba():
        return jsonify({"success": False, "message": "En la copia de prueba no se actualizan estados (escribe en SmsLog)."}), 400
    infobip = (CONFIG or load_config()).get("infobip", {})
    api_key, base_url = infobip.get("api_key", "").strip(), infobip.get("base_url", "").strip()
    if not api_key or not base_url:
        return jsonify({"success": False, "message": "Falta la configuración de Infobip en config.json."}), 400
    if not _ivr_init_bq():
        return jsonify({"success": False, "message": "No se pudo inicializar BigQuery."}), 500
    try:
        resultado = actualizar_estados_pendientes(api_key=api_key, base_url=base_url, client=bq_client)
        from dashboard_sms import _cache
        _cache.clear()
        log_activity(f"📨 Estados SMS actualizados a mano: {resultado}")
        return jsonify({**resultado, "success": bool(resultado.get("success"))})
    except Exception as exc:
        logger.exception("Error actualizando estados SMS")
        return jsonify({"success": False, "message": str(exc)}), 500
# ==================================================
# 📋 ENDPOINT: DETALLES DE UN BULKID
# ==================================================

@app.route("/api/dashboards/detalles/<path:bulk_id>", methods=["GET"])
def get_detalles_dashboard(bulk_id):
    """
    Devuelve todos los detalles de un bulkId leyendo desde SmsLog
    (los de Infobip van por /api/dashboards/mensajes).
    """
    try:
        from google.cloud import bigquery
        
        logger.info(f"📋 Consultando detalles para bulkId: {bulk_id}")
        
        # 🔥 Verificar qué columnas existen en SmsLog
        check_columns_query = """
            SELECT column_name
            FROM `capable-arbor-209819.Temporal.INFORMATION_SCHEMA.COLUMNS`
            WHERE table_name = 'SmsLog'
        """
        
        try:
            columnas_existentes = {row.column_name for row in bq_client.query(check_columns_query).result()}
        except Exception as e:
            logger.warning(f"⚠️ No se pudo verificar columnas: {e}")
            columnas_existentes = set()
        
        logger.info(f"📋 Columnas disponibles: {columnas_existentes}")
        
        #  Construir SELECT dinámico
        columnas_select = ["telefono", "campana", "usuario", "fecha_envio", "resultado"]
        
        if "message_id" in columnas_existentes:
            columnas_select.append("message_id")
        else:
            columnas_select.append("'' AS message_id")
        
        if "error" in columnas_existentes:
            columnas_select.append("error")
        else:
            columnas_select.append("'' AS error")
        
        if "fecha_actualizacion" in columnas_existentes:
            columnas_select.append("fecha_actualizacion")
        else:
            columnas_select.append("fecha_envio AS fecha_actualizacion")
        
        select_str = ", ".join(columnas_select)
        
        query = f"""
            SELECT {select_str}
            FROM `{SMS_LOG_TABLE}`
            WHERE bulk_id = @bulk_id
            ORDER BY fecha_envio DESC
            LIMIT 5000
        """
        
        job_config = bigquery.QueryJobConfig(query_parameters=[
            bigquery.ScalarQueryParameter("bulk_id", "STRING", bulk_id)
        ])
        
        resultados = list(bq_client.query(query, job_config=job_config).result())
        
        logger.info(f"📋 {len(resultados)} registros encontrados para {bulk_id}")
        
        if not resultados:
            return jsonify({
                "success": False,
                "message": f"No se encontraron mensajes para el bulkId {bulk_id}"
            }), 404
        
        # Mapear estado
        detalles = []
        for row in resultados:
            resultado = (row.resultado or "").upper()
            if resultado == "ENTREGADO":
                estado = "ENTREGADO"
            elif resultado in ["FALLIDO", "UNDELIVERABLE", "REJECTED", "EXPIRED"]:
                estado = "FALLIDO"
            elif resultado in ["PENDIENTE", "PENDING", "ENVIADO"]:
                estado = "PENDIENTE"
            else:
                estado = "SIN_REPORTE"
            
            fecha_act = getattr(row, 'fecha_actualizacion', None) or row.fecha_envio
            
            detalles.append({
                "telefono": row.telefono or "",
                "message_id": getattr(row, 'message_id', '') or "",
                "estado": estado,
                "group_name": resultado,
                "sent_at": row.fecha_envio.isoformat() if row.fecha_envio else "",
                "done_at": fecha_act.isoformat() if fecha_act else "",
                "precio": 0,
                "currency": "COP",
                "error": getattr(row, 'error', '') or ""
            })
        
        # Calcular estadísticas
        total = len(detalles)
        entregados = sum(1 for d in detalles if d["estado"] == "ENTREGADO")
        fallidos = sum(1 for d in detalles if d["estado"] == "FALLIDO")
        pendientes = sum(1 for d in detalles if d["estado"] == "PENDIENTE")
        tasa = (entregados / total * 100) if total > 0 else 0
        
        return jsonify({
            "success": True,
            "data": {
                "bulk_id": bulk_id,
                "campana": resultados[0].campana or "",
                "usuario": resultados[0].usuario or "",
                "fecha_envio": resultados[0].fecha_envio.strftime("%Y-%m-%d %H:%M:%S") if resultados[0].fecha_envio else "",
                "total": total,
                "entregados": entregados,
                "fallidos": fallidos,
                "pendientes": pendientes,
                "tasa_entrega": round(tasa, 2),
                "detalles": detalles
            },
            "detalles": detalles,
            "total_detalles": len(detalles)
        })
        
    except Exception as e:
        logger.error(f"❌ Error obteniendo detalles: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({
            "success": False,
            "message": str(e)
        }), 500

# ==================== LICUADORA ====================
# Oferta mensual de descuento por cliente (licuadora.py puro + licuadora_bq.py; docs/licuadora.md).
# Paso 1: calcular y bajar el Excel para la aprobación (Carolina Bernal ajusta, Elizabeth Ramírez
# aprueba). Paso 2: subir el Excel aprobado y publicar (Excel de mensajería, Campanas_licuadora_AAAAMM
# y BPM). Un solo trabajo a la vez, en un hilo; la página pregunta el avance.

_licuadora_trabajo = {"corriendo": False, "que": "", "mensaje": "", "avance": None, "error": "",
                      "inicio": None, "fin": None, "usuario": ""}
_licuadora_lock = _threading.Lock()


def _licuadora_avance(texto, avance=None):
    _licuadora_trabajo["mensaje"] = texto
    if avance is not None:
        _licuadora_trabajo["avance"] = avance
    logger.info(f"🍹 [LICUADORA] {texto}")


def _licuadora_lanzar(que, funcion, *args):
    with _licuadora_lock:
        if _licuadora_trabajo["corriendo"]:
            return False
        _licuadora_trabajo.update(corriendo=True, que=que, mensaje="Empezando…", avance=None, error="",
                                  inicio=datetime.now(COLOMBIA_TZ).strftime("%H:%M:%S"), fin=None,
                                  usuario=registro_logs.usuario_sesion() or "")

    def correr():
        try:
            funcion(*args)
        except Exception as e:
            logger.exception(f"❌ [LICUADORA] {que}: {e}")
            _licuadora_trabajo["error"] = str(e)[:500]
        finally:
            _licuadora_trabajo.update(corriendo=False, fin=datetime.now(COLOMBIA_TZ).strftime("%H:%M:%S"))

    _threading.Thread(target=correr, daemon=True, name=f"licuadora_{que}").start()
    return True


def _licuadora_calcular(mes, usuario):
    import licuadora_bq as LB
    from modo_prueba import es_copia_prueba
    t0 = time.time()
    r = LB.calcular(get_bigquery_client(), mes, avance=_licuadora_avance, copia_prueba=es_copia_prueba())
    _licuadora_avance(f"Listo: {r['clientes']:,} clientes con oferta propuesta.".replace(",", "."))
    registro_logs.registrar_envio("LICUADORA", "PROPUESTA", usuario=usuario, campana=f"Licuadora {mes} · paso 1",
                                  clientes={"con oferta": r["clientes"]},
                                  datos={"Tabla temporal": r.get("temporal") or "(no se guardó)"},
                                  duracion=time.time() - t0, origen="desde la pantalla")


def _licuadora_subir(mes, contenido, usuario):
    import licuadora_bq as LB
    _licuadora_avance("Leyendo el Excel aprobado…")
    r = LB.leer_excel_aprobado(contenido, mes)
    _licuadora_avance(f"Excel aprobado leído ({usuario}): {r['clientes']:,} clientes.".replace(",", "."))


def _licuadora_publicar(mes, hacer_bq, hacer_bpm, usuario, solo_fallidos=False):
    import licuadora_bq as LB
    from services import bpm_rebanca
    t0 = time.time()
    client = get_bigquery_client()
    pub = LB.leer_estado(mes).get("publicacion") or {}
    if solo_fallidos:
        import pandas as _pd
        final = _pd.read_parquet(LB.ruta(mes, LB.ARCHIVO_FINAL))
        fallidos = set((pub.get("bpm") or {}).get("fallidos") or [])
        todos = _pd.Series(sorted(fallidos))
    else:
        final, conteo = LB.preparar_final(client, mes, avance=_licuadora_avance)
        pub = {"fecha": datetime.now(COLOMBIA_TZ).strftime("%Y-%m-%d %H:%M"), "usuario": usuario, **conteo}
        LB.guardar_estado(mes, publicacion=pub)
        if hacer_bq:
            _licuadora_avance("Subiendo la tabla a BigQuery…")
            pub["bigquery"] = LB.subir_bigquery(client, mes, final)
            LB.guardar_estado(mes, publicacion=pub)
        todos = LB.leer_todos_intradia(client) if hacer_bpm else None
    if hacer_bpm:
        import licuadora as L
        registros = L.registros_bpm(todos, final)
        if solo_fallidos:
            registros = registros[registros["ID_salesforce"].isin(fallidos)]
        _licuadora_avance(f"Cargando al BPM: 0 de {len(registros):,}…".replace(",", "."), 0)

        def av(hechos, total, errores):
            _licuadora_avance(f"Cargando al BPM: {hechos:,} de {total:,}".replace(",", ".") +
                              (f" · {errores:,} con error".replace(",", ".") if errores else ""),
                              round(100 * hechos / max(total, 1)))
        r = bpm_rebanca.cargar(load_config(), registros, avance=av)
        anterior = pub.get("bpm") or {}
        pub["bpm"] = {"fecha": datetime.now(COLOMBIA_TZ).strftime("%Y-%m-%d %H:%M"),
                      "con_oferta": int((registros["con_campanaAccion"] != "").sum()),
                      "vaciados": int((registros["con_campanaAccion"] == "").sum()),
                      "exitosos": r["exitosos"] + (anterior.get("exitosos", 0) if solo_fallidos else 0),
                      "errores": r["errores"], "fallidos": r["fallidos"], "ultimo_error": r["ultimo_error"],
                      "total": anterior.get("total", r["total"]) if solo_fallidos else r["total"]}
        LB.guardar_estado(mes, publicacion=pub)
    bq = pub.get("bigquery") or {}
    bpm = pub.get("bpm") or {}
    estado = "ERROR" if bpm.get("errores") else "ENVIADO"
    registro_logs.registrar_envio(
        "LICUADORA", estado, usuario=usuario, campana=f"Licuadora {mes} · publicar",
        clientes={"aprobados": pub.get("aprobados"), "publicados": pub.get("elegibles"),
                  "BPM con oferta": bpm.get("con_oferta"), "BPM con error": bpm.get("errores")},
        datos={"BigQuery": bq.get("tabla") if hacer_bq else "(no)", "BPM": "sí" if hacer_bpm else "(no)",
               "Reintento": "solo los que fallaron" if solo_fallidos else ""},
        error=(f"{bpm['errores']} registros del BPM con error: {bpm.get('ultimo_error')}" if bpm.get("errores") else None),
        duracion=time.time() - t0, origen="desde la pantalla")
    _licuadora_avance("Publicación terminada." if not bpm.get("errores")
                      else f"Publicación terminada con {bpm['errores']:,} registros del BPM con error.".replace(",", "."))


@app.route("/licuadora", methods=["GET"])
def licuadora_pagina():
    return render_template("licuadora.html")


@app.route("/api/licuadora/estado", methods=["GET"])
def licuadora_estado():
    import licuadora_bq as LB
    from modo_prueba import es_copia_prueba
    from services import bpm_rebanca
    mes = LB.mes_actual()
    est = LB.leer_estado(mes)
    pub = dict(est.get("publicacion") or {})
    if pub.get("bpm"):
        pub["bpm"] = {k: v for k, v in pub["bpm"].items() if k != "fallidos"}
    est["publicacion"] = pub or None
    archivos = {c: os.path.exists(LB.ruta(mes, n)) for c, n in LB.EXCELS_MENSAJERIA.items()}
    archivos["aprobacion"] = os.path.exists(LB.ruta(mes, LB.nombre_excel_aprobacion(mes)))
    tabla = None
    if request.args.get("tabla") == "1":
        try:
            tabla = LB.info_tabla(get_bigquery_client(), LB.tabla_final(mes))
        except Exception:
            tabla = None
    return jsonify({"success": True, "mes": mes, "estado": est, "trabajo": _licuadora_trabajo,
                    "parametros": LB.parametros(mes), "archivos": archivos, "tabla": tabla,
                    "tabla_nombre": LB.tabla_final(mes).replace(LB.P + ".", ""),
                    "copia_prueba": es_copia_prueba(), "falta_bpm": bpm_rebanca.falta_config(load_config())})


@app.route("/api/licuadora/parametros", methods=["POST"])
def licuadora_parametros():
    import licuadora_bq as LB
    d = request.get_json(silent=True) or {}
    try:
        p = {"gac": float(d["gac"]), "umbral_membresia": float(d["umbral_membresia"]),
             "membresia_baja": float(d["membresia_baja"]), "membresia_alta": float(d["membresia_alta"]),
             "mensaje": str(d.get("mensaje") or "")}
    except (KeyError, TypeError, ValueError):
        return jsonify({"success": False, "message": "Revisa los parámetros: deben ser números."}), 400
    if not (0 <= p["gac"] < 1):
        return jsonify({"success": False, "message": "El % de GACS va entre 0 y 1 (por ejemplo 0,238)."}), 400
    if p["mensaje"] and not p["mensaje"].endswith(" "):
        p["mensaje"] += " "
    LB.guardar_estado(LB.mes_actual(), parametros=p)
    return jsonify({"success": True, "parametros": p})


@app.route("/api/licuadora/calcular", methods=["POST"])
def licuadora_calcular():
    import licuadora_bq as LB
    ok = _licuadora_lanzar("calcular", _licuadora_calcular, LB.mes_actual(), registro_logs.usuario_sesion() or "")
    if not ok:
        return jsonify({"success": False, "message": "Ya hay un proceso de la licuadora corriendo."}), 409
    return jsonify({"success": True, "message": "Calculando la licuadora (toma unos minutos)."})


@app.route("/api/licuadora/subir", methods=["POST"])
def licuadora_subir():
    import licuadora_bq as LB
    # El Excel de la licuadora pesa 35–100 MB (el de octubre 97 MB); el límite general de Omnic es 16 MB.
    request.max_content_length = 250 * 1024 * 1024
    f = request.files.get("archivo")
    if not f or not f.filename.lower().endswith((".xlsx", ".xlsm")):
        return jsonify({"success": False, "message": "Sube el Excel aprobado (.xlsx)."}), 400
    contenido = f.read()
    mes = LB.mes_actual()
    with open(LB.ruta(mes, "aprobado_subido.xlsx"), "wb") as g:
        g.write(contenido)
    ok = _licuadora_lanzar("subir", _licuadora_subir, mes, contenido, registro_logs.usuario_sesion() or "")
    if not ok:
        return jsonify({"success": False, "message": "Ya hay un proceso de la licuadora corriendo."}), 409
    return jsonify({"success": True, "message": "Leyendo el Excel aprobado…"})


@app.route("/api/licuadora/publicar", methods=["POST"])
def licuadora_publicar():
    import licuadora_bq as LB
    from modo_prueba import es_copia_prueba
    from services import bpm_rebanca
    d = request.get_json(silent=True) or {}
    hacer_bq, hacer_bpm = bool(d.get("bigquery", True)), bool(d.get("bpm", True))
    solo_fallidos = bool(d.get("solo_fallidos"))
    mes = LB.mes_actual()
    if not os.path.exists(LB.ruta(mes, LB.ARCHIVO_APROBADO)):
        return jsonify({"success": False, "message": "Primero sube el Excel aprobado."}), 400
    if es_copia_prueba() and (hacer_bq or hacer_bpm):
        return jsonify({"success": False, "message": "La copia de prueba no escribe en BigQuery ni en el BPM. "
                        "Desmarca los dos para generar solo los Excel."}), 400
    if hacer_bpm and bpm_rebanca.falta_config(load_config()):
        return jsonify({"success": False, "message": bpm_rebanca.falta_config(load_config())}), 400
    if solo_fallidos and not os.path.exists(LB.ruta(mes, LB.ARCHIVO_FINAL)):
        return jsonify({"success": False, "message": "No hay una publicación anterior para reintentar."}), 400
    ok = _licuadora_lanzar("publicar", _licuadora_publicar, mes, hacer_bq and not solo_fallidos, hacer_bpm,
                           registro_logs.usuario_sesion() or "", solo_fallidos)
    if not ok:
        return jsonify({"success": False, "message": "Ya hay un proceso de la licuadora corriendo."}), 409
    return jsonify({"success": True, "message": "Publicando la licuadora…"})


@app.route("/api/licuadora/descargar/<clave>", methods=["GET"])
def licuadora_descargar(clave):
    import licuadora_bq as LB
    mes = LB.mes_actual()
    nombres = dict(LB.EXCELS_MENSAJERIA, aprobacion=LB.nombre_excel_aprobacion(mes))
    if clave not in nombres or not os.path.exists(LB.ruta(mes, nombres[clave])):
        return jsonify({"success": False, "message": "Ese archivo todavía no existe."}), 404
    return send_file(LB.ruta(mes, nombres[clave]), as_attachment=True, download_name=nombres[clave])


# ==================== MAIN ====================

if __name__ == "__main__":
    init_bigquery()
    # Sin debug ni reloader: un solo proceso, y por lo tanto un solo scheduler.
    # Con el reloader se levantaban dos procesos y cada tarea programada al
    # arrancar corría dos veces. Tras editar un .py hay que reiniciar a mano.
    # Puerto configurable con la variable de entorno PORT (por defecto 5000),
    # para poder correr una copia de prueba sin chocar con la aplicación real.
    app.run(debug=False, use_reloader=False, host="0.0.0.0",
            port=int(os.environ.get("PORT", "5000")))
