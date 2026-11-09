"""
Transcripción de las llamadas del 9028 (Mantenimiento) con Whisper local → BigQuery (bcrodriguez 09/11/2026).

Cada noche (job transcripcion_9028 de app.py, apagado por defecto: config.json transcripcion.activo):
  1. Campañas del skill del día en SalesForce.Campanas_Marcador (Skill o "-9028-" en el audio).
  2. CDR del día en EstaQ (Extensiones › Informe Todas las Llamadas › Ver CDR): contestadas, con
     grabación y HABLADO ≥ min_hablado_s, de esas campañas. EstaQ trae ~17 % más grabaciones que
     BigQuery. Una llamada puede salir dos veces (un asesor no contestó y otro sí, misma grabación):
     se deja una fila por ID LLAMADA.
  3. Las que no están en la tabla se bajan en ZIP (botón "Grabaciones": WAV GSM 6.10 mono 8 kHz,
     lotes de 50), se transcriben con faster-whisper en CPU y se guardan con load jobs; cada WAV se
     borra apenas se transcribe.
EstaQ deja una sola sesión por usuario: SESION_UNICA se toma solo para entrar y bajar cada lote; la
transcripción va sin candado. No usa "Análisis de Sentimientos" de EstaQ (cobra por minuto).

Tabla: Temporal.transcripciones_9028 (config transcripcion.tabla; _Prueba en la copia de prueba),
particionada por fecha y agrupada por campaña. Sin teléfonos ni nombres: del CDR solo se guardan
el Contacto__c (USERFIELD) y la extensión del asesor.

Prueba a mano (con Omnic apagado o sin cargas en curso: la sesión de EstaQ es única):
  python -m services.transcripcion_llamadas --fecha 2026-11-05 --limite 20 [--modelo medium]
"""
import argparse
import html
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import zipfile
from datetime import date, datetime, timedelta

PROYECTO = "capable-arbor-209819"
CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.json")
LOTE_ZIP = 50          # el botón "Grabaciones" de EstaQ baja de a 50
MAX_ERROR = 300

PISTA_VOCABULARIO = ("Llamada de cobranza en Colombia. Mora, saldo, cuota, acuerdo de pago, descuento, "
                     "fecha de pago, centrales de riesgo, paz y salvo.")

CONFIG_DEFECTO = {
    "activo": False, "skill": "9028", "min_hablado_s": 20, "modelo": "medium", "beam_size": 5,
    "cpu_threads": 0, "hora_inicio": "19:30", "hora_fin": "06:30", "dias_atras": 7,
    "lote_bigquery": 25, "tabla": "Temporal.transcripciones_9028", "pista_vocabulario": PISTA_VOCABULARIO,
    # Empieza en 0; si el texto sale repetitivo (compresión > 2,4) reintenta con más temperatura. Con 0
    # solo, 2 de las 20 llamadas de la prueba del 09/11/2026 quedaron en bucle (una palabra 208 veces).
    "temperaturas": [0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
}

# (nombre, tipo, descripción) de Temporal.transcripciones_9028.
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
    ("estado", "STRING", "OK o ERROR"),
    ("error", "STRING", "Mensaje de error (máx. 300 caracteres)"),
    ("fecha_proceso", "DATETIME", "Cuándo se transcribió (hora Colombia)"),
]


def leer_config(config: dict) -> dict:
    """Sección "transcripcion" de config.json con sus valores por defecto (activo=False)."""
    t = {**CONFIG_DEFECTO, **((config or {}).get("transcripcion") or {})}
    t["activo"] = bool(t.get("activo"))
    t["skill"] = str(t["skill"]).strip()
    for clave in ("min_hablado_s", "beam_size", "cpu_threads", "dias_atras", "lote_bigquery"):
        t[clave] = int(t[clave])
    temperaturas = t["temperaturas"] if isinstance(t["temperaturas"], (list, tuple)) else [t["temperaturas"]]
    t["temperaturas"] = [float(x) for x in temperaturas] or [0.0]
    return t


def _config_json() -> dict:
    try:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def tabla(cfg: dict) -> str:
    """Nombre completo de la tabla; en la copia de prueba lleva _Prueba."""
    try:
        from modo_prueba import es_copia_prueba
        sufijo = "_Prueba" if es_copia_prueba() else ""
    except ImportError:
        sufijo = ""
    nombre = cfg["tabla"] if cfg["tabla"].count(".") == 2 else f"{PROYECTO}.{cfg['tabla']}"
    return nombre + sufijo


def _ahora() -> datetime:
    """Hora de Colombia sin zona (como guarda el resto de Omnic)."""
    import pytz
    return datetime.now(pytz.timezone("America/Bogota")).replace(tzinfo=None)


def _hora(texto: str):
    h, m = (int(x) for x in str(texto).split(":")[:2])
    return h, m


def hasta_hora_fin(cfg: dict, desde: datetime = None) -> datetime:
    """Próxima hora_fin después de `desde` (la noche que empieza a las 19:30 termina mañana a las 06:30)."""
    desde = desde or _ahora()
    h, m = _hora(cfg["hora_fin"])
    fin = desde.replace(hour=h, minute=m, second=0, microsecond=0)
    return fin if fin > desde else fin + timedelta(days=1)


def en_ventana(cfg: dict, ahora: datetime = None) -> bool:
    """¿Estamos entre hora_inicio y hora_fin? (sirve para retomar si Omnic se reinicia de noche)."""
    ahora = ahora or _ahora()
    ini, fin = _hora(cfg["hora_inicio"]), _hora(cfg["hora_fin"])
    actual = (ahora.hour, ahora.minute)
    return (ini <= actual < fin) if ini < fin else (actual >= ini or actual < fin)


# ──────────────────────────────────────────────────────────── BigQuery

def campanas_9028(client, fecha, skill: str = "9028") -> list:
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


def asegurar_tabla(client, cfg: dict):
    """Crea la tabla si no existe (particionada por fecha, agrupada por campaña). Nunca la borra."""
    from google.cloud import bigquery
    from google.api_core.exceptions import NotFound
    nombre = tabla(cfg)
    try:
        return client.get_table(nombre)
    except NotFound:
        t = bigquery.Table(nombre, schema=[bigquery.SchemaField(n, ti, description=d) for n, ti, d in COLUMNAS])
        t.time_partitioning = bigquery.TimePartitioning(field="fecha")
        t.clustering_fields = ["campana"]
        t.description = ("Transcripciones de las llamadas del skill 9028 con faster-whisper local "
                         "(services/transcripcion_llamadas.py). Una fila por llamada; sin teléfonos ni nombres.")
        return client.create_table(t)


def ya_guardadas(client, cfg: dict, fecha) -> set:
    """uniqueids del día que ya están en la tabla (OK o ERROR)."""
    from google.cloud import bigquery
    from google.api_core.exceptions import NotFound
    try:
        filas = client.query(f"SELECT DISTINCT uniqueid FROM `{tabla(cfg)}` WHERE fecha = @fecha",
                             job_config=bigquery.QueryJobConfig(query_parameters=[
                                 bigquery.ScalarQueryParameter("fecha", "DATE", str(fecha))])).result()
        return {r.uniqueid for r in filas}
    except NotFound:
        return set()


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


def cdr_estaq(cliente, fecha, campanas: list, min_hablado: int, skill: str = None) -> list:
    """CDR del día de esas campañas: contestadas, con grabación y HABLADO > min_hablado (filtro de EstaQ)."""
    datos = {"FechaInicial": str(fecha), "FechaFinal": str(fecha), "HoraInicial": "00:00", "HoraFinal": "23:59",
             "tiempofecha": "Diario", "llamadas": "0", "extension": "", "tipollamadas": "TODAS",
             "TiempoMinimo": str(min_hablado), "DuracionMinima": "", "DuracionMaxima": "", "uniqueid": "",
             "userfield": "", "Campanna": ",".join(campanas), "direccion": "TODAS", "Medio": "",
             "Estado": "ANSWERED", "ConGrabacion": "SI", "VerCodigoGestion": "NO", "CDR": "CDR"}
    from services.estaq_service import decodificar_pagina
    r = cliente.session.post(cliente._url("estadisticasEntrada.php"), data=datos, timeout=300,
                             headers={"Referer": cliente._url("informeentradasalida.php")})
    if r.status_code != 200:
        raise RuntimeError(f"EstaQ respondió {r.status_code} al pedir el CDR del {fecha}")
    filas = parsear_cdr(decodificar_pagina(r.content), skill)
    return [f for f in filas if (f["hablado_cdr_s"] or 0) >= min_hablado and f["estado_cdr"] == "ANSWERED"]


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
    """Carga el modelo en la primera llamada que haya que transcribir (y una sola vez por noche)."""

    def __init__(self, cfg: dict, nombre: str = None):
        self.cfg, self.nombre, self._modelo = cfg, nombre or cfg["modelo"], None

    def transcribe(self, *args, **kwargs):
        if self._modelo is None:
            self._modelo = cargar_modelo(self.cfg, self.nombre)
        return self._modelo.transcribe(*args, **kwargs)


def transcribir(modelo, audio, cfg: dict) -> dict:
    """Transcribe el numpy de decodificar(). Devuelve transcripcion, segmentos, duracion_audio_s, tiempo_voz_s."""
    segmentos, info = modelo.transcribe(
        audio, language="es", beam_size=cfg["beam_size"], temperature=cfg["temperaturas"], vad_filter=True,
        condition_on_previous_text=False, initial_prompt=cfg["pista_vocabulario"] or None)
    partes = [(s.start, s.end, s.text.strip()) for s in segmentos]
    return {
        "transcripcion": " ".join(t for _, _, t in partes if t),
        "segmentos": "\n".join(f"[{a:.1f}-{b:.1f}] {t}" for a, b, t in partes if t),
        "duracion_audio_s": round(len(audio) / 16000, 1),
        "tiempo_voz_s": round(getattr(info, "duration_after_vad", None) or sum(b - a for a, b, _ in partes), 1),
    }


# ──────────────────────────────────────────────────────────── proceso

def _fila(c: dict, fecha, modelo: str, **extra) -> dict:
    return {
        "uniqueid": c["uniqueid"], "fecha": str(fecha), "fecha_hora": c["fecha_hora"] or None,
        "skill": c["skill"], "campana": c["campana"], "contacto": c["contacto"],
        "extension_asesor": c["extension_asesor"], "duracion_cdr_s": c["duracion_cdr_s"],
        "hablado_cdr_s": c["hablado_cdr_s"], "duracion_audio_s": None, "tiempo_voz_s": None,
        "transcripcion": None, "segmentos": None, "modelo": modelo, "segundos_proceso": None,
        "estado": "OK", "error": None, "fecha_proceso": _ahora().strftime("%Y-%m-%d %H:%M:%S"), **extra,
    }


def pendientes(client, cfg: dict, fecha, cliente=None, log=print) -> list:
    """Filas del CDR del día que todavía no están en la tabla (para cortar y retomar sin duplicar).
    Entra a EstaQ con SESION_UNICA tomada."""
    campanas = campanas_9028(client, fecha, cfg["skill"])
    if not campanas:
        return []
    from services.estaq_service import EstaqClient, SESION_UNICA
    with SESION_UNICA:
        cliente = cliente or EstaqClient()
        cliente.login()
        cdr = cdr_estaq(cliente, fecha, campanas, cfg["min_hablado_s"], cfg["skill"])
    hechas = ya_guardadas(client, cfg, fecha)
    faltan = [c for c in cdr if c["uniqueid"] not in hechas]
    log(f"🎙️ Transcripción {cfg['skill']} {fecha}: {len(campanas)} campañas, {len(cdr)} llamadas en el CDR "
        f"(≥ {cfg['min_hablado_s']} s), {len(hechas)} ya en la tabla, {len(faltan)} pendientes")
    return faltan


def procesar_dia(fecha, limite: int = None, cfg: dict = None, client=None, modelo=None,
                 log=print, hasta: datetime = None, nombre_modelo: str = None) -> dict:
    """
    Transcribe las llamadas pendientes de un día. Baja de a 50 con SESION_UNICA (login nuevo por
    lote: los otros jobs de Omnic entran a EstaQ entre lotes) y transcribe sin candado. Para a la
    hora `hasta` aunque queden pendientes. Las que no vinieron en el ZIP no se guardan (se reintentan
    la próxima vez); si falla la transcripción queda estado='ERROR' y no se repite.
    """
    cfg = cfg or leer_config(_config_json())
    if client is None:
        from conexion_bigquery import get_bigquery_client
        client = get_bigquery_client()
    faltan = pendientes(client, cfg, fecha, log=log)
    if limite:
        faltan = faltan[:limite]
    r = {"fecha": str(fecha), "pendientes": len(faltan), "ok": 0, "error": 0, "sin_audio": 0,
         "minutos_audio": 0.0, "segundos_proceso": 0.0, "segundos_descarga": 0.0, "detenido": False}
    if not faltan:
        return r
    nombre_modelo = nombre_modelo or cfg["modelo"]
    modelo = modelo or ModeloPerezoso(cfg, nombre_modelo)
    from services.estaq_service import EstaqClient, SESION_UNICA
    carpeta = tempfile.mkdtemp(prefix=f"transcripcion_{cfg['skill']}_")
    por_guardar, hechas = [], 0
    try:
        for i in range(0, len(faltan), LOTE_ZIP):
            if hasta and _ahora() >= hasta:
                r["detenido"] = True
                break
            lote = faltan[i:i + LOTE_ZIP]
            t0 = time.time()
            with SESION_UNICA:
                cliente = EstaqClient()
                cliente.login()
                rutas, no_vinieron = descargar_zip(cliente, [c["uniqueid"] for c in lote], carpeta)
            r["segundos_descarga"] += time.time() - t0
            r["sin_audio"] += len(no_vinieron)
            log(f"🎙️ Transcripción {cfg['skill']} {fecha}: lote {i // LOTE_ZIP + 1} bajado de EstaQ en "
                f"{time.time() - t0:.0f} s ({len(rutas)} audios" + (f", {len(no_vinieron)} no vinieron)" if no_vinieron else ")"))
            for c in lote:
                if c["uniqueid"] not in rutas:
                    continue
                if hasta and _ahora() >= hasta:
                    r["detenido"] = True
                    break
                t1 = time.time()
                try:
                    audio = decodificar(rutas[c["uniqueid"]])
                    res = transcribir(modelo, audio, cfg)
                    fila = _fila(c, fecha, nombre_modelo, **res, segundos_proceso=round(time.time() - t1, 1))
                    r["ok"] += 1
                    r["minutos_audio"] += res["duracion_audio_s"] / 60
                except Exception as e:
                    fila = _fila(c, fecha, nombre_modelo, estado="ERROR", error=str(e)[:MAX_ERROR],
                                 segundos_proceso=round(time.time() - t1, 1))
                    r["error"] += 1
                finally:
                    try:
                        os.remove(rutas[c["uniqueid"]])
                    except OSError:
                        pass
                r["segundos_proceso"] += time.time() - t1
                por_guardar.append(fila)
                hechas += 1
                if len(por_guardar) >= cfg["lote_bigquery"]:
                    guardar(client, cfg, por_guardar)
                    por_guardar = []
                if hechas % 25 == 0:
                    log(f"🎙️ Transcripción {cfg['skill']} {fecha}: {hechas}/{len(faltan)} (OK {r['ok']}, "
                        f"ERROR {r['error']}) · {r['minutos_audio']:.0f} min de audio · "
                        f"{r['segundos_proceso'] / 3600:.1f} h de proceso")
            if r["detenido"]:
                break
    finally:
        guardar(client, cfg, por_guardar)
        shutil.rmtree(carpeta, ignore_errors=True)
    return r


def procesar_pendientes(cfg: dict = None, client=None, log=print, hasta: datetime = None) -> list:
    """Ayer y los días anteriores (hasta dias_atras) con pendientes, del más reciente al más viejo."""
    cfg = cfg or leer_config(_config_json())
    if client is None:
        from conexion_bigquery import get_bigquery_client
        client = get_bigquery_client()
    hoy = _ahora().date()
    resultados, modelo = [], ModeloPerezoso(cfg)
    log(f"🎙️ Transcripción {cfg['skill']}: empieza ({cfg['modelo']}, hasta "
        f"{hasta.strftime('%d/%m %H:%M') if hasta else 'terminar'})")
    for atras in range(1, cfg["dias_atras"] + 1):
        if hasta and _ahora() >= hasta:
            break
        fecha = hoy - timedelta(days=atras)
        try:
            r = procesar_dia(fecha, cfg=cfg, client=client, modelo=modelo, log=log, hasta=hasta)
        except Exception as e:
            log(f"❌ Transcripción {cfg['skill']} {fecha}: {str(e)[:MAX_ERROR]}", "ERROR")
            continue
        resultados.append(r)
        if r["detenido"]:
            break
    ok = sum(r["ok"] for r in resultados)
    err = sum(r["error"] for r in resultados)
    minutos = sum(r["minutos_audio"] for r in resultados)
    horas = sum(r["segundos_proceso"] for r in resultados) / 3600
    detenido = any(r["detenido"] for r in resultados)
    log(f"🎙️ Transcripción {cfg['skill']}: fin · OK {ok}, ERROR {err}, sin audio "
        f"{sum(r['sin_audio'] for r in resultados)} · {minutos:.0f} min de audio · {horas:.1f} h de proceso"
        + (" · se detuvo por la hora de fin, sigue mañana" if detenido else ""))
    return resultados


# ──────────────────────────────────────────────────────────── línea de comandos

def main(argv=None):
    p = argparse.ArgumentParser(description="Transcribe las llamadas del 9028 de un día (prueba a mano).")
    p.add_argument("--fecha", required=True, help="AAAA-MM-DD")
    p.add_argument("--limite", type=int, default=None, help="máximo de llamadas")
    p.add_argument("--modelo", default=None, help="small, medium… (por defecto el de config.json)")
    a = p.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    cfg = leer_config(_config_json())
    if a.modelo:
        cfg["modelo"] = a.modelo
    t0 = time.time()
    r = procesar_dia(date.fromisoformat(a.fecha), limite=a.limite, cfg=cfg, log=print)
    s_min = r["segundos_proceso"] / r["minutos_audio"] if r["minutos_audio"] else 0
    print(f"\nListo en {(time.time() - t0) / 60:.1f} min · {r['pendientes']} pendientes · OK {r['ok']} · "
          f"ERROR {r['error']} · sin audio {r['sin_audio']} · descarga {r['segundos_descarga']:.1f} s · "
          f"{r['minutos_audio']:.1f} min de audio · {s_min:.0f} s de proceso por minuto de audio · tabla {tabla(cfg)}")


if __name__ == "__main__":
    main()
