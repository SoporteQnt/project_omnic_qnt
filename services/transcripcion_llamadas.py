"""
Transcripción de llamadas del marcador con Whisper local → BigQuery (bcrodriguez 09/11/2026).

Skills (config.json transcripcion.skills, por prioridad; 09/11/2026: 9028 Mantenimiento, 9029 JUD,
9020 RBK, 9008 Satélites), cada una con su modelo y su mínimo de HABLADO. Cada noche (job
transcripcion_9028 de app.py, apagado por defecto: transcripcion.activo):
  1. Bajar (un hilo, con SESION_UNICA solo para entrar y bajar cada lote): por skill y día (hoy,
     ayer… dias_atras) las campañas del skill en SalesForce.Campanas_Marcador, el CDR de EstaQ
     (contestadas, con grabación, HABLADO ≥ min_hablado_s; una fila por ID LLAMADA) y las
     grabaciones que no están ni en la tabla ni en la cola, en ZIP de 50 (WAV GSM mono 8 kHz,
     ~1,6 kB por segundo de audio) a la cola local datos/transcripcion/cola/<fecha>/<skill>/ (con
     cdr.json: lo que se guarda del CDR). Así quedan en el PC aunque transcribirlas tarde días.
  2. Transcribir (otro hilo, sin candado de EstaQ): de la cola por prioridad (skill en el orden de
     la lista, día más reciente primero) hasta la hora de parar, con faster-whisper en CPU. Cada
     WAV se borra cuando su fila ya quedó en BigQuery.
La noche del sábado corre hasta el lunes a la hora_fin (fin_de_semana_hasta_lunes). Se sube a
BigQuery cada lote_bigquery llamadas, con el botón "Subir ya" de la página y al apagar Omnic. No usa
"Análisis de Sentimientos" de EstaQ (cobra por minuto). Nunca corren dos transcripciones a la vez.

Calidad: desde el 12/11/2026 no se le pasa pista de vocabulario a Whisper (la repetía en vez de
transcribir); si config trae una, va en hotwords. Si la pista sale en el texto, se quita; las
repeticiones en bucle se colapsan a 3; sin voz (< 2 s o texto vacío) queda estado SIN_VOZ. La columna
calidad lleva las banderas: sin_voz, pista, bucle, corta (y retranscrita en las que se volvieron a
transcribir sin pista). Desde el 02/12/2026 las formas en que Whisper escribe «QNT» (Cuenete, Cúnete,
QNP, QNTE, Q&A…) quedan como QNT (corregir_vocabulario; lo ya guardado se corrige con --corregir).

Lista prioritaria (02/12/2026, pedido de Analítica para las alertas de localización): cada corrida lee de
BigQuery las llamadas de clientes NO_LOCALIZADO (intradía) con más de prioridad.min_hablado_s de HABLADO
cuya gestión de esa llamada (regla de tipificacion_marcador) es NO CONTESTA o no tiene gestión (~250–500
por día hábil, un tercio de skills que no están en la lista, como 9024, 9021, 9053). Se bajan primero,
de cualquier skill, y se transcriben antes que todo lo demás con prioridad.modelo (medium); la columna
prioridad dice por qué.

CDR: el «Ver CDR» de EstaQ devuelve como máximo 2.000 filas, así que se pide campaña por campaña (y la
que llega al tope, por horas con la casilla UsarHorario).

Tabla: Temporal.transcripciones_llamadas (config tabla; _Prueba en la copia de prueba), particionada
por fecha y agrupada por skill y campaña; al empezar cada corrida se copia lo que falte de
tabla_anterior (Temporal.transcripciones_9028, la primera). Sin teléfonos ni nombres: del CDR solo se
guardan el Contacto__c (USERFIELD) y la extensión del asesor.

Línea de comandos (con Omnic apagado: la sesión de EstaQ es única):
  python -m services.transcripcion_llamadas --desde 2026-11-05 [--hasta …] [--skill 9028] [--limite 20]
  python -m services.transcripcion_llamadas --fecha 2026-11-05 --corregir [--aplicar]
"""
import argparse
import heapq
import html
import io
import json
import os
import re
import shutil
import sys
import threading
import time
import zipfile
from collections import Counter
from datetime import date, datetime, timedelta

PROYECTO = "capable-arbor-209819"
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(RAIZ, "config.json")
LOTE_ZIP = 50          # el botón "Grabaciones" de EstaQ baja de a 50
TOPE_CDR = 2000        # el «Ver CDR» de EstaQ no devuelve más filas por consulta
MAX_ERROR = 300
MANIFIESTO = "cdr.json"

# Pista de vocabulario que se le pasaba a Whisper hasta el 12/11/2026. Ya no se pasa por defecto
# (pista_vocabulario = ""): Whisper la repetía en vez de transcribir (9005, 11/11: 57 conversaciones de
# hasta 16 min quedaron vacías y 141 llamadas con la pista como texto; sin ella salieron bien). Se sigue
# usando para reconocerla si sale en el texto.
PISTA_VOCABULARIO = ("Llamada de cobranza en Colombia. Mora, saldo, cuota, acuerdo de pago, descuento, "
                     "fecha de pago, centrales de riesgo, paz y salvo.")

# Segundos de CPU por minuto de audio, mientras la corrida no mida el suyo: medium medido con todos
# los hilos el 09/11/2026 (05/11, 9028); small estimado ~2,5 veces más rápido.
RITMO_DEFECTO = {"medium": 41.0, "small": 16.0}

CONFIG_DEFECTO = {
    "activo": False,
    "skills": None,              # por prioridad: ["9028", …] o [{"skill", "nombre", "modelo", "min_hablado_s"}]
    "skill": "9028",             # clave vieja (una sola skill)
    "min_hablado_s": 20, "modelo": "medium", "beam_size": 5,
    # Empieza en 0; si el texto sale repetitivo (compresión > 2,4) reintenta con más temperatura. Con 0
    # solo, 2 de las 20 llamadas de la prueba del 09/11/2026 quedaron en bucle (una palabra 208 veces).
    "temperaturas": [0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
    "incluir_hoy": True,         # la noche empieza por las llamadas de hoy
    "cpu_threads": 0, "cpu_threads_manual": 4,
    "hora_inicio": "19:30", "hora_fin": "06:30", "fin_de_semana_hasta_lunes": True,
    "dias_atras": 7, "max_dias_cola": 10, "lote_bigquery": 25,
    "tabla": "Temporal.transcripciones_llamadas", "tabla_anterior": "Temporal.transcripciones_9028",
    "carpeta_cola": "datos/transcripcion/cola", "pista_vocabulario": "",
    # Lista prioritaria (ver el encabezado): se baja y transcribe primero, con su propio modelo.
    "prioridad": {"activo": True, "modelo": "medium", "min_hablado_s": 30},
}

MIN_VOZ_S = 2          # menos voz que esto (VAD) = SIN_VOZ
MAX_PALABRAS_CORTA = 10
UMBRAL_PISTA = 0.6     # ≥ 60 % de las palabras de la pista, en el mismo orden = la pista se coló

# Una sola corrida a la vez (la de la noche y la lanzada a mano). AVANCE la muestra en la página.
CORRIENDO = threading.Lock()
CANDADO_AVANCE = threading.Lock()
AVANCE = {}
ULTIMA = {}
# Filas transcritas que aún no están en BigQuery (las sube el lote, el botón "Subir ya" o el apagado).
CANDADO_SUBIR = threading.Lock()
_SUBIR = {"filas": [], "rutas": [], "client": None, "cfg": None, "ultima": None, "subidas": 0}
CANDADO_COLA = threading.Lock()

# (nombre, tipo, descripción) de la tabla.
COLUMNAS = [
    ("uniqueid", "STRING", "ID de la llamada en EstaQ (= Id_Llamada de SalesForce.Campanas_Marcador)"),
    ("fecha", "DATE", "Día de la llamada (partición)"),
    ("fecha_hora", "DATETIME", "Inicio de la llamada según el CDR de EstaQ (hora Colombia)"),
    ("skill", "STRING", "Skill tomado del nombre de la grabación"),
    ("campana", "STRING", "CodCampanna de EstaQ (sin la C)"),
    ("contacto", "STRING", "Contacto__c (USERFIELD del CDR = Info1 del marcador)"),
    ("extension_asesor", "STRING", "Extensión PJSIP del asesor que contestó (sin nombre)"),
    ("duracion_cdr_s", "INT64", "DURACION del CDR (s)"),
    ("hablado_cdr_s", "INT64", "HABLADO del CDR (s); la grabación dura ~5 s menos"),
    ("duracion_audio_s", "FLOAT64", "Duración de la grabación (s)"),
    ("tiempo_voz_s", "FLOAT64", "Segundos con voz según el VAD de Whisper"),
    ("transcripcion", "STRING", "Texto completo (asesor y cliente mezclados: la grabación es mono)"),
    ("segmentos", "STRING", "Una línea por segmento: [inicio-fin] texto (segundos)"),
    ("modelo", "STRING", "Modelo de faster-whisper usado"),
    ("segundos_proceso", "FLOAT64", "Segundos de CPU que tomó transcribirla"),
    ("estado", "STRING", "OK, SIN_VOZ (menos de 2 s de voz o texto vacío) o ERROR"),
    ("error", "STRING", "Mensaje de error (máx. 300 caracteres)"),
    ("fecha_proceso", "DATETIME", "Cuándo se transcribió (hora Colombia)"),
    ("calidad", "STRING", "Banderas separadas por |: sin_voz, pista (se quitó la pista de vocabulario que "
                          "Whisper repitió), bucle (repeticiones colapsadas a 3), corta (menos de 10 palabras)"),
    ("prioridad", "STRING", "Por qué se transcribió primero (lista prioritaria, desde el 02/12/2026): "
                            "«NO_LOCALIZADO no contesta» o «NO_LOCALIZADO sin gestión»; vacío = cola normal"),
]


# ──────────────────────────────────────────────────────────── configuración y horario

def leer_config(config: dict) -> dict:
    """Sección "transcripcion" de config.json con sus valores por defecto (activo=False). skills queda
    como lista de {skill, nombre, modelo, min_hablado_s} por prioridad; acepta la clave vieja skill."""
    t = {**CONFIG_DEFECTO, **((config or {}).get("transcripcion") or {})}
    for clave in ("activo", "incluir_hoy", "fin_de_semana_hasta_lunes"):
        t[clave] = bool(t.get(clave))
    for clave in ("min_hablado_s", "beam_size", "cpu_threads", "cpu_threads_manual", "dias_atras",
                  "max_dias_cola", "lote_bigquery"):
        t[clave] = int(t[clave])
    temperaturas = t["temperaturas"] if isinstance(t["temperaturas"], (list, tuple)) else [t["temperaturas"]]
    t["temperaturas"] = [float(x) for x in temperaturas] or [0.0]
    skills = []
    for s in t.get("skills") or [t.get("skill") or "9028"]:
        s = s if isinstance(s, dict) else {"skill": s}
        sk = str(s.get("skill") or "").strip()
        if sk and all(x["skill"] != sk for x in skills):
            skills.append({"skill": sk, "nombre": str(s.get("nombre") or sk), "modelo": str(s.get("modelo") or t["modelo"]),
                           "min_hablado_s": int(s.get("min_hablado_s") or t["min_hablado_s"])})
    t["skills"] = skills
    t["skill"] = skills[0]["skill"]
    p = {**CONFIG_DEFECTO["prioridad"], **(((config or {}).get("transcripcion") or {}).get("prioridad") or {})}
    t["prioridad"] = {"activo": bool(p["activo"]), "modelo": str(p["modelo"] or t["modelo"]),
                      "min_hablado_s": int(p["min_hablado_s"])}
    return t


def skill_cfg(cfg: dict, skill: str) -> dict:
    return next((s for s in cfg["skills"] if s["skill"] == str(skill)),
                {"skill": str(skill), "nombre": str(skill), "modelo": cfg["modelo"], "min_hablado_s": cfg["min_hablado_s"]})


def _config_json() -> dict:
    try:
        with open(CONFIG_PATH, encoding="utf-8-sig") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _nombre_tabla(cfg: dict, clave: str):
    nombre = (cfg.get(clave) or "").strip()
    if not nombre:
        return None
    try:
        from modo_prueba import es_copia_prueba
        sufijo = "_Prueba" if es_copia_prueba() else ""
    except ImportError:
        sufijo = ""
    return (nombre if nombre.count(".") == 2 else f"{PROYECTO}.{nombre}") + sufijo


def tabla(cfg: dict) -> str:
    """Nombre completo de la tabla; en la copia de prueba lleva _Prueba."""
    return _nombre_tabla(cfg, "tabla")


def tabla_anterior(cfg: dict):
    return _nombre_tabla(cfg, "tabla_anterior")


def _ahora() -> datetime:
    """Hora de Colombia sin zona (como guarda el resto de Omnic)."""
    import pytz
    return datetime.now(pytz.timezone("America/Bogota")).replace(tzinfo=None)


def _hora(texto: str):
    h, m = (int(x) for x in str(texto).split(":")[:2])
    return h, m


def hasta_hora_fin(cfg: dict, desde: datetime = None) -> datetime:
    """Próxima hora_fin después de `desde` (la noche que empieza a las 19:30 termina mañana a las
    06:30). Con fin_de_semana_hasta_lunes, si cae en domingo pasa al lunes: la del sábado corre ~35 h."""
    desde = desde or _ahora()
    h, m = _hora(cfg["hora_fin"])
    fin = desde.replace(hour=h, minute=m, second=0, microsecond=0)
    if fin <= desde:
        fin += timedelta(days=1)
    if cfg.get("fin_de_semana_hasta_lunes") and fin.weekday() == 6:
        fin += timedelta(days=1)
    return fin


def en_ventana(cfg: dict, ahora: datetime = None) -> bool:
    """¿Estamos entre hora_inicio y hora_fin (o en domingo, con fin_de_semana_hasta_lunes)?"""
    ahora = ahora or _ahora()
    ini, fin = _hora(cfg["hora_inicio"]), _hora(cfg["hora_fin"])
    actual = (ahora.hour, ahora.minute)
    if cfg.get("fin_de_semana_hasta_lunes") and ahora.weekday() == 6:
        return True
    return (ini <= actual < fin) if ini < fin else (actual >= ini or actual < fin)


def hasta_manual(cfg: dict, desde: datetime = None) -> datetime:
    """Hasta cuándo corre una transcripción lanzada a mano: de día, hasta la hora_inicio (para que la de
    la noche siga con todo); si ya es de noche, hasta la hora_fin."""
    desde = desde or _ahora()
    if en_ventana(cfg, desde):
        return hasta_hora_fin(cfg, desde)
    h, m = _hora(cfg["hora_inicio"])
    return desde.replace(hour=h, minute=m, second=0, microsecond=0)


def fechas_noche(cfg: dict, hoy: date = None) -> list:
    """Hoy (si incluir_hoy), ayer… hasta dias_atras, del más reciente al más viejo."""
    hoy = hoy or _ahora().date()
    return [hoy - timedelta(days=d) for d in range(0 if cfg["incluir_hoy"] else 1, cfg["dias_atras"] + 1)]


# ──────────────────────────────────────────────────────────── BigQuery

def campanas_skill(client, fecha, skill: str) -> list:
    """CodCampanna del día con llamadas del skill (columna Skill o "-<skill>-" en el nombre del audio)."""
    from google.cloud import bigquery
    sql = f"""
        SELECT DISTINCT CodCampanna
        FROM `{PROYECTO}.SalesForce.Campanas_Marcador`
        WHERE Fecha = @fecha AND CodCampanna IS NOT NULL
          AND (Skill = @skill OR audio LIKE @patron)
        ORDER BY CodCampanna"""
    cfg = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("fecha", "DATE", str(fecha)),
        bigquery.ScalarQueryParameter("skill", "STRING", skill),
        bigquery.ScalarQueryParameter("patron", "STRING", f"%-{skill}-%"),
    ])
    return [str(r.CodCampanna) for r in client.query(sql, job_config=cfg).result()]


campanas_9028 = campanas_skill   # nombre de la primera versión


def asegurar_tabla(client, cfg: dict):
    """Crea la tabla si no existe (particionada por fecha, agrupada por skill y campaña) y le agrega las
    columnas nuevas de COLUMNAS. Nunca la borra ni quita columnas."""
    from google.cloud import bigquery
    from google.api_core.exceptions import NotFound
    nombre = tabla(cfg)
    try:
        t = client.get_table(nombre)
        faltan = [bigquery.SchemaField(n, ti, description=d) for n, ti, d in COLUMNAS
                  if n not in {c.name for c in t.schema}]
        if faltan:
            t.schema = list(t.schema) + faltan
            t = client.update_table(t, ["schema"])
        return t
    except NotFound:
        t = bigquery.Table(nombre, schema=[bigquery.SchemaField(n, ti, description=d) for n, ti, d in COLUMNAS])
        t.time_partitioning = bigquery.TimePartitioning(field="fecha")
        t.clustering_fields = ["skill", "campana"]
        t.description = ("Transcripciones de las llamadas del marcador con faster-whisper local "
                         "(services/transcripcion_llamadas.py). Una fila por llamada; sin teléfonos ni nombres.")
        return client.create_table(t)


def migrar_tabla(client, cfg: dict, log=print) -> int:
    """Copia a la tabla actual las filas de tabla_anterior que no estén (uniqueid + fecha). Se puede
    repetir: lo que ya se copió no se copia otra vez. La tabla anterior no se toca."""
    from google.api_core.exceptions import NotFound
    origen, destino = tabla_anterior(cfg), tabla(cfg)
    if not origen or origen == destino:
        return 0
    try:
        en_origen = {c.name for c in client.get_table(origen).schema}
    except NotFound:
        return 0
    asegurar_tabla(client, cfg)
    columnas = ", ".join(n for n, _, _ in COLUMNAS)
    seleccion = ", ".join(f"o.{n}" if n in en_origen else f"CAST(NULL AS {ti}) AS {n}" for n, ti, _ in COLUMNAS)
    job = client.query(f"""INSERT INTO `{destino}` ({columnas})
        SELECT {seleccion} FROM `{origen}` o
        WHERE NOT EXISTS (SELECT 1 FROM `{destino}` d WHERE d.uniqueid = o.uniqueid AND d.fecha = o.fecha)""")
    job.result()
    n = job.num_dml_affected_rows or 0
    if n:
        log(f"🎙️ Transcripción: {n} filas copiadas de {origen.split('.')[-1]} a {destino.split('.')[-1]}")
    return n


def ya_guardadas(client, cfg: dict, fecha) -> set:
    """uniqueids del día que ya están en la tabla (OK, SIN_VOZ o ERROR)."""
    from google.cloud import bigquery
    from google.api_core.exceptions import NotFound
    try:
        filas = client.query(f"SELECT DISTINCT uniqueid FROM `{tabla(cfg)}` WHERE fecha = @fecha",
                             job_config=bigquery.QueryJobConfig(query_parameters=[
                                 bigquery.ScalarQueryParameter("fecha", "DATE", str(fecha))])).result()
        return {r.uniqueid for r in filas}
    except NotFound:
        return set()


# Lista prioritaria: llamadas de clientes NO_LOCALIZADO (estado de hoy en el intradía) con más de @min_s de
# HABLADO cuya gestión de esa llamada es NO CONTESTA o que no tienen gestión. La gestión de cada llamada sale
# con la regla de tipificacion_marcador (GESTION_DE_LA_LLAMADA): de las del cliente desde 2 min antes de
# empezar hasta 3 min después de colgar, la del asesor de la llamada y de mayor contacto, a igual contacto la
# última; si no hay ahí, la primera hasta la siguiente llamada del cliente ese día o el fin del día. El
# tiempo de voz real solo se sabe al transcribir: de las de esta lista ya transcritas (24/11–01/12), solo el
# 5–9 % tenía más de 30 s de voz (el resto, timbre, buzón o silencio). Lee ~1,6 GB (qnt_GestionOportunidad no
# tiene partición).
SQL_PRIORIDAD = f"""
WITH llam0 AS (
  SELECT DISTINCT TRIM(Id_Llamada) AS uid, TRIM(Info1) AS cli, Fecha AS dia, TRIM(CodCampanna) AS camp,
         COALESCE(NULLIF(TRIM(Skill), ''), REGEXP_EXTRACT(UPPER(audio), r'-(\\d{{4}})-[\\d.]+\\.WAV$')) AS skill,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) AS t,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', Fecha_Llamada) AS colgo,
         SAFE_CAST(Tiempo_Hablado AS INT64) AS seg, NULLIF(TRIM(user_RBK), '') AS usr
  FROM `{PROYECTO}.SalesForce.Campanas_Marcador`
  WHERE Fecha BETWEEN @desde AND @hasta AND SAFE_CAST(Tiempo_Hablado AS INT64) > @min_s
    AND IFNULL(TRIM(Info1), '') NOT IN ('', 'SENUELO') AND IFNULL(TRIM(Id_Llamada), '') != ''
    AND SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) IS NOT NULL
),
llam AS (
  SELECT *, COALESCE(IF(sig > t, sig, NULL), DATETIME(DATE_ADD(dia, INTERVAL 1 DAY))) AS fin,
         LEAST(COALESCE(IF(sig > t, sig, NULL), DATETIME(DATE_ADD(dia, INTERVAL 1 DAY))),
               DATETIME_ADD(COALESCE(IF(colgo >= t, colgo, NULL), DATETIME_ADD(t, INTERVAL seg SECOND)),
                            INTERVAL 3 MINUTE)) AS cerca
  FROM (SELECT *, LEAD(t) OVER (PARTITION BY cli, dia ORDER BY t) AS sig FROM llam0)
),
i AS (SELECT Contacto__c, ANY_VALUE(localizado_historico) AS loc FROM `{PROYECTO}.Campanas.Campanas_intradia` GROUP BY 1),
g AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f, UPPER(TRIM(ges_resultadoPrincipal)) AS res,
         UPPER(TRIM(ges_estadoContacto)) AS est, NULLIF(TRIM(ges_userRbk), '') AS usr
  FROM `{PROYECTO}.MySql.qnt_GestionOportunidad`
  WHERE ges_fechaGestion >= DATETIME_SUB(DATETIME(@desde), INTERVAL 2 MINUTE)
    AND ges_fechaGestion < DATETIME(DATE_ADD(@hasta, INTERVAL 1 DAY))
    AND ID_ContactoSalesforce IN (SELECT cli FROM llam)
),
tip AS (
  SELECT l.uid, ANY_VALUE(l.dia) AS dia, ANY_VALUE(l.skill) AS skill, ANY_VALUE(l.camp) AS camp, ANY_VALUE(l.cli) AS cli,
         ARRAY_AGG(IF(g.f IS NULL, NULL, STRUCT(g.res AS res, g.est AS est)) IGNORE NULLS
                   ORDER BY (g.f < l.cerca) DESC,
                            IF(g.f < l.cerca, IFNULL(g.usr = l.usr, FALSE), FALSE) DESC,
                            IF(g.f < l.cerca, CASE g.est WHEN 'CLIENTE CONTACTADO' THEN 3
                                                         WHEN 'CONTACTO CON TERCERO' THEN 2 ELSE 1 END, 0) DESC,
                            IF(g.f < l.cerca, DATETIME_DIFF(l.t, g.f, SECOND), DATETIME_DIFF(g.f, l.t, SECOND))
                   LIMIT 1)[SAFE_OFFSET(0)] AS gestion
  FROM llam l
  LEFT JOIN g ON g.cli = l.cli AND g.f >= DATETIME_SUB(l.t, INTERVAL 2 MINUTE) AND g.f < l.fin
  GROUP BY l.uid
)
SELECT tip.uid AS uniqueid, tip.dia AS fecha, tip.skill, tip.camp AS campana, tip.cli AS contacto,
       IF(tip.gestion IS NULL, 'NO_LOCALIZADO sin gestión', 'NO_LOCALIZADO no contesta') AS motivo
FROM tip JOIN i ON i.Contacto__c = tip.cli
WHERE i.loc = 'NO_LOCALIZADO' AND tip.skill IS NOT NULL AND tip.camp IS NOT NULL
  AND (tip.gestion IS NULL OR tip.gestion.res = 'NO CONTESTA')"""


def lista_prioridad(client, cfg: dict, fechas: list) -> dict:
    """{uniqueid: {fecha, skill, campana, contacto, motivo}} de la lista prioritaria en esas fechas (una consulta)."""
    from google.cloud import bigquery
    if not fechas:
        return {}
    fechas = sorted(str(f) for f in fechas)
    filas = client.query(SQL_PRIORIDAD, job_config=bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("desde", "DATE", fechas[0]),
        bigquery.ScalarQueryParameter("hasta", "DATE", fechas[-1]),
        bigquery.ScalarQueryParameter("min_s", "INT64", cfg["prioridad"]["min_hablado_s"])])).result()
    return {r.uniqueid: {"fecha": str(r.fecha), "skill": str(r.skill), "campana": r.campana, "contacto": r.contacto,
                         "motivo": r.motivo} for r in filas if str(r.fecha) in fechas}


def guardar(client, cfg: dict, filas: list):
    """Load job (no streaming) a la tabla."""
    if not filas:
        return
    from google.cloud import bigquery
    asegurar_tabla(client, cfg)
    job = client.load_table_from_json(filas, tabla(cfg), job_config=bigquery.LoadJobConfig(
        schema=[bigquery.SchemaField(n, t) for n, t, _ in COLUMNAS],
        write_disposition=bigquery.WriteDisposition.WRITE_APPEND))
    job.result()


def resumen(client, cfg: dict, desde, hasta, skill: str = None) -> list:
    """Por día y skill: llamadas, OK, SIN_VOZ, ERROR y minutos de audio."""
    from google.cloud import bigquery
    from google.api_core.exceptions import NotFound
    parametros = [bigquery.ScalarQueryParameter("desde", "DATE", str(desde)),
                  bigquery.ScalarQueryParameter("hasta", "DATE", str(hasta))]
    if skill:
        parametros.append(bigquery.ScalarQueryParameter("skill", "STRING", skill))
    try:
        return [dict(r) for r in client.query(
            f"""SELECT CAST(fecha AS STRING) fecha, skill, COUNT(*) llamadas, COUNTIF(estado = 'OK') ok,
                       COUNTIF(estado = 'SIN_VOZ') sin_voz, COUNTIF(estado = 'ERROR') error,
                       ROUND(SUM(duracion_audio_s) / 60) min_audio
                FROM `{tabla(cfg)}` WHERE fecha BETWEEN @desde AND @hasta {'AND skill = @skill' if skill else ''}
                GROUP BY 1, 2 ORDER BY 1 DESC, 2""",
            job_config=bigquery.QueryJobConfig(query_parameters=parametros)).result()]
    except NotFound:
        return []


def llamadas_dia(client, cfg: dict, fecha, skill: str = None, pagina: int = 1, por_pagina: int = 50) -> dict:
    """Transcripciones de un día (primeros 300 caracteres), por página."""
    from google.cloud import bigquery
    from google.api_core.exceptions import NotFound
    pagina, por_pagina = max(1, int(pagina)), max(1, min(200, int(por_pagina)))
    parametros = [bigquery.ScalarQueryParameter("fecha", "DATE", str(fecha)),
                  bigquery.ScalarQueryParameter("lim", "INT64", por_pagina),
                  bigquery.ScalarQueryParameter("off", "INT64", (pagina - 1) * por_pagina)]
    if skill:
        parametros.append(bigquery.ScalarQueryParameter("skill", "STRING", skill))
    try:
        filas = [dict(r) for r in client.query(
            f"""SELECT uniqueid, FORMAT_DATETIME('%Y-%m-%d %H:%M:%S', fecha_hora) fecha_hora, skill, campana,
                       extension_asesor, hablado_cdr_s, ROUND(duracion_audio_s) audio_s, estado, calidad,
                       SUBSTR(transcripcion, 1, 300) texto, COUNT(*) OVER () total
                FROM `{tabla(cfg)}` WHERE fecha = @fecha {'AND skill = @skill' if skill else ''}
                ORDER BY fecha_hora, uniqueid LIMIT @lim OFFSET @off""",
            job_config=bigquery.QueryJobConfig(query_parameters=parametros)).result()]
    except NotFound:
        filas = []
    return {"filas": filas, "total": filas[0]["total"] if filas else 0, "pagina": pagina, "por_pagina": por_pagina}


# ──────────────────────────────────────────────────────────── EstaQ

def _texto(fragmento: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragmento or ""))).strip()


def _entero(texto):
    m = re.search(r"\d+", texto or "")
    return int(m.group(0)) if m else None


def parsear_cdr(pagina: str, skill: str = None) -> list:
    """
    Filas del "Ver CDR" de EstaQ, una por ID LLAMADA. EstaQ no cierra <tr>/<td>: se separa por
    <tr y <td y las columnas se ubican por su encabezado. Con `skill`, solo grabaciones de ese skill.
    Si una llamada sale dos veces queda la contestada con más HABLADO.
    """
    tabla_html = re.search(r"<table\b[^>]*>(.*?)</table>", pagina or "", re.S | re.I)
    if not tabla_html:
        return []
    encabezados = [_texto(x).upper() for x in re.findall(r"<th\b[^>]*>(.*?)</th>", tabla_html.group(1), re.S | re.I)]
    col = {nombre: i for i, nombre in enumerate(encabezados)}
    necesarias = ["FECHA", "CANAL DESTINO", "DURACION", "HABLADO", "ESTADO", "USERFIELD", "CAMPAÑA", "GRABACION", "ID LLAMADA"]
    if any(n not in col for n in necesarias):
        raise ValueError(f"El CDR de EstaQ cambió de columnas: {encabezados}")
    por_id = {}
    for tr in re.split(r"<tr\b[^>]*>", tabla_html.group(1), flags=re.I)[1:]:
        celdas = [_texto(c) for c in re.split(r"<td\b[^>]*>", tr, flags=re.I)[1:]]
        if len(celdas) <= col["ID LLAMADA"]:
            continue
        grabacion = next((p for p in celdas[col["GRABACION"]].split() if p.upper().endswith(".WAV")), "")
        m_skill = re.search(r"-(\d{4})-[\d.]+\.WAV$", grabacion, re.I)
        uid = celdas[col["ID LLAMADA"]]
        if not grabacion or not re.fullmatch(r"\d+\.\d+", uid) or (skill and (not m_skill or m_skill.group(1) != skill)):
            continue
        ext = re.search(r"/(\d+)-", celdas[col["CANAL DESTINO"]])
        fila = {
            "uniqueid": uid,
            "fecha_hora": celdas[col["FECHA"]],
            "skill": m_skill.group(1) if m_skill else None,
            "campana": celdas[col["CAMPAÑA"]].lstrip("Cc") or None,
            "contacto": celdas[col["USERFIELD"]] or None,
            "extension_asesor": ext.group(1) if ext else None,
            "duracion_cdr_s": _entero(celdas[col["DURACION"]]),
            "hablado_cdr_s": _entero(celdas[col["HABLADO"]]),
            "estado_cdr": celdas[col["ESTADO"]],
        }
        previa = por_id.get(uid)
        clave = lambda f: (f["estado_cdr"] == "ANSWERED", f["hablado_cdr_s"] or 0)
        if previa is None or clave(fila) > clave(previa):
            por_id[uid] = fila
    return list(por_id.values())


def _pedir_cdr(cliente, fecha, campanas: list, min_hablado: int, skill: str = None, horas: tuple = None) -> list:
    """Una consulta al «Ver CDR». Con horas=(HH:MM, HH:MM) marca UsarHorario: sin esa casilla EstaQ
    ignora HoraInicial/HoraFinal (11/11/2026: todos los bloques de una hora devolvían el día entero)."""
    datos = {"FechaInicial": str(fecha), "FechaFinal": str(fecha), "HoraInicial": horas[0] if horas else "00:00",
             "HoraFinal": horas[1] if horas else "23:59", "tiempofecha": "Diario", "llamadas": "0", "extension": "",
             "tipollamadas": "TODAS", "TiempoMinimo": str(min_hablado), "DuracionMinima": "", "DuracionMaxima": "",
             "uniqueid": "", "userfield": "", "Campanna": ",".join(campanas), "direccion": "TODAS", "Medio": "",
             "Estado": "ANSWERED", "ConGrabacion": "SI", "VerCodigoGestion": "NO", "CDR": "CDR"}
    if horas:
        datos["UsarHorario"] = "1"
    from services.estaq_service import decodificar_pagina
    r = cliente.session.post(cliente._url("estadisticasEntrada.php"), data=datos, timeout=300,
                             headers={"Referer": cliente._url("informeentradasalida.php")})
    if r.status_code != 200:
        raise RuntimeError(f"EstaQ respondió {r.status_code} al pedir el CDR del {fecha}")
    return parsear_cdr(decodificar_pagina(r.content), skill)


def _tramos(ini: str, fin: str, minutos: int) -> list:
    """Tramos de `minutos` entre ini y fin (HH:MM); se pisan en el minuto del borde."""
    t, tope, out = datetime.strptime(ini, "%H:%M"), datetime.strptime(fin, "%H:%M"), []
    while t < tope:
        s = min(t + timedelta(minutes=minutos), tope)
        out.append((t.strftime("%H:%M"), s.strftime("%H:%M")))
        t = s
    return out


def cdr_estaq(cliente, fecha, campanas: list, min_hablado: int, skill: str = None) -> list:
    """CDR del día de esas campañas: contestadas, con grabación y HABLADO ≥ min_hablado. El «Ver CDR»
    devuelve como máximo TOPE_CDR filas (9005 del 11/11/2026: 2.671 llamadas en 7 campañas y salían
    2.000), así que se pide campaña por campaña y la que llega al tope se parte por hora, media hora y
    cuarto de hora."""
    casi = int(TOPE_CDR * 0.95)
    clave = lambda f: (f["estado_cdr"] == "ANSWERED", f["hablado_cdr_s"] or 0)
    por_id = {}
    for camp in campanas:
        filas = _pedir_cdr(cliente, fecha, [camp], min_hablado, skill)
        if len(filas) >= casi:
            filas, tramos = [], [(a, b, 60) for a, b in _tramos("00:00", "23:59", 60)]
            while tramos:
                a, b, minutos = tramos.pop(0)
                parte = _pedir_cdr(cliente, fecha, [camp], min_hablado, skill, (a, b))
                if len(parte) >= casi and minutos > 15:
                    tramos[:0] = [(x, y, minutos // 2) for x, y in _tramos(a, b, minutos // 2)]
                    continue
                filas += parte
        for f in filas:
            previa = por_id.get(f["uniqueid"])
            if previa is None or clave(f) > clave(previa):
                por_id[f["uniqueid"]] = f
    return [f for f in por_id.values() if (f["hablado_cdr_s"] or 0) >= min_hablado and f["estado_cdr"] == "ANSWERED"]


def descargar_zip(cliente, uniqueids: list, carpeta: str) -> tuple:
    """
    Baja las grabaciones en lotes de 50 (botón "Grabaciones" de EstaQ) a `carpeta`.
    Devuelve ({uniqueid: ruta_wav}, [uniqueids que no vinieron]).
    """
    rutas = {}
    for i in range(0, len(uniqueids), LOTE_ZIP):
        lote = uniqueids[i:i + LOTE_ZIP]
        r = cliente.session.post(cliente._url("Grabaciones_Descarga.php"), timeout=600,
                                 data={"DATA": json.dumps(lote), "dToken": f"batch_{int(time.time() * 1000)}"},
                                 headers={"Referer": cliente._url("estadisticasEntrada.php")})
        if r.status_code != 200 or r.content[:2] != b"PK":
            raise RuntimeError(f"EstaQ no devolvió el ZIP de grabaciones (HTTP {r.status_code}, "
                               f"{r.headers.get('Content-Type')})")
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            for nombre in z.namelist():
                m = re.search(r"_(\d+\.\d+)\.WAV$", nombre, re.I)
                if m and m.group(1) in lote:
                    ruta = os.path.join(carpeta, f"{m.group(1)}.wav")
                    with open(ruta, "wb") as fh:
                        fh.write(z.read(nombre))
                    rutas[m.group(1)] = ruta
    return rutas, [u for u in uniqueids if u not in rutas]


# ──────────────────────────────────────────────────────────── cola local

def carpeta_cola(cfg: dict) -> str:
    ruta = cfg["carpeta_cola"]
    return ruta if os.path.isabs(ruta) else os.path.join(RAIZ, ruta)


def _carpeta(cfg: dict, fecha, skill: str) -> str:
    return os.path.join(carpeta_cola(cfg), str(fecha), str(skill))


def _leer_manifiesto(carpeta: str) -> dict:
    try:
        with open(os.path.join(carpeta, MANIFIESTO), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _escribir_manifiesto(carpeta: str, datos: dict):
    tmp = os.path.join(carpeta, MANIFIESTO + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(datos, fh, ensure_ascii=False)
    os.replace(tmp, os.path.join(carpeta, MANIFIESTO))


def _item(fecha, skill: str, uid: str, ruta: str, cdr: dict) -> dict:
    return {"fecha": str(fecha), "skill": str(skill), "uniqueid": uid, "ruta": ruta, "cdr": cdr,
            "min_est": max(1, (cdr.get("hablado_cdr_s") or 0) - 5) / 60, "prioridad": cdr.get("prioridad")}


def _en_cola(carpeta: str) -> set:
    with CANDADO_COLA:
        return {n[:-4] for n in os.listdir(carpeta) if n.lower().endswith(".wav")} if os.path.isdir(carpeta) else set()


def leer_cola(cfg: dict, skills=None, fechas=None) -> list:
    """Grabaciones bajadas que aún no están en BigQuery (WAV con su fila en cdr.json)."""
    raiz, items = carpeta_cola(cfg), []
    fechas = {str(f) for f in fechas} if fechas else None
    if not os.path.isdir(raiz):
        return items
    for f in sorted(os.listdir(raiz)):
        if not os.path.isdir(os.path.join(raiz, f)) or (fechas and f not in fechas):
            continue
        for sk in os.listdir(os.path.join(raiz, f)):
            carpeta = os.path.join(raiz, f, sk)
            if not os.path.isdir(carpeta) or (skills and sk not in skills):
                continue
            manifiesto = _leer_manifiesto(carpeta)
            for nombre in os.listdir(carpeta):
                uid = nombre[:-4]
                if nombre.lower().endswith(".wav") and uid in manifiesto:
                    items.append(_item(f, sk, uid, os.path.join(carpeta, nombre), manifiesto[uid]))
    return items


def _limpiar_carpetas(rutas: list):
    """Borra las carpetas de la cola que ya no tienen grabaciones (y el día si queda vacío)."""
    with CANDADO_COLA:
        for carpeta in {os.path.dirname(r) for r in rutas}:
            try:
                if os.path.isdir(carpeta) and not any(n.lower().endswith(".wav") for n in os.listdir(carpeta)):
                    shutil.rmtree(carpeta, ignore_errors=True)
                    dia = os.path.dirname(carpeta)
                    if os.path.isdir(dia) and not os.listdir(dia):
                        os.rmdir(dia)
            except OSError:
                pass


def encolar_dia(client, cfg: dict, sk: dict, fecha, limite: int = None, log=print, parar=None, al_bajar=None) -> dict:
    """CDR del día de la skill en EstaQ y baja a la cola local las grabaciones que no están ni en la
    tabla ni en la cola. SESION_UNICA para entrar y para cada ZIP (entre lotes Omnic usa EstaQ)."""
    from services.estaq_service import EstaqClient, SESION_UNICA
    r = {"fecha": str(fecha), "skill": sk["skill"], "cdr": 0, "en_tabla": 0, "en_cola": 0, "bajadas": 0, "no_vinieron": 0}
    campanas = campanas_skill(client, fecha, sk["skill"])
    if not campanas:
        return r
    t0 = time.time()
    with SESION_UNICA:
        cliente = EstaqClient()
        cliente.login()
        cdr = cdr_estaq(cliente, fecha, campanas, sk["min_hablado_s"], sk["skill"])
    hechas = ya_guardadas(client, cfg, fecha)
    en_cola = _en_cola(_carpeta(cfg, fecha, sk["skill"]))
    faltan = [c for c in cdr if c["uniqueid"] not in hechas and c["uniqueid"] not in en_cola]
    r.update(cdr=len(cdr), en_tabla=sum(c["uniqueid"] in hechas for c in cdr), en_cola=len(en_cola))
    if limite:
        faltan = faltan[:max(0, limite - len(en_cola))]
    r["bajadas"], r["no_vinieron"] = _bajar_lotes(cfg, fecha, sk["skill"], faltan, parar, al_bajar)
    log(f"🎙️ Transcripción {sk['skill']} {fecha}: {len(campanas)} campañas, {r['cdr']} llamadas en el CDR "
        f"(≥ {sk['min_hablado_s']} s), {r['en_tabla']} ya en la tabla, {r['en_cola']} ya en la cola, "
        f"{r['bajadas']} bajadas en {time.time() - t0:.0f} s" + (f", {r['no_vinieron']} no vinieron" if r["no_vinieron"] else ""))
    return r


def _bajar_lotes(cfg: dict, fecha, skill: str, faltan: list, parar=None, al_bajar=None) -> tuple:
    """Baja a la cola (carpeta del día × skill) las grabaciones de estas filas del CDR, en ZIP de 50, con
    SESION_UNICA por lote (entre lotes Omnic usa EstaQ). Devuelve (bajadas, no_vinieron)."""
    from services.estaq_service import EstaqClient, SESION_UNICA
    carpeta, bajadas, no = _carpeta(cfg, fecha, skill), 0, 0
    for i in range(0, len(faltan), LOTE_ZIP):
        if parar and parar():
            break
        lote = faltan[i:i + LOTE_ZIP]
        with SESION_UNICA:
            cliente = EstaqClient()
            cliente.login()
            with CANDADO_COLA:
                os.makedirs(carpeta, exist_ok=True)
                manifiesto = _leer_manifiesto(carpeta)
                manifiesto.update({c["uniqueid"]: c for c in lote})
                _escribir_manifiesto(carpeta, manifiesto)
                rutas, no_vinieron = descargar_zip(cliente, [c["uniqueid"] for c in lote], carpeta)
        bajadas += len(rutas)
        no += len(no_vinieron)
        if al_bajar:
            al_bajar([_item(fecha, skill, c["uniqueid"], rutas[c["uniqueid"]], c) for c in lote if c["uniqueid"] in rutas])
    return bajadas, no


def encolar_prioridad(client, cfg: dict, prioritarias: dict, log=print, parar=None, al_bajar=None) -> dict:
    """Baja primero las grabaciones de la lista prioritaria que no están ni en la tabla ni en la cola, de
    cualquier skill (también las que no están en transcripcion.skills): por día (el más reciente primero) ×
    skill, el CDR de EstaQ de sus campañas y solo esas llamadas. En el cdr.json quedan marcadas (prioridad),
    así que la próxima corrida las sigue poniendo primero."""
    from services.estaq_service import EstaqClient, SESION_UNICA
    grupos = {}
    for uid, p in prioritarias.items():
        grupos.setdefault((p["fecha"], p["skill"]), {})[uid] = p
    total = {"lista": len(prioritarias), "en_tabla": 0, "en_cola": 0, "sin_cdr": 0, "bajadas": 0, "no_vinieron": 0}
    t0 = time.time()
    for fecha, skill in sorted(grupos, key=lambda k: (k[0], k[1]), reverse=True):
        if parar and parar():
            break
        lista = grupos[(fecha, skill)]
        hechas = ya_guardadas(client, cfg, fecha)
        en_cola = _en_cola(_carpeta(cfg, fecha, skill))
        faltan_ids = {u for u in lista if u not in hechas and u not in en_cola}
        total["en_tabla"] += sum(u in hechas for u in lista)
        total["en_cola"] += sum(u in en_cola for u in lista)
        if not faltan_ids:
            continue
        campanas = sorted({lista[u]["campana"] for u in faltan_ids})
        with SESION_UNICA:
            cliente = EstaqClient()
            cliente.login()
            cdr = cdr_estaq(cliente, fecha, campanas, max(0, cfg["prioridad"]["min_hablado_s"] - 5), skill)
        faltan = [{**c, "prioridad": lista[c["uniqueid"]]["motivo"]} for c in cdr if c["uniqueid"] in faltan_ids]
        total["sin_cdr"] += len(faltan_ids) - len(faltan)
        bajadas, no = _bajar_lotes(cfg, fecha, skill, faltan, parar, al_bajar)
        total["bajadas"] += bajadas
        total["no_vinieron"] += no
    log(f"🎙️ Transcripción · lista prioritaria: {total['lista']} llamadas · {total['en_tabla']} ya en la tabla · "
        f"{total['en_cola']} ya en la cola · {total['bajadas']} bajadas en {time.time() - t0:.0f} s"
        + (f" · {total['sin_cdr']} no salieron en el CDR" if total["sin_cdr"] else "")
        + (f" · {total['no_vinieron']} no vinieron" if total["no_vinieron"] else ""))
    return total


# ──────────────────────────────────────────────────────────── Whisper

def decodificar(ruta: str):
    """Audio a float32 16 kHz mono con PyAV (faster-whisper 1.2 llama av.open con un argumento que
    PyAV 19 ya no acepta, por eso no se le pasa la ruta)."""
    import av
    import numpy as np
    with av.open(ruta) as contenedor:
        flujo = contenedor.streams.audio[0]
        remuestreo = av.AudioResampler(format="s16", layout="mono", rate=16000)
        partes = [o.to_ndarray() for marco in contenedor.decode(flujo) for o in remuestreo.resample(marco)]
        partes += [o.to_ndarray() for o in remuestreo.resample(None)]
    if not partes:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(partes, axis=1).reshape(-1).astype(np.float32) / 32768.0


def cargar_modelo(cfg: dict, modelo: str = None):
    """WhisperModel en CPU int8, desde ~/.cache/huggingface/hub. Si no está, lo baja verificando el
    certificado con certifi (a Windows le falta la raíz que usa huggingface.co)."""
    from faster_whisper import WhisperModel
    nombre = modelo or cfg["modelo"]
    opciones = dict(device="cpu", compute_type="int8", cpu_threads=cfg["cpu_threads"])
    try:
        return WhisperModel(nombre, local_files_only=True, **opciones)
    except Exception:
        try:
            import ssl
            import certifi
            import httpx2
            from huggingface_hub import set_client_factory
            from huggingface_hub.utils._http import hf_request_event_hook
            contexto = ssl.create_default_context(cafile=certifi.where())
            set_client_factory(lambda: httpx2.Client(verify=contexto, event_hooks={"request": [hf_request_event_hook]},
                                                     follow_redirects=True, timeout=None))
        except Exception:
            pass   # otra versión de huggingface_hub: usa sus propios certificados
        return WhisperModel(nombre, **opciones)


class ModeloPerezoso:
    """Carga el modelo en la primera llamada que haya que transcribir (y una sola vez por corrida)."""

    def __init__(self, cfg: dict, nombre: str = None):
        self.cfg, self.nombre, self._modelo = cfg, nombre or cfg["modelo"], None

    def transcribe(self, *args, **kwargs):
        if self._modelo is None:
            self._modelo = cargar_modelo(self.cfg, self.nombre)
        return self._modelo.transcribe(*args, **kwargs)


def transcribir(modelo, audio, cfg: dict) -> dict:
    """Transcribe el numpy de decodificar() y limpia el texto (ver limpiar). Devuelve transcripcion,
    segmentos, duracion_audio_s, tiempo_voz_s, estado (OK / SIN_VOZ) y calidad."""
    opciones = dict(language="es", beam_size=cfg["beam_size"], temperature=cfg["temperaturas"], vad_filter=True,
                    condition_on_previous_text=False)
    pista = cfg["pista_vocabulario"] or None
    if pista:
        try:   # hotwords (faster-whisper ≥ 1.0) no arrastra la pista como texto previo
            segmentos, info = modelo.transcribe(audio, hotwords=pista, **opciones)
        except TypeError:
            segmentos, info = modelo.transcribe(audio, initial_prompt=pista, **opciones)
    else:
        segmentos, info = modelo.transcribe(audio, **opciones)
    partes = [(s.start, s.end, s.text.strip()) for s in segmentos]
    voz = round(getattr(info, "duration_after_vad", None) or sum(b - a for a, b, _ in partes), 1)
    return {"duracion_audio_s": round(len(audio) / 16000, 1), "tiempo_voz_s": voz,
            **limpiar(partes, voz, pista or PISTA_VOCABULARIO)}


# ──────────────────────────────────────────────────────────── limpieza del texto

def _palabras(texto: str) -> list:
    return re.findall(r"[a-záéíóúüñ0-9]+", (texto or "").lower())


# Cómo escribe Whisper «QNT» (medido el 02/12/2026 en las llamadas del 17/11 al 01/12 con texto: QNT 3.383
# veces, Cuenete 606, QNP 182, Q&A 119, Cuénete 76, QNC 35, Cúnete 33, QNTE 25, QNTA 23, Q&T 17, QNTR 17,
# QNTM 14…; con más de 30 s de voz, QNT bien escrito salía en el 49 % de las llamadas con medium y el 29 %
# con small). En una llamada de cobranza ninguna de esas formas es otra cosa. No entran «cuente» («cuando
# cuente con el recurso») ni «Conte» (apellido). La pista de vocabulario no sirvió (ver PISTA_VOCABULARIO).
_QNT = re.compile(r"(?<![\w&])(?:cu?[eéóúou]n[eé]t[eé]|qu[eé]n[eé]t[eé]|q ?n ?t[a-z]{0,3}|q\. ?n\. ?t\.|qn[a-z]|q ?& ?[a-z])"
                  r"(?![\w&])", re.IGNORECASE)


def corregir_vocabulario(texto: str) -> str:
    """Deja como «QNT» las formas en que Whisper escribe el nombre de la empresa (ver _QNT)."""
    return _QNT.sub("QNT", texto or "")


def es_pista(texto: str, pista: str, umbral: float = UMBRAL_PISTA) -> bool:
    """¿El texto trae la pista de vocabulario? (≥ umbral de sus palabras, en el mismo orden). Whisper la
    repite cuando no oye nada: en la prueba del 05/11 una llamada sin voz salió igual a la pista."""
    p, t = _palabras(pista), _palabras(texto)
    if not p or len(t) < umbral * len(p):
        return False
    previa = [0] * (len(t) + 1)      # subsecuencia común más larga, fila a fila
    for a in p:
        actual = [0]
        for j, b in enumerate(t):
            actual.append(previa[j] + 1 if a == b else max(previa[j + 1], actual[j]))
        previa = actual
    return previa[-1] >= umbral * len(p)


def colapsar_bucles(texto: str, mas_de: int = 4, dejar: int = 3) -> tuple:
    """La misma palabra o frase corta (1 a 4 palabras) repetida más de `mas_de` veces seguidas queda en
    `dejar` ("ya ya ya…" ×200 → "ya ya ya"). Devuelve (texto, hubo_bucle)."""
    tokens, hubo = (texto or "").split(), False
    for n in (1, 2, 3, 4):
        norm = [re.sub(r"[^\wáéíóúüñ]", "", t.lower()) for t in tokens]
        salida, i = [], 0
        while i < len(tokens):
            frase = norm[i:i + n]
            k = 1
            if len(frase) == n and all(frase):
                while norm[i + k * n:i + (k + 1) * n] == frase:
                    k += 1
            if k > mas_de:
                salida += tokens[i:i + dejar * n]
                i += k * n
                hubo = True
            else:
                salida.append(tokens[i])
                i += 1
        tokens = salida
    return " ".join(tokens), hubo


def limpiar(partes: list, tiempo_voz_s: float, pista: str) -> dict:
    """De los segmentos [(inicio, fin, texto)] quita los que son la pista de vocabulario, colapsa
    bucles y decide el estado: SIN_VOZ si hay menos de MIN_VOZ_S de voz o el texto queda vacío.
    Devuelve transcripcion, segmentos, estado y calidad (banderas separadas por |)."""
    banderas, limpios = [], []
    for a, b, t in partes:
        if pista and es_pista(t, pista):
            banderas.append("pista")
            continue
        t, bucle = colapsar_bucles(corregir_vocabulario(t))
        if bucle:
            banderas.append("bucle")
        if t:
            limpios.append((a, b, t))
    texto, bucle = colapsar_bucles(" ".join(t for _, _, t in limpios))
    if bucle:
        banderas.append("bucle")
    if pista and texto and es_pista(texto, pista):   # la pista partida en varios segmentos
        texto, limpios = "", []
        banderas.append("pista")
    sin_voz = (tiempo_voz_s or 0) < MIN_VOZ_S or not texto
    if sin_voz:
        banderas.append("sin_voz")
    elif len(_palabras(texto)) < MAX_PALABRAS_CORTA:
        banderas.append("corta")
    return {
        "transcripcion": texto,
        "segmentos": "\n".join(f"[{a:.1f}-{b:.1f}] {t}" for a, b, t in limpios),
        "estado": "SIN_VOZ" if sin_voz else "OK",
        "calidad": "|".join(dict.fromkeys(banderas)) or None,
    }


def leer_segmentos(texto: str) -> list:
    """Inverso de la columna segmentos: "[1.5-3.2] texto" por línea → [(1.5, 3.2, "texto")]."""
    partes = []
    for linea in (texto or "").splitlines():
        m = re.match(r"\[(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)\]\s*(.*)", linea)
        if m:
            partes.append((float(m.group(1)), float(m.group(2)), m.group(3).strip()))
    return partes


# ──────────────────────────────────────────────────────────── subir a BigQuery

def _fila(c: dict, fecha, modelo: str, **extra) -> dict:
    return {
        "uniqueid": c["uniqueid"], "fecha": str(fecha), "fecha_hora": c.get("fecha_hora") or None,
        "skill": c.get("skill"), "campana": c.get("campana"), "contacto": c.get("contacto"),
        "extension_asesor": c.get("extension_asesor"), "duracion_cdr_s": c.get("duracion_cdr_s"),
        "hablado_cdr_s": c.get("hablado_cdr_s"), "duracion_audio_s": None, "tiempo_voz_s": None,
        "transcripcion": None, "segmentos": None, "modelo": modelo, "segundos_proceso": None,
        "estado": "OK", "error": None, "fecha_proceso": _ahora().strftime("%Y-%m-%d %H:%M:%S"),
        "calidad": None, "prioridad": c.get("prioridad"), **extra,
    }


def agregar_para_subir(client, cfg: dict, fila: dict, ruta: str = None) -> int:
    """Deja la fila lista para subir; devuelve cuántas hay esperando."""
    with CANDADO_SUBIR:
        _SUBIR["filas"].append(fila)
        _SUBIR["rutas"].append(ruta)
        _SUBIR["client"], _SUBIR["cfg"] = client, cfg
        return len(_SUBIR["filas"])


def por_subir() -> dict:
    with CANDADO_SUBIR:
        return {"n": len(_SUBIR["filas"]), "ultima": _SUBIR["ultima"], "subidas": _SUBIR["subidas"]}


def subir_ya(log=None) -> int:
    """Sube de una vez (load job) todo lo transcrito que no está en BigQuery y borra sus WAV de la cola.
    Lo puede llamar la corrida, el botón "Subir ya" o el apagado: el candado evita subir dos veces; si
    el load falla las filas quedan esperando."""
    with CANDADO_SUBIR:
        filas, rutas = _SUBIR["filas"], _SUBIR["rutas"]
        if not filas:
            return 0
        guardar(_SUBIR["client"], _SUBIR["cfg"], filas)
        _SUBIR.update(filas=[], rutas=[], ultima=_ahora().strftime("%Y-%m-%d %H:%M:%S"),
                      subidas=_SUBIR["subidas"] + len(filas))
    rutas = [r for r in rutas if r]
    for ruta in rutas:
        try:
            os.remove(ruta)
        except OSError:
            pass
    _limpiar_carpetas(rutas)
    if log:
        log(f"🎙️ Transcripción: {len(filas)} llamadas subidas a BigQuery")
    return len(filas)


def subir_al_salir():
    """atexit de Omnic: lo transcrito que no alcanzó a subir se sube antes de cerrar."""
    try:
        n = subir_ya()
        if n:
            print(f"🎙️ Transcripción: {n} llamadas subidas a BigQuery al cerrar Omnic")
    except Exception as e:
        print(f"❌ Transcripción: no se pudieron subir las llamadas pendientes al cerrar: {e}")


# ──────────────────────────────────────────────────────────── avance y ritmo

def _archivo_ritmo(cfg: dict) -> str:
    return os.path.join(os.path.dirname(carpeta_cola(cfg)), "ritmo.json")


def leer_ritmo(cfg: dict) -> dict:
    try:
        with open(_archivo_ritmo(cfg), encoding="utf-8") as fh:
            return {**RITMO_DEFECTO, **json.load(fh)}
    except (OSError, ValueError):
        return dict(RITMO_DEFECTO)


def _guardar_ritmo(cfg: dict, ritmo: dict):
    try:
        os.makedirs(os.path.dirname(_archivo_ritmo(cfg)), exist_ok=True)
        with open(_archivo_ritmo(cfg), "w", encoding="utf-8") as fh:
            json.dump(ritmo, fh)
    except OSError:
        pass


def _ritmo_corrida(cfg: dict, avance: dict) -> dict:
    """Ritmo de cada modelo en esta corrida (si ya hay 2 min de audio), si no el último conocido."""
    ritmo = leer_ritmo(cfg)
    for modelo, minutos in (avance.get("min_modelo") or {}).items():
        if minutos >= 2:
            ritmo[modelo] = round(avance["seg_modelo"][modelo] / minutos, 1)
    return ritmo


def _grupo(cfg: dict, fecha, skill: str) -> dict:
    """Avance de un día × skill (se llama con CANDADO_AVANCE tomado)."""
    clave = f"{fecha}|{skill}"
    g = AVANCE.setdefault("grupos", {}).get(clave)
    if g is None:
        sk = skill_cfg(cfg, skill)
        g = AVANCE["grupos"][clave] = {"fecha": str(fecha), "skill": str(skill), "nombre": sk["nombre"],
                                       "modelo": sk["modelo"], "cdr": None, "en_tabla": None, "en_cola": 0,
                                       "hechas": 0, "ok": 0, "sin_voz": 0, "error": 0,
                                       "min_total": 0.0, "min_hechos_est": 0.0, "min_audio": 0.0}
    return g


def estado_corrida(cfg: dict) -> dict:
    """Lo que muestra la página: avance por día × skill y total, ritmo, tiempo que falta y si alcanza."""
    with CANDADO_AVANCE:
        a = json.loads(json.dumps(AVANCE, default=str))
    orden = {s["skill"]: i for i, s in enumerate(cfg["skills"])}
    grupos = sorted((a.get("grupos") or {}).values(),
                    key=lambda g: (-int(g["fecha"].replace("-", "")), orden.get(g["skill"], 99)))
    ritmo = _ritmo_corrida(cfg, a)
    falta_s, total, listas = 0.0, 0, 0
    for g in grupos:
        base = g["cdr"] if g["cdr"] is not None else (g["en_cola"] + g["hechas"])
        g["listas"] = (g["en_tabla"] or 0) + g["hechas"]
        g["total"] = max(base, g["listas"])
        g["pct"] = round(100 * g["listas"] / g["total"]) if g["total"] else 100
        g["falta_min"] = round(max(0.0, g["min_total"] - g["min_hechos_est"]))
        falta_s += max(0.0, g["min_total"] - g["min_hechos_est"]) * ritmo.get(g["modelo"], RITMO_DEFECTO["medium"])
        total += g["total"]
        listas += g["listas"]
    fin = _ahora() + timedelta(seconds=falta_s)
    hasta = a.get("hasta")
    return {**{k: v for k, v in a.items() if k != "grupos"}, "grupos": grupos, "ritmo": ritmo,
            "total": total, "listas": listas, "pct": round(100 * listas / total) if total else 0,
            "falta_min": round(falta_s / 60), "fin_estimado": fin.strftime("%Y-%m-%d %H:%M"),
            "alcanza": (fin.strftime("%Y-%m-%d %H:%M") <= hasta) if hasta else True}


# ──────────────────────────────────────────────────────────── corrida

class _Cola:
    """Grabaciones por transcribir, la de más prioridad primero: las de la lista prioritaria, luego skill en
    el orden de la lista, día más reciente, y hora de la llamada. Las agrega el hilo que baja y las saca el
    que transcribe."""

    def __init__(self, orden: dict, prioritarias: dict = None):
        self.orden, self._heap, self._vistas, self._candado = orden, [], set(), threading.Lock()
        self.prioritarias = prioritarias or {}

    def agregar(self, items: list) -> list:
        nuevos = []
        with self._candado:
            for it in items:
                clave = (it["skill"], it["uniqueid"])
                if clave in self._vistas:
                    continue
                self._vistas.add(clave)
                motivo = it["cdr"].get("prioridad") or (self.prioritarias.get(it["uniqueid"]) or {}).get("motivo")
                if motivo:
                    it["cdr"]["prioridad"] = it["prioridad"] = motivo
                prioridad = (0 if motivo else 1, self.orden.get(it["skill"], 99), -int(it["fecha"].replace("-", "")),
                             it["cdr"].get("fecha_hora") or "", it["uniqueid"])
                heapq.heappush(self._heap, (prioridad, it["uniqueid"], it))
                nuevos.append(it)
        return nuevos

    def sacar(self):
        with self._candado:
            return heapq.heappop(self._heap)[2] if self._heap else None


def _encolar_en(cfg: dict, cola: _Cola, items: list):
    nuevos = cola.agregar(items)
    with CANDADO_AVANCE:
        for it in nuevos:
            g = _grupo(cfg, it["fecha"], it["skill"])
            g["en_cola"] += 1
            g["min_total"] += it["min_est"]


def _bajar(client, cfg: dict, skills: list, fechas: list, limite, cola: _Cola, log, parar: threading.Event, hasta):
    """Hilo que baja: primero la lista prioritaria (cola.prioritarias), luego skill por skill (por
    prioridad), día por día (el más reciente primero)."""
    if cola.prioritarias:
        try:
            encolar_prioridad(client, cfg, cola.prioritarias, log=log, parar=parar.is_set,
                              al_bajar=lambda items: _encolar_en(cfg, cola, items))
        except Exception as e:
            log(f"❌ Transcripción · lista prioritaria: no se pudo bajar: {str(e)[:MAX_ERROR]}", "ERROR")
    for sk in skills:
        for fecha in fechas:
            if parar.is_set() or (hasta and _ahora() >= hasta):
                return
            try:
                r = encolar_dia(client, cfg, sk, fecha, limite=limite, log=log, parar=parar.is_set,
                                al_bajar=lambda items: _encolar_en(cfg, cola, items))
                if r["cdr"]:
                    with CANDADO_AVANCE:
                        g = _grupo(cfg, fecha, sk["skill"])
                        g["cdr"], g["en_tabla"] = r["cdr"], r["en_tabla"]
            except Exception as e:
                log(f"❌ Transcripción {sk['skill']} {fecha}: no se pudo bajar: {str(e)[:MAX_ERROR]}", "ERROR")


def _transcribir_cola(client, cfg: dict, cola: _Cola, bajando: threading.Thread, limite, log, hasta) -> bool:
    """Transcribe lo que haya en la cola hasta vaciarla (y que el hilo que baja termine) o hasta la hora
    `hasta`. Devuelve True si paró por la hora."""
    modelos, hechas_por, guardadas, n = {}, Counter(), {}, 0
    while True:
        if hasta and _ahora() >= hasta:
            return True
        it = cola.sacar()
        if it is None:
            if bajando.is_alive():
                time.sleep(3)
                continue
            return False
        clave = (it["fecha"], it["skill"])
        if limite and hechas_por[clave] >= limite:
            continue
        if it["fecha"] not in guardadas:
            guardadas[it["fecha"]] = ya_guardadas(client, cfg, it["fecha"])
        if it["uniqueid"] in guardadas[it["fecha"]]:     # ya estaba en BigQuery: solo se limpia la cola
            try:
                os.remove(it["ruta"])
            except OSError:
                pass
            _limpiar_carpetas([it["ruta"]])
            continue
        # las de la lista prioritaria con su modelo; como van primero, se cambia de modelo pocas veces
        nombre = cfg["prioridad"]["modelo"] if it.get("prioridad") else skill_cfg(cfg, it["skill"])["modelo"]
        if nombre not in modelos:          # un modelo en memoria a la vez (medium ~1,5 GB)
            modelos.clear()
            modelos[nombre] = ModeloPerezoso(cfg, nombre)
        t1 = time.time()
        try:
            res = transcribir(modelos[nombre], decodificar(it["ruta"]), cfg)
            fila = _fila(it["cdr"], it["fecha"], nombre, **res, segundos_proceso=round(time.time() - t1, 1))
        except Exception as e:
            res = None
            fila = _fila(it["cdr"], it["fecha"], nombre, estado="ERROR", error=str(e)[:MAX_ERROR],
                         segundos_proceso=round(time.time() - t1, 1))
        segundos = time.time() - t1
        with CANDADO_AVANCE:
            g = _grupo(cfg, it["fecha"], it["skill"])
            g["hechas"] += 1
            g["en_cola"] = max(0, g["en_cola"] - 1)
            g[{"OK": "ok", "SIN_VOZ": "sin_voz"}.get(fila["estado"], "error")] += 1
            g["min_hechos_est"] += it["min_est"]
            if it.get("prioridad"):
                AVANCE.setdefault("prioridad", {"lista": 0, "hechas": 0})["hechas"] += 1
            if res:
                g["min_audio"] += res["duracion_audio_s"] / 60
                AVANCE.setdefault("seg_modelo", {})[nombre] = AVANCE["seg_modelo"].get(nombre, 0) + segundos
                AVANCE.setdefault("min_modelo", {})[nombre] = AVANCE["min_modelo"].get(nombre, 0) + res["duracion_audio_s"] / 60
        hechas_por[clave] += 1
        n += 1
        if agregar_para_subir(client, cfg, fila, it["ruta"]) >= cfg["lote_bigquery"]:
            subir_ya()
        if n % 25 == 0:
            e = estado_corrida(cfg)
            log(f"🎙️ Transcripción: {n} transcritas en esta corrida · {e['listas']}/{e['total']} listas ({e['pct']} %) · "
                f"faltan ~{e['falta_min'] // 60} h {e['falta_min'] % 60} min")


def _avisar_cola_vieja(cfg: dict, items: list, log):
    if not items:
        return
    vieja = min(it["fecha"] for it in items)
    dias = (_ahora().date() - date.fromisoformat(vieja)).days
    if dias > cfg["max_dias_cola"]:
        log(f"⚠️ Transcripción: la cola local tiene grabaciones del {vieja} ({dias} días) sin transcribir; "
            f"la CPU no da abasto (subir min_hablado_s o usar small en más skills)", "WARNING")


def correr(cfg: dict, client=None, log=print, skills: list = None, fechas: list = None, limite: int = None,
           hasta: datetime = None, espera: float = 0, origen: str = "noche", toda_la_cola: bool = True):
    """
    Una corrida: baja (hilo aparte) y transcribe por prioridad. skills = lista de códigos (None = todas
    las de config), fechas = días a bajar (None = hoy y dias_atras); toda_la_cola = también transcribe lo
    que quedó en la cola local de días anteriores. limite = máximo por día × skill. espera = segundos que
    espera si ya hay otra corriendo (0 = no espera). Devuelve None si no pudo correr.
    """
    if not (CORRIENDO.acquire(timeout=espera) if espera else CORRIENDO.acquire(blocking=False)):
        log(f"🎙️ Transcripción ({origen}): ya hay una corriendo, no se lanza otra")
        return None
    parar = threading.Event()
    try:
        if client is None:
            from conexion_bigquery import get_bigquery_client
            client = get_bigquery_client()
        if por_subir()["n"]:
            subir_ya(log)                    # lo que quedó de antes, para no transcribirlo dos veces
        migrar_tabla(client, cfg, log)
        lista = [s for s in cfg["skills"] if not skills or s["skill"] in {str(x) for x in skills}]
        orden = {s["skill"]: i for i, s in enumerate(lista)}
        fechas = sorted({str(f) for f in (fechas or fechas_noche(cfg))}, reverse=True)
        with CANDADO_AVANCE:
            AVANCE.clear()
            AVANCE.update(origen=origen, inicio=_ahora().strftime("%Y-%m-%d %H:%M:%S"),
                          hasta=hasta.strftime("%Y-%m-%d %H:%M") if hasta else None, hilos=cfg["cpu_threads"],
                          skills=[s["skill"] for s in lista], fechas=fechas, grupos={}, seg_modelo={}, min_modelo={})
        prioritarias = {}
        if cfg["prioridad"]["activo"]:
            try:
                prioritarias = lista_prioridad(client, cfg, fechas)
                if skills:                   # corrida de algunas skills: solo las de esas skills
                    prioritarias = {u: p for u, p in prioritarias.items() if p["skill"] in orden}
            except Exception as e:
                log(f"⚠️ Transcripción: no se pudo leer la lista prioritaria, sigue sin ella: {str(e)[:MAX_ERROR]}",
                    "WARNING")
        with CANDADO_AVANCE:
            AVANCE["prioridad"] = {"lista": len(prioritarias), "hechas": 0, "modelo": cfg["prioridad"]["modelo"]}
        nombres = ", ".join(s["skill"] + " " + s["modelo"] for s in lista)
        log(f"🎙️ Transcripción ({origen}): empieza · skills {nombres} · días {fechas[-1]} a {fechas[0]} · "
            f"hasta {hasta.strftime('%d/%m %H:%M') if hasta else 'terminar'}"
            + (f" · lista prioritaria: {len(prioritarias)} llamadas, primero y con {cfg['prioridad']['modelo']}"
               if prioritarias else ""))
        cola = _Cola(orden, prioritarias)
        # de la cola local, las de estas skills y las de la lista prioritaria (de cualquier skill)
        previos = [it for it in leer_cola(cfg, fechas=None if toda_la_cola else fechas)
                   if it["skill"] in orden or it["uniqueid"] in prioritarias or it["cdr"].get("prioridad")]
        _encolar_en(cfg, cola, previos)
        _avisar_cola_vieja(cfg, previos, log)
        bajando = threading.Thread(target=_bajar, args=(client, cfg, lista, fechas, limite, cola, log, parar, hasta),
                                   name="transcripcion-bajar", daemon=True)
        bajando.start()
        detenido = _transcribir_cola(client, cfg, cola, bajando, limite, log, hasta)
        parar.set()
        bajando.join(timeout=300)
        e = estado_corrida(cfg)
        _guardar_ritmo(cfg, e["ritmo"])
        ULTIMA.clear()
        ULTIMA.update(origen=origen, inicio=e.get("inicio"), fin=_ahora().strftime("%Y-%m-%d %H:%M:%S"),
                      grupos=e["grupos"], detenido=detenido, listas=e["listas"], total=e["total"])
        pri = e.get("prioridad") or {}
        log(f"🎙️ Transcripción ({origen}): fin · " + " · ".join(
            f"{g['fecha']} {g['skill']}: OK {g['ok']}, sin voz {g['sin_voz']}, error {g['error']}"
            for g in e["grupos"] if g["hechas"])
            + (f" · lista prioritaria: {pri.get('hechas', 0)} de {pri['lista']} transcritas en esta corrida" if pri.get("lista") else "")
            + (" · paró por la hora, sigue en la próxima corrida" if detenido else ""))
        return e
    except Exception as e:
        ULTIMA.clear()
        ULTIMA.update(origen=origen, fin=_ahora().strftime("%Y-%m-%d %H:%M:%S"), error=str(e)[:MAX_ERROR])
        raise
    finally:
        parar.set()
        try:
            subir_ya(log)
        except Exception as e:
            log(f"❌ Transcripción: no se pudo subir lo pendiente ({por_subir()['n']} llamadas; se reintenta "
                f"con el botón o al cerrar): {str(e)[:MAX_ERROR]}", "ERROR")
        with CANDADO_AVANCE:
            AVANCE.clear()
        CORRIENDO.release()


def corregir_guardadas(client, cfg: dict, fecha, aplicar: bool = False, log=print) -> list:
    """Pasa la limpieza (pista, bucles, SIN_VOZ, calidad) a las filas OK ya guardadas de un día, desde
    su columna segmentos (el audio ya no está). Con aplicar=True hace un solo UPDATE; si no, solo
    muestra lo que cambiaría."""
    from google.cloud import bigquery
    if aplicar:
        asegurar_tabla(client, cfg)          # agrega la columna calidad si falta
    tiene_calidad = "calidad" in {c.name for c in client.get_table(tabla(cfg)).schema}
    parametro = [bigquery.ScalarQueryParameter("fecha", "DATE", str(fecha))]
    filas = list(client.query(
        f"SELECT uniqueid, tiempo_voz_s, transcripcion, segmentos, estado, "
        f"{'calidad' if tiene_calidad else 'CAST(NULL AS STRING) AS calidad'} FROM `{tabla(cfg)}` "
        f"WHERE fecha = @fecha AND estado != 'ERROR'", job_config=bigquery.QueryJobConfig(query_parameters=parametro)).result())
    cambios = []
    for f in filas:
        nuevo = limpiar(leer_segmentos(f.segmentos), f.tiempo_voz_s, cfg["pista_vocabulario"] or PISTA_VOCABULARIO)
        # Un texto ya limpio no muestra el bucle o la pista que se quitaron: se conservan sus banderas.
        banderas = [b for b in (f.calidad or "").split("|") + (nuevo["calidad"] or "").split("|") if b]
        nuevo["calidad"] = "|".join(dict.fromkeys(banderas)) or None
        if (nuevo["transcripcion"] or "") != (f.transcripcion or "") or nuevo["estado"] != f.estado \
                or nuevo["calidad"] != f.calidad or nuevo["segmentos"] != (f.segmentos or ""):
            cambios.append({"uniqueid": f.uniqueid, **nuevo, "antes": f.estado,
                            "car_antes": len(f.transcripcion or ""), "car_despues": len(nuevo["transcripcion"])})
    log(f"🎙️ Corrección {fecha}: {len(filas)} filas, {len(cambios)} cambian")
    if aplicar and cambios:
        estructura = [bigquery.StructQueryParameter(None, *(bigquery.ScalarQueryParameter(k, "STRING", c[k])
                      for k in ("uniqueid", "transcripcion", "segmentos", "estado", "calidad"))) for c in cambios]
        client.query(
            f"""UPDATE `{tabla(cfg)}` t SET transcripcion = c.transcripcion, segmentos = c.segmentos,
                    estado = c.estado, calidad = c.calidad
                FROM UNNEST(@cambios) c WHERE t.fecha = @fecha AND t.uniqueid = c.uniqueid""",
            job_config=bigquery.QueryJobConfig(query_parameters=parametro + [
                bigquery.ArrayQueryParameter("cambios", "STRUCT", estructura)])).result()
        log(f"🎙️ Corrección {fecha}: {len(cambios)} filas actualizadas")
    return cambios


# ──────────────────────────────────────────────────────────── línea de comandos

def main(argv=None):
    p = argparse.ArgumentParser(description="Transcribe llamadas del marcador (prueba a mano, con Omnic apagado).")
    p.add_argument("--fecha", help="un día AAAA-MM-DD (igual a --desde y --hasta)")
    p.add_argument("--desde", help="AAAA-MM-DD")
    p.add_argument("--hasta", help="AAAA-MM-DD (por defecto = desde)")
    p.add_argument("--skill", action="append", help="skill (se puede repetir); por defecto las de config.json")
    p.add_argument("--limite", type=int, default=None, help="máximo de llamadas por día × skill")
    p.add_argument("--corregir", action="store_true", help="no transcribe: limpia las filas ya guardadas de --fecha")
    p.add_argument("--aplicar", action="store_true", help="con --corregir, hace el UPDATE (si no, solo muestra)")
    p.add_argument("--migrar", action="store_true", help="solo copia a la tabla nueva lo de la anterior")
    p.add_argument("--prioridad", action="store_true", help="no transcribe: muestra la lista prioritaria de esas fechas")
    a = p.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    cfg = leer_config(_config_json())
    from conexion_bigquery import get_bigquery_client
    if a.migrar:
        print("filas copiadas:", migrar_tabla(get_bigquery_client(), cfg))
        return
    desde = a.desde or a.fecha
    if not desde:
        p.error("falta --fecha o --desde")
    if a.corregir:
        for c in corregir_guardadas(get_bigquery_client(), cfg, date.fromisoformat(desde), aplicar=a.aplicar):
            print(f"  …{c['uniqueid'][-6:]}: {c['antes']} → {c['estado']} · calidad {c['calidad']} · "
                  f"{c['car_antes']} → {c['car_despues']} caracteres")
        return
    d0, d1 = date.fromisoformat(desde), date.fromisoformat(a.hasta or desde)
    fechas = [d1 - timedelta(days=i) for i in range((d1 - d0).days + 1)]
    if a.prioridad:
        lista = lista_prioridad(get_bigquery_client(), cfg, fechas)
        for (f, sk, mot), n in sorted(Counter((x["fecha"], x["skill"], x["motivo"]) for x in lista.values()).items()):
            print(f"  {f} {sk} {mot}: {n}")
        print(f"lista prioritaria: {len(lista)} llamadas (modelo {cfg['prioridad']['modelo']}, "
              f"> {cfg['prioridad']['min_hablado_s']} s de hablado)")
        return
    t0 = time.time()
    e = correr(cfg, log=print, skills=a.skill, fechas=fechas, limite=a.limite, origen="línea de comandos",
               toda_la_cola=False)
    if e:
        print(f"\nListo en {(time.time() - t0) / 60:.1f} min · {e['listas']}/{e['total']} listas · ritmo {e['ritmo']} · "
              f"tabla {tabla(cfg)}")


if __name__ == "__main__":
    main()
