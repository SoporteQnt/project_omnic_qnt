"""
bitacora_sheets.py — Bitácora de seguimiento de campañas EstaQ en Google Sheets (bcrodriguez 14/12/2026).

Cada 2 horas (8–18, lun–sáb, y 19:10 de cierre) llena una hoja con TODAS las campañas de EstaQ del día
(Predictivo, Audio, Doble vía, Triple vía): una fila por día × ID EstaQ. La fila se actualiza en su
sitio; si no existe, se agrega abajo.

Columnas automáticas: Fecha, Día, ID EstaQ, Campaña, Operación, Objetivo, Tipo IVR,
Base / segmento, Hora inicio, Hora fin, Cargados, Contestó, % contestó, Positivos,
% positivos, Acuerdos, Contactos, Quién. Sin Líneas ni Costo (bcrodriguez, 14/12/2026).
Se llenan SOLO SI ESTÁN VACÍAS (lo escrito a mano manda): Descripción y Hipótesis (jtortiz 14/12/2026).
Columnas A MANO (el job nunca las escribe): Audio (Campanas_Marcador no trae el audio del IVR), Resultado vs su tipo, Nota, Decisión.

  Contactos   contactos + recontactos que generó la campaña ese día (resultados_marcador, las reglas de
              En vivo y del Tablero).
  Descripción si la campaña salió del Ciclo de cliente, la de su tarea (la misma del correo: título,
              etapas y estrategia); si no, la que se escribió en Marcador › Enviar o en la ficha de la
              Bitácora de tareas.
  Hipótesis   la que dejó la carga de Omnic (con la misma consulta); si no, hipotesis_bitacora con la
              misma tarea, el mismo nombre o la misma operación × tipo × etapa.
  Quién       «Analítica» si la subió Juliana o Brayan (creador en EstaQ, analitica_marcador.EQUIPO), se
              cargó desde Omnic (Enviar, Ciclo, programación, ficha) o su nombre es de Analítica (ANALI…:
              las cargas de Omnic de antes de las fichas); si no, «Comercial» (jtortiz 14/12/2026).
              Las de localización (analitica_marcador.LOCALIZACION) siempre son «Comercial».

Fuentes:
  SalesForce.Campanas_Marcador   registros del día (cargados = clientes distintos, contestó = procesado y
                                 no está en bitacora.NO_CONTESTA, positivos IVR = dashboard_marcador; en
                                 Predictivo positivo = «Predictivo - Contesto Agente»), horas (1.ª y última modificación llamada).
  Campanas.Campanas_intradia     operador más frecuente → informe_marcador.operacion.
  Temporal.Omnic_Acuerdos_Ultima acuerdos creados ese día por clientes de la campaña después de su primera
                                 llamada en ella (no anulados).
  bitacora_tareas                objetivo y base (ficha → Ciclo/Terminator → programación).
Tipo: ColaOpcion se parte por el nombre (TRIPLE/DOBLE/DOLE); sin pista es triple si alguien pidió WhatsApp.
Cola va con Doble vía (igual que embudo_omnicanal).

Config (config.json): "bitacora_sheets": {"activo": false, "sheet_id": "", "pestana": "Bitácora"}.
Solo una copia activa (la de bcrodriguez). En copia de prueba no escribe.
"""
import logging
from datetime import date, datetime

logger = logging.getLogger(__name__)
P = "capable-arbor-209819"
CREDENCIALES = "config/google_key.json"
DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
ENCABEZADOS = ["Fecha", "Día", "ID EstaQ", "Campaña", "Operación", "Objetivo", "Tipo IVR", "Audio",
               "Base / segmento", "Hora inicio", "Hora fin", "Cargados", "Contestó", "% contestó",
               "Positivos", "% positivos", "Acuerdos", "Contactos", "Quién", "Descripción",
               "Hipótesis", "Resultado vs su tipo", "Nota: qué aprendí", "Decisión"]
MANUALES = {"Audio", "Resultado vs su tipo", "Nota: qué aprendí", "Decisión"}
SOLO_SI_VACIA = {"Descripción", "Hipótesis"}
SIN_PARECIDAS = "Sin campañas parecidas en los últimos 30 días: es una prueba nueva."
TIPOS = ("Predictivo", "Audio", "Doble vía", "Triple vía")


def leer_config(config: dict) -> dict:
    c = dict((config or {}).get("bitacora_sheets") or {})
    c.setdefault("activo", False)
    c.setdefault("sheet_id", "")
    c.setdefault("pestana", "Bitácora")
    return c


def sql_dia(no_contesta: list, positivos_ivr: list, procesado: str) -> str:
    nc = ", ".join(f"'{r}'" for r in no_contesta)
    pos = ", ".join(f"'{r}'" for r in positivos_ivr)
    return f"""
WITH crudo AS (
  SELECT DISTINCT CodCampanna AS id, TRIM(REGEXP_REPLACE(Nombre, r'\\s+', ' ')) AS nombre, Tipo AS tipo,
         TRIM(Info1) AS c, IFNULL(Telefono1, '') AS tel, IFNULL(resultado, 'No Marcado') AS resultado,
         IFNULL(SAFE_CAST(conteo_llamadas AS INT64), 0) AS intentos,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) AS modif,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaInicioMarcacion) AS ini
  FROM `{P}.SalesForce.Campanas_Marcador`
  WHERE Fecha = @dia AND IFNULL(TRIM(Info1), '') != ''
),
registro AS (   -- un registro por cliente × teléfono: la versión más reciente
  SELECT id, c, tel, ANY_VALUE(nombre) AS nombre, ANY_VALUE(tipo) AS tipo,
         ARRAY_AGG(resultado ORDER BY modif DESC LIMIT 1)[OFFSET(0)] AS resultado, MAX(intentos) AS intentos,
         MIN(IF(intentos > 0, modif, NULL)) AS ini, MAX(IF(intentos > 0, modif, NULL)) AS fin,
         LOGICAL_OR(resultado = 'Envia WhatsApp') AS wsp
  FROM crudo GROUP BY 1, 2, 3
),
cli AS (SELECT DISTINCT id, c FROM registro),
op AS (
  SELECT Contacto__c AS c, ANY_VALUE(Operado_Por__c) AS operador
  FROM `{P}.Campanas.Campanas_intradia` WHERE Contacto__c IN (SELECT c FROM cli) GROUP BY 1
),
primera AS (SELECT id, c, MIN(ini) AS t FROM registro WHERE ini IS NOT NULL GROUP BY 1, 2),
acu AS (
  SELECT p.id, COUNT(DISTINCT a.Contacto__c) AS acuerdos
  FROM `{P}.Temporal.Omnic_Acuerdos_Ultima` a JOIN primera p ON p.c = a.Contacto__c
  WHERE DATE(TIMESTAMP(a.CreatedDate), 'America/Bogota') = @dia
    AND DATETIME(TIMESTAMP(a.CreatedDate), 'America/Bogota') >= p.t
    AND NOT STARTS_WITH(UPPER(IFNULL(a.Estado__c, '')), 'ANULADO')
  GROUP BY 1
),
camp AS (
  SELECT r.id, ANY_VALUE(r.nombre) AS nombre, ANY_VALUE(r.tipo) AS tipo,
         COUNT(DISTINCT r.c) AS cargados,
         COUNT(DISTINCT IF({procesado} AND r.resultado NOT IN ({nc}), r.c, NULL)) AS contesto,
         COUNT(DISTINCT IF(IF(r.tipo = 'Predictivo', r.resultado = 'Predictivo - Contesto Agente',
                              r.resultado IN ({pos})), r.c, NULL)) AS positivos,
         MIN(r.ini) AS ini, MAX(r.fin) AS fin, LOGICAL_OR(r.wsp) AS wsp,
         APPROX_TOP_COUNT(o.operador, 1)[SAFE_OFFSET(0)].value AS operador
  FROM registro r LEFT JOIN op o ON o.c = r.c
  GROUP BY 1
)
SELECT camp.*, IFNULL(acu.acuerdos, 0) AS acuerdos FROM camp LEFT JOIN acu USING (id) ORDER BY id
"""


def tipo_de(tipo: str, nombre: str, wsp: bool) -> str:
    n = (nombre or "").upper()
    if tipo == "Predictivo":
        return "Predictivo"
    if tipo == "Audio":
        return "Audio"
    if tipo == "ColaOpcion":
        if "TRIPLE" in n:
            return "Triple vía"
        if "DOBLE" in n or "DOLE" in n:
            return "Doble vía"
        return "Triple vía" if wsp else "Doble vía"
    if tipo == "Cola":
        return "Doble vía"
    return tipo or ""


def _pct(a, b):
    return round(a / b, 4) if b else ""


def _hora(dt):
    return dt.strftime("%H:%M") if dt else ""


def filas_dia(client, dia: date) -> list:
    """Campañas del día como dicts con las columnas automáticas."""
    from google.cloud import bigquery
    import bitacora as bi
    import dashboard_marcador as dm
    import informe_marcador as im
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter("dia", "DATE", dia)])
    sql = sql_dia(list(bi.NO_CONTESTA), list(dm.RESULTADOS_POSITIVO_IVR),
                  bi._PROCESADO.replace("resultado", "r.resultado").replace("intentos", "r.intentos"))
    import resultados_marcador as rm
    hoy = datetime.now().date()
    try:
        res = rm.obtener_resultados(client, dia, dia, hoy).get("por_campana") or {}
    except Exception as exc:
        logger.warning("Bitácora Sheets: sin contactos (%s)", exc)
        res = {}
    out = []
    for r in client.query(sql, job_config=cfg).result():
        rc = res.get(str(r["id"])) or {}
        out.append({
            "_tipo": r["tipo"] or "", "Contactos": (rc.get("contactos") or 0) + (rc.get("recontactos") or 0),
            "Fecha": dia.isoformat(), "Día": DIAS[dia.weekday()], "ID EstaQ": str(r["id"]),
            "Campaña": r["nombre"] or "", "Operación": im.operacion(r["operador"] or "") if r["operador"] else "",
            "Tipo IVR": tipo_de(r["tipo"], r["nombre"], r["wsp"]),
            "Hora inicio": _hora(r["ini"]), "Hora fin": _hora(r["fin"]),
            "Cargados": r["cargados"], "Contestó": r["contesto"], "% contestó": _pct(r["contesto"], r["cargados"]),
            "Positivos": r["positivos"], "% positivos": _pct(r["positivos"], r["cargados"]),
            "Acuerdos": r["acuerdos"],
        })
    return out


def completar_diseno(client, filas: list, dia: date = None) -> None:
    """Objetivo, Base / segmento, Descripción, Quién e Hipótesis de cada campaña."""
    import analitica_marcador as am
    import bitacora_tareas as bt
    dia = dia or datetime.now().date()
    ids = [f["ID EstaQ"] for f in filas]
    try:
        autos, fichas = bt.leer_automaticos(client, ids), bt.leer_fichas(client, ids)
    except Exception as exc:
        logger.warning("Bitácora Sheets: sin diseño (%s)", exc)
        autos, fichas = {}, {}
    creadores, totales = _creadores(dia)
    equipo = {u.lower() for u in am.EQUIPO}
    for f in filas:
        i = f["ID EstaQ"]
        ficha, auto = fichas.get(i) or {}, autos.get(i)
        d = bt.elegir_diseno(ficha, auto)
        f["Objetivo"] = d.get("objetivo") or ""
        f["Base / segmento"] = " · ".join(x for x in [d.get("tarea"), d.get("diseno")] if x)[:300]
        # Si salió del Ciclo de cliente, la descripción de su tarea; si no, la escrita en Enviar o en la ficha
        # (jtortiz 14/12/2026).
        if auto and auto.get("origen") in ("ciclo", "terminator"):
            desc = auto.get("descripcion_ciclo") or " · ".join(auto.get("descripcion") or [])
        else:
            desc = ficha.get("descripcion") or ""
        f["Descripción"] = corto(desc)
        # Las cargas de Omnic quedan en EstaQ con la cuenta del PC (en el de jtortiz, Alison.Gomez): las de
        # antes de que cada carga dejara su ficha se reconocen por el nombre (ANALITICA, ANALI, ANA…).
        de_analitica = (bool(ficha) or bool(auto) or (creadores.get(i) or "").strip().lower() in equipo
                        or am.es_analitica(f["Campaña"]))
        # Localización siempre es de Comercial, la haya subido quien la haya subido (jtortiz 14/12/2026).
        if am.es_localizacion(f["Campaña"]):
            de_analitica = False
        f["Quién"] = "Analítica" if de_analitica else "Comercial"
        f["Hipótesis"] = ficha.get("hipotesis") or ""
    _hipotesis(client, [f for f in filas if not f["Hipótesis"]], autos, totales, dia)


def corto(texto, largo: int = 400) -> str:
    """Texto de una celda legible: hasta `largo` caracteres, cortado en el último « · » (o espacio)."""
    t = " ".join(str(texto or "").split())
    if len(t) <= largo:
        return t
    corte = t.rfind(" · ", 0, largo)
    corte = corte if corte > largo // 2 else t.rfind(" ", 0, largo)
    return t[:corte].rstrip(" ·,;") + "…"


def _creadores(dia: date) -> tuple:
    """({campaña: creador en EstaQ}, {campaña: registros en EstaQ}) de la caché de la Bitácora (lee EstaQ
    solo lo que falte); si EstaQ falla, lo guardado."""
    import bitacora
    try:
        creadores = bitacora.creadores(dia, dia)
    except Exception as exc:
        logger.warning("Bitácora Sheets: sin creadores de EstaQ (%s)", exc)
        try:
            import json
            creadores = json.loads(bitacora.ARCHIVO_CREADORES.read_text(encoding="utf-8")).get("campanas") or {}
        except (OSError, ValueError):
            creadores = {}
    try:
        totales = bitacora.totales_estaq()
    except Exception:
        totales = {}
    return creadores, totales


_recetas_dia = {}   # día → {campaña anterior: {consulta, tarea}}


def _hipotesis(client, filas: list, autos: dict, totales: dict, dia: date) -> None:
    """Hipótesis de las campañas que no la trajeron de su carga en Omnic (hipotesis_bitacora)."""
    if not filas:
        return
    import analitica_marcador as am
    import bitacora_tareas as bt
    import hipotesis_bitacora as hb
    try:
        hist = hb.historial(client, dia)
        if dia not in _recetas_dia:
            previos = bt.leer_automaticos(client, [h["id"] for h in hist])
            _recetas_dia.clear()
            _recetas_dia[dia] = {i: {"consulta": "", "tarea": f"{a.get('origen')}:{a.get('tarea')}" if a.get("tarea") else ""}
                                 for i, a in previos.items()}
        ops = am.operaciones_campanas(client, dia, dia, datetime.now().date())
    except Exception as exc:
        logger.warning("Bitácora Sheets: sin hipótesis (%s)", exc)
        return
    for f in filas:
        a = autos.get(f["ID EstaQ"]) or {}
        nueva = {"id": f["ID EstaQ"], "nombre": f["Campaña"], "tipo": f.get("_tipo") or "",
                 "operacion": (ops.get(f["ID EstaQ"]) or {}).get("operacion") or "", "consulta": "",
                 "tarea": f"{a.get('origen')}:{a.get('tarea')}" if a.get("tarea") else "",
                 "registros": totales.get(f["ID EstaQ"]) or 0}
        f["Hipótesis"] = hb.sugerir(hist, nueva, _recetas_dia[dia])["texto"] or SIN_PARECIDAS


def _col(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def fusionar(actuales: list, nuevas: list) -> tuple:
    """actuales: valores de la hoja (fila 1 = encabezados). Devuelve (actualizaciones [(fila, valores)],
    agregadas [valores]). Solo toca columnas automáticas; las manuales se conservan."""
    enc = actuales[0] if actuales else ENCABEZADOS
    idx = {h: i for i, h in enumerate(enc)}
    i_f, i_id = idx.get("Fecha"), idx.get("ID EstaQ")
    donde = {}
    for n, fila in enumerate(actuales[1:], start=2):
        fila = fila + [""] * (len(enc) - len(fila))
        donde[(fila[i_f], str(fila[i_id]))] = (n, fila)
    act, nuevas_filas = [], []
    for f in nuevas:
        clave = (f["Fecha"], f["ID EstaQ"])
        n, base = donde.get(clave, (None, [""] * len(enc)))
        valores = list(base)
        for h, i in idx.items():
            if h in MANUALES or h not in f:
                continue
            if h in SOLO_SI_VACIA and str(valores[i] or "").strip():
                continue
            valores[i] = f[h]
        (act.append((n, valores)) if n else nuevas_filas.append(valores))
    return act, nuevas_filas


def escribir(hoja, nuevas: list) -> dict:
    actuales = hoja.get_all_values(value_render_option="FORMULA")
    if not actuales or not any(actuales[0]):
        hoja.update(range_name="A1", values=[ENCABEZADOS])
        actuales = [ENCABEZADOS]
    act, agregar = fusionar(actuales, nuevas)
    ultima = _col(len(actuales[0]) - 1)
    if act:
        hoja.batch_update([{"range": f"A{n}:{ultima}{n}", "values": [v]} for n, v in act],
                          value_input_option="USER_ENTERED")
    if agregar:
        hoja.append_rows(agregar, value_input_option="USER_ENTERED", table_range="A1")
    return {"actualizadas": len(act), "agregadas": len(agregar)}


def dar_formato(sh, hoja) -> None:
    """Encabezado fijo, filtro y porcentajes. Se puede repetir sin daño."""
    n = len(ENCABEZADOS)
    pct = [ENCABEZADOS.index("% contestó"), ENCABEZADOS.index("% positivos")]
    reqs = [
        {"updateSheetProperties": {"properties": {"sheetId": hoja.id, "gridProperties": {"frozenRowCount": 1}},
                                   "fields": "gridProperties.frozenRowCount"}},
        {"setBasicFilter": {"filter": {"range": {"sheetId": hoja.id, "startRowIndex": 0, "startColumnIndex": 0,
                                                 "endColumnIndex": n}}}},
        {"repeatCell": {"range": {"sheetId": hoja.id, "startRowIndex": 0, "endRowIndex": 1},
                        "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
                        "fields": "userEnteredFormat.textFormat.bold"}},
    ]
    for i in pct:
        reqs.append({"repeatCell": {"range": {"sheetId": hoja.id, "startRowIndex": 1, "startColumnIndex": i,
                                              "endColumnIndex": i + 1},
                                    "cell": {"userEnteredFormat": {"numberFormat": {"type": "PERCENT", "pattern": "0.0%"}}},
                                    "fields": "userEnteredFormat.numberFormat"}})
    sh.batch_update({"requests": reqs})


TOKEN_USUARIO = "config/token.json"   # sesión del usuario de QNT (python bitacora_sheets.py --login, una vez)


def _cliente_sheets():
    """Con config/token.json escribe como el usuario de QNT (QNT no deja compartir con la cuenta de
    servicio, que además no tiene espacio en Drive). Sin token, la cuenta de servicio."""
    import os
    import gspread
    if os.path.exists(TOKEN_USUARIO):
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        creds = Credentials.from_authorized_user_file(TOKEN_USUARIO, ["https://www.googleapis.com/auth/spreadsheets"])
        if not creds.valid and creds.refresh_token:
            creds.refresh(Request())
        return gspread.authorize(creds)
    return gspread.service_account(filename=CREDENCIALES)


def abrir_hoja(cfg: dict):
    import gspread
    gc = _cliente_sheets()
    sh = gc.open_by_key(cfg["sheet_id"])
    try:
        hoja = sh.worksheet(cfg["pestana"])
    except gspread.WorksheetNotFound:
        hoja = sh.sheet1 if not any(sh.sheet1.row_values(1)) else sh.add_worksheet(cfg["pestana"], 2000, len(ENCABEZADOS))
        if hoja.title != cfg["pestana"]:
            hoja.update_title(cfg["pestana"])
    return sh, hoja


def correr(client, config: dict, dia: date = None, escribir_hoja: bool = True) -> dict:
    cfg = leer_config(config)
    dia = dia or datetime.now().date()
    filas = filas_dia(client, dia)
    completar_diseno(client, filas, dia)
    r = {"dia": dia.isoformat(), "campanas": len(filas), "filas": filas}
    if not escribir_hoja:
        return r
    try:
        from modo_prueba import es_copia_prueba
        if es_copia_prueba():
            r["omitido"] = "copia de prueba"
            return r
    except Exception:
        pass
    r["bigquery"] = subir_bq(client, dia, filas)
    import os
    if os.path.exists(TOKEN_USUARIO) and cfg["sheet_id"]:   # con sesión de usuario, directo a la hoja
        sh, hoja = abrir_hoja(cfg)
        r.update(escribir(hoja, filas))
        dar_formato(sh, hoja)
    return r


# ─── Tabla en BigQuery (la lee el Apps Script de la hoja: apps_script/bitacora_campanas.gs) ───────
TABLA_BQ = f"{P}.Temporal.Omnic_Bitacora_Campanas"
CAMPOS_BQ = [   # (columna BQ, encabezado de la hoja, tipo)
    ("fecha", "Fecha", "DATE"), ("dia", "Día", "STRING"), ("id_estaq", "ID EstaQ", "STRING"),
    ("campana", "Campaña", "STRING"), ("operacion", "Operación", "STRING"), ("objetivo", "Objetivo", "STRING"),
    ("tipo", "Tipo IVR", "STRING"), ("base", "Base / segmento", "STRING"), ("hora_inicio", "Hora inicio", "STRING"),
    ("hora_fin", "Hora fin", "STRING"), ("cargados", "Cargados", "INT64"),
    ("contesto", "Contestó", "INT64"), ("pct_contesto", "% contestó", "FLOAT64"), ("positivos", "Positivos", "INT64"),
    ("pct_positivos", "% positivos", "FLOAT64"), ("acuerdos", "Acuerdos", "INT64"),
    # jtortiz 14/12/2026: contactos, quién (Analítica / Comercial), descripción e hipótesis.
    ("contactos", "Contactos", "INT64"), ("quien", "Quién", "STRING"), ("descripcion", "Descripción", "STRING"),
    ("hipotesis", "Hipótesis", "STRING"),
]
COLUMNAS_NUEVAS = ("contactos", "quien", "descripcion", "hipotesis")   # se agregan a la tabla que ya existía


def filas_bq(filas: list, ahora: datetime) -> list:
    out = []
    for f in filas:
        d = {}
        for col, enc, tipo in CAMPOS_BQ:
            v = f.get(enc, "")
            if tipo in ("INT64", "FLOAT64"):
                v = None if v in ("", None) else (int(v) if tipo == "INT64" else float(v))
            d[col] = v
        d["actualizado"] = ahora.strftime("%Y-%m-%dT%H:%M:%S")
        out.append(d)
    return out


def subir_bq(client, dia: date, filas: list) -> int:
    """Reemplaza las filas del día (DELETE del día + carga). Sin streaming: el DELETE no choca."""
    from google.cloud import bigquery
    esquema = [bigquery.SchemaField(c, t) for c, _, t in CAMPOS_BQ] + [bigquery.SchemaField("actualizado", "DATETIME")]
    client.create_table(bigquery.Table(TABLA_BQ, schema=esquema), exists_ok=True)
    tipos = {c: t for c, _, t in CAMPOS_BQ}
    client.query(f"ALTER TABLE `{TABLA_BQ}` " + ", ".join(
        f"ADD COLUMN IF NOT EXISTS {c} {tipos[c]}" for c in COLUMNAS_NUEVAS)).result()
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter("dia", "DATE", dia)])
    client.query(f"DELETE FROM `{TABLA_BQ}` WHERE fecha = @dia", job_config=cfg).result()
    if filas:
        job = client.load_table_from_json(filas_bq(filas, datetime.now()), TABLA_BQ, job_config=bigquery.LoadJobConfig(
            schema=esquema, write_disposition="WRITE_APPEND"))
        job.result(timeout=300)
    return len(filas)


if __name__ == "__main__":
    # Una sola vez, en el PC que corre la bitácora: abre el navegador para entrar con la cuenta de QNT
    # y guarda config/token.json (necesita config/credentials.json, cliente OAuth «App de escritorio»).
    import sys
    if "--login" in sys.argv:
        from google_auth_oauthlib.flow import InstalledAppFlow
        flow = InstalledAppFlow.from_client_secrets_file(
            "config/credentials.json", ["https://www.googleapis.com/auth/spreadsheets"])
        creds = flow.run_local_server(port=0)
        with open(TOKEN_USUARIO, "w", encoding="utf-8") as f:
            f.write(creds.to_json())
        print("Sesión guardada en", TOKEN_USUARIO)
