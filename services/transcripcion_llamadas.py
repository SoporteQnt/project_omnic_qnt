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
La noche empieza por HOY (incluir_hoy; las campañas paran a las 19:00) y sigue con ayer y hacia atrás.
De día se puede lanzar desde Omnic (Marcador › /transcripcion, solo Admin) con menos hilos de CPU
(cpu_threads_manual); para sola a la hora_inicio para que la noche siga. Nunca corren dos a la vez.

Calidad (vista en la prueba del 05/11/2026): la pista de vocabulario va en hotwords y, si igual se
cuela en el texto, se quita; las repeticiones en bucle se colapsan a 3; sin voz (< 2 s o texto vacío)
queda estado SIN_VOZ. La columna calidad lleva las banderas: sin_voz, pista, bucle, corta.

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
import threading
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
    "incluir_hoy": True,         # la noche empieza por las llamadas de hoy
    "cpu_threads_manual": 4,     # hilos de la corrida lanzada a mano de día (compite con el PC)
}

MIN_VOZ_S = 2          # menos voz que esto (VAD) = SIN_VOZ
MAX_PALABRAS_CORTA = 10
UMBRAL_PISTA = 0.6     # ≥ 60 % de las palabras de la pista, en el mismo orden = la pista se coló

# Una sola transcripción a la vez (la de la noche y la lanzada a mano); AVANCE la muestra en la página.
CORRIENDO = threading.Lock()
AVANCE = {}
ULTIMA = {}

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
    ("estado", "STRING", "OK, SIN_VOZ (menos de 2 s de voz o texto vacío) o ERROR"),
    ("error", "STRING", "Mensaje de error (máx. 300 caracteres)"),
    ("fecha_proceso", "DATETIME", "Cuándo se transcribió (hora Colombia)"),
    ("calidad", "STRING", "Banderas separadas por |: sin_voz, pista (se quitó la pista de vocabulario que "
                          "Whisper repitió), bucle (repeticiones colapsadas a 3), corta (menos de 10 palabras)"),
]


def leer_config(config: dict) -> dict:
    """Sección "transcripcion" de config.json con sus valores por defecto (activo=False)."""
    t = {**CONFIG_DEFECTO, **((config or {}).get("transcripcion") or {})}
    t["activo"] = bool(t.get("activo"))
    t["incluir_hoy"] = bool(t.get("incluir_hoy"))
    t["skill"] = str(t["skill"]).strip()
    for clave in ("min_hablado_s", "beam_size", "cpu_threads", "cpu_threads_manual", "dias_atras", "lote_bigquery"):
        t[clave] = int(t[clave])
    temperaturas = t["temperaturas"] if isinstance(t["temperaturas"], (list, tuple)) else [t["temperaturas"]]
    t["temperaturas"] = [float(x) for x in temperaturas] or [0.0]
    return t


def _config_json() -> dict:
    try:
        with open(CONFIG_PATH, encoding="utf-8-sig") as fh:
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


def hasta_manual(cfg: dict, desde: datetime = None) -> datetime:
    """Hasta cuándo corre una transcripción lanzada a mano: de día, hasta la hora_inicio (para que la de
    la noche siga con todo); si ya es de noche, hasta la hora_fin."""
    desde = desde or _ahora()
    if en_ventana(cfg, desde):
        return hasta_hora_fin(cfg, desde)
    h, m = _hora(cfg["hora_inicio"])
    return desde.replace(hour=h, minute=m, second=0, microsecond=0)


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
    """Crea la tabla si no existe (particionada por fecha, agrupada por campaña) y le agrega las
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
    """Transcribe el numpy de decodificar() y limpia el texto (ver limpiar). Devuelve transcripcion,
    segmentos, duracion_audio_s, tiempo_voz_s, estado (OK / SIN_VOZ) y calidad."""
    opciones = dict(language="es", beam_size=cfg["beam_size"], temperature=cfg["temperaturas"], vad_filter=True,
                    condition_on_previous_text=False)
    pista = cfg["pista_vocabulario"] or None
    try:   # hotwords (faster-whisper ≥ 1.0) no arrastra la pista como texto previo
        segmentos, info = modelo.transcribe(audio, hotwords=pista, **opciones)
    except TypeError:
        segmentos, info = modelo.transcribe(audio, initial_prompt=pista, **opciones)
    partes = [(s.start, s.end, s.text.strip()) for s in segmentos]
    voz = round(getattr(info, "duration_after_vad", None) or sum(b - a for a, b, _ in partes), 1)
    return {"duracion_audio_s": round(len(audio) / 16000, 1), "tiempo_voz_s": voz,
            **limpiar(partes, voz, cfg["pista_vocabulario"])}


# ──────────────────────────────────────────────────────────── limpieza del texto

def _palabras(texto: str) -> list:
    return re.findall(r"[a-záéíóúüñ0-9]+", (texto or "").lower())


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
        t, bucle = colapsar_bucles(t)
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


# ──────────────────────────────────────────────────────────── proceso

def _fila(c: dict, fecha, modelo: str, **extra) -> dict:
    return {
        "uniqueid": c["uniqueid"], "fecha": str(fecha), "fecha_hora": c["fecha_hora"] or None,
        "skill": c["skill"], "campana": c["campana"], "contacto": c["contacto"],
        "extension_asesor": c["extension_asesor"], "duracion_cdr_s": c["duracion_cdr_s"],
        "hablado_cdr_s": c["hablado_cdr_s"], "duracion_audio_s": None, "tiempo_voz_s": None,
        "transcripcion": None, "segmentos": None, "modelo": modelo, "segundos_proceso": None,
        "estado": "OK", "error": None, "fecha_proceso": _ahora().strftime("%Y-%m-%d %H:%M:%S"),
        "calidad": None, **extra,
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
    AVANCE.update(fecha=str(fecha), cdr=len(cdr), en_tabla=len(hechas), pendientes=len(faltan))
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
    r = {"fecha": str(fecha), "pendientes": len(faltan), "ok": 0, "sin_voz": 0, "error": 0, "sin_audio": 0,
         "minutos_audio": 0.0, "segundos_proceso": 0.0, "segundos_descarga": 0.0, "detenido": False}
    AVANCE.update(a_procesar=len(faltan), hechas=0, ok=0, sin_voz=0, error=0, minutos_audio=0.0)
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
                    r["sin_voz" if res["estado"] == "SIN_VOZ" else "ok"] += 1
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
                AVANCE.update(hechas=hechas, ok=r["ok"], sin_voz=r["sin_voz"], error=r["error"],
                              minutos_audio=round(r["minutos_audio"], 1), segundos_proceso=round(r["segundos_proceso"]))
                if len(por_guardar) >= cfg["lote_bigquery"]:
                    guardar(client, cfg, por_guardar)
                    por_guardar = []
                if hechas % 25 == 0:
                    log(f"🎙️ Transcripción {cfg['skill']} {fecha}: {hechas}/{len(faltan)} (OK {r['ok']}, "
                        f"SIN_VOZ {r['sin_voz']}, ERROR {r['error']}) · {r['minutos_audio']:.0f} min de audio · "
                        f"{r['segundos_proceso'] / 3600:.1f} h de proceso")
            if r["detenido"]:
                break
    finally:
        guardar(client, cfg, por_guardar)
        shutil.rmtree(carpeta, ignore_errors=True)
    return r


def procesar_pendientes(cfg: dict = None, client=None, log=print, hasta: datetime = None) -> list:
    """Hoy (si incluir_hoy), ayer y los días anteriores hasta dias_atras, del más reciente al más viejo."""
    cfg = cfg or leer_config(_config_json())
    if client is None:
        from conexion_bigquery import get_bigquery_client
        client = get_bigquery_client()
    hoy = _ahora().date()
    resultados, modelo = [], ModeloPerezoso(cfg)
    log(f"🎙️ Transcripción {cfg['skill']}: empieza ({cfg['modelo']}, hasta "
        f"{hasta.strftime('%d/%m %H:%M') if hasta else 'terminar'})")
    for atras in range(0 if cfg["incluir_hoy"] else 1, cfg["dias_atras"] + 1):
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
    _log_fin(cfg, resultados, log)
    return resultados


def _log_fin(cfg: dict, resultados: list, log):
    suma = lambda k: sum(r[k] for r in resultados)
    detenido = any(r["detenido"] for r in resultados)
    log(f"🎙️ Transcripción {cfg['skill']}: fin · OK {suma('ok')}, SIN_VOZ {suma('sin_voz')}, ERROR {suma('error')}, "
        f"sin audio {suma('sin_audio')} · {suma('minutos_audio'):.0f} min de audio · "
        f"{suma('segundos_proceso') / 3600:.1f} h de proceso"
        + (" · se detuvo por la hora de corte, sigue en la próxima corrida" if detenido else ""))


def correr(cfg: dict, client=None, log=print, fecha=None, limite: int = None, hasta: datetime = None,
           espera: float = 0, origen: str = "noche"):
    """
    Corrida con el candado CORRIENDO: con `fecha` solo ese día (hasta `limite` llamadas); sin ella,
    procesar_pendientes. espera = segundos que espera si ya hay una corriendo (la de la noche espera a
    que termine la llamada en curso de la de día); 0 = no espera. Devuelve None si no pudo correr.
    """
    if not (CORRIENDO.acquire(timeout=espera) if espera else CORRIENDO.acquire(blocking=False)):
        log(f"🎙️ Transcripción {cfg['skill']} ({origen}): ya hay una corriendo, no se lanza otra")
        return None
    try:
        AVANCE.clear()
        AVANCE.update(origen=origen, inicio=_ahora().strftime("%Y-%m-%d %H:%M:%S"),
                      hasta=hasta.strftime("%Y-%m-%d %H:%M") if hasta else None, hilos=cfg["cpu_threads"])
        if fecha:
            resultados = [procesar_dia(fecha, limite=limite, cfg=cfg, client=client, log=log, hasta=hasta)]
            _log_fin(cfg, resultados, log)
        else:
            resultados = procesar_pendientes(cfg, client=client, log=log, hasta=hasta)
        ULTIMA.clear()
        ULTIMA.update(AVANCE, fin=_ahora().strftime("%Y-%m-%d %H:%M:%S"), resultados=resultados)
        return resultados
    except Exception as e:
        ULTIMA.clear()
        ULTIMA.update(AVANCE, fin=_ahora().strftime("%Y-%m-%d %H:%M:%S"), error=str(e)[:MAX_ERROR])
        raise
    finally:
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
        nuevo = limpiar(leer_segmentos(f.segmentos), f.tiempo_voz_s, cfg["pista_vocabulario"])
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
    p = argparse.ArgumentParser(description="Transcribe las llamadas del 9028 de un día (prueba a mano).")
    p.add_argument("--fecha", required=True, help="AAAA-MM-DD")
    p.add_argument("--limite", type=int, default=None, help="máximo de llamadas")
    p.add_argument("--modelo", default=None, help="small, medium… (por defecto el de config.json)")
    p.add_argument("--corregir", action="store_true", help="no transcribe: limpia las filas ya guardadas de --fecha")
    p.add_argument("--aplicar", action="store_true", help="con --corregir, hace el UPDATE (si no, solo muestra)")
    a = p.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    cfg = leer_config(_config_json())
    if a.modelo:
        cfg["modelo"] = a.modelo
    if a.corregir:
        from conexion_bigquery import get_bigquery_client
        for c in corregir_guardadas(get_bigquery_client(), cfg, date.fromisoformat(a.fecha), aplicar=a.aplicar):
            print(f"  …{c['uniqueid'][-6:]}: {c['antes']} → {c['estado']} · calidad {c['calidad']} · "
                  f"{c['car_antes']} → {c['car_despues']} caracteres")
        return
    t0 = time.time()
    r = procesar_dia(date.fromisoformat(a.fecha), limite=a.limite, cfg=cfg, log=print)
    s_min = r["segundos_proceso"] / r["minutos_audio"] if r["minutos_audio"] else 0
    print(f"\nListo en {(time.time() - t0) / 60:.1f} min · {r['pendientes']} pendientes · OK {r['ok']} · "
          f"ERROR {r['error']} · sin audio {r['sin_audio']} · descarga {r['segundos_descarga']:.1f} s · "
          f"{r['minutos_audio']:.1f} min de audio · {s_min:.0f} s de proceso por minuto de audio · tabla {tabla(cfg)}")


if __name__ == "__main__":
    main()
