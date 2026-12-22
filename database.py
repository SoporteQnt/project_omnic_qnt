from datetime import datetime, timezone

import pytz
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import inspect, text

db = SQLAlchemy()

_COLOMBIA_TZ = pytz.timezone("America/Bogota")


def _ahora_utc():
    """Hora UTC sin zona (reemplazo de datetime.utcnow, obsoleto)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _ahora_colombia():
    """Hora de Colombia sin zona, como el resto de fechas de programaciones Wolkvox."""
    return datetime.now(_COLOMBIA_TZ).replace(tzinfo=None)


def _ensure_campaign_columns():
    """Agrega columnas nuevas a campaign_parametrization si la tabla ya existía."""
    inspector = inspect(db.engine)
    if "campaign_parametrization" not in inspector.get_table_names():
        return

    existing = {col["name"] for col in inspector.get_columns("campaign_parametrization")}
    migrations = {
        "servidor": "ALTER TABLE campaign_parametrization ADD COLUMN servidor VARCHAR(255) DEFAULT ''",
        "api": "ALTER TABLE campaign_parametrization ADD COLUMN api VARCHAR(255) DEFAULT ''",
        "total_clientes": "ALTER TABLE campaign_parametrization ADD COLUMN total_clientes INTEGER DEFAULT 0",
        "clientes_llamados": "ALTER TABLE campaign_parametrization ADD COLUMN clientes_llamados INTEGER DEFAULT 0",
        "clientes_contactados": "ALTER TABLE campaign_parametrization ADD COLUMN clientes_contactados INTEGER DEFAULT 0",
        "ejecutada": "ALTER TABLE campaign_parametrization ADD COLUMN ejecutada INTEGER DEFAULT 0",
        "tipo_campana": "ALTER TABLE campaign_parametrization ADD COLUMN tipo_campana VARCHAR(50) DEFAULT ''",
        "flujo_proceso_id": "ALTER TABLE campaign_parametrization ADD COLUMN flujo_proceso_id VARCHAR(100) DEFAULT ''",
    }
    for column, ddl in migrations.items():
        if column not in existing:
            db.session.execute(text(ddl))
    db.session.commit()


def _ensure_auto_campaign_columns():
    """Agrega columnas nuevas a auto_campaign si la tabla ya existia."""
    inspector = inspect(db.engine)
    if "auto_campaign" not in inspector.get_table_names():
        return

    existing = {col["name"] for col in inspector.get_columns("auto_campaign")}
    migrations = {
        "operation": "ALTER TABLE auto_campaign ADD COLUMN operation VARCHAR(255) DEFAULT ''",
        "type": "ALTER TABLE auto_campaign ADD COLUMN type VARCHAR(255) DEFAULT ''",
        "campaign_type": "ALTER TABLE auto_campaign ADD COLUMN campaign_type VARCHAR(50) DEFAULT ''",
        "description": "ALTER TABLE auto_campaign ADD COLUMN description TEXT DEFAULT ''",
        "start_date": "ALTER TABLE auto_campaign ADD COLUMN start_date DATETIME",
        "user_name": "ALTER TABLE auto_campaign ADD COLUMN user_name VARCHAR(255) DEFAULT ''",
        "last_precount": "ALTER TABLE auto_campaign ADD COLUMN last_precount INTEGER DEFAULT 0",
        "flujo_proceso_id": "ALTER TABLE auto_campaign ADD COLUMN flujo_proceso_id VARCHAR(100) DEFAULT ''",
    }
    for column, ddl in migrations.items():
        if column not in existing:
            db.session.execute(text(ddl))
    db.session.commit()


def _ensure_ivr_cargue_columns():
    """Agrega columnas nuevas a ivr_cargues (historial IVR EstaQ) si la tabla ya existía."""
    inspector = inspect(db.engine)
    if "ivr_cargues" not in inspector.get_table_names():
        return

    existing = {col["name"] for col in inspector.get_columns("ivr_cargues")}
    migrations = {
        "tipo_marcado": "ALTER TABLE ivr_cargues ADD COLUMN tipo_marcado VARCHAR(20)",
        "programacion_id": "ALTER TABLE ivr_cargues ADD COLUMN programacion_id INTEGER",
        "usuario": "ALTER TABLE ivr_cargues ADD COLUMN usuario VARCHAR(100)",
    }
    for column, ddl in migrations.items():
        if column not in existing:
            db.session.execute(text(ddl))
    db.session.commit()


# Recurrentes "cada N minutos" (programaciones_intervalo.py): mismas columnas en
# SMS, Robot e IVR (_ColumnasIntervalo). hora_fin ya existía en Robot.
_COLUMNAS_INTERVALO = {
    "cada_minutos": "INTEGER",
    "hora_fin": "VARCHAR(5)",
    "descanso_inicio": "VARCHAR(5)",
    "descanso_fin": "VARCHAR(5)",
    "ultima_vuelta": "DATETIME",
    "vueltas_hoy": "INTEGER DEFAULT 0",
    "enviados_hoy": "INTEGER DEFAULT 0",
    "resumen_vuelta": "TEXT",
}


def _migraciones_intervalo(tabla):
    return {columna: f"ALTER TABLE {tabla} ADD COLUMN {columna} {tipo}" for columna, tipo in _COLUMNAS_INTERVALO.items()}


def _quitar_columnas_retiradas():
    """
    excluir_enviados la alcanzó a crear una versión de prueba de las vueltas
    (22/10/2026, solo en el PC donde se probó) y ya no está en los modelos. En
    programaciones_email_recurrentes es NOT NULL sin valor por defecto y haría
    fallar cada alta, así que se borra donde exista (DROP COLUMN, SQLite 3.35+).
    """
    inspector = inspect(db.engine)
    tablas = ("programaciones_email_recurrentes", "programaciones_sms", "programaciones_campanas", "programaciones_ivr")
    for tabla in tablas:
        if tabla in inspector.get_table_names() and "excluir_enviados" in {c["name"] for c in inspector.get_columns(tabla)}:
            db.session.execute(text(f"ALTER TABLE {tabla} DROP COLUMN excluir_enviados"))
    db.session.commit()


def _ensure_programacion_campana_columns():
    """Agrega columnas nuevas a programaciones_campanas (Wolkvox) si la tabla ya existía."""
    inspector = inspect(db.engine)
    if "programaciones_campanas" not in inspector.get_table_names():
        return

    existing = {col["name"] for col in inspector.get_columns("programaciones_campanas")}
    migrations = {
        "ultimo_error": "ALTER TABLE programaciones_campanas ADD COLUMN ultimo_error TEXT",
        "intentos_hoy": "ALTER TABLE programaciones_campanas ADD COLUMN intentos_hoy INTEGER DEFAULT 0",
        "fecha_ultimo_intento": "ALTER TABLE programaciones_campanas ADD COLUMN fecha_ultimo_intento DATETIME",
        "campaign_type": "ALTER TABLE programaciones_campanas ADD COLUMN campaign_type VARCHAR(50) DEFAULT 'predictive'",
        "fecha_inicio": "ALTER TABLE programaciones_campanas ADD COLUMN fecha_inicio VARCHAR(10)",
        "prefijo": "ALTER TABLE programaciones_campanas ADD COLUMN prefijo VARCHAR(10)",
        "iniciar_al_cargar": "ALTER TABLE programaciones_campanas ADD COLUMN iniciar_al_cargar BOOLEAN NOT NULL DEFAULT 1",
        "saludo_id": "ALTER TABLE programaciones_campanas ADD COLUMN saludo_id INTEGER",
        "excluir_duplicados": "ALTER TABLE programaciones_campanas ADD COLUMN excluir_duplicados BOOLEAN NOT NULL DEFAULT 1",
        "esperar_servidor": "ALTER TABLE programaciones_campanas ADD COLUMN esperar_servidor VARCHAR(255)",
        "esperar_campana": "ALTER TABLE programaciones_campanas ADD COLUMN esperar_campana VARCHAR(100)",
        "fecha_inicio_al_terminar": "ALTER TABLE programaciones_campanas ADD COLUMN fecha_inicio_al_terminar DATETIME",
        "usuario": "ALTER TABLE programaciones_campanas ADD COLUMN usuario VARCHAR(255)",
        **_migraciones_intervalo("programaciones_campanas"),
    }
    for column, ddl in migrations.items():
        if column not in existing:
            db.session.execute(text(ddl))
    db.session.commit()


def _ensure_programacion_ivr_columns():
    """Agrega columnas nuevas a programaciones_ivr (EstaQ) si la tabla ya existía."""
    inspector = inspect(db.engine)
    if "programaciones_ivr" not in inspector.get_table_names():
        return

    existing = {col["name"] for col in inspector.get_columns("programaciones_ivr")}
    migrations = {
        "tipo_programacion": "ALTER TABLE programaciones_ivr ADD COLUMN tipo_programacion VARCHAR(20) DEFAULT 'simple'",
        "hora_inicio": "ALTER TABLE programaciones_ivr ADD COLUMN hora_inicio VARCHAR(5)",
        "fecha_inicio": "ALTER TABLE programaciones_ivr ADD COLUMN fecha_inicio VARCHAR(10)",
        "fecha_fin": "ALTER TABLE programaciones_ivr ADD COLUMN fecha_fin VARCHAR(10)",
        "ejecuciones": "ALTER TABLE programaciones_ivr ADD COLUMN ejecuciones INTEGER DEFAULT 0",
        "ultima_ejecucion": "ALTER TABLE programaciones_ivr ADD COLUMN ultima_ejecucion DATETIME",
        "ultimo_resultado": "ALTER TABLE programaciones_ivr ADD COLUMN ultimo_resultado VARCHAR(20)",
        "alcance_duplicados": "ALTER TABLE programaciones_ivr ADD COLUMN alcance_duplicados VARCHAR(300) DEFAULT 'general'",
        "excluir_acuerdos_mes": "ALTER TABLE programaciones_ivr ADD COLUMN excluir_acuerdos_mes BOOLEAN DEFAULT 0",
        "horas_vueltas": "ALTER TABLE programaciones_ivr ADD COLUMN horas_vueltas VARCHAR(200)",
        "campana_fija": "ALTER TABLE programaciones_ivr ADD COLUMN campana_fija VARCHAR(20)",
        **_migraciones_intervalo("programaciones_ivr"),
    }
    for column, ddl in migrations.items():
        if column not in existing:
            db.session.execute(text(ddl))
    db.session.commit()


def _ensure_puente_ivr_columns():
    """
    Columnas nuevas de puentes_ivr y puentes_ivr_enviados: destino por operación (rutas,
    campana_destino; 25/11/2026) y fuente «consulta generadora» (fuente, consulta_sql; 30/11/2026).
    """
    inspector = inspect(db.engine)
    tablas = inspector.get_table_names()
    migraciones = {
        "puentes_ivr": {
            "rutas": "ALTER TABLE puentes_ivr ADD COLUMN rutas TEXT DEFAULT '[]'",
            "fuente": "ALTER TABLE puentes_ivr ADD COLUMN fuente VARCHAR(20) NOT NULL DEFAULT 'ivr'",
            "consulta_sql": "ALTER TABLE puentes_ivr ADD COLUMN consulta_sql TEXT",
            "conteo_vuelta": "ALTER TABLE puentes_ivr ADD COLUMN conteo_vuelta TEXT",
        },
        "puentes_ivr_enviados": {
            "campana_destino": "ALTER TABLE puentes_ivr_enviados ADD COLUMN campana_destino VARCHAR(20)"},
    }
    for tabla, columnas in migraciones.items():
        if tabla not in tablas:
            continue
        existing = {col["name"] for col in inspector.get_columns(tabla)}
        for column, ddl in columnas.items():
            if column not in existing:
                db.session.execute(text(ddl))
    db.session.commit()


def _ensure_flujos_columns():
    """flujos_seguimiento.activado (07/12/2026): la última vez que «Activar» creó sus campañas y puentes."""
    inspector = inspect(db.engine)
    if "flujos_seguimiento" not in inspector.get_table_names():
        return
    columnas = {c["name"] for c in inspector.get_columns("flujos_seguimiento")}
    for columna in ("activado", "mensajes"):   # mensajes (11/12/2026): SMS y doble vía por operación del flujo
        if columna not in columnas:
            db.session.execute(text(f"ALTER TABLE flujos_seguimiento ADD COLUMN {columna} TEXT"))
            db.session.commit()


def _ensure_programacion_sms_columns():
    """Agrega columnas nuevas a programaciones_sms si la tabla ya existía."""
    inspector = inspect(db.engine)
    if "programaciones_sms" not in inspector.get_table_names():
        return

    existing = {col["name"] for col in inspector.get_columns("programaciones_sms")}
    migrations = {
        "filas_excel": "ALTER TABLE programaciones_sms ADD COLUMN filas_excel TEXT",
        "link_whatsapp": "ALTER TABLE programaciones_sms ADD COLUMN link_whatsapp TEXT",
        "ultimo_error": "ALTER TABLE programaciones_sms ADD COLUMN ultimo_error TEXT",
        "intentos_hoy": "ALTER TABLE programaciones_sms ADD COLUMN intentos_hoy INTEGER DEFAULT 0",
        "fecha_ultimo_intento": "ALTER TABLE programaciones_sms ADD COLUMN fecha_ultimo_intento DATETIME",
        "proveedor": "ALTER TABLE programaciones_sms ADD COLUMN proveedor VARCHAR(10) DEFAULT 'cocom'",
        "flash": "ALTER TABLE programaciones_sms ADD COLUMN flash BOOLEAN DEFAULT 0",
        # IDs del constructor (como Valoro): van en el callbackData y el campaignReferenceId de Infobip.
        "id_mensaje": "ALTER TABLE programaciones_sms ADD COLUMN id_mensaje VARCHAR(100)",
        "id_campana": "ALTER TABLE programaciones_sms ADD COLUMN id_campana VARCHAR(100)",
        "link_mensaje": "ALTER TABLE programaciones_sms ADD COLUMN link_mensaje TEXT",
        **_migraciones_intervalo("programaciones_sms"),
    }
    for column, ddl in migrations.items():
        if column not in existing:
            db.session.execute(text(ddl))
    db.session.commit()


def _ensure_mensajes_columns():
    """Columnas del constructor de mensajes (Valoro) en Mensajes_: Momento, Etapa, IDs y Link."""
    inspector = inspect(db.engine)
    if "Mensajes_" not in inspector.get_table_names():
        return
    existentes = {c["name"] for c in inspector.get_columns("Mensajes_")}
    nuevas = {"Momento": "VARCHAR(100)", "Etapa": "INTEGER", "IdMensaje": "VARCHAR(100)",
              "IdCampana": "VARCHAR(100)", "Link": "TEXT"}
    for columna, tipo in nuevas.items():
        if columna not in existentes:
            db.session.execute(text(f'ALTER TABLE "Mensajes_" ADD COLUMN {columna} {tipo}'))
    db.session.commit()


def _ensure_usuarios_columns():
    """Agrega columnas nuevas a usuarios si la tabla ya existía."""
    inspector = inspect(db.engine)
    if "usuarios" not in inspector.get_table_names():
        return
    existing = {col["name"] for col in inspector.get_columns("usuarios")}
    migrations = {
        "actualizado": "ALTER TABLE usuarios ADD COLUMN actualizado DATETIME",
    }
    for column, ddl in migrations.items():
        if column not in existing:
            db.session.execute(text(ddl))
    db.session.commit()


def _avisar_columnas_faltantes():
    """
    Compara cada modelo con su tabla y avisa de las columnas que faltan
    (create_all no las agrega a tablas existentes). Solo avisa: la columna
    se agrega en el _ensure_*_columns que corresponda.
    """
    import logging
    logger = logging.getLogger(__name__)
    inspector = inspect(db.engine)
    tablas = set(inspector.get_table_names())
    for tabla in db.metadata.sorted_tables:
        if tabla.name not in tablas:
            continue
        existentes = {col["name"] for col in inspector.get_columns(tabla.name)}
        faltantes = [col.name for col in tabla.columns if col.name not in existentes]
        if faltantes:
            logger.warning(
                f"⚠️ Tabla '{tabla.name}': faltan columnas {faltantes}. "
                f"Agréguelas en el _ensure_*_columns correspondiente."
            )


def init_db(app):
    db.init_app(app)
    with app.app_context():
        db.create_all()
        _ensure_campaign_columns()
        _ensure_auto_campaign_columns()
        _ensure_programacion_campana_columns()
        _ensure_ivr_cargue_columns()
        _ensure_programacion_sms_columns()
        _ensure_mensajes_columns()
        _ensure_programacion_ivr_columns()
        _ensure_puente_ivr_columns()
        _ensure_flujos_columns()
        _ensure_usuarios_columns()
        _quitar_columnas_retiradas()
        _avisar_columnas_faltantes()


class ScheduledCSV(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    filename = db.Column(db.String(255), nullable=False)
    api_url = db.Column(db.String(500), nullable=False)
    scheduled_time = db.Column(db.DateTime, nullable=False)
    status = db.Column(db.String(50), default="pending")


class APIEndpoint(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    url = db.Column(db.String(500), nullable=False)
    frequency_minutes = db.Column(db.Integer, nullable=False, default=0)


class ScheduledQuery(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    api_url = db.Column(db.String(500), nullable=False)
    frequency_minutes = db.Column(db.Integer, nullable=False)
    last_run = db.Column(db.DateTime, default=None)
    last_status = db.Column(db.String(50), default=None)  # EXEC or FAILED
    last_error = db.Column(db.String(500), default=None)
    last_execution_time = db.Column(db.DateTime, default=None)


class Campaign(db.Model):
    __tablename__ = "campaign_parametrization"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    nombre = db.Column(db.String(255), nullable=False)
    descripcion = db.Column(db.Text, nullable=True, default="")
    operacion = db.Column(db.String(255), nullable=False)
    tipo = db.Column(db.String(255), nullable=False)
    tipo_campana = db.Column(db.String(50), nullable=False, default="")
    flujo_proceso_id = db.Column(db.String(100), nullable=True, default="")
    fecha_inicio = db.Column(db.DateTime, nullable=False)
    consulta = db.Column(db.Text, nullable=False)
    usuario = db.Column(db.String(255), nullable=False)
    servidor = db.Column(db.String(255), nullable=True, default="")
    api = db.Column(db.String(255), nullable=True, default="")
    total_clientes = db.Column(db.Integer, nullable=False, default=0)
    clientes_llamados = db.Column(db.Integer, nullable=False, default=0)
    clientes_contactados = db.Column(db.Integer, nullable=False, default=0)
    ejecutada = db.Column(db.Boolean, nullable=False, default=False)


class AutoCampaign(db.Model):
    __tablename__ = "auto_campaign"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    name = db.Column(db.String(255), nullable=False)
    operation = db.Column(db.String(255), nullable=True, default="")
    type = db.Column(db.String(255), nullable=True, default="")
    campaign_type = db.Column(db.String(50), nullable=True, default="")
    description = db.Column(db.Text, nullable=True, default="")
    start_date = db.Column(db.DateTime, nullable=True)
    user_name = db.Column(db.String(255), nullable=True, default="")
    bigquery_query = db.Column(db.Text, nullable=False)
    wolkvox_add_record_endpoint = db.Column(db.String(500), nullable=False)
    wolkvox_delete_records_endpoint = db.Column(db.String(500), nullable=True, default="")
    wolkvox_campaign_id = db.Column(db.String(100), nullable=False)
    server_name = db.Column(db.String(255), nullable=True, default="")
    flujo_proceso_id = db.Column(db.String(100), nullable=True, default="")
    field_mapping = db.Column(db.JSON, nullable=False, default=dict)
    schedule_type = db.Column(db.String(20), nullable=False, default="manual")
    schedule_value = db.Column(db.JSON, nullable=True)
    status = db.Column(db.Boolean, nullable=False, default=True)
    running = db.Column(db.Boolean, nullable=False, default=False)
    last_run = db.Column(db.DateTime, nullable=True)
    next_run = db.Column(db.DateTime, nullable=True)
    last_precount = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=_ahora_utc)
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=_ahora_utc,
        onupdate=_ahora_utc,
    )


class AutoCampaignExecutionLog(db.Model):
    __tablename__ = "auto_campaign_execution_log"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    auto_campaign_id = db.Column(
        db.Integer,
        db.ForeignKey("auto_campaign.id"),
        nullable=False,
    )
    start_time = db.Column(db.DateTime, nullable=False, default=_ahora_utc)
    end_time = db.Column(db.DateTime, nullable=True)
    records_fetched = db.Column(db.Integer, nullable=False, default=0)
    records_sent = db.Column(db.Integer, nullable=False, default=0)
    records_failed = db.Column(db.Integer, nullable=False, default=0)
    error_message = db.Column(db.Text, nullable=True)
    csv_file_path = db.Column(db.String(500), nullable=True)
    report_file_path = db.Column(db.String(500), nullable=True)


class CampaignExecution(db.Model):
    __tablename__ = "campaign_execution"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey("campaign_parametrization.id"), nullable=False)
    start_time = db.Column(db.DateTime, nullable=False, default=_ahora_utc)
    end_time = db.Column(db.DateTime, nullable=True)
    status = db.Column(db.String(50), nullable=False)  # e.g., 'running', 'success', 'failed'
    total_rows = db.Column(db.Integer, nullable=False, default=0)
    upload_success = db.Column(db.Boolean, nullable=False, default=False)
    message = db.Column(db.Text, nullable=True)


class CampaignLog(db.Model):
    __tablename__ = "campaign_log"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    campaign_execution_id = db.Column(db.Integer, db.ForeignKey("campaign_execution.id"), nullable=False)
    timestamp = db.Column(db.DateTime, nullable=False, default=_ahora_utc)
    level = db.Column(db.String(20), nullable=False)  # e.g., 'INFO', 'WARNING', 'ERROR'
    message = db.Column(db.Text, nullable=False)


class SmsLog(db.Model):
    """Resumen local de cada ejecución SMS para la pantalla de historial."""
    __tablename__ = "sms_log"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    campana = db.Column(db.String(255), nullable=False, default="")
    usuario = db.Column(db.String(255), nullable=False, default="")
    query_sql = db.Column(db.Text, nullable=False, default="")
    plantilla = db.Column(db.Text, nullable=False, default="")
    total_preparados = db.Column(db.Integer, nullable=False, default=0)
    total_enviados = db.Column(db.Integer, nullable=False, default=0)
    total_fallidos = db.Column(db.Integer, nullable=False, default=0)
    estado = db.Column(db.String(20), nullable=False, default="enviado")
    fecha_creacion = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    fecha_envio = db.Column(db.DateTime, nullable=True)


class _ColumnasIntervalo:
    """
    Recurrente "cada N minutos" (programaciones_intervalo.py), igual en SMS,
    Robot, IVR y Email. cada_minutos vacío = una vez al día, como siempre.
    Las vueltas van de hora_inicio a hora_fin sin el descanso y cada una va
    solo a los clientes nuevos del día (ClienteEnviadoVuelta). ultima_vuelta
    (hora de Colombia, sin zona) es la última hecha y vueltas_hoy/enviados_hoy
    se reinician con la primera vuelta de cada día.
    """
    cada_minutos = db.Column(db.Integer, nullable=True)
    hora_fin = db.Column(db.String(5), nullable=True)
    descanso_inicio = db.Column(db.String(5), nullable=True)
    descanso_fin = db.Column(db.String(5), nullable=True)
    ultima_vuelta = db.Column(db.DateTime, nullable=True)
    vueltas_hoy = db.Column(db.Integer, default=0)
    enviados_hoy = db.Column(db.Integer, default=0)
    resumen_vuelta = db.Column(db.Text, nullable=True)

    def intervalo_dict(self):
        """Campos del intervalo para las APIs de Programaciones."""
        import programaciones_intervalo as _pi
        return {
            "cada_minutos": self.cada_minutos,
            "hora_fin": self.hora_fin or "",
            "descanso_inicio": self.descanso_inicio or "",
            "descanso_fin": self.descanso_fin or "",
            "ultima_vuelta":self.ultima_vuelta.strftime("%Y-%m-%d %H:%M") if self.ultima_vuelta else "",
            "intervalo": _pi.descripcion(self),
            "hoy": _pi.resumen_hoy(self, _ahora_colombia()),
        }


class ProgramacionCampana(_ColumnasIntervalo, db.Model):
    __tablename__ = 'programaciones_campanas'
    
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    nombre = db.Column(db.String(255), nullable=False)
    campana_id = db.Column(db.Integer, nullable=True)
    bigquery_query = db.Column(db.Text, nullable=False)
    wolkvox_campaign_id = db.Column(db.String(100), nullable=False)
    server_name = db.Column(db.String(255), nullable=False)
    tipo_programacion = db.Column(db.String(20), default='simple')  
    fecha_programada = db.Column(db.DateTime)  
    fecha_inicio = db.Column(db.String(10))    
    hora_inicio = db.Column(db.String(5), default='08:00')
    hora_fin = db.Column(db.String(5), nullable=True)
    fecha_fin = db.Column(db.String(10))
    estado = db.Column(db.String(20), default='pendiente')
    fecha_ejecucion = db.Column(db.DateTime)
    total_destinatarios = db.Column(db.Integer, default=0)
    fecha_creacion = db.Column(db.DateTime, default=_ahora_colombia)
    fecha_actualizacion = db.Column(db.DateTime, default=_ahora_colombia, onupdate=_ahora_colombia)
    # Tipo de campaña en Wolkvox (predictive / preview) para el add_record.
    campaign_type = db.Column(db.String(50), default='predictive')
    # Reintentos (ver wolkvox_programaciones.py)
    ultimo_error = db.Column(db.Text, nullable=True)
    intentos_hoy = db.Column(db.Integer, default=0)
    fecha_ultimo_intento = db.Column(db.DateTime, nullable=True)
    # Prefijo de marcación para tel1/tel2/tel3 ('9157' o '95'). Vacío en las
    # programaciones anteriores: se deja el que traiga la consulta.
    prefijo = db.Column(db.String(10), nullable=True)
    # False: la carga deja la campaña detenida (campaign_status=0) y se le da
    # play a mano desde Programaciones. True (por defecto): queda en play.
    iniciar_al_cargar = db.Column(db.Boolean, default=True, nullable=False)
    # Saludo del robot (SaludoRobot) que va en customer_last_name de todos los
    # registros. Vacío: sin saludo, se deja el apellido que traiga la consulta.
    saludo_id = db.Column(db.Integer, nullable=True)
    # True (por defecto): no carga teléfonos ya cargados hoy, como siempre.
    # False: los incluye (mismo interruptor que "Excluir duplicados" de Enviar).
    excluir_duplicados = db.Column(db.Boolean, default=True, nullable=False)
    # Quien la creó (usuario de la sesión): sale en logs/ (registro_logs) cuando el scheduler la carga.
    usuario = db.Column(db.String(255), nullable=True)
    # "Al terminar": se carga detenida (iniciar_al_cargar=False) y el escáner
    # le da play cuando la campaña esperar_campana de esperar_servidor termina
    # (en el tablero de Wolkvox, llamados = total). Vacío: no espera ninguna.
    esperar_servidor = db.Column(db.String(255), nullable=True)
    esperar_campana = db.Column(db.String(100), nullable=True)
    # Último play automático "al terminar" (uno por día).
    fecha_inicio_al_terminar = db.Column(db.DateTime, nullable=True)


class SaludoRobot(db.Model):
    """
    Saludo del robot de voz (issue #30, ver saludos_robot.py). Se elige en
    Terminator (Enviar, Programar, Excel) y va igual en customer_last_name
    de todos los registros del cargue. Una vez usado, el texto no se edita
    (para poder medir cada mensaje): se crea otro y este se desactiva.
    """
    __tablename__ = 'saludos_robot'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    nombre = db.Column(db.String(80), nullable=False, unique=True)
    texto = db.Column(db.Text, nullable=False)
    activo = db.Column(db.Boolean, default=True, nullable=False)
    usos = db.Column(db.Integer, default=0, nullable=False)
    fecha_ultimo_uso = db.Column(db.DateTime, nullable=True)
    fecha_creacion = db.Column(db.DateTime, default=_ahora_colombia)
    fecha_actualizacion = db.Column(db.DateTime, default=_ahora_colombia, onupdate=_ahora_colombia)

    def a_dict(self):
        from saludos_robot import marcadores_usados
        fecha = lambda d: d.strftime("%Y-%m-%d %H:%M") if d else ""
        return {
            "id": self.id,
            "nombre": self.nombre,
            "texto": self.texto,
            "activo": bool(self.activo),
            "usos": self.usos or 0,
            "marcadores": marcadores_usados(self.texto),
            "fecha_ultimo_uso": fecha(self.fecha_ultimo_uso),
            "fecha_creacion": fecha(self.fecha_creacion),
        }


class PlantillaEmail(db.Model):
    """
    Plantilla de email guardada (asunto + HTML con {{variables}}). Se elige en
    /config-email. Si ya se usó, editarla crea otra ("<nombre> v2") para que lo
    enviado antes no cambie.
    """
    __tablename__ = 'plantillas_email'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    nombre = db.Column(db.String(120), nullable=False, unique=True)
    asunto = db.Column(db.String(255), nullable=False, default='')
    html = db.Column(db.Text, nullable=False)
    activa = db.Column(db.Boolean, default=True, nullable=False)
    usos = db.Column(db.Integer, default=0, nullable=False)
    fecha_ultimo_uso = db.Column(db.DateTime, nullable=True)
    usuario = db.Column(db.String(100), nullable=True)
    fecha_creacion = db.Column(db.DateTime, default=_ahora_colombia)
    fecha_actualizacion = db.Column(db.DateTime, default=_ahora_colombia, onupdate=_ahora_colombia)

    def a_dict(self):
        from services.email_service import variables_de_plantilla
        fecha = lambda d: d.strftime("%Y-%m-%d %H:%M") if d else ""
        return {
            "id": self.id,
            "nombre": self.nombre,
            "asunto": self.asunto or "",
            "html": self.html,
            "activa": bool(self.activa),
            "usos": self.usos or 0,
            "variables": variables_de_plantilla(self.html, self.asunto),
            "fecha_ultimo_uso": fecha(self.fecha_ultimo_uso),
            "usuario": self.usuario or "",
            "fecha_creacion": fecha(self.fecha_creacion),
            "fecha_actualizacion": fecha(self.fecha_actualizacion),
        }


class PositivoEntregado(db.Model):
    """
    Positivo del robot ya entregado (pestaña Positivos): al descargar un XLSX o
    el ZIP queda registrado cada contacto, uno por día, para que la próxima
    descarga con "Solo positivos no entregados" no lo repita.
    contacto = Contacto__c o, si no hay, los últimos 10 dígitos del teléfono.
    """
    __tablename__ = 'positivos_entregados'
    __table_args__ = (db.UniqueConstraint('fecha_dia', 'contacto', name='uq_positivo_dia_contacto'),)

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    fecha_dia = db.Column(db.String(10), nullable=False, index=True)
    contacto = db.Column(db.String(60), nullable=False)
    grupo = db.Column(db.String(40), nullable=True)
    operacion = db.Column(db.String(80), nullable=True)
    hora = db.Column(db.Integer, nullable=True)
    archivo = db.Column(db.String(200), nullable=True)
    entregado_en = db.Column(db.DateTime, default=_ahora_colombia, nullable=False)


class PositivoIvrEntregado(db.Model):
    """
    Positivo IVR ya entregado (Marcador › Positivos): como PositivoEntregado del
    robot, pero aparte para no mezclar los dos canales. Uno por cliente y día.
    contacto = Contacto__c o, si no hay, los 10 dígitos del celular.
    """
    __tablename__ = 'positivos_ivr_entregados'
    __table_args__ = (db.UniqueConstraint('fecha_dia', 'contacto', name='uq_positivo_ivr_dia_contacto'),)

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    fecha_dia = db.Column(db.String(10), nullable=False, index=True)
    contacto = db.Column(db.String(60), nullable=False)
    grupo = db.Column(db.String(40), nullable=True)
    operacion = db.Column(db.String(80), nullable=True)
    campana = db.Column(db.String(20), nullable=True)
    hora = db.Column(db.Integer, nullable=True)
    archivo = db.Column(db.String(200), nullable=True)
    entregado_en = db.Column(db.DateTime, default=_ahora_colombia, nullable=False)


class ConsumoWolkvoxDia(db.Model):
    """
    Consumo de Wolkvox de un día en un servidor (pestaña Gastos Wolkvox).
    Lo llena la tarea diaria con gastos_wolkvox.consumo_dia; el mes se arma
    sumando días. asr_segundos es la suma de 'time' de diagram_7.
    """
    __tablename__ = 'consumo_wolkvox_dia'
    __table_args__ = (db.UniqueConstraint('fecha', 'servidor', name='uq_consumo_wolkvox_fecha_servidor'),)

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    fecha = db.Column(db.String(10), nullable=False, index=True)
    servidor = db.Column(db.String(80), nullable=False)
    llamadas = db.Column(db.Integer, default=0, nullable=False)
    ivr_minutos = db.Column(db.Float, default=0, nullable=False)
    tts_creditos = db.Column(db.Float, default=0, nullable=False)
    asr_segundos = db.Column(db.Float, default=0, nullable=False)
    asr_reconocimientos = db.Column(db.Integer, default=0, nullable=False)
    sms = db.Column(db.Integer, default=0, nullable=False)
    nlp_creditos = db.Column(db.Float, default=0, nullable=False)
    actualizado_en = db.Column(db.DateTime, default=_ahora_colombia, onupdate=_ahora_colombia)

    def a_dict(self):
        from gastos_wolkvox import CAMPOS
        datos = {c: getattr(self, c) or 0 for c in CAMPOS}
        datos.update(fecha=self.fecha, servidor=self.servidor,
                     actualizado_en=self.actualizado_en.strftime("%Y-%m-%d %H:%M") if self.actualizado_en else "")
        return datos


class TarifaWolkvox(db.Model):
    """
    Ítem de la tabla de costos de Wolkvox. Si fuente está vacía la cantidad es
    fija (licencias, conector...) y se edita en la pestaña; si no, sale del
    consumo del mes. Se siembra con gastos_wolkvox.ITEMS_DEFECTO.
    """
    __tablename__ = 'tarifas_wolkvox'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    clave = db.Column(db.String(40), nullable=False, unique=True)
    nombre = db.Column(db.String(80), nullable=False)
    fuente = db.Column(db.String(40), nullable=True)
    cantidad = db.Column(db.Float, nullable=True)
    valor = db.Column(db.Float, default=0, nullable=False)
    orden = db.Column(db.Integer, default=0, nullable=False)
    actualizado_en = db.Column(db.DateTime, default=_ahora_colombia, onupdate=_ahora_colombia)

    def a_dict(self):
        return {"clave": self.clave, "nombre": self.nombre, "fuente": self.fuente,
                "cantidad": self.cantidad, "valor": self.valor}


class TarifaEmail(db.Model):
    """
    Tarifa de la pestaña Gastos Email: valor de un correo enviado en
    EnvíaloSimple (1 crédito). Una sola fila, clave 'correo'; se siembra con
    gastos_email.TARIFA_DEFECTO y vale para todos los meses.
    """
    __tablename__ = 'tarifas_email'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    clave = db.Column(db.String(40), nullable=False, unique=True)
    valor = db.Column(db.Float, default=0, nullable=False)
    actualizado_en = db.Column(db.DateTime, default=_ahora_colombia, onupdate=_ahora_colombia)


class ConsumoTroncalDia(db.Model):
    """
    Consumo de un día en la troncal del IVR (pestaña Gastos IVR), copiado de
    la hoja de Google Sheets que llena el área que tiene el reporte del
    proveedor. La hoja manda: cada lectura reemplaza la tabla completa.
    """
    __tablename__ = 'consumo_troncal_dia'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    fecha = db.Column(db.String(10), nullable=False, unique=True, index=True)
    costo = db.Column(db.Float, default=0, nullable=False)
    segundos = db.Column(db.Integer, nullable=True)
    saldo = db.Column(db.Float, nullable=True)
    costo_celular = db.Column(db.Float, nullable=True)
    seg_celular = db.Column(db.Integer, nullable=True)
    costo_fijo = db.Column(db.Float, nullable=True)
    seg_fijo = db.Column(db.Integer, nullable=True)
    llamadas = db.Column(db.Integer, nullable=True)
    fila = db.Column(db.Integer, nullable=True)
    actualizado_en = db.Column(db.DateTime, default=_ahora_colombia, onupdate=_ahora_colombia)

    CAMPOS = ("fecha", "costo", "segundos", "saldo", "costo_celular", "seg_celular",
              "costo_fijo", "seg_fijo", "llamadas", "fila")

    def a_dict(self):
        return {c: getattr(self, c) for c in self.CAMPOS}


class ProgramacionSms(_ColumnasIntervalo, db.Model):
    __tablename__ = 'programaciones_sms'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    tipo_programacion = db.Column(db.String(255), nullable=False)
    consulta_sql = db.Column(db.Text, nullable=True)
    plantilla = db.Column(db.Text, nullable=False)
    campana = db.Column(db.String(100), nullable=False)
    usuario = db.Column(db.String(100), nullable=False)
    estado = db.Column(db.String(20), default='pendiente')
    total_destinatarios = db.Column(db.Integer, default=0)
    confirmar_reenvio = db.Column(db.Boolean, default=False)
    fecha_programada = db.Column(db.DateTime)
    hora_inicio = db.Column(db.String(5), default='08:00')
    fecha_fin = db.Column(db.String(10))
    # Filas del Excel (JSON) cuando la base no sale de una consulta (issue #39).
    filas_excel = db.Column(db.Text, nullable=True)
    # Link de WhatsApp del día (Id Mensaje WS) en programaciones simples con consulta.
    link_whatsapp = db.Column(db.Text, nullable=True)
    # Reintentos (issue #44), mismas reglas que las programaciones Wolkvox:
    # una recurrente que falla sigue 'pendiente' y reintenta (máx. 2 por día).
    ultimo_error = db.Column(db.Text, nullable=True)
    intentos_hoy = db.Column(db.Integer, default=0)
    fecha_ultimo_intento = db.Column(db.DateTime, nullable=True)  # hora de Colombia, sin zona
    # Por dónde sale: 'cocom' (Infobip) o 'raptor' (services/raptor_sms.py; una vez y todos los días,
    # no cada N minutos). Mientras Raptor envía, estado = 'enviando'.
    proveedor = db.Column(db.String(10), default='cocom')
    # SMS flash (Raptor is_flash = 1; COCOM "flash": true): el celular lo muestra en pantalla (jtortiz 14/12/2026).
    flash = db.Column(db.Boolean, default=False)
    # Del constructor de mensajes: ID del mensaje, ID de la campaña y link de {{Link}}.
    id_mensaje = db.Column(db.String(100), nullable=True)
    id_campana = db.Column(db.String(100), nullable=True)
    link_mensaje = db.Column(db.Text, nullable=True)
    fecha_ejecucion = db.Column(
        db.DateTime,
        nullable=True
    )
    fecha_creacion = db.Column(db.DateTime, default=datetime.utcnow)
    fecha_actualizacion = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        onupdate=datetime.utcnow
    )
    
class MensajeOperacion(db.Model):
    __tablename__ = 'Mensajes_'
    
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    # Constructor de mensajes (igual a Valoro): momento del cliente, etapa 1 a 4, IDs y link.
    Momento = db.Column(db.String(100))
    Etapa = db.Column(db.Integer)
    IdMensaje = db.Column(db.String(100))
    IdCampana = db.Column(db.String(100))
    Link = db.Column(db.Text)
    # Columnas viejas (operador/tipo/categoría): se conservan; Operador es NOT NULL en las bases que ya existen.
    Operador = db.Column(db.String(100), nullable=False, default='')
    Mensaje = db.Column(db.Text, nullable=False)
    Tipo = db.Column(db.String(50))
    Estado = db.Column(db.Integer, default=1)
    fecha_creacion = db.Column(db.DateTime, default=datetime.utcnow)
    Categoria = db.Column(db.String(100))
    Operadores = db.Column(db.Text)

    def to_dict(self):
        return {
            'id': self.id,
            'momento': self.Momento or '',
            'etapa': self.Etapa,
            'id_mensaje': self.IdMensaje or '',
            'id_campana': self.IdCampana or '',
            'link': self.Link or '',
            'operador': self.Operador,
            'mensaje': self.Mensaje,
            'tipo': self.Tipo,
            'estado': self.Estado,
            'fecha_creacion': self.fecha_creacion.isoformat() if self.fecha_creacion else None,
            'operadores': self.Operadores,
            'categoria': self.Categoria,

        }


class IvrCargue(db.Model):
    """
    Cargue de registros a una campaña IVR de EstaQ (pantalla /ivr/campanas).
    Con sus registros se cruzan los positivos de SalesForce.Campanas_Marcador.
    """
    __tablename__ = 'ivr_cargues'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    campana_id = db.Column(db.String(20), nullable=True, index=True)
    campana_nombre = db.Column(db.String(200), nullable=True)
    tipo_marcado = db.Column(db.String(20), nullable=True)  # audio / doble_via / triple_via / predictivo
    fecha = db.Column(db.DateTime, default=_ahora_colombia, nullable=False)
    enviados = db.Column(db.Integer, default=0)
    consulta_sql = db.Column(db.Text, nullable=True)
    estado = db.Column(db.String(20), default='cargado')  # cargado / error / creada (campaña sin registros)
    mensaje_estaq = db.Column(db.Text, nullable=True)
    programacion_id = db.Column(db.Integer, nullable=True, index=True)  # ProgramacionIvr que lo generó
    usuario = db.Column(db.String(100), nullable=True)
    registros = db.relationship('IvrCargueRegistro', backref='cargue', lazy='dynamic',
                                cascade='all, delete-orphan')

    def to_dict(self):
        return {
            "id": self.id,
            "campana_id": self.campana_id,
            "campana_nombre": self.campana_nombre,
            "tipo_marcado": self.tipo_marcado or "",
            "fecha": self.fecha.strftime("%Y-%m-%d %H:%M:%S") if self.fecha else "",
            "enviados": self.enviados,
            "estado": self.estado,
            "mensaje_estaq": self.mensaje_estaq or "",
            "programacion_id": self.programacion_id,
            "usuario": self.usuario or "",
        }


class IvrCargueRegistro(db.Model):
    """Registro enviado en un cargue IVR (consecutivo = columna 1 del CSV de EstaQ)."""
    __tablename__ = 'ivr_cargue_registros'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    cargue_id = db.Column(db.Integer, db.ForeignKey('ivr_cargues.id'), nullable=False, index=True)
    consecutivo = db.Column(db.Integer, nullable=False)
    contacto_id = db.Column(db.String(60), nullable=True, index=True)
    telefono = db.Column(db.String(20), nullable=True)
    nombre = db.Column(db.String(200), nullable=True)


class PuenteIvr(db.Model):
    """
    Puente en vivo (puente_ivr.py): cada cada_minutos lee de EstaQ los registros de las campañas
    IVR de origen y agrega los positivos a campana_destino con la API Solati_MarcadorAdd.
    Vive en el app.db de este PC (como las programaciones): solo esta copia lo corre.
    """
    __tablename__ = 'puentes_ivr'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    nombre = db.Column(db.String(120), nullable=False)
    # 'ivr' = positivos de campañas IVR de origen (EstaQ); 'consulta' = lo que trae consulta_sql
    # (BigQuery) y aún no está en la campaña destino (jtortiz 30/11/2026).
    fuente = db.Column(db.String(20), nullable=False, default='ivr')
    consulta_sql = db.Column(db.Text, nullable=True)
    origen_ids = db.Column(db.String(500), nullable=True)      # IDs EstaQ separados por coma
    origen_nombre = db.Column(db.String(120), nullable=True)   # o: campañas de hoy cuyo nombre lo contiene
    campana_destino = db.Column(db.String(20), nullable=False)   # general («los demás»); '' si solo hay rutas
    # JSON [{"clave": operador u operación, "campana": ID}]: destino según el operador del cliente
    # (puente_ivr.destino_de, bcrodriguez 25/11/2026). Vacío = todos a campana_destino.
    rutas = db.Column(db.Text, nullable=True, default='[]')
    resultados = db.Column(db.Text, nullable=False, default='[]')   # JSON: estados que cuentan como positivo
    cada_minutos = db.Column(db.Integer, nullable=False, default=3)
    hora_inicio = db.Column(db.String(5), nullable=True)
    hora_fin = db.Column(db.String(5), nullable=True)
    max_por_vuelta = db.Column(db.Integer, default=500)
    activo = db.Column(db.Boolean, default=False)
    ultima_vuelta = db.Column(db.DateTime, nullable=True)
    resumen_vuelta = db.Column(db.Text, nullable=True)
    ultimo_error = db.Column(db.Text, nullable=True)
    ultima_respuesta = db.Column(db.Text, nullable=True)       # texto de la API (recortado)
    # JSON con las cuentas de la última vuelta (puente_ivr.conteo_vuelta): positivos, faltan por
    # enviar, sin campaña y lo que le falta por marcar al IVR de origen (jtortiz 11/12/2026).
    conteo_vuelta = db.Column(db.Text, nullable=True)
    usuario = db.Column(db.String(100), nullable=True)
    fecha_creacion = db.Column(db.DateTime, default=_ahora_colombia)
    fecha_actualizacion = db.Column(db.DateTime, default=_ahora_colombia, onupdate=_ahora_colombia)


class PuenteIvrEnviado(db.Model):
    """Cliente que un puente ya mandó a su campaña destino ese día (clave = hash, nunca el dato)."""
    __tablename__ = 'puentes_ivr_enviados'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    puente_id = db.Column(db.Integer, nullable=False, index=True)
    dia = db.Column(db.Date, nullable=False, index=True)
    clave = db.Column(db.String(32), nullable=False)
    campana_origen = db.Column(db.String(20), nullable=True)
    campana_destino = db.Column(db.String(20), nullable=True)   # a cuál fue (con destino por operación)
    estado = db.Column(db.String(60), nullable=True)
    momento = db.Column(db.DateTime, default=_ahora_colombia)
    __table_args__ = (db.UniqueConstraint('puente_id', 'dia', 'clave', name='uq_puente_dia_clave'),)


class RemarcadoCorto(db.Model):
    """Transferido de ≤ 10 s que Omnic ya volvió a subir a su campaña ese día (remarcar_marcador;
    clave = hash de campaña + cliente + teléfono, nunca el dato). Una vez por día y campaña."""
    __tablename__ = 'remarcados_cortos'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    campana = db.Column(db.String(20), nullable=False, index=True)
    dia = db.Column(db.Date, nullable=False, index=True)
    clave = db.Column(db.String(32), nullable=False)
    usuario = db.Column(db.String(80), nullable=True)
    momento = db.Column(db.DateTime, default=_ahora_colombia)
    __table_args__ = (db.UniqueConstraint('campana', 'dia', 'clave', name='uq_remarcado_corto'),)


class AgenteCampana(db.Model):
    """
    Campaña que el agente del marcador cargó en EstaQ (agente_marcador.py). Es su perímetro:
    solo a estas campañas les sube o baja líneas. Simulada = modo simular o copia de prueba
    (no existe en EstaQ, campana_id vacío).
    """
    __tablename__ = 'agente_campanas'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    dia = db.Column(db.Date, nullable=False, index=True)
    campana_id = db.Column(db.String(20), nullable=True, index=True)
    nombre = db.Column(db.String(200), nullable=True)
    archivo = db.Column(db.String(60), nullable=False)      # operación del Ciclo (DIGITAL, RBK, QNT_COBRO…)
    tarea_id = db.Column(db.String(60), nullable=True, index=True)
    motivo = db.Column(db.String(30), nullable=False, default='plan')   # plan / relleno
    registros = db.Column(db.Integer, default=0)
    quitados_comercial = db.Column(db.Integer, default=0)
    lineas = db.Column(db.Integer, nullable=True)           # última cantidad conocida
    simulada = db.Column(db.Boolean, default=False)
    creada = db.Column(db.DateTime, default=_ahora_colombia, nullable=False)


class AgenteEvento(db.Model):
    """
    Lo que hablan los dos agentes del marcador: alertas del Vigía (clase 'alerta', estado
    nueva / atendida / descartada) y decisiones del Estratega (clase 'decision': plan, subir,
    bajar, relleno, error).
    """
    __tablename__ = 'agente_eventos'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    momento = db.Column(db.DateTime, default=_ahora_colombia, nullable=False, index=True)
    clase = db.Column(db.String(10), nullable=False)
    tipo = db.Column(db.String(30), nullable=False)
    severidad = db.Column(db.String(15), nullable=True)
    estado = db.Column(db.String(15), nullable=True)
    archivo = db.Column(db.String(60), nullable=True)
    campana_id = db.Column(db.String(20), nullable=True, index=True)
    texto = db.Column(db.Text, nullable=True)
    alerta_id = db.Column(db.Integer, nullable=True)        # decisión → alerta que atendió
    simulada = db.Column(db.Boolean, default=False)



class ProgramacionIvr(_ColumnasIntervalo, db.Model):
    """
    Cargue IVR (EstaQ) programado (job ivr_programado_<id>). Al ejecutarse vuelve
    a correr la consulta, crea la campaña con el nombre armado ese día
    (HoraInicio = hora de ejecución, HoraFinal 19:00) y sube los registros.
    'simple' corre una vez en fecha_programada; 'recurrente' corre todos los
    días con horario a hora_inicio entre fecha_inicio y fecha_fin, y
    fecha_programada es la próxima ejecución (ver ivr_programaciones.py).
    """
    __tablename__ = 'programaciones_ivr'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    nombre = db.Column(db.String(100), nullable=False)  # sin fecha: se agrega al ejecutar
    tipo_marcado = db.Column(db.String(20), nullable=False, default='audio')
    consulta_sql = db.Column(db.Text, nullable=False)
    campos = db.Column(db.Text, nullable=False, default='{}')  # JSON: campos EstaQ + "_audios" (rutas .wav)
    mapeo = db.Column(db.Text, nullable=False, default='{}')   # JSON: destino EstaQ -> columna
    excluir_duplicados = db.Column(db.Boolean, default=True)
    # Contra qué campañas de hoy se quitan los ya cargados (ivr_validacion.alcance_duplicados):
    # general / predictivo / ivr / campanas:178669,178670
    alcance_duplicados = db.Column(db.String(300), default='general')
    # «Excluir con acuerdo este mes» (opcional, jtortiz 07/12/2026): fuera quien tiene
    # Fecha_Acuerdo_de_Pago__c_1 desde el 1.º del mes en el intradía (filtro_cartera.acuerdos_mes).
    excluir_acuerdos_mes = db.Column(db.Boolean, default=False)
    # «A horas fijas» (programaciones_intervalo.HORAS_FIJAS en cada_minutos): "09:30,13:30".
    horas_vueltas = db.Column(db.String(200), nullable=True)
    # Programar a una campaña que ya existe en EstaQ (jtortiz 07/12/2026: «pasar de predictivo normal
    # a programada sin borrar el ID»): cada corrida sube a este ID, nunca crea campaña, y solo a los
    # clientes que todavía no están en ella. Vacío = crea su campaña (lo de siempre).
    campana_fija = db.Column(db.String(20), nullable=True)
    fecha_programada = db.Column(db.DateTime, nullable=False)  # naive, hora Colombia (en recurrente, la próxima)
    estado = db.Column(db.String(20), default='pendiente')
    # pendiente / ejecutando / completado / fallido / cancelado / bloqueado_copia /
    # pausado (sin job: no carga a su hora hasta que se reanude en Programaciones)
    tipo_programacion = db.Column(db.String(20), default='simple')  # simple / recurrente
    hora_inicio = db.Column(db.String(5), nullable=True)   # recurrente: 'HH:MM'
    fecha_inicio = db.Column(db.String(10), nullable=True)  # recurrente: 'AAAA-MM-DD'
    fecha_fin = db.Column(db.String(10), nullable=True)     # recurrente: vacío = sin fin
    ejecuciones = db.Column(db.Integer, default=0)          # días que ya corrió (recurrente)
    ultima_ejecucion = db.Column(db.DateTime, nullable=True)
    ultimo_resultado = db.Column(db.String(20), nullable=True)  # recurrente: completado / fallido del último día
    intentos = db.Column(db.Integer, default=0)
    ultimo_error = db.Column(db.Text, nullable=True)
    campana_id = db.Column(db.String(20), nullable=True)  # campaña creada (un reintento la reutiliza)
    cargue_id = db.Column(db.Integer, nullable=True)      # IvrCargue que generó
    usuario = db.Column(db.String(100), nullable=True)
    fecha_creacion = db.Column(db.DateTime, default=_ahora_colombia)
    fecha_actualizacion = db.Column(db.DateTime, default=_ahora_colombia, onupdate=_ahora_colombia)

    def to_dict(self):
        def fecha(valor):
            return valor.strftime("%Y-%m-%d %H:%M") if valor else ""
        return {
            "id": self.id,
            "nombre": self.nombre,
            "tipo_marcado": self.tipo_marcado,
            "fecha_programada": fecha(self.fecha_programada),
            "estado": self.estado,
            "intentos": self.intentos or 0,
            "ultimo_error": self.ultimo_error or "",
            "campana_id": self.campana_id or "",
            "cargue_id": self.cargue_id,
            "usuario": self.usuario or "",
            "fecha_creacion": fecha(self.fecha_creacion),
            "tipo_programacion": self.tipo_programacion or "simple",
            "hora_inicio": self.hora_inicio or "",
            "fecha_inicio": self.fecha_inicio or "",
            "fecha_fin": self.fecha_fin or "",
            "ejecuciones": self.ejecuciones or 0,
            "ultima_ejecucion": fecha(self.ultima_ejecucion),
            "ultimo_resultado": self.ultimo_resultado or "",
            **self.intervalo_dict(),
            "horas_vueltas": self.horas_vueltas or "",
            "campana_fija": self.campana_fija or "",
        }


class ProgramacionEmailRecurrente(_ColumnasIntervalo, db.Model):
    """
    Email recurrente (job email_recurrente_<id>). Las de una sola vez siguen en
    BigQuery (Temporal.ProgramacionEmail); estas viven en app.db, como las de
    SMS. Sin cada_minutos corre una vez al día a hora_inicio (máx. 2 intentos,
    10 min entre ellos, como SMS); con cada_minutos, en vueltas
    (programaciones_intervalo.py). Siempre dentro del horario de contacto.
    """
    __tablename__ = 'programaciones_email_recurrentes'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    campana = db.Column(db.String(255), nullable=False, default='')
    consulta_sql = db.Column(db.Text, nullable=False)
    plantilla = db.Column(db.Text, nullable=False)
    asunto = db.Column(db.String(255), nullable=False, default='')
    reply_email = db.Column(db.String(255), nullable=True)
    confirmar_reenvio = db.Column(db.Boolean, default=False, nullable=False)
    usuario = db.Column(db.String(255), nullable=True)
    estado = db.Column(db.String(20), default='pendiente')  # pendiente / completado / cancelado
    hora_inicio = db.Column(db.String(5), nullable=False, default='08:00')
    fecha_inicio = db.Column(db.String(10), nullable=True)
    fecha_fin = db.Column(db.String(10), nullable=True)
    total_destinatarios = db.Column(db.Integer, default=0)
    fecha_ejecucion = db.Column(db.DateTime, nullable=True)  # último envío, hora de Colombia
    ultimo_error = db.Column(db.Text, nullable=True)
    intentos_hoy = db.Column(db.Integer, default=0)
    fecha_ultimo_intento = db.Column(db.DateTime, nullable=True)
    fecha_creacion = db.Column(db.DateTime, default=_ahora_colombia)
    fecha_actualizacion = db.Column(db.DateTime, default=_ahora_colombia, onupdate=_ahora_colombia)

    def to_dict(self):
        def fecha(valor):
            return valor.strftime("%Y-%m-%d %H:%M") if valor else ""
        return {
            "id": self.id,
            "campana": self.campana or "",
            "consulta_sql": self.consulta_sql,
            "asunto": self.asunto or "",
            "usuario": self.usuario or "",
            "estado": self.estado,
            "hora_inicio": self.hora_inicio or "",
            "fecha_inicio": self.fecha_inicio or "",
            "fecha_fin": self.fecha_fin or "",
            "confirmar_reenvio": bool(self.confirmar_reenvio),
            "total_destinatarios": self.total_destinatarios or 0,
            "fecha_ejecucion": fecha(self.fecha_ejecucion),
            "ultimo_error": self.ultimo_error or "",
            "intentos_hoy": self.intentos_hoy or 0,
            "fecha_creacion": fecha(self.fecha_creacion),
            **self.intervalo_dict(),
        }


class ClienteEnviadoVuelta(db.Model):
    """
    Cliente que ya recibió hoy en una vuelta de una recurrente "cada N minutos":
    las siguientes vueltas no se lo repiten. clave = hash del teléfono/correo/ID
    (programaciones_intervalo.clave_cliente): nunca el dato. canal: sms / email
    / robot / ivr. Se borra lo de más de DIAS_GUARDAR_ENVIADOS días al arrancar.
    """
    __tablename__ = 'clientes_enviados_vuelta'
    __table_args__ = (
        db.UniqueConstraint('canal', 'programacion_id', 'fecha', 'clave', name='uq_cliente_enviado_vuelta'),
        db.Index('ix_cliente_enviado_vuelta_prog', 'canal', 'programacion_id', 'fecha'),
    )

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    canal = db.Column(db.String(10), nullable=False)
    programacion_id = db.Column(db.String(40), nullable=False)
    fecha = db.Column(db.String(10), nullable=False)
    clave = db.Column(db.String(64), nullable=False)
    creado_en = db.Column(db.DateTime, default=_ahora_colombia, nullable=False)


class Usuario(db.Model):
    """
    Usuario de la aplicación (login). Perfiles en usuarios.py:
    'admin' usa todo; 'analitica' y 'comercial' ven todo sin cargar, enviar ni configurar.
    La clave se guarda con generate_password_hash, nunca en texto plano.
    """
    __tablename__ = 'usuarios'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    usuario = db.Column(db.String(50), unique=True, nullable=False)  # en minúsculas
    nombre = db.Column(db.String(100), nullable=False, default='')
    clave_hash = db.Column(db.String(255), nullable=False)
    perfil = db.Column(db.String(20), nullable=False, default='comercial')
    activo = db.Column(db.Boolean, nullable=False, default=True)
    # True: al ingresar solo puede ir a /cambiar-clave (usuario admin sembrado,
    # o clave puesta por otra persona desde /usuarios).
    debe_cambiar_clave = db.Column(db.Boolean, nullable=False, default=False)
    fecha_creacion = db.Column(db.DateTime, default=_ahora_colombia)
    ultimo_ingreso = db.Column(db.DateTime, nullable=True)
    # Último cambio real (crear, perfil, activo, clave): decide qué copia gana al
    # sincronizar con BigQuery (usuarios_bq.py). None = nunca cambió en este PC.
    actualizado = db.Column(db.DateTime, nullable=True)


class RegistroAccion(db.Model):
    """
    Lo que hace cada usuario (todo lo que no es GET, descargas e ingresos).
    Nunca guarda el cuerpo de la petición, teléfonos, correos ni claves.
    """
    __tablename__ = 'registro_acciones'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    fecha = db.Column(db.DateTime, default=_ahora_colombia, nullable=False, index=True)
    usuario = db.Column(db.String(50), nullable=False, default='', index=True)
    perfil = db.Column(db.String(20), nullable=False, default='')
    metodo = db.Column(db.String(10), nullable=False, default='')
    ruta = db.Column(db.String(255), nullable=False, default='')
    canal = db.Column(db.String(20), nullable=False, default='otro', index=True)
    accion = db.Column(db.String(300), nullable=False, default='')
    campana = db.Column(db.String(200), nullable=True)
    registros = db.Column(db.Integer, nullable=True)
    estado_http = db.Column(db.Integer, nullable=True)
    resultado = db.Column(db.String(320), nullable=True)


class TareaSeguimiento(db.Model):
    """
    Tarea de Performance · Seguimiento tareas: una base cargada (lista de
    Contacto__c) que se mide desde la hora de carga ('desde') hasta 'hasta'
    (o ahora). Ver contacto.seguimiento_tareas.
    """
    __tablename__ = 'tareas_seguimiento'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    nombre = db.Column(db.String(200), nullable=False)
    operador = db.Column(db.String(100), nullable=True)
    objetivo = db.Column(db.String(40), nullable=True)
    estrategia = db.Column(db.String(300), nullable=True)
    creada = db.Column(db.DateTime, default=_ahora_colombia, nullable=False)
    desde = db.Column(db.DateTime, nullable=False)   # hora de carga (Colombia, sin zona)
    hasta = db.Column(db.DateTime, nullable=True)    # cerrada; sin valor = sigue corriendo
    registros = db.Column(db.Integer, default=0)
    contactos = db.Column(db.Text, nullable=False)   # JSON con los Contacto__c
    p_esperado = db.Column(db.Float, nullable=True)  # contacto por llamada que esperaba el generador
    usuario = db.Column(db.String(100), nullable=True)

    def to_dict(self):
        def fecha(valor):
            return valor.strftime("%Y-%m-%d %H:%M") if valor else ""
        return {
            "id": self.id, "nombre": self.nombre, "operador": self.operador or "",
            "objetivo": self.objetivo or "", "estrategia": self.estrategia or "",
            "creada": fecha(self.creada), "desde": fecha(self.desde), "hasta": fecha(self.hasta),
            "registros": self.registros or 0, "p_esperado": self.p_esperado,
        }


class AvisoInformeMarcador(db.Model):
    """
    Veces que el informe del marcador (informe_marcador.py) avisó "Mover ya"
    de una campaña en el día: una fila por día × CodCampanna. Solo cuentan los
    envíos programados (no la vista previa ni las pruebas) y una vez por hora
    ('ultima' guarda la hora del último aviso contado).
    """
    __tablename__ = 'avisos_informe_marcador'
    __table_args__ = (db.UniqueConstraint('dia', 'campana', name='uq_aviso_dia_campana'),)

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    dia = db.Column(db.Date, nullable=False)
    campana = db.Column(db.String(30), nullable=False)
    nombre = db.Column(db.String(200), nullable=True)
    veces = db.Column(db.Integer, default=0, nullable=False)
    ultima = db.Column(db.DateTime, nullable=True)   # Colombia, sin zona


class MetaRecaudoPropia(db.Model):
    """
    Meta de recaudo diaria que pone el equipo para cada bloque del comité (Jurídica y JUD, RBK,
    Mantenimiento…), la "nuestra meta" de Performance › Ritmo de recaudo (ritmo_recaudo.py).
    Una fila por bloque; solo Admin la cambia. Vive en el app.db de cada copia.
    """
    __tablename__ = 'metas_recaudo_propias'

    bloque = db.Column(db.String(30), primary_key=True)
    valor = db.Column(db.Float, nullable=False, default=0)
    actualizado = db.Column(db.DateTime, default=_ahora_colombia, nullable=False)
    usuario = db.Column(db.String(100), nullable=True)


class FlujoSeguimiento(db.Model):
    """
    Flujo de Performance › Flujos (p. ej. "RBK · Perdidos"): pasos en orden, cada uno con las
    campañas del marcador que lo forman (IDs de EstaQ o un texto del nombre). La página mide
    cada paso con las mismas cifras del Tablero y En vivo (/api/ivr/dashboard y
    /api/ivr/resultados). 'pasos' = JSON [{nombre, canal, campanas: [ID…], buscar}].
    """
    __tablename__ = 'flujos_seguimiento'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    nombre = db.Column(db.String(200), nullable=False)
    operacion = db.Column(db.String(60), nullable=True)
    objetivo = db.Column(db.String(200), nullable=True)
    desde = db.Column(db.Date, nullable=False)
    hasta = db.Column(db.Date, nullable=True)      # sin valor = sigue corriendo (hasta hoy)
    pasos = db.Column(db.Text, nullable=False, default='[]')
    notas = db.Column(db.Text, nullable=True)
    creado = db.Column(db.DateTime, default=_ahora_colombia, nullable=False)
    actualizado = db.Column(db.DateTime, default=_ahora_colombia, nullable=False)
    usuario = db.Column(db.String(100), nullable=True)
    # JSON de la última activación: {fecha, campanas: {paso: id}, programacion, puentes: [id], usuario}
    activado = db.Column(db.Text, nullable=True)
    # JSON {sms|doble_via|sms_escucho: {OPERACION: texto}}; vacío = los de por defecto (flujos_seguimiento)
    mensajes = db.Column(db.Text, nullable=True)

    def to_dict(self):
        import json
        try:
            pasos = json.loads(self.pasos or '[]')
        except ValueError:
            pasos = []
        return {
            "id": self.id, "nombre": self.nombre, "operacion": self.operacion or "",
            "objetivo": self.objetivo or "",
            "desde": self.desde.isoformat() if self.desde else "",
            "hasta": self.hasta.isoformat() if self.hasta else "",
            "pasos": pasos, "notas": self.notas or "", "usuario": self.usuario or "",
            "actualizado": self.actualizado.strftime("%Y-%m-%d %H:%M") if self.actualizado else "",
            "activado": _json_o_nada(self.activado),
            "mensajes": _json_o_nada(self.mensajes) or {},
        }


def _json_o_nada(texto):
    import json
    try:
        return json.loads(texto) if texto else None
    except ValueError:
        return None


class AjusteFlujos(db.Model):
    """
    ⚙️ Ajustes de Flujos (la «ruedita», rodri 05/12/2026): lo que las recetas de Performance › Flujos
    leen en vez de constantes. Una fila por clave: 'general' (horas de los pasos, % de control, minutos
    del puente), 'op:<OPERACION>' y 'operador:<OPERADOR>' (skill, campaña predictivo destino del
    puente, líneas, reintentos, remarcado, código corto). datos = JSON; reglas en
    flujos_seguimiento.normalizar_ajustes. Vive en el app.db de este PC, como los flujos y el puente.
    Tabla nueva: la crea db.create_all (no necesita _ensure_*).
    """
    __tablename__ = 'ajustes_flujos'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    clave = db.Column(db.String(80), nullable=False, unique=True)
    datos = db.Column(db.Text, nullable=False, default='{}')
    actualizado = db.Column(db.DateTime, default=_ahora_colombia, nullable=False)
    usuario = db.Column(db.String(100), nullable=True)


class CargueParrilla(db.Model):
    """
    Un cargue de una línea de la parrilla de mensajería (parrilla_web.py, jcdelgadillo 18/12/2026):
    la línea vive en BigQuery (Mensajeria.Omnic_Parrilla); aquí queda cada vez que alguien la
    cargó por la API de COCOM (Infobip) o Raptor: a cuántos, cuántos salieron, quitados por
    motivo, quién y cuándo. Nunca teléfonos. estado: en_cola | enviando | terminado | parcial |
    fallido | detenido. bitacora: '' | 'ok' | 'error: …'. Tabla nueva: la crea db.create_all.
    """
    __tablename__ = 'cargue_parrilla'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    fecha = db.Column(db.String(10), nullable=False, index=True)       # AAAA-MM-DD (Colombia)
    linea_id = db.Column(db.String(160), nullable=False, index=True)
    campana = db.Column(db.String(250), nullable=False)
    proveedor = db.Column(db.String(10), nullable=False, default='COCOM')
    estado = db.Column(db.String(12), nullable=False, default='en_cola')
    a_enviar = db.Column(db.Integer, default=0)
    enviados = db.Column(db.Integer, default=0)
    fallidos = db.Column(db.Integer, default=0)
    quitados = db.Column(db.Text, nullable=True)                       # JSON {motivo: n}
    trabajo_id = db.Column(db.String(20), nullable=True)               # Raptor
    error = db.Column(db.String(900), nullable=True)
    bitacora = db.Column(db.String(300), nullable=True, default='')
    usuario = db.Column(db.String(100), nullable=True)
    inicio = db.Column(db.DateTime, default=_ahora_colombia, nullable=False)
    fin = db.Column(db.DateTime, nullable=True)


class AjusteMensajeria(db.Model):
    """
    Ajustes de la parrilla de mensajería por clave: 'bitacora:AAAA-MM' = ID del Google Sheet de
    la bitácora del mes; 'parrilla_sheet:AAAA-MM' y 'parrilla_hoja:AAAA-MM' = el Sheet y la hoja
    de la parrilla donde se copian los apoyos mientras se prueba. Tabla nueva: la crea db.create_all.
    """
    __tablename__ = 'ajuste_mensajeria'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    clave = db.Column(db.String(150), nullable=False, unique=True)
    valor = db.Column(db.Text, nullable=False, default='')
    usuario = db.Column(db.String(100), nullable=True)
    actualizado = db.Column(db.DateTime, default=_ahora_colombia, nullable=False)
