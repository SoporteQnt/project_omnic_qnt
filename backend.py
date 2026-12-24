import csv
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import shutil
import threading
from collections import deque
import requests
from datetime import datetime, timedelta, timezone
from pathlib import Path
from flask import Flask, current_app
from database import db, init_db, Campaign, ScheduledCSV, APIEndpoint, ScheduledQuery
from auto_campaigns import check_auto_campaigns_schedule
from werkzeug.utils import secure_filename
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.triggers.cron import CronTrigger  # 🔥 CORREGIDO: sin timedelta
from bigquery import count_query_results, escribir_resultados_campana
from conexion_bigquery import client, get_bigquery_client
from general_params import (
    get_campaign_check_interval_seconds,
    get_console_message_interval_seconds,
    get_log_retention_hours,
)
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

from servers import get_server
import registro_logs

# - ScheduledCSV: Modelo para tareas CSV programadas
# - APIEndpoint: Modelo para endpoints API configurables
# - upload_csv_to_api(): Carga CSV a API
# - consume_api(): Consume endpoints API
# - execute_scheduled_query(): Ejecuta queries programadas
# - execute_pending_tasks(): Ejecuta todas las tareas programadas
# - list_saved_csv_files(): Lista archivos CSV
# - save_csv_file(): Guarda archivos CSV
# - allowed_file(): Valida extensiones de archivos
# - read_csv_metadata(): Lee metadata de CSV
# - rotate_log_if_needed(): Rotación de logs

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_FOLDER = BASE_DIR / "uploads"
DOWNLOAD_FOLDER = BASE_DIR / "downloads"
LOG_FILE = BASE_DIR / "execution_log.txt"
CONFIG_FILE = BASE_DIR / "config.json"
ALLOWED_EXTENSIONS = {"csv"}
CAMPAIGN_SCHEDULER_JOB_ID = "execute_pending_tasks"
CONSOLE_MESSAGE_JOB_ID = "console_message_heartbeat"

CONFIG = {}


def load_config():
    try:
        with CONFIG_FILE.open("r", encoding="utf-8") as f:
            nuevo = json.load(f)
            if isinstance(nuevo, dict):
                CONFIG.clear()
                CONFIG.update(nuevo)
            logger.debug(f"Configuración cargada desde {CONFIG_FILE}")
    except FileNotFoundError:
        CONFIG.clear()
        logger.warning(f"No se encontró {CONFIG_FILE}. Usando configuración vacía.")
    except Exception as e:
        CONFIG.clear()
        logger.error(f"Error cargando {CONFIG_FILE}: {e}")
    return CONFIG


def get_authorization_headers(server_name: str | None = None):
    """Obtener headers de autorización con el token.

    Si se pasa `server_name`, intenta usar el token configurado para ese
    servidor en `config.json`. Si no existe, cae al token global
    `wolkvox-token`.
    """
    headers: dict[str, str] = {}
    token = ""

    if server_name:
        try:
            srv = get_server(server_name)
            if srv:
                t = srv.get("token")
                if t is not None and str(t).strip():
                    token = str(t).strip()
        except Exception:
            token = ""

    if not token:
        token = CONFIG.get("wolkvox-token") or ""

    if token:
        headers["Authorization"] = f"Bearer {token}"
        headers["wolkvox-token"] = token

    return headers


# Logging: tablero (memoria) = actividad en vivo; archivo = solo ejecución de tareas.
LOG_FORMAT = "%(asctime)s - %(levelname)s - %(message)s"
LOG_DATEFMT = "%Y-%m-%d %H:%M:%S"
LOG_MAX_LINES = 3000
# app_log.txt: todo lo que sale en consola; 5 MB por archivo, 10 respaldos
# (app_log.txt.1 ... .10), ~50 MB en total.
APP_LOG_FILE = BASE_DIR / "app_log.txt"
APP_LOG_MAX_BYTES = 5 * 1024 * 1024
APP_LOG_BACKUPS = 10
ACTIVITY_LOG_MAX_LINES = 300
_log_io_lock = threading.Lock()
_activity_log: deque[str] = deque(maxlen=ACTIVITY_LOG_MAX_LINES)
_activity_lock = threading.Lock()


# ============================================================
# NUEVO: ActivityLogHandler para capturar logs automáticamente
# ============================================================
class ActivityLogHandler(logging.Handler):
    """Envía los logs al panel del dashboard mediante _activity_log."""

    def emit(self, record):
        try:
            message = self.format(record)

            with _activity_lock:
                _activity_log.append(message)

        except Exception:
            self.handleError(record)


def _configure_logging() -> None:
    formatter = logging.Formatter(LOG_FORMAT, datefmt=LOG_DATEFMT)

    # logs/ (registro_logs.py): consola y errores en .txt. Antes del StreamHandler,
    # para que la consola de logging también quede en logs/consola.
    registro_logs.instalar()

    root = logging.getLogger()
    root.setLevel(logging.INFO)

    # -----------------------------
    # Consola
    # -----------------------------
    if not any(
        isinstance(h, logging.StreamHandler)
        and not isinstance(h, logging.FileHandler)
        for h in root.handlers
    ):
        console = logging.StreamHandler()
        console.setFormatter(formatter)
        root.addHandler(console)

    # -----------------------------
    # Dashboard (NUEVO)
    # -----------------------------
    if not any(
        isinstance(h, ActivityLogHandler)
        for h in root.handlers
    ):
        activity_handler = ActivityLogHandler()
        activity_handler.setFormatter(formatter)
        root.addHandler(activity_handler)

    # -----------------------------
    # Archivo con todo lo de la consola (scanner, cargas Wolkvox, errores).
    # El tablero solo guarda en memoria las últimas líneas (~1 hora) y se
    # borra al reiniciar; este archivo queda como historial. Rota por tamaño.
    # -----------------------------
    if not any(
        isinstance(h, RotatingFileHandler)
        and Path(h.baseFilename).resolve() == APP_LOG_FILE.resolve()
        for h in root.handlers
    ):
        app_file_handler = RotatingFileHandler(
            str(APP_LOG_FILE),
            maxBytes=APP_LOG_MAX_BYTES,
            backupCount=APP_LOG_BACKUPS,
            encoding="utf-8",
        )
        app_file_handler.setFormatter(formatter)
        root.addHandler(app_file_handler)

    # logs/errores: advertencias y errores de todo el código, con traceback.
    if not any(isinstance(h, registro_logs._ManejadorErrores) for h in root.handlers):
        root.addHandler(registro_logs.manejador_errores())

    # ==================================================
    # LOGGER EXECUTION
    # ==================================================
    execution_logger = logging.getLogger("execution")
    execution_logger.setLevel(logging.INFO)
    execution_logger.propagate = False

    if not any(
        isinstance(h, logging.FileHandler)
        for h in execution_logger.handlers
    ):
        file_handler = logging.FileHandler(
            str(LOG_FILE),
            encoding="utf-8"
        )

        file_handler.setFormatter(formatter)
        execution_logger.addHandler(file_handler)

    if not any(isinstance(h, registro_logs._ManejadorErrores) for h in execution_logger.handlers):
        execution_logger.addHandler(registro_logs.manejador_errores())

    # ==================================================
    # LOGGERS RUIDOSOS
    # ==================================================
    for noisy in (
        "apscheduler",
        "apscheduler.scheduler",
        "werkzeug"
    ):
        logging.getLogger(noisy).setLevel(logging.WARNING)


_configure_logging()
logger = logging.getLogger(__name__)
execution_logger = logging.getLogger("execution")


def _format_log_line(level: str, message: str) -> str:
    ts = datetime.now().strftime(LOG_DATEFMT)
    return f"{ts} - {level.upper()} - {message}"


def log_activity(message: str, level: str = "INFO") -> None:
    """Visible en el tablero (/api/recent_logs); no escribe en disco."""
    line = _format_log_line(level, message)
    with _activity_lock:
        _activity_log.append(line)


def log_to_file(message: str, level: str = "INFO") -> None:
    """Persiste en execution_log.txt y refleja en el tablero web."""
    log_fn = getattr(execution_logger, level.lower(), execution_logger.info)
    log_fn(message)
    log_activity(message, level)


def log_task(message: str, level: str = "INFO") -> None:
    """Ejecución real de tarea: archivo + tablero (una línea por mensaje)."""
    log_to_file(message, level)


def log_gui_action(action: str, **fields) -> None:
    """Acción desde la interfaz: solo tablero (no archivo)."""
    if fields:
        detail = ", ".join(f"{key}={value}" for key, value in fields.items())
        log_activity(f"[GUI] {action} — {detail}")
    else:
        log_activity(f"[GUI] {action}")


def _execution_log_file_handlers():
    """Handlers que escriben en execution_log.txt."""
    log_path = LOG_FILE.resolve()
    for handler in execution_logger.handlers:
        if isinstance(handler, logging.FileHandler):
            try:
                if Path(handler.baseFilename).resolve() == log_path:
                    yield handler
            except (TypeError, ValueError, OSError):
                continue


def _close_execution_log_handlers():
    for handler in list(_execution_log_file_handlers()):
        handler.close()
        execution_logger.removeHandler(handler)


def _attach_execution_log_handler():
    if any(True for _ in _execution_log_file_handlers()):
        return
    handler = logging.FileHandler(str(LOG_FILE), encoding="utf-8")
    handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=LOG_DATEFMT))
    execution_logger.addHandler(handler)


def _clave_sesiones():
    """
    Clave para firmar las sesiones (login): variable de entorno SECRET_KEY o
    "secret_key" de config.json. Si no hay, se genera una al azar y cada
    reinicio cierra las sesiones abiertas.
    """
    clave = os.environ.get("SECRET_KEY", "").strip()
    if not clave:
        try:
            with CONFIG_FILE.open("r", encoding="utf-8") as f:
                clave = str(json.load(f).get("secret_key") or "").strip()
        except Exception:
            clave = ""
    if not clave:
        import secrets
        clave = secrets.token_hex(32)
        try:
            datos = {}
            if CONFIG_FILE.exists():
                with CONFIG_FILE.open("r", encoding="utf-8") as f:
                    datos = json.load(f)
            if isinstance(datos, dict) and not datos.get("secret_key"):
                datos["secret_key"] = clave
                with CONFIG_FILE.open("w", encoding="utf-8") as f:
                    json.dump(datos, f, indent=2, ensure_ascii=False)
                logger.info("🔐 Se generó y guardó secret_key en config.json para conservar sesiones.")
        except Exception:
            logger.warning("⚠️ Sin secret_key en config.json ni SECRET_KEY: se usa una clave al azar "
                           "y las sesiones se cierran en cada reinicio.")
    return clave


app = Flask(__name__)
app.config["JSON_SORT_KEYS"] = False
app.config["SECRET_KEY"] = _clave_sesiones()
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("HTTPS", "").strip() == "1"
# Sin tiempo de sesión en la práctica (bcrodriguez 23/11/2026: «me toca estar iniciando sesión»):
# la cookie se renueva en cada petición, así que solo se cierra con Salir, un año sin entrar, un
# cambio de secret_key o si el usuario queda inactivo.
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=365)
app.config["UPLOAD_FOLDER"] = str(UPLOAD_FOLDER)
app.config["DOWNLOAD_FOLDER"] = str(DOWNLOAD_FOLDER)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024
app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{BASE_DIR / 'app.db'}"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
import pytz

init_db(app)
scheduler = BackgroundScheduler()
COLOMBIA_TZ = pytz.timezone("America/Bogota")

scheduler = BackgroundScheduler(
    timezone=COLOMBIA_TZ
)
scheduler.start()
for job in scheduler.get_jobs():
    if job.id.startswith('wolkvox_'):
        scheduler.remove_job(job.id)
        print(f"🗑️ Job viejo eliminado: {job.id}")
UPLOAD_FOLDER.mkdir(parents=True, exist_ok=True)
DOWNLOAD_FOLDER.mkdir(parents=True, exist_ok=True)
load_config()


def reschedule_campaign_check_job(seconds: int | None = None) -> int:
    """Reprograma el job de revisión de campañas sin reiniciar la aplicación."""
    interval = int(seconds) if seconds is not None else get_campaign_check_interval_seconds()
    scheduler.reschedule_job(
        CAMPAIGN_SCHEDULER_JOB_ID,
        trigger=IntervalTrigger(seconds=interval),
    )
    logger.info(f"Scheduler de campañas reprogramado: cada {interval} segundos")
    return interval


def reschedule_console_message_job(seconds: int | None = None) -> int:
    """Reprograma el mensaje en consola."""
    interval = (
        int(seconds)
        if seconds is not None
        else get_console_message_interval_seconds()
    )
    scheduler.reschedule_job(
        CONSOLE_MESSAGE_JOB_ID,
        trigger=IntervalTrigger(seconds=interval),
    )
    logger.info(f"Mensaje consola reprogramado: cada {interval} segundos")
    return interval


def get_wolkvox_params() -> dict:
    """Parametros extra para peticiones Wolkvox."""
    return {}


def upload_csv_to_api(filename: str, api_url: str):
    """Carga un CSV de uploads/ a la API indicada."""
    pass


def consume_api(endpoint_id: int):
    """Consume un endpoint registrado en APIEndpoint."""
    pass


def _today_range(now: datetime) -> tuple[datetime, datetime]:
    """Inicio y fin del dia calendario de now (hora local)."""
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = now.replace(hour=23, minute=59, second=59, microsecond=999999)
    return start, end


def campaign_to_log_dict(campaign: Campaign) -> dict:
    """Todos los campos de la campaña para el log de ejecución."""
    fecha = campaign.fecha_inicio
    return {
        "id": campaign.id,
        "nombre": campaign.nombre,
        "descripcion": campaign.descripcion or "",
        "operacion": campaign.operacion,
        "tipo": campaign.tipo,
        "tipo_campana": campaign.tipo_campana or "",
        "flujo_proceso_id": campaign.flujo_proceso_id or "",
        "usuario": campaign.usuario,
        "servidor": campaign.servidor or "",
        "api": campaign.api or "",
        "fecha_inicio": fecha.strftime("%Y-%m-%d %H:%M:%S") if fecha else "",
        "consulta": campaign.consulta or "",
        "total_clientes": int(campaign.total_clientes or 0),
        "clientes_llamados": int(campaign.clientes_llamados or 0),
        "clientes_contactados": int(campaign.clientes_contactados or 0),
        "ejecutada": bool(campaign.ejecutada),
    }


def get_client_count_from_query(campaign: Campaign) -> tuple[int | None, str | None]:
    """Obtiene cuantos clientes debe procesar la campaña segun su consulta BigQuery."""
    consulta = (campaign.consulta or "").strip()
    if not consulta:
        return None, "La campaña no tiene consulta definida."

    bq_client = get_bigquery_client()
    if bq_client is None:
        return None, "Cliente BigQuery no disponible."

    result = count_query_results(bq_client, consulta)
    if result.get("success"):
        return int(result.get("total", 0)), None
    return None, result.get("message", "Error al contar clientes.")


def _compact_log_value(key: str, value) -> str:
    text = str(value).replace("\n", " ").replace("\r", " ").strip()
    if key == "consulta" and len(text) > 100:
        return text[:100] + "…"
    return text


def format_campaign_execution_line(
    campaign: Campaign,
    *,
    prefix: str = "EJECUCION",
    clientes_query: int | None = None,
    nota: str = "",
) -> str:
    data = campaign_to_log_dict(campaign)
    if clientes_query is not None:
        data["clientes_a_ejecutar_query"] = clientes_query
    if nota:
        data["estado"] = nota
    fields = ", ".join(
        f"{key}={_compact_log_value(key, value)}" for key, value in data.items()
    )
    tag = f"[{prefix}]" if prefix else ""
    return f"{tag} {fields}"


def log_campaign_execution_line(
    campaign: Campaign,
    *,
    prefix: str = "EJECUCION",
    clientes_query: int | None = None,
    nota: str = "",
    level: str = "INFO",
) -> None:
    line = format_campaign_execution_line(
        campaign,
        prefix=prefix,
        clientes_query=clientes_query,
        nota=nota,
    )
    print(line, flush=True)
    log_task(line, level=level)


def get_campaigns_scheduled_for_today(now: datetime) -> list[Campaign]:
    """Campañas programadas para el dia calendario actual."""
    day_start, day_end = _today_range(now)
    return (
        Campaign.query.filter(
            Campaign.fecha_inicio.isnot(None),
            Campaign.fecha_inicio >= day_start,
            Campaign.fecha_inicio <= day_end,
        )
        .order_by(Campaign.fecha_inicio.asc())
        .all()
    )


def get_past_unexecuted_campaigns(now: datetime) -> list[Campaign]:
    """Campañas de dias anteriores que no se ejecutaron."""
    day_start, _ = _today_range(now)
    return (
        Campaign.query.filter(
            Campaign.fecha_inicio.isnot(None),
            Campaign.fecha_inicio < day_start,
            Campaign.ejecutada.is_(False),
        )
        .order_by(Campaign.fecha_inicio.asc())
        .all()
    )


def run_campaign_api_consumption(campaign: Campaign) -> bool:
    """Inicia la secuencia Wolkvox definida."""
    from campaign_execution import requires_wolkvox_execution, start_campaign_wolkvox_workflow_async

    load_config()
    if not requires_wolkvox_execution(campaign):
        log_task(
            f"[API] Campaña id={campaign.id} ({campaign.nombre}): "
            f"sin flujo Wolkvox; no se invocan APIs"
        )
        return False

    started = start_campaign_wolkvox_workflow_async(campaign.id, app)
    if started:
        log_task(
            f"[API] Campaña id={campaign.id} ({campaign.nombre}) "
            f"servidor={campaign.servidor or '-'} flujo={campaign.flujo_proceso_id}: "
            f"secuencia Wolkvox iniciada en segundo plano"
        )
    else:
        log_task(
            f"[API] Campaña id={campaign.id}: secuencia Wolkvox ya en ejecución",
            level="WARNING",
        )
    return started


def execute_campaign(campaign: Campaign):
    """Ejecuta una campaña del dia."""
    clientes_query, count_error = get_client_count_from_query(campaign)
    level = "WARNING" if count_error else "INFO"
    if not count_error and clientes_query is not None:
        campaign.total_clientes = clientes_query
        db.session.commit()

    run_campaign_api_consumption(campaign)
    campaign.ejecutada = True
    db.session.commit()

    nota = "ejecutada"
    if count_error:
        nota += f"; error_conteo={count_error}"
    from campaign_execution import requires_wolkvox_execution

    if requires_wolkvox_execution(campaign):
        nota += "; secuencia_wolkvox=en_curso"
    log_campaign_execution_line(
        campaign,
        clientes_query=clientes_query,
        nota=nota,
        level=level,
    )


def get_campaigns_due_for_execution(now: datetime) -> list[Campaign]:
    """Campañas de HOY cuya hora ya llegó y aún no se ejecutaron."""
    day_start, day_end = _today_range(now)
    return (
        Campaign.query.filter(
            Campaign.fecha_inicio.isnot(None),
            Campaign.fecha_inicio >= day_start,
            Campaign.fecha_inicio <= day_end,
            Campaign.fecha_inicio <= now,
            Campaign.ejecutada.is_(False),
        )
        .order_by(Campaign.fecha_inicio.asc())
        .all()
    )


LOG_BACKUP_GLOB = "execution_log_backup_*.txt"


def cleanup_old_log_files() -> list[str]:
    """Elimina archivos de log rotados más antiguos que log_retention_hours."""
    retention_hours = get_log_retention_hours()
    cutoff_ts = datetime.now().timestamp() - (retention_hours * 3600)
    deleted: list[str] = []

    for path in BASE_DIR.glob(LOG_BACKUP_GLOB):
        try:
            if path.resolve() == LOG_FILE.resolve():
                continue
            if path.stat().st_mtime < cutoff_ts:
                path.unlink()
                deleted.append(path.name)
        except OSError as e:
            logger.warning(f"No se pudo eliminar log antiguo {path.name}: {e}")

    if deleted:
        log_activity(
            f"Logs de respaldo eliminados (retención {retention_hours} h): {', '.join(deleted)}"
        )
    return deleted


def read_recent_log_lines(limit: int = 200) -> list[str]:
    """Últimas líneas de actividad para el tablero."""
    with _activity_lock:
        if not _activity_log:
            return []
        return list(_activity_log)[-limit:]


def rotate_log_if_needed():
    """Rota execution_log.txt al superar LOG_MAX_LINES."""
    with _log_io_lock:
        if not LOG_FILE.exists():
            return
        try:
            with LOG_FILE.open("r", encoding="utf-8", errors="replace") as f:
                line_count = sum(1 for _ in f)
        except OSError as e:
            logger.warning(f"No se pudo leer el log para rotación: {e}")
            return

        if line_count < LOG_MAX_LINES:
            return

        backup_file = BASE_DIR / (
            f"execution_log_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
        )
        _close_execution_log_handlers()
        try:
            shutil.copy2(LOG_FILE, backup_file)
            LOG_FILE.unlink(missing_ok=True)
            _attach_execution_log_handler()
            log_to_file(f"Archivo de log rotado: {backup_file.name}")
            cleanup_old_log_files()
        except OSError as e:
            _attach_execution_log_handler()
            logger.error(f"No se pudo rotar el log: {e}")


def execute_scheduled_query(query_id: int):
    """Ejecuta una consulta HTTP programada."""
    query = ScheduledQuery.query.get(query_id)
    if not query:
        log_task(f"Query {query_id} no encontrada.", level="ERROR")
        return
    try:
        log_task(f"Iniciando ejecución de consulta a API {query.api_url} (query_id={query_id})")
        headers = get_authorization_headers()
        response = requests.get(query.api_url, headers=headers, params=get_wolkvox_params())
        if response.status_code == 200:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"query_{query_id}_{timestamp}.json"
            filepath = DOWNLOAD_FOLDER / filename
            with filepath.open("w", encoding="utf-8") as f:
                f.write(response.text)
            query.last_run = datetime.now(timezone.utc).replace(tzinfo=None)
            query.last_status = "EXEC"
            query.last_error = None
            query.last_execution_time = datetime.now(timezone.utc).replace(tzinfo=None)
            db.session.commit()
            log_task(f"[EXEC] Query a {query.api_url}: Éxito, guardado en {filename}")
        else:
            error_msg = f"HTTP {response.status_code}"
            query.last_status = "FAILED"
            query.last_error = error_msg
            query.last_execution_time = datetime.now(timezone.utc).replace(tzinfo=None)
            db.session.commit()
            log_task(f"[EXEC] Query a {query.api_url}: Error {response.status_code}", level="WARNING")
    except Exception as e:
        error_msg = str(e)
        query.last_status = "FAILED"
        query.last_error = error_msg
        query.last_execution_time = datetime.now(timezone.utc).replace(tzinfo=None)
        db.session.commit()
        log_task(f"[EXEC] Error ejecutando query a {query.api_url}: {e}", level="ERROR")


def console_message_heartbeat():
    """Mensaje fijo en consola cada N segundos."""
    print(
        f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] Consultando campañas programadas...",
        flush=True,
    )


def execute_pending_tasks():
    """Orquestador del scheduler de campañas."""
    with app.app_context():
        try:
            rotate_log_if_needed()
            cleanup_old_log_files()
        except Exception as e:
            logger.error(f"Error en rotación de log (se continúa el ciclo): {e}")

        load_config()
        now = datetime.now()

        due_campaigns = get_campaigns_due_for_execution(now)
        today_campaigns = get_campaigns_scheduled_for_today(now)
        pendientes_hoy = sum(1 for c in today_campaigns if not c.ejecutada)

        if due_campaigns:
            log_activity(
                f"Scheduler: ejecutando {len(due_campaigns)} campaña(s) "
                f"({pendientes_hoy} pendiente(s) hoy)"
            )
        else:
            log_activity(
                f"Scheduler: sin campañas por ejecutar ahora "
                f"({pendientes_hoy} pendiente(s) hoy)"
            )

        for campaign in due_campaigns:
            try:
                execute_campaign(campaign)
            except Exception as e:
                log_task(
                    f"Error ejecutando campaña id={campaign.id} ({campaign.nombre}): {e}",
                    level="ERROR",
                )
                db.session.rollback()

        try:
            auto_result = check_auto_campaigns_schedule(app)
            if auto_result.get("due"):
                log_activity(
                    f"Scheduler automático: {auto_result.get('started', 0)} iniciada(s), "
                    f"{auto_result.get('skipped', 0)} omitida(s)"
                )
        except Exception as e:
            log_task(f"Error revisando campañas automáticas: {e}", level="ERROR")
            db.session.rollback()


# =============Elimina datos de las campñas============================
# Servidores activos (los blasters están inactivos temporalmente).
SERVIDORES_LIMPIEZA_DIARIA = [
    "operacion-interna",
    "qnt_digital",
]


def limpiar_campanas_wolkvox_diario():
    """
    Cierre diario (20:00): detiene las campañas en play y limpia todas las
    campañas de los servidores activos, para liberar los cupos y no dejar
    registros de un día para otro. Si detener falla, igual se intenta limpiar.
    """
    from auto_campaign_executor import _get_base_url_wolkvox

    servidores = SERVIDORES_LIMPIEZA_DIARIA

    total_limpiadas = 0
    total_detenidas = 0

    from modo_prueba import motivo_bloqueo_servidor

    with app.app_context():
        for servidor in servidores:
            # Copia de prueba: ninguno de estos servidores es 'prueba' → se omiten.
            motivo_copia = motivo_bloqueo_servidor(servidor)
            if motivo_copia:
                logger.warning(f"🧪 Limpieza diaria omitida para {servidor}: {motivo_copia}")
                continue
            try:
                token = _obtener_token_servidor(servidor)
                if not token:
                    logger.warning(f"⚠️ Sin token para {servidor}")
                    continue

                base_url = _get_base_url_wolkvox(servidor)
                url = f"{base_url}/api/v2/information.php?api=campaigns"

                resp = requests.get(url, headers={"wolkvox-token": token}, timeout=60)

                if not resp.ok:
                    logger.warning(f"⚠️ {servidor}: HTTP {resp.status_code}")
                    continue

                campanas = resp.json().get("data", [])

                for camp in campanas:
                    campaign_id = str(camp.get("campaign_id", "")).strip()
                    status = str(camp.get("status", "")).strip().lower()
                    records = str(camp.get("records", "0")).strip()
                    type_campaign = str(camp.get("type_campaign", "predictive")).strip()

                    # En play: detener primero (misma acción que el botón "Detener").
                    if status != "stopped":
                        stop_resp = requests.put(
                            f"{base_url}/api/v2/campaign.php",
                            params={"api": "stop", "campaign_id": campaign_id},
                            headers={"wolkvox-token": token},
                            timeout=60,
                        )
                        if stop_resp.ok:
                            total_detenidas += 1
                            logger.info(f"⏹️ {camp.get('campaign_name')} (ID={campaign_id}) detenida (estado '{status}')")
                        else:
                            logger.warning(
                                f"⏹️ No se pudo detener {campaign_id} (estado '{status}'): "
                                f"HTTP {stop_resp.status_code}; se intenta limpiar igual"
                            )

                    logger.info(f"🧹 Limpiando {camp.get('campaign_name')} (ID={campaign_id})")

                    clear_url = f"{base_url}/api/v2/campaign.php"
                    clear_params = {
                        "api": "clear_campaign",
                        "type_campaign": type_campaign,
                        "campaign_id": campaign_id,
                    }

                    clear_resp = requests.delete(
                        clear_url,
                        params=clear_params,
                        headers={"wolkvox-token": token},
                        timeout=60,
                    )

                    if clear_resp.ok:
                        total_limpiadas += 1
                        logger.info(f"✅ {camp.get('campaign_name')} limpiada")
                    else:
                        logger.warning(f"❌ No se pudo limpiar {campaign_id}: HTTP {clear_resp.status_code}")

            except Exception as e:
                logger.warning(f"❌ Error en {servidor}: {e}")

        logger.info(
            f"🏁 Limpieza diaria Wolkvox finalizada. Detenidas: {total_detenidas}, "
            f"limpiadas: {total_limpiadas}"
        )


servidores = [
        "operacion-interna",
        "qnt_digital",
        "qnt_juridico_blaster",
        "qnt_cobro_blaster",
        "Qnt_RBK_blaster",
        "Qnt_recaudo_blaster",
    ]
def _fetch_servidor(servidor, app):
    """Trae las campañas de UN servidor. Corre en un hilo del pool."""
    from auto_campaign_executor import _get_base_url_wolkvox
    from modo_prueba import (
        CAMPANAS_PERMITIDAS, es_copia_prueba, id_de_campana_wolkvox,
        motivo_bloqueo_destino, motivo_bloqueo_servidor,
    )

    # Copia de prueba: solo el servidor 'prueba' (además del filtro de total_campañas_hoy).
    motivo_copia = motivo_bloqueo_servidor(servidor)
    if motivo_copia:
        logger.warning(f"🧪 Tablero: {motivo_copia}")
        return servidor, []

    with app.app_context():
        try:
            base_url = _get_base_url_wolkvox(servidor)
            # Copia de prueba: el host debe ser el de 'prueba' (wv0016).
            motivo_copia = motivo_bloqueo_destino(base_url)
            if motivo_copia:
                logger.warning(f"🧪 Tablero: {motivo_copia}")
                return servidor, []

            token = _obtener_token_servidor(servidor)
            if not token:
                logger.warning(f"⚠️ Sin token para {servidor}")
                return servidor, []

            url = f"{base_url}/api/v2/real_time.php?api=campaigns"
            resp = requests.get(url, headers={"wolkvox-token": token}, timeout=20)

            if not resp.ok:
                logger.warning(f"⚠️ {servidor}: HTTP {resp.status_code}")
                return servidor, []

            campanas = resp.json().get("data", [])
            # Copia de prueba: el Tablero solo muestra la campaña permitida
            # (sin botones sobre otras campañas de la misma instancia).
            if es_copia_prueba():
                campanas = [c for c in campanas if id_de_campana_wolkvox(c) in CAMPANAS_PERMITIDAS]
            for c in campanas:
                c["servidor"] = servidor
            logger.info(f"✅ {servidor}: {len(campanas)} campañas")
            return servidor, campanas
        except Exception as e:
            logger.warning(f"❌ Error en {servidor}: {e}")
            return servidor, []


def limpiar_campana_wolkvox_por_id(server_name, campaign_id, token=None):
    """
    Limpia TODOS los registros de una campaña específica en Wolkvox.
    Requiere el server_name y campaign_id. Si no se pasa token, lo obtiene
    con _obtener_token_servidor (definido en este mismo módulo).
    """
    from auto_campaign_executor import _get_base_url_wolkvox

    campaign_id = str(campaign_id).strip()
    if not campaign_id:
        logger.warning("⚠️ limpiar_campana_wolkvox_por_id: campaign_id vacío")
        return False

    # Copia de prueba: solo el servidor 'prueba', la campaña permitida y el
    # host de 'prueba' (wv0016).
    from modo_prueba import es_copia_prueba, motivo_bloqueo_objetivo
    motivo_copia = motivo_bloqueo_objetivo(
        server_name, campaign_id,
        url=_get_base_url_wolkvox(server_name) if es_copia_prueba() else None,
    )
    if motivo_copia:
        logger.warning(f"🧪 clear_campaign campaña={campaign_id} rechazado: {motivo_copia}")
        return False

    if not token:
        token = _obtener_token_servidor(server_name)   # 👈 esta función ya está en backend.py
    if not token:
        logger.warning(f"⚠️ Sin token para limpiar campaña {campaign_id} en {server_name}")
        return False

    # Registro de cada limpieza: código HTTP y texto de la respuesta, sin
    # token (se reemplaza por ***), sin números largos (se enmascaran),
    # sin URL completa ni cabeceras. Las excepciones se registran solo por
    # su tipo, porque su mensaje puede incluir la URL.
    from wolkvox_filtros import resumen_respuesta_segura, respuesta_campana_ya_vacia

    etiqueta = f"clear_campaign campaña={campaign_id} servidor={server_name}"

    try:
        base_url = _get_base_url_wolkvox(server_name)
        clear_url = f"{base_url}/api/v2/campaign.php"

        # Detectar tipo de campaña consultando la info de la campaña
        type_campaign = "predictive"  # default
        origen_tipo = "por defecto"
        # True solo si la consulta de campañas confirmó que este ID existe.
        # Se usa también para aceptar el 404 de "campaña ya vacía".
        encontrada = False
        try:
            info_url = f"{base_url}/api/v2/information.php?api=campaigns"
            info_resp = requests.get(
                info_url,
                headers={"wolkvox-token": token},
                timeout=30,
            )
            if info_resp.ok:
                for camp in info_resp.json().get("data", []):
                    if str(camp.get("campaign_id", "")).strip() == campaign_id:
                        type_campaign = str(camp.get("type_campaign", "predictive")).strip()
                        origen_tipo = "detectado"
                        encontrada = True
                        break
            logger.info(
                f"🧹 {etiqueta} detección de tipo → HTTP {info_resp.status_code}, "
                f"campaña {'encontrada' if encontrada else 'no encontrada'}"
            )
        except Exception as e:
            logger.warning(
                f"⚠️ {etiqueta} no se pudo detectar el tipo ({type(e).__name__}); "
                f"se usa '{type_campaign}'"
            )

        clear_params = {
            "api": "clear_campaign",
            "type_campaign": type_campaign,
            "campaign_id": campaign_id,
        }

        clear_resp = requests.delete(
            clear_url,
            params=clear_params,
            headers={"wolkvox-token": token},
            timeout=60,
        )

        linea = (
            f"🧹 {etiqueta} type_campaign={type_campaign} ({origen_tipo}) → "
            f"HTTP {clear_resp.status_code} | respuesta: "
            f"{resumen_respuesta_segura(clear_resp.text, token)}"
        )

        if clear_resp.ok:
            logger.info(linea)
            logger.info(f"🧹 Campaña {campaign_id} ({server_name}) limpiada antes del cargue")
            return True

        # Campaña ya vacía: Wolkvox responde 404 "have not been deleted". Ya
        # está en el estado deseado, así que cuenta como limpieza exitosa, pero
        # SOLO si la consulta previa confirmó que la campaña existe: ese mensaje
        # es genérico y también podría salir con un ID o tipo incorrectos.
        if respuesta_campana_ya_vacia(clear_resp.status_code, clear_resp.text):
            if encontrada:
                logger.info(linea)
                logger.info(
                    f"🧹 Campaña {campaign_id} ({server_name}) ya estaba vacía "
                    f"(HTTP 404 'have not been deleted'): se considera limpia"
                )
                return True
            logger.warning(linea)
            logger.warning(
                f"❌ Campaña {campaign_id} ({server_name}): Wolkvox respondió 404 "
                f"'have not been deleted', pero no se confirmó que la campaña exista "
                f"(no encontrada o no se pudo consultar): se cuenta como fallo"
            )
            return False

        logger.warning(linea)
        logger.warning(f"❌ No se pudo limpiar campaña {campaign_id} en {server_name}")
        return False

    except Exception as e:
        logger.error(f"❌ {etiqueta} error al limpiar ({type(e).__name__})")
        return False


def liberar_campanas_terminadas(server_name, campaign_id_a_cargar, token=None):
    """
    Antes de una carga: detiene y limpia las campañas del mismo servidor que
    ya terminaron (en play con 0 registros; regla en
    wolkvox_filtros.campanas_terminadas), para liberar su cupo de "en play".
    Aplica a todas las campañas del servidor, también a las prendidas a mano.

    Nunca toca la campaña que se va a cargar ni las que tienen una carga en
    curso. No lanza excepciones: si algo falla se registra y la carga sigue.
    En la copia de prueba no hace nada.
    Devuelve la lista de IDs detenidos y limpiados.
    """
    from auto_campaign_executor import _get_base_url_wolkvox
    from wolkvox_filtros import campanas_terminadas, resumen_respuesta_segura

    if es_copia_prueba():
        return []

    contexto = f"Antes de cargar la campaña {campaign_id_a_cargar} en {server_name}"
    liberadas = []
    try:
        token = token or _obtener_token_servidor(server_name)
        if not token:
            logger.warning(f"🔎 {contexto}: sin token, no se revisan campañas terminadas")
            return []

        base_url = _get_base_url_wolkvox(server_name)
        resp = requests.get(
            f"{base_url}/api/v2/information.php?api=campaigns",
            headers={"wolkvox-token": token},
            timeout=30,
        )
        if not resp.ok:
            logger.warning(
                f"🔎 {contexto}: no se pudo consultar las campañas (HTTP {resp.status_code}); "
                f"no se revisan campañas terminadas"
            )
            return []

        terminadas = campanas_terminadas(
            resp.json().get("data", []), server_name, excluir_ids=[campaign_id_a_cargar]
        )
        if not terminadas:
            logger.info(f"🔎 {contexto}: ninguna campaña terminada en el servidor")
            return []

        for camp in terminadas:
            campaign_id = str(camp.get("campaign_id")).strip()
            nombre = camp.get("campaign_name") or campaign_id
            logger.info(
                f"🔎 {contexto}: {nombre} (ID={campaign_id}) terminó "
                f"(estado '{camp.get('status')}', 0 registros) → detener y limpiar"
            )
            try:
                stop_resp = requests.put(
                    f"{base_url}/api/v2/campaign.php",
                    params={"api": "stop", "campaign_id": campaign_id},
                    headers={"wolkvox-token": token},
                    timeout=60,
                )
                detenida = stop_resp.ok
                if not detenida:
                    logger.warning(
                        f"⏹️ No se pudo detener {campaign_id}: HTTP {stop_resp.status_code} | "
                        f"{resumen_respuesta_segura(stop_resp.text, token)}; se intenta limpiar igual"
                    )
            except Exception as exc:
                detenida = False
                logger.warning(f"⏹️ Error al detener {campaign_id} ({type(exc).__name__}); se intenta limpiar igual")

            limpia = limpiar_campana_wolkvox_por_id(server_name, campaign_id, token=token)
            logger.info(
                f"⏹️🧹 Campaña terminada {nombre} (ID={campaign_id}) en {server_name} → "
                f"detenida={detenida}, limpia={limpia}"
            )
            if detenida:
                liberadas.append(campaign_id)
    except Exception as exc:
        logger.warning(f"🔎 {contexto}: error revisando campañas terminadas ({type(exc).__name__})")
    return liberadas


def total_campañas_hoy(app=None):
    """Versión CONCURRENTE: consulta SOLO los servidores específicos."""
    app = app or current_app._get_current_object()
    
    servidores = [
        "operacion-interna",
        "qnt_digital_2_dashboard",
        "qnt_juridico_blaster",
        "qnt_cobro_blaster",
        "Qnt_RBK_blaster",
        "Qnt_recaudo_blaster",
    ]

    # Copia de prueba: el Tablero solo consulta el servidor 'prueba', para no
    # mostrar (ni ofrecer botones sobre) campañas de servidores reales.
    from modo_prueba import es_copia_prueba, SERVIDOR_PRUEBA
    if es_copia_prueba():
        servidores = [SERVIDOR_PRUEBA]

    todas_las_campañas = []
    servidores_activos = []

    with ThreadPoolExecutor(max_workers=len(servidores)) as executor:
        futures = {executor.submit(_fetch_servidor, s, app): s for s in servidores}
        for future in as_completed(futures):
            servidor, campanas = future.result()
            if campanas:
                todas_las_campañas.extend(campanas)
                servidores_activos.append(servidor)

    logger.info(f"📊 Total campañas: {len(todas_las_campañas)}")
    return {
        "campañas": todas_las_campañas,
        "servidores": servidores_activos,
        "total": len(todas_las_campañas),
    }


# ============Toker de wokvox
def _obtener_token_servidor(server_name):
    """Obtiene el token Wolkvox de un servidor específico."""
    try:
        srv = get_server(server_name)
        if srv:
            token = srv.get("token") or ""
            return token.strip() or None
    except Exception:
        pass
    return None


# ========== EJECUTAR BIGQUERY_PROCESSOR ==========
def ejecutar_bigquery_processor(fecha: str = None):
    """
    Ejecuta bigquery_processor.py para procesar los datos descargados.
    """
    import subprocess
    import sys
    from datetime import datetime
    
    if fecha is None:
        fecha = datetime.now().strftime("%Y-%m-%d")
    
    try:
        # Verificar que el archivo existe
        if not os.path.exists("bigquery_processor.py"):
            log_task(f"❌ No se encontró bigquery_processor.py", level="ERROR")
            return False
        
        log_task(f"🔄 Ejecutando bigquery_processor.py para {fecha}...")

        # Se captura la salida para que quede en app_log.txt y, si falla, la
        # causa llegue a execution_log.txt (antes solo se veía el código).
        # PYTHONIOENCODING: en Windows la salida por tubería usa cp1252 y los
        # emojis del log del script darían UnicodeEncodeError.
        resultado = subprocess.run(
            [sys.executable, "bigquery_processor.py", fecha],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            timeout=3600  # 1 hora máximo
        )

        lineas = (resultado.stdout + resultado.stderr).splitlines()
        for linea in lineas:
            logger.info(f"[bigquery_processor] {linea}")

        if resultado.returncode == 0:
            log_task(f"✅ bigquery_processor.py completado exitosamente para {fecha}")
            return True
        elif resultado.returncode == 2:  # CODIGO_SALIDA_SIN_CDR
            log_task(f"⚠️ bigquery_processor.py: sin archivos CDR para {fecha}, no se procesó", level="WARNING")
            return False
        else:
            log_task(f"❌ bigquery_processor.py falló con código {resultado.returncode}", level="ERROR")
            for linea in lineas[-15:]:
                log_task(f"   {linea}", level="ERROR")
            return False
            
    except subprocess.TimeoutExpired:
        log_task(f"❌ bigquery_processor.py excedió el tiempo límite (1 hora)", level="ERROR")
        return False
    except Exception as e:
        log_task(f"❌ Error ejecutando bigquery_processor.py: {e}", level="ERROR")
        return False


def reprocesar_dia_anterior():
    """
    Vuelve a bajar los CDR completos del día anterior y reprocesa
    Embudos_Robot_Advanced para ese día. Sin esto, las ventas hechas después
    de la última corrida (o un día cuya corrida de la tarde falló) nunca
    quedaban marcadas. Si ayer fue domingo (sin llamadas) toma el sábado.
    """
    anterior = datetime.now() - timedelta(days=1)
    if anterior.weekday() == 6:
        anterior -= timedelta(days=1)
    fecha = anterior.strftime("%Y-%m-%d")
    log_task(f"🔁 Reproceso del embudo del día anterior ({fecha})...")

    try:
        from download_auto import descargar_todos_los_reportes
        descargar_todos_los_reportes(fecha, procesar=False)
    except Exception as e:
        log_task(f"⚠️ No se pudieron volver a bajar los CDR de {fecha}: {e}", level="WARNING")
    # Los AMD no se vuelven a bajar (solo dan nombres de campaña y gastan
    # consultas de la API): se usan los guardados en la descarga de las 18:00.

    return ejecutar_bigquery_processor(fecha)


def programar_bigquery_processor():
    """
    Programa bigquery_processor.py para ejecutarse después de cada descarga.
    """
    from config import HORARIOS_EJECUCION
    
    if not os.path.exists("bigquery_processor.py"):
        logger.warning("⚠️ bigquery_processor.py no encontrado")
        return
    
    logger.info("="*60)
    logger.info("📦 PROGRAMANDO BIGQUERY_PROCESSOR")
    logger.info("="*60)
    
    for horario in HORARIOS_EJECUCION:
        hora, minuto = horario.split(":")
        # Sumar 5 minutos al horario de descarga
        minuto_ajustado = int(minuto) + 5
        if minuto_ajustado >= 60:
            minuto_ajustado = minuto_ajustado - 60
            hora_ajustada = int(hora) + 1
        else:
            hora_ajustada = int(hora)
        
        if hora_ajustada >= 24:
            hora_ajustada = hora_ajustada - 24
        
        hora_str = f"{hora_ajustada:02d}:{minuto_ajustado:02d}"
        
        trigger = CronTrigger(hour=hora_ajustada, minute=minuto_ajustado)
        scheduler.add_job(
            ejecutar_bigquery_processor,
            trigger=trigger,
            id=f"bigquery_processor_{horario}",
            replace_existing=True,
            args=[None]  # fecha=None = hoy
        )
        logger.info(f"   ✅ bigquery_processor programado a las {hora_str} (después de descarga a las {horario})")

    scheduler.add_job(
        reprocesar_dia_anterior,
        trigger=CronTrigger(day_of_week="mon-sat", hour=6, minute=30),
        id="bigquery_processor_dia_anterior",
        replace_existing=True,
    )
    logger.info("   ✅ Reproceso del día anterior programado a las 06:30 (lun-sáb)")

    logger.info("="*60)


# ========== INICIALIZAR DESCARGA AUTOMÁTICA ==========

def init_auto_download_on_startup():
    """Inicializa los sistemas de descargas automáticas al iniciar la aplicación."""
    try:
        from config import DESCARGAR_CDR, DESCARGAR_AMD, MODO_DESCARGA, HORARIOS_EJECUCION
        import importlib.util
        
        logger.info("="*60)
        logger.info("📦 SISTEMA DE DESCARGAS AUTOMÁTICAS")
        logger.info("="*60)
        logger.info(f"📅 Modo: {MODO_DESCARGA}")
        logger.info(f"📋 CDR: {'ACTIVADO' if DESCARGAR_CDR else 'DESACTIVADO'}")
        logger.info(f"📋 AMD: {'ACTIVADO' if DESCARGAR_AMD else 'DESACTIVADO'}")
        logger.info(f"🕐 Horarios: {', '.join(HORARIOS_EJECUCION)}")
        logger.info("="*60)
        
        # ===== PROGRAMAR BIGQUERY_PROCESSOR =====
        programar_bigquery_processor()
        
        #  INICIAR CDR
        if DESCARGAR_CDR:
            spec = importlib.util.find_spec("download_auto")
            if spec is not None:
                from download_auto import iniciar_scheduler, estado_scheduler
                logger.info("🔄 Activando descargas automáticas CDR...")
                resultado = iniciar_scheduler()
                if resultado:
                    logger.info("✅ Descargas automáticas CDR ACTIVADAS")
                else:
                    logger.warning("⚠️ No se pudieron activar las descargas CDR")
            else:
                logger.info("⏭️ Módulo download_auto no encontrado.")
        else:
            logger.info("⏭️ Descargas CDR desactivadas en config.py")
        
        #  INICIAR AMD - ESTA ES LA PARTE QUE FALLA
        if DESCARGAR_AMD:
            spec = importlib.util.find_spec("download_campaign_detail")
            if spec is not None:
                from download_campaign_detail import iniciar_scheduler_amd, estado_scheduler_amd
                logger.info("🔄 Activando descargas automáticas AMD...")
                
                #  EJECUTAR EL SCHEDULER
                resultado = iniciar_scheduler_amd()  # ← ESTO DEBE CORRER
                
                if resultado:
                    logger.info("✅ Descargas automáticas AMD ACTIVADAS")
                else:
                    logger.warning("⚠️ No se pudieron activar las descargas AMD")
            else:
                logger.info("⏭️ Módulo download_campaign_detail no encontrado.")
        else:
            logger.info("⏭️ Descargas AMD desactivadas en config.py")
            
    except ImportError as e:
        logger.error(f"Error importando config: {e}")
    except Exception as e:
        logger.error(f"Error inicializando descargas automáticas: {e}")
        import traceback
        traceback.print_exc()


# ==================================================
# 🔄 POLLING DE ESTADOS SMS (CORREGIDO)
# ==================================================

def polling_estados_sms():
    """
    Consulta el estado de los SMS pendientes y actualiza BigQuery.
    Se ejecuta cada 10 minutos.
    """
    try:
        logger.info("="*60)
        logger.info("🔄 POLLING DE ESTADOS SMS")
        logger.info("="*60)
        
        # Obtener configuración de Infobip
        config = load_config()
        infobip_config = config.get("infobip", {})
        api_key = infobip_config.get("api_key", "").strip()
        base_url = infobip_config.get("base_url", "").strip()
        
        if not api_key or not base_url:
            logger.error("❌ Configuración de Infobip incompleta")
            return
        
        # Obtener cliente de BigQuery
        from conexion_bigquery import get_bigquery_client
        client = get_bigquery_client()
        
        if not client:
            logger.error("❌ No se pudo conectar a BigQuery")
            return
        
        # 🔥 Importar la función CORRECTA desde sms_service
        from services.sms_service import actualizar_estados_pendientes
        
        # Ejecutar polling
        resultado = actualizar_estados_pendientes(
            api_key=api_key,
            base_url=base_url,
            client=client
        )
        
        logger.info(f"📊 Resultado del polling: {resultado}")
        logger.info("="*60)
        
    except Exception as e:
        logger.exception(f"❌ Error en polling de estados: {e}")


# ==================================================
#  POLLING DE ESTADOS SMS - CADA 10 MINUTOS
# ==================================================

# En una copia de prueba (WOLKVOX_COPIA_PRUEBA=1) no se programa: el polling
# actualiza en BigQuery los estados de los SMS de producción.
from modo_prueba import es_copia_prueba

if es_copia_prueba():
    logger.warning("🧪 WOLKVOX_COPIA_PRUEBA=1: no se programa el polling de estados SMS.")
else:
    scheduler.add_job(
        polling_estados_sms,
        trigger=IntervalTrigger(minutes=10),
        id="sms_polling_estados",
        replace_existing=True,
        next_run_time=datetime.now() + timedelta(seconds=60)  # Primera en 60s
    )
    logger.info("✅ Polling de estados SMS programado cada 10 minutos")


# ========== INICIALIZAR SCHEDULER ==========
_initial_interval = get_campaign_check_interval_seconds()
_console_interval = get_console_message_interval_seconds()
_now = datetime.now()
scheduler.add_job(
    execute_pending_tasks,
    trigger=IntervalTrigger(seconds=_initial_interval),
    id=CAMPAIGN_SCHEDULER_JOB_ID,
    replace_existing=True,
)
scheduler.add_job(
    console_message_heartbeat,
    trigger=IntervalTrigger(seconds=_console_interval),
    id=CONSOLE_MESSAGE_JOB_ID,
    replace_existing=True,
    next_run_time=_now,
)
scheduler.add_job(
    limpiar_campanas_wolkvox_diario,
    trigger=CronTrigger(hour=20, minute=0),
    id="limpiar_campanas_wolkvox_diario",
    replace_existing=True,
)
# Cierre del horario de contacto (horario_contacto.py): job cierre_horario_contacto
# en app.py, cada minuto, al cierre del horario de ese día (ajustable en
# Programaciones › Horarios): detiene y limpia Wolkvox y pausa EstaQ. La limpieza
# de las 20:00 queda de respaldo.
logger.info(
    f"Scheduler de campañas iniciado: cada {_initial_interval} segundos"
)
logger.info(
    f"Mensaje consola (independiente): cada {_console_interval} segundos"
)
log_activity("Aplicación iniciada; monitoreo de campañas activo")
console_message_heartbeat()

# ========== INICIAR DESCARGAS AUTOMÁTICAS ==========
# En una copia de prueba (WOLKVOX_COPIA_PRUEBA=1) no se inician: las descargas
# CDR/AMD y el bigquery_processor programado escriben en Embudos_Robot_Advanced
# de producción.
from modo_prueba import es_copia_prueba

if es_copia_prueba():
    logger.warning(
        "🧪 WOLKVOX_COPIA_PRUEBA=1: copia de prueba. No se inician las descargas "
        "CDR/AMD ni el bigquery_processor programado."
    )
elif not (load_config().get("descargas_wolkvox") or {}).get("activo", True):
    # Interruptor por copia (config.json no va a git): sin la clave siguen activas, como antes.
    logger.warning(
        "⏭️ descargas_wolkvox.activo = false en config.json: no se inician las descargas "
        "CDR/AMD ni el bigquery_processor programado en esta copia."
    )
else:
    init_auto_download_on_startup()