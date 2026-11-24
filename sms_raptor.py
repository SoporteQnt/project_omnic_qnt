"""
sms_raptor.py - Agrega a Mensajeria.Omnic_SMS los SMS de Raptor que falten, de sus DOS fuentes
(jtortiz 05/11/2026; API desde el 06/11/2026). La tabla tiene los SMS de COCOM y de Raptor juntos
(ver sms_omnic.py). Traffic_Source dice de dónde viene cada SMS: 'RAPTOR PORTAL' o 'RAPTOR API'.

Las dos fuentes traen SMS DISTINTOS (validado 06/11/2026: ningún teléfono + día está en las dos):
  - PORTAL: las campañas armadas en el portal de RaptorCX. Informe que se genera y descarga con
    inicio de sesión (pruebaApiR.py, usuario y clave de la sección "Raptor" de config.json).
    Trae el nombre de la campaña → con él se buscan Id_campana e Id_Mensaje_. No trae texto.
  - API: lo que se envía por la API (/send, /send-batch). "Detalle de envíos" (POST
    /prod/reports/sends, llave x-api-key de config.json). Trae el texto y las partes, pero no
    el nombre de la campaña (campaign_id llega null): Communication_Name = 'Raptor API AAAA-MM-DD'
    e Id_campana / Id_Mensaje_ vacíos.
  Ninguna de las dos trae clics: el portal no tiene la columna y en la API clicked_at llega null
  (el clic solo sale de /reports/message-click con el message_id de cada envío).
Si una fuente falla (p. ej. el inicio de sesión del portal), la otra se carga igual y se avisa.

Cada corrida:
  1. Portal: informe de los últimos DIAS_ATRAS_PORTAL (7) días hasta hoy (rangos de 35 días como
     máximo). Reglas de cargue_sms_raptor.py (bcrodriguez, 03/11/2026): solo centro de costo
     signostech_q y Enviado = SI; DELIVRD→Delivered, EXPIRED→Expired, REJECTD→Rejected,
     UNDELIV→Undeliverable; Done_At y Communication_Start_Date = FechaProcesamiento;
     Communication_Name = Campaña; Messages_Count = Sms. Sin estado final: se espera
     DIAS_ESPERA_PORTAL (3) días y luego entra como 'Pending'.
  2. API: detalle desde el último día ya cargado de la API (mínimo hoy − DIAS_ATRAS_API) hasta hoy
     (páginas de 500 con cursor, rangos de 60 días como máximo); primera carga desde INICIO.
     To = phone, Text = body, Message_Length = largo del texto, Messages_Count = parts,
     Done_At y Communication_Start_Date = send_time; delivered→Delivered, failed→Undeliverable,
     expired→Expired; pending/unknown esperan y a los DIAS_ATRAS_API días entran como 'Pending'.
  3. Las dos: From 89892, User_Name 'Brayan Rodriguez'. Se queda solo con los SMS que NO estén
     ya registrados. Llave = To + Communication_Start_Date + Communication_Name. Nunca borra ni
     cambia filas existentes.
  4. Solo para los nuevos busca:
       - Contacto__c: el teléfono en la intradía de HOY (Telefono_1 → … → Tel_Prioridad_5,
         ciclo._tel) y, si no está en esos campos, en la lista Todos_telefonos; vale el primer
         campo donde aparece, vacío si ahí hay varios clientes.
       - Network_Name: el operador más reciente del mismo teléfono en los SMS de COCOM de los
         últimos DIAS_OPERADOR días (ninguna fuente lo trae; el prefijo no sirve por la portabilidad).
       - Segmento: el del mismo teléfono en los SMS de COCOM del día más cercano al del SMS
         (ninguna fuente lo trae; es del cliente y cambia con el tiempo; acierta 97,5 %).
       - Nombre_Banco: Entidad_principal del cliente en la intradía sin su sufijo (BANCAMIA4 →
         BANCAMIA; coincide 98,3 % con COCOM y el resto es el mismo banco con sufijo).
       - Id_campana e Id_Mensaje_ (solo portal): los que ya tiene en Omnic_SMS una campaña con
         el mismo nombre (primero las de Raptor, después las de COCOM); si el nombre es nuevo
         quedan vacíos y se avisa.
     Los teléfonos van en tablas de paso (carga gratuita), nunca como lista en la consulta.
  5. Los agrega con una carga (WRITE_APPEND, no consulta).
  - No escribe en modo copia de prueba (modo_prueba), salvo --seco.

CLI:
  python sms_raptor.py --seco                         # baja las dos fuentes y dice cuántos son nuevos
  python sms_raptor.py                                # baja y carga los nuevos
  python sms_raptor.py --solo portal|api [--seco]     # una sola fuente
  python sms_raptor.py --desde AAAA-MM-DD [--hasta AAAA-MM-DD] [--seco]   # mismo rango para las dos
  python sms_raptor.py --archivo informe.csv --solo portal --seco         # informe del portal ya bajado
  python sms_raptor.py --completar-operador           # llena Network_Name vacío de lo ya cargado
  python sms_raptor.py --completar-segmento [--seco]  # llena Segmento vacío de lo ya cargado
  python sms_raptor.py --completar-banco [--seco]     # llena Nombre_Banco vacío de lo ya cargado
  python sms_raptor.py --completar-cliente [--seco]   # busca Contacto__c (y su banco) de lo ya cargado sin cliente
Job: sms_raptor_cada_hora en app.py (a los :40, de 7 a 22 h; antes del 06/11/2026 cada 3 h).
"""

import io
import json
import logging
import os
import threading
import time
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pandas as pd

P = "capable-arbor-209819"
TABLA = f"{P}.Mensajeria.Omnic_SMS"
INTRADIA = f"{P}.Campanas.Campanas_intradia"
FUENTE_PORTAL = "RAPTOR PORTAL"      # Traffic_Source de lo que viene del informe del portal
FUENTE_API = "RAPTOR API"            # Traffic_Source de lo que viene del detalle de la API
FUENTES_TS = (FUENTE_PORTAL, FUENTE_API)   # = sms_omnic.RAPTOR
EN_RAPTOR = "('RAPTOR PORTAL', 'RAPTOR API')"   # para SQL
NOMBRE_API = "Raptor API "           # Communication_Name de los SMS de la API: 'Raptor API AAAA-MM-DD'
FUENTES = ("portal", "api")
INICIO = date(2026, 9, 1)            # la API tiene envíos desde el 08/09/2026
DIAS_OPERADOR = 30                   # días de SMS de COCOM donde se busca el operador (30 ≈ 180: 238.590 vs 238.598 tel.)
DIAS_IDS = 120                       # ventana donde se buscan los Ids por nombre de campaña
COLUMNAS = [
    "Contacto__c", "Traffic_Source", "Communication_Name", "Communication_Start_Date", "From", "To",
    "Network_Name", "Status", "Done_At", "Text", "Message_Length", "Messages_Count", "User_Name", "Clicks",
    "Data_Payload", "Segmento", "Id_campana", "Id_Mensaje_", "Nombre_Banco", "fecha_localizacion",
    "fecha_acuerdo", "fecha_pago", "saldo_capital", "valor_pago", "valor_acuerdo", "DESCRIPCION_CAMPANA",
]
LLAVE = ["To", "Communication_Start_Date", "Communication_Name"]
TELEFONOS = ["Telefono_1", "Telefono_2", "Telefono_3", "Tel_Prioridad_4", "Tel_Prioridad_5"]

# portal
CENTRO_COSTO = "signostech_q"
DIAS_ATRAS_PORTAL = 7                # el informe cubre de hoy − 7 a hoy
DIAS_ESPERA_PORTAL = 3               # un SMS sin estado final más viejo que esto entra como 'Pending'
MAX_DIAS_PORTAL = 35                 # Raptor rechaza un informe de más de 35 días (HTTP 400)
ESTADOS_PORTAL = {"DELIVRD": "Delivered", "EXPIRED": "Expired", "REJECTD": "Rejected", "UNDELIV": "Undeliverable"}

# API
URL_DETALLE = "https://qivc46tntj.execute-api.us-east-1.amazonaws.com/prod/reports/sends"
DIAS_ATRAS_API = 2                   # cada corrida relee hoy y los 2 días anteriores
MARGEN_UNION = timedelta(minutes=5)  # mismo SMS en portal y API: mismo teléfono y día, hora a menos de esto
                                     # (sin un caso real todavía: ajustar con el primero que salga en las dos)
MAX_DIAS_API = 59                   # la API acepta rangos de máximo 60 días
POR_PAGINA = 500                     # máximo de la API
ESTADOS_API = {"delivered": "Delivered", "failed": "Undeliverable", "expired": "Expired"}

_candado = threading.Lock()         # solo dentro de este proceso; entre copias de Omnic: _tomar_candado_copias
log = logging.getLogger(__name__)

# Candado entre copias de Omnic: la carga anota en el control de Omnic_SMS (su descripción, el mismo de
# sms_omnic) que está cargando. Sin esto, dos copias que corren a la vez ven el mismo SMS como nuevo y lo
# insertan dos veces (pasó el 24/11/2026 con 6 SMS de prueba).
CLAVE_CANDADO = "raptor_cargando"
CANDADO_VENCE = timedelta(minutes=60)   # un aviso más viejo es de una corrida que se cortó (la más larga: 34 min)
_COLOMBIA = timezone(timedelta(hours=-5))


def _vacia(index) -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(pd.NA, index=index, dtype="object") for c in COLUMNAS})


def _cerrar(salida: pd.DataFrame, conteo: dict, fuente: str) -> tuple:
    salida["From"] = 89892
    salida["User_Name"] = "Brayan Rodriguez"
    salida["Traffic_Source"] = fuente
    malas = salida["Done_At"].isna() | salida["To"].isna() | salida["Communication_Name"].isna()
    conteo["sin_fecha_o_telefono"] = int(malas.sum())
    salida = salida[~malas].drop_duplicates(LLAVE)
    for c in ["From", "To", "Message_Length", "Messages_Count"]:
        salida[c] = pd.to_numeric(salida[c], errors="coerce").astype("Int64")
    conteo["sms_unicos"] = len(salida)
    return salida.reset_index(drop=True), conteo


# ---------------------------------------------------------------- portal

def descargar_portal(desde: date, hasta: date) -> pd.DataFrame:
    """El informe del portal del rango, en memoria (no deja archivos con datos de clientes).
    Un rango de más de 35 días se pide en tramos (Raptor no acepta más ni dos informes a la vez)."""
    tramos, d = [], desde
    while d <= hasta:
        fin = min(hasta, d + timedelta(days=MAX_DIAS_PORTAL))   # Raptor mide fin − inicio ≤ 35
        tramos.append(_descargar_tramo_portal(d, fin))
        d = fin + timedelta(days=1)
    return pd.concat(tramos, ignore_index=True)


def _descargar_tramo_portal(desde: date, hasta: date) -> pd.DataFrame:
    import requests
    import pruebaApiR as raptor
    a, b = desde.isoformat(), hasta.isoformat()
    raptor.iniciar_sesion()
    ignorar = raptor.generar_reporte(a, b)
    link = raptor.esperar_reporte(a, b, ignorar_id=ignorar)
    for intento in range(3):
        try:
            r = requests.get(link, timeout=900)      # el link de S3 trae su firma: sin la sesión
            r.raise_for_status()
            break
        except requests.RequestException:
            if intento == 2:
                raise
            time.sleep(10 * (intento + 1))
    return pd.read_csv(io.BytesIO(r.content), dtype=str, encoding="utf-8-sig")


def transformar_portal(df: pd.DataFrame, hoy: date = None):
    """(filas listas sin Contacto, operador ni Ids, conteos). Solo QNT y enviados."""
    hoy = hoy or date.today()
    faltan = [c for c in ["Campaña", "Centro de Costo", "Telefono", "FechaProcesamiento", "Enviado", "Sms",
                          "EstadoNotificacion"] if c not in df.columns]
    if faltan:
        raise ValueError(f"Al informe del portal de Raptor le faltan columnas: {faltan}")
    conteo = {"leidas": len(df)}
    df = df[df["Centro de Costo"].str.strip() == CENTRO_COSTO]
    conteo["qnt"] = len(df)
    df = df[df["Enviado"].str.strip().str.upper() == "SI"]
    conteo["enviados"] = len(df)
    estado = df["EstadoNotificacion"].fillna("").str.strip().str.upper().map(ESTADOS_PORTAL)
    fecha = pd.to_datetime(df["FechaProcesamiento"].str.strip(), format="%Y-%m-%d %H:%M:%S", errors="coerce")
    viejo = fecha.dt.date < (hoy - timedelta(days=DIAS_ESPERA_PORTAL))
    estado = estado.where(estado.notna() | ~viejo, "Pending")
    conteo["pendientes_cargados"] = int((estado == "Pending").sum())
    conteo["sin_estado_aun"] = int(estado.isna().sum())
    ok = estado.notna()
    df, estado, fecha = df[ok], estado[ok], fecha[ok]
    salida = _vacia(df.index)
    salida["Communication_Name"] = df["Campaña"].str.strip()
    salida["Communication_Start_Date"] = fecha.dt.strftime("%d/%m/%Y %H:%M:%S")
    salida["To"] = pd.to_numeric(df["Telefono"].str.replace(r"\D", "", regex=True), errors="coerce")
    salida["Status"] = estado
    salida["Done_At"] = fecha.dt.date
    salida["Messages_Count"] = pd.to_numeric(df["Sms"], errors="coerce")
    return _cerrar(salida, conteo, FUENTE_PORTAL)


# ---------------------------------------------------------------- API

def _config_api() -> dict:
    ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
    with open(ruta, encoding="utf-8") as f:
        cfg = json.load(f).get("Raptor") or {}
    if not cfg.get("x-api-key"):
        raise RuntimeError("Falta 'x-api-key' en la sección 'Raptor' de config.json.")
    return cfg


def descargar_api(desde: date, hasta: date) -> pd.DataFrame:
    """El detalle de envíos de la API del rango, en memoria. Más de 60 días se pide en tramos."""
    cfg = _config_api()
    url = cfg.get("url") or cfg.get("url-") or URL_DETALLE
    tramos, d = [], desde
    while d <= hasta:
        fin = min(hasta, d + timedelta(days=MAX_DIAS_API))
        tramos.append(_descargar_tramo_api(url, cfg["x-api-key"], d, fin))
        d = fin + timedelta(days=1)
    return pd.concat(tramos, ignore_index=True) if tramos else pd.DataFrame()


def _descargar_tramo_api(url: str, llave: str, desde: date, hasta: date) -> pd.DataFrame:
    import requests
    cuerpo = {"date_init": f"{desde.isoformat()}T00:00:00-05:00",
              "date_end": f"{hasta.isoformat()}T23:59:59-05:00", "limit": POR_PAGINA}
    cabeza = {"x-api-key": llave, "Content-Type": "application/json"}
    filas = []
    with requests.Session() as s:
        while True:
            for intento in range(4):
                try:
                    r = s.post(url, headers=cabeza, json=cuerpo, timeout=120)
                    if r.status_code in (429, 500, 502, 503, 504):
                        raise requests.HTTPError(f"HTTP {r.status_code}", response=r)
                    r.raise_for_status()
                    break
                except requests.RequestException:
                    if intento == 3:
                        raise
                    time.sleep(5 * (intento + 1))
            j = r.json()
            filas.extend(j.get("data") or [])
            if not j.get("has_more"):
                break
            cuerpo["cursor"] = j["next_cursor"]
    return pd.DataFrame(filas, columns=["phone", "parts", "delivery_status", "send_time", "body"])


def transformar_api(df: pd.DataFrame, hoy: date = None):
    """(filas listas sin Contacto ni operador, conteos). Los pending/unknown esperan; con
    DIAS_ATRAS_API días (la última vez que se releen) entran como 'Pending'."""
    hoy = hoy or date.today()
    conteo = {"leidas": len(df)}
    if df.empty:
        return pd.DataFrame(columns=COLUMNAS), conteo
    # send_time llega '2026-10-28T14:05:31-05:00': la hora ya es la de Colombia
    fecha = pd.to_datetime(df["send_time"].astype(str).str[:19], format="%Y-%m-%dT%H:%M:%S", errors="coerce")
    estado = df["delivery_status"].fillna("").astype(str).str.strip().str.lower().map(ESTADOS_API)
    ultima_vez = fecha.dt.date <= (hoy - timedelta(days=DIAS_ATRAS_API))
    estado = estado.where(estado.notna() | ~ultima_vez, "Pending")
    conteo["pendientes_cargados"] = int((estado == "Pending").sum())
    conteo["sin_estado_aun"] = int(estado.isna().sum())
    ok = estado.notna()
    df, estado, fecha = df[ok], estado[ok], fecha[ok]
    texto = df["body"].astype("string")
    salida = _vacia(df.index)
    salida["Communication_Name"] = NOMBRE_API + fecha.dt.strftime("%Y-%m-%d")
    salida["Communication_Start_Date"] = fecha.dt.strftime("%d/%m/%Y %H:%M:%S")
    salida["To"] = pd.to_numeric(df["phone"].astype(str).str.replace(r"\D", "", regex=True), errors="coerce")
    salida["Status"] = estado
    salida["Done_At"] = fecha.dt.date
    salida["Text"] = texto
    salida["Message_Length"] = texto.str.len()
    salida["Messages_Count"] = pd.to_numeric(df["parts"], errors="coerce")
    return _cerrar(salida, conteo, FUENTE_API)


# ---------------------------------------------------------------- BigQuery

def ultimo_dia_api(client):
    """Último Done_At con SMS de la API de Raptor, o None. Se reconocen por Message_Length (solo la API
    trae el texto; un SMS unido con el portal toma el nombre de la campaña). Lee 3 columnas desde INICIO."""
    q = (f"SELECT MAX(Done_At) FROM `{TABLA}` WHERE Done_At >= '{INICIO}' AND Traffic_Source IN {EN_RAPTOR} "
         f"AND Message_Length IS NOT NULL")
    return next(iter(client.query(q).result()))[0]


def registrados(client, dias: list) -> pd.DataFrame:
    """Los SMS de Raptor ya cargados en esos días: llave, Text, Message_Length y Status (para la
    llave exacta y para unir portal + API). Lee 8 columnas de esas particiones."""
    from google.cloud import bigquery
    q = f"""SELECT `To`, Done_At, Traffic_Source, Communication_Start_Date, Communication_Name, Text, Message_Length, Status
            FROM `{TABLA}` WHERE Done_At IN UNNEST(@dias) AND Traffic_Source IN {EN_RAPTOR} AND `To` IS NOT NULL"""
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ArrayQueryParameter("dias", "DATE", dias)])
    filas = [dict(r) for r in client.query(q, job_config=cfg).result()]
    return pd.DataFrame(filas, columns=["To", "Done_At", "Traffic_Source", "Communication_Start_Date",
                                        "Communication_Name", "Text", "Message_Length", "Status"])


def aplicar_cambios(client, cambios: pd.DataFrame) -> int:
    """Une en la tabla el SMS de una fuente con el de la otra ya cargado (MERGE desde una tabla de
    paso; solo filas de Raptor de esos días). Lee las particiones que toca (~1,6 GB por día)."""
    from google.cloud import bigquery
    if cambios.empty:
        return 0
    paso = f"{P}.Temporal.Omnic_SMS_raptor_union_{uuid4().hex[:12]}"
    esquema = [bigquery.SchemaField(c, t) for c, t in [
        ("Done_At", "DATE"), ("To", "INTEGER"), ("viejo_inicio", "STRING"), ("viejo_nombre", "STRING"),
        ("Traffic_Source", "STRING"), ("Communication_Name", "STRING"), ("Communication_Start_Date", "STRING"), ("Id_campana", "STRING"),
        ("Id_Mensaje_", "STRING"), ("Text", "STRING"), ("Message_Length", "INTEGER"), ("Status", "STRING")]]
    datos = cambios[[f.name for f in esquema]].copy()
    datos["Message_Length"] = pd.to_numeric(datos["Message_Length"], errors="coerce").astype("Int64")
    en_dias = ", ".join(f"DATE '{d}'" for d in sorted(set(datos["Done_At"])))
    try:
        client.load_table_from_dataframe(
            datos, paso, job_config=bigquery.LoadJobConfig(schema=esquema, write_disposition="WRITE_TRUNCATE")).result()
        q = f"""
        MERGE `{TABLA}` t USING `{paso}` s
        ON t.Done_At IN ({en_dias}) AND t.Traffic_Source IN {EN_RAPTOR} AND t.Done_At = s.Done_At
           AND t.`To` = s.`To` AND t.Communication_Start_Date = s.viejo_inicio AND t.Communication_Name = s.viejo_nombre
        WHEN MATCHED THEN UPDATE SET
          Traffic_Source = s.Traffic_Source, Communication_Name = s.Communication_Name, Communication_Start_Date = s.Communication_Start_Date,
          Id_campana = IFNULL(s.Id_campana, t.Id_campana), Id_Mensaje_ = IFNULL(s.Id_Mensaje_, t.Id_Mensaje_),
          Text = IFNULL(t.Text, s.Text), Message_Length = IFNULL(t.Message_Length, s.Message_Length),
          Status = s.Status"""
        j = client.query(q)
        j.result()
        return j.num_dml_affected_rows or 0
    finally:
        client.delete_table(paso, not_found_ok=True)


def ids_por_campana(client, nombres: list, hoy: date) -> dict:
    """{nombre: (Id_campana, Id_Mensaje_)} de las campañas con ese nombre ya en Omnic_SMS."""
    from google.cloud import bigquery
    q = f"""SELECT Communication_Name, Id_campana, Id_Mensaje_
            FROM `{TABLA}`
            WHERE Done_At >= @desde AND Communication_Name IN UNNEST(@nombres) AND Id_Mensaje_ IS NOT NULL
            GROUP BY 1, 2, 3
            QUALIFY ROW_NUMBER() OVER (PARTITION BY Communication_Name
                    ORDER BY LOGICAL_OR(Traffic_Source IN {EN_RAPTOR}) DESC, COUNT(*) DESC) = 1"""
    cfg = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("desde", "DATE", hoy - timedelta(days=DIAS_IDS)),
        bigquery.ArrayQueryParameter("nombres", "STRING", nombres)])
    return {r[0]: (r[1], r[2]) for r in client.query(q, job_config=cfg).result()}


def _sql_cliente_por_telefono(telefonos_sql: str) -> str:
    """SELECT tel, cli de la intradía de hoy: primero los campos de teléfono en orden y, de último,
    la lista Todos_telefonos (trae también teléfonos viejos). Vale el primer campo donde aparece;
    cli es NULL si ahí aparece en más de un cliente."""
    from ciclo import _tel
    campos = ", ".join(f"STRUCT({k} AS o, {_tel('i.' + c)} AS tel)" for k, c in enumerate(TELEFONOS, 1))
    return f"""
        WITH u AS (
          SELECT a.o, a.tel, i.Contacto__c
          FROM `{INTRADIA}` i, UNNEST([{campos}]) a
          WHERE i.Contacto__c IS NOT NULL AND a.tel IN ({telefonos_sql})
          UNION ALL
          SELECT {len(TELEFONOS) + 1} AS o, RIGHT(t, 10) AS tel, i.Contacto__c
          FROM `{INTRADIA}` i, UNNEST(REGEXP_EXTRACT_ALL(CAST(i.Todos_telefonos AS STRING), r'[0-9]{{10,12}}')) t
          WHERE i.Contacto__c IS NOT NULL AND RIGHT(t, 10) IN ({telefonos_sql})
        ),
        primero AS (SELECT tel, MIN(o) AS o FROM u GROUP BY tel)
        SELECT tel, IF(COUNT(DISTINCT Contacto__c) = 1, ANY_VALUE(Contacto__c), NULL) AS cli
        FROM u JOIN primero USING (tel, o)
        GROUP BY tel"""


def clientes_por_telefono(client, telefonos: list) -> dict:
    """{teléfono de 10 dígitos: Contacto__c} con la intradía de hoy."""
    from google.cloud import bigquery
    paso = f"{P}.Temporal.Omnic_SMS_raptor_tel_{uuid4().hex[:12]}"
    try:
        client.load_table_from_dataframe(
            pd.DataFrame({"tel": sorted(set(telefonos))}), paso,
            job_config=bigquery.LoadJobConfig(schema=[bigquery.SchemaField("tel", "STRING")],
                                              write_disposition="WRITE_TRUNCATE")).result()
        q = _sql_cliente_por_telefono(f"SELECT tel FROM `{paso}`")
        return {r.tel: r.cli for r in client.query(q).result()}
    finally:
        client.delete_table(paso, not_found_ok=True)


SQL_BANCO = '''UPPER(TRIM(REGEXP_REPLACE(i.Entidad_principal, r"[0-9].*$", "")))'''


def bancos_por_cliente(client, clientes: list) -> dict:
    """{Contacto__c: Nombre_Banco} con la intradía de hoy (unos MB)."""
    from google.cloud import bigquery
    if not clientes:
        return {}
    q = f"SELECT i.Contacto__c, {SQL_BANCO} AS banco FROM `{INTRADIA}` i WHERE i.Contacto__c IN UNNEST(@clientes)"
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ArrayQueryParameter("clientes", "STRING", clientes)])
    return {r.Contacto__c: r.banco for r in client.query(q, job_config=cfg).result() if r.banco}


def _sql_operador(desde: date, hasta: date, telefonos_sql: str) -> str:
    """SELECT To, red: el operador más reciente de cada teléfono en los SMS de COCOM de Omnic_SMS
    (Network_Name lo reporta la red al entregar; el prefijo no sirve por la portabilidad)."""
    return f"""
        SELECT `To`, ARRAY_AGG(Network_Name ORDER BY Done_At DESC, Communication_Start_Date DESC LIMIT 1)[OFFSET(0)] AS red
        FROM `{TABLA}`
        WHERE Done_At BETWEEN '{desde}' AND '{hasta}' AND IFNULL(Traffic_Source, '') NOT IN {EN_RAPTOR}
          AND IFNULL(Network_Name, '') != '' AND `To` IN ({telefonos_sql})
        GROUP BY `To`"""


def operador_por_telefono(client, telefonos: list, hoy: date) -> dict:
    """{To: Network_Name} con los SMS de COCOM de los últimos DIAS_OPERADOR días (~1,4 GB).
    Los teléfonos van en una tabla de paso, nunca como lista en la consulta."""
    from google.cloud import bigquery
    paso = f"{P}.Temporal.Omnic_SMS_raptor_red_{uuid4().hex[:12]}"
    try:
        client.load_table_from_dataframe(
            pd.DataFrame({"To": sorted({int(t) for t in telefonos})}), paso,
            job_config=bigquery.LoadJobConfig(schema=[bigquery.SchemaField("To", "INTEGER")],
                                              write_disposition="WRITE_TRUNCATE")).result()
        q = _sql_operador(hoy - timedelta(days=DIAS_OPERADOR), hoy, f"SELECT `To` FROM `{paso}`")
        return {r[0]: r[1] for r in client.query(q).result()}
    finally:
        client.delete_table(paso, not_found_ok=True)


def _sql_segmento(desde: date, hasta: date, pares_sql: str) -> str:
    """SELECT To, Done_At, seg: el Segmento del mismo teléfono en los SMS de COCOM del día más
    cercano al del SMS (empate: el día más reciente; en cada día, el segmento más repetido).
    Segmento es del cliente y cambia con el tiempo (35 % de los teléfonos tuvo más de uno en 30
    días, 2,4 % el mismo día), por eso se toma por fecha. Validado 06/11/2026: acierta 97,5 %."""
    return f"""
        WITH p AS ({pares_sql}),
        c AS (
          SELECT `To`, Done_At, APPROX_TOP_COUNT(Segmento, 1)[OFFSET(0)].value AS seg
          FROM `{TABLA}`
          WHERE Done_At BETWEEN '{desde}' AND '{hasta}' AND IFNULL(Traffic_Source, '') NOT IN {EN_RAPTOR}
            AND IFNULL(Segmento, '') != '' AND `To` IN (SELECT `To` FROM p)
          GROUP BY 1, 2)
        SELECT p.`To`, p.Done_At,
          ARRAY_AGG(c.seg ORDER BY ABS(DATE_DIFF(c.Done_At, p.Done_At, DAY)), c.Done_At DESC LIMIT 1)[OFFSET(0)] AS seg
        FROM p JOIN c USING (`To`)
        GROUP BY 1, 2"""


def segmento_por_telefono(client, filas: pd.DataFrame, hoy: date) -> dict:
    """{(To, Done_At): Segmento} para las filas nuevas, con los SMS de COCOM desde DIAS_OPERADOR
    días antes del SMS más viejo hasta hoy. Los pares van en una tabla de paso."""
    from google.cloud import bigquery
    pares = filas[["To", "Done_At"]].drop_duplicates().copy()
    pares["To"] = pares["To"].astype("int64")
    paso = f"{P}.Temporal.Omnic_SMS_raptor_seg_{uuid4().hex[:12]}"
    try:
        client.load_table_from_dataframe(
            pares, paso, job_config=bigquery.LoadJobConfig(
                schema=[bigquery.SchemaField("To", "INTEGER"), bigquery.SchemaField("Done_At", "DATE")],
                write_disposition="WRITE_TRUNCATE")).result()
        desde = min(pares["Done_At"]) - timedelta(days=DIAS_OPERADOR)
        q = _sql_segmento(desde, hoy, f"SELECT `To`, Done_At FROM `{paso}`")
        return {(r[0], r[1]): r[2] for r in client.query(q).result()}
    finally:
        client.delete_table(paso, not_found_ok=True)


def completar_segmento(client, hoy: date, seco: bool = False):
    """Llena Segmento de los SMS de Raptor ya cargados que lo tengan vacío (UPDATE solo de esa
    columna en filas de Raptor; ~55 GB con los días de sep–nov/2026). seco=True: devuelve los GB."""
    dias = [r[0] for r in client.query(
        f"SELECT DISTINCT Done_At FROM `{TABLA}` WHERE Done_At >= '{INICIO}' AND Traffic_Source IN {EN_RAPTOR} "
        f"AND IFNULL(Segmento, '') = ''").result()]
    if not dias:
        return 0
    en_dias = ", ".join(f"DATE '{d}'" for d in sorted(dias))
    pares = (f"SELECT DISTINCT `To`, Done_At FROM `{TABLA}` WHERE Done_At IN ({en_dias}) "
             f"AND Traffic_Source IN {EN_RAPTOR} AND IFNULL(Segmento, '') = ''")
    q = f"""
        UPDATE `{TABLA}` t SET Segmento = s.seg
        FROM ({_sql_segmento(min(dias) - timedelta(days=DIAS_OPERADOR), hoy, pares)}) s
        WHERE t.Done_At IN ({en_dias}) AND t.Traffic_Source IN {EN_RAPTOR} AND IFNULL(t.Segmento, '') = ''
          AND t.`To` = s.`To` AND t.Done_At = s.Done_At"""
    if seco:
        from google.cloud import bigquery
        j = client.query(q, job_config=bigquery.QueryJobConfig(dry_run=True, use_query_cache=False))
        return round(j.total_bytes_processed / 1e9, 2)
    j = client.query(q)
    j.result()
    return j.num_dml_affected_rows or 0


def completar_banco(client, hoy: date, seco: bool = False):
    """Llena Nombre_Banco de los SMS de Raptor ya cargados que tengan cliente y no tengan banco
    (UPDATE solo de esa columna en filas de Raptor; lee las particiones que toca, unos 26 GB).
    seco=True: no cambia nada, devuelve los GB que leería."""
    dias = [r[0] for r in client.query(
        f"SELECT DISTINCT Done_At FROM `{TABLA}` WHERE Done_At >= '{INICIO}' AND Traffic_Source IN {EN_RAPTOR} "
        f"AND IFNULL(Nombre_Banco, '') = '' AND IFNULL(Contacto__c, '') != ''").result()]
    if not dias:
        return 0
    en_dias = ", ".join(f"DATE '{d}'" for d in sorted(dias))
    q = f"""
        UPDATE `{TABLA}` t SET Nombre_Banco = s.banco
        FROM (SELECT i.Contacto__c, {SQL_BANCO} AS banco FROM `{INTRADIA}` i
              WHERE IFNULL(i.Entidad_principal, '') != '') s
        WHERE t.Done_At IN ({en_dias}) AND t.Traffic_Source IN {EN_RAPTOR} AND IFNULL(t.Nombre_Banco, '') = ''
          AND t.Contacto__c = s.Contacto__c AND IFNULL(s.banco, '') != ''"""
    from google.cloud import bigquery
    if seco:
        j = client.query(q, job_config=bigquery.QueryJobConfig(dry_run=True, use_query_cache=False))
        return round(j.total_bytes_processed / 1e9, 2)
    j = client.query(q)
    j.result()
    return j.num_dml_affected_rows or 0


def completar_cliente(client, hoy: date, seco: bool = False):
    """Busca en la intradía de hoy el Contacto__c de los SMS de Raptor ya cargados que no lo tengan
    y, con él, su Nombre_Banco (UPDATE solo de esas dos columnas en filas de Raptor).
    seco=True: no cambia nada, devuelve los GB que leería."""
    from google.cloud import bigquery
    sin_cliente = f"Traffic_Source IN {EN_RAPTOR} AND IFNULL(Contacto__c, '') = ''"
    dias = [r[0] for r in client.query(
        f"SELECT DISTINCT Done_At FROM `{TABLA}` WHERE Done_At >= '{INICIO}' AND {sin_cliente}").result()]
    if not dias:
        return 0
    en_dias = ", ".join(f"DATE '{d}'" for d in sorted(dias))
    telefonos = (f"SELECT DISTINCT RIGHT(CAST(`To` AS STRING), 10) FROM `{TABLA}` "
                 f"WHERE Done_At IN ({en_dias}) AND {sin_cliente}")
    q = f"""
        UPDATE `{TABLA}` t SET Contacto__c = s.cli, Nombre_Banco = s.banco
        FROM (
          SELECT c.tel, c.cli, {SQL_BANCO} AS banco
          FROM ({_sql_cliente_por_telefono(telefonos)}) c
          LEFT JOIN `{INTRADIA}` i ON i.Contacto__c = c.cli
          WHERE c.cli IS NOT NULL
        ) s
        WHERE t.Done_At IN ({en_dias}) AND t.Traffic_Source IN {EN_RAPTOR} AND IFNULL(t.Contacto__c, '') = ''
          AND RIGHT(CAST(t.`To` AS STRING), 10) = s.tel"""
    if seco:
        j = client.query(q, job_config=bigquery.QueryJobConfig(dry_run=True, use_query_cache=False))
        return round(j.total_bytes_processed / 1e9, 2)
    j = client.query(q)
    j.result()
    return j.num_dml_affected_rows or 0


def completar_operador(client, hoy: date, dias_cocom: int = 180, seco: bool = False):
    """Llena Network_Name de los SMS de Raptor ya cargados que lo tengan vacío (UPDATE solo de esa
    columna en filas de Raptor). Para ponerse al día; la carga normal ya los sube con operador.
    Solo toca las particiones de los días con SMS de Raptor sin operador (un UPDATE lee todas las
    columnas de cada partición que toca: ~55 GB con los días de sep–nov/2026).
    seco=True: no cambia nada, devuelve los GB que leería."""
    dias = [r[0] for r in client.query(
        f"SELECT DISTINCT Done_At FROM `{TABLA}` WHERE Done_At >= '{INICIO}' AND Traffic_Source IN {EN_RAPTOR} "
        f"AND Network_Name IS NULL").result()]
    if not dias:
        return 0
    en_dias = ", ".join(f"DATE '{d}'" for d in sorted(dias))
    q = f"""
        UPDATE `{TABLA}` t SET Network_Name = o.red
        FROM ({_sql_operador(hoy - timedelta(days=dias_cocom), hoy,
                             f"SELECT `To` FROM `{TABLA}` WHERE Done_At IN ({en_dias}) AND Traffic_Source IN {EN_RAPTOR}")}) o
        WHERE t.Done_At IN ({en_dias}) AND t.Traffic_Source IN {EN_RAPTOR} AND t.Network_Name IS NULL
          AND t.`To` = o.`To`"""
    if seco:
        from google.cloud import bigquery
        j = client.query(q, job_config=bigquery.QueryJobConfig(dry_run=True, use_query_cache=False))
        return round(j.total_bytes_processed / 1e9, 2)
    j = client.query(q)
    j.result()
    return j.num_dml_affected_rows or 0


# ---------------------------------------------------------------- unión portal + API

FINALES = {"Delivered", "Undeliverable", "Expired", "Rejected"}


def _hora(df: pd.DataFrame) -> pd.Series:
    return pd.to_datetime(df["Communication_Start_Date"], format="%d/%m/%Y %H:%M:%S", errors="coerce")


def _es_api(df: pd.DataFrame) -> pd.Series:
    return df["Traffic_Source"] == FUENTE_API


def emparejar(a: pd.DataFrame, b: pd.DataFrame, margen: timedelta = None) -> list:
    """[(índice en a, índice en b)]: el mismo SMS = mismo To, mismo Done_At y hora de envío a
    menos de `margen`. Uno a uno, primero las parejas más cercanas en hora."""
    margen = MARGEN_UNION if margen is None else margen
    if a.empty or b.empty:
        return []
    x = pd.DataFrame({"ia": a.index, "To": a["To"].astype("Int64").values,
                      "Done_At": a["Done_At"].values, "ha": _hora(a).values})
    y = pd.DataFrame({"ib": b.index, "To": b["To"].astype("Int64").values,
                      "Done_At": b["Done_At"].values, "hb": _hora(b).values})
    m = x.merge(y, on=["To", "Done_At"])
    if m.empty:
        return []
    m["dif"] = (m["ha"] - m["hb"]).abs()
    m = m[m["dif"] <= margen].sort_values("dif", kind="stable")
    usa, usb, pares = set(), set(), []
    for ia, ib in zip(m["ia"], m["ib"]):
        if ia not in usa and ib not in usb:
            usa.add(ia); usb.add(ib); pares.append((ia, ib))
    return pares


def estado_union(api, portal):
    """El estado de la API si es final; si no, el del portal (si lo trae)."""
    if pd.notna(api) and api in FINALES:
        return api
    return portal if pd.notna(portal) else api


def planear(nuevos: pd.DataFrame, cargados: pd.DataFrame, margen: timedelta = None):
    """Une el mismo SMS de las dos fuentes en UNA fila: del portal el nombre de la campaña, la
    hora, Id_campana e Id_Mensaje_; de la API el texto y su largo; el estado de la API si es final.
    nuevos: filas de esta corrida que no están por llave exacta (de las dos fuentes).
    cargados: SMS de Raptor ya en la tabla esos días (To, Done_At, Communication_Start_Date,
      Communication_Name, Text, Message_Length, Status).
    Devuelve (filas a insertar, cambios a filas ya cargadas, conteos). Sin BigQuery: se prueba
    con datos de ejemplo. Los cambios llevan viejo_inicio / viejo_nombre (la llave actual de la fila)
    y los valores finales."""
    margen = MARGEN_UNION if margen is None else margen
    conteo = {"unidos_en_corrida": 0, "api_a_cargado": 0, "portal_a_cargado": 0, "api_ya_unido": 0}
    nuevos = nuevos.copy()
    api_n, por_n = nuevos[_es_api(nuevos)], nuevos[~_es_api(nuevos)]
    quitar, unidos, cambios = set(), set(), []

    # 1. Los dos nuevos en esta corrida → una fila: la del portal con el texto de la API
    for ip, ia in emparejar(por_n, api_n, margen):
        nuevos.at[ip, "Text"] = api_n.at[ia, "Text"]
        nuevos.at[ip, "Message_Length"] = api_n.at[ia, "Message_Length"]
        nuevos.at[ip, "Status"] = estado_union(api_n.at[ia, "Status"], por_n.at[ip, "Status"])
        quitar.add(ia)
        unidos.add(ip)
        conteo["unidos_en_corrida"] += 1

    if not cargados.empty:
        api_c, por_c = cargados[_es_api(cargados)], cargados[~_es_api(cargados)]
        # 2. API nueva con su SMS del portal ya cargado: se le pone el texto (si ya lo tiene, ya se unió antes)
        resto_api = api_n.drop(index=[i for i in quitar if i in api_n.index])
        for ia, ic in emparejar(resto_api, por_c, margen):
            quitar.add(ia)
            fila = por_c.loc[ic]
            if pd.notna(fila.get("Text")):
                conteo["api_ya_unido"] += 1
                continue
            cambios.append({
                "Done_At": fila["Done_At"], "To": int(fila["To"]),
                "viejo_inicio": fila["Communication_Start_Date"], "viejo_nombre": fila["Communication_Name"],
                "Traffic_Source": fila["Traffic_Source"], "Communication_Name": fila["Communication_Name"],
                "Communication_Start_Date": fila["Communication_Start_Date"],
                "Id_campana": None, "Id_Mensaje_": None,
                "Text": api_n.at[ia, "Text"], "Message_Length": api_n.at[ia, "Message_Length"],
                "Status": estado_union(api_n.at[ia, "Status"], fila["Status"])})
            conteo["api_a_cargado"] += 1
        # 3. Portal nuevo con su SMS de la API ya cargado: esa fila toma la campaña, la hora y los Id
        resto_por = por_n[[i not in unidos for i in por_n.index]]   # los unidos en el paso 1 ya tienen su API
        for ip, ic in emparejar(resto_por, api_c, margen):
            quitar.add(ip)
            fila, p = api_c.loc[ic], por_n.loc[ip]
            cambios.append({
                "Done_At": fila["Done_At"], "To": int(fila["To"]),
                "viejo_inicio": fila["Communication_Start_Date"], "viejo_nombre": fila["Communication_Name"],
                "Traffic_Source": FUENTE_PORTAL, "Communication_Name": p["Communication_Name"],
                "Communication_Start_Date": p["Communication_Start_Date"],
                "Id_campana": p["Id_campana"] if pd.notna(p["Id_campana"]) else None,
                "Id_Mensaje_": p["Id_Mensaje_"] if pd.notna(p["Id_Mensaje_"]) else None,
                "Text": None, "Message_Length": None,
                "Status": estado_union(fila["Status"], p["Status"])})
            conteo["portal_a_cargado"] += 1

    insertar = nuevos.drop(index=list(quitar)).reset_index(drop=True)
    return insertar, pd.DataFrame(cambios), conteo


TABLA_ENVIOS = f"{P}.Mensajeria.Omnic_SMS_Raptor_Envios"


def envios_omnic(client, dias: list) -> pd.DataFrame:
    """Lo enviado por Raptor desde SMS › Enviar de Omnic esos días (services/raptor_sms.py), con el
    formato de Omnic_SMS para emparejar: To, Done_At, Communication_Start_Date, campaña, usuario, Ids, clic."""
    from google.cloud import bigquery
    q = f"""SELECT telefono, fecha_envio, campana, usuario, Id_campana, Id_Mensaje_, clic FROM `{TABLA_ENVIOS}`
            WHERE DATE(fecha_envio) IN UNNEST(@dias) AND enviado"""
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ArrayQueryParameter("dias", "DATE", dias)])
    filas = [dict(r) for r in client.query(q, job_config=cfg).result()]
    df = pd.DataFrame(filas, columns=["telefono", "fecha_envio", "campana", "usuario", "Id_campana",
                                      "Id_Mensaje_", "clic"])
    if df.empty:
        return df
    fecha = pd.to_datetime(df["fecha_envio"])
    df["To"] = df["telefono"].astype("Int64")
    df["Done_At"] = fecha.dt.date
    df["Communication_Start_Date"] = fecha.dt.strftime("%d/%m/%Y %H:%M:%S")
    return df


def _datos_de_omnic(client, filas: pd.DataFrame) -> int:
    """A los SMS de la API enviados desde Omnic les pone la campaña, el usuario, los Ids y el clic
    con que se enviaron (mismo teléfono y día, hora a menos de MARGEN_UNION; el reloj del PC puede
    ir unos segundos distinto al de Raptor). Los demás quedan 'Raptor API AAAA-MM-DD'."""
    api = filas[_es_api(filas)]
    if api.empty:
        return 0
    env = envios_omnic(client, sorted(api["Done_At"].unique()))
    n = 0
    for ia, ie in emparejar(api, env):
        e = env.loc[ie]
        if pd.notna(e["campana"]) and str(e["campana"]).strip():
            filas.at[ia, "Communication_Name"] = str(e["campana"]).strip()
        if pd.notna(e["usuario"]) and str(e["usuario"]).strip():
            filas.at[ia, "User_Name"] = str(e["usuario"]).strip()
        for c in ("Id_campana", "Id_Mensaje_"):
            if pd.notna(e[c]):
                filas.at[ia, c] = e[c]
        if pd.notna(e["clic"]) and bool(e["clic"]):
            filas.at[ia, "Clicks"] = 1.0
        n += 1
    return n


def cargar(client, filas: pd.DataFrame):
    """Agrega las filas a Omnic_SMS con una carga (no consulta, no borra)."""
    from google.cloud import bigquery
    esquema = client.get_table(TABLA).schema
    filas = filas.copy()
    filas["Clicks"] = pd.to_numeric(filas["Clicks"], errors="coerce")
    client.load_table_from_dataframe(
        filas[COLUMNAS], TABLA,
        job_config=bigquery.LoadJobConfig(schema=esquema, write_disposition="WRITE_APPEND")).result()


# ---------------------------------------------------------------- flujo

def _leer_fuente(client, fuente: str, hoy: date, desde: date, hasta: date, archivo: str = None):
    """(filas, conteos) de una fuente."""
    if fuente == "portal":
        d = desde or hoy - timedelta(days=DIAS_ATRAS_PORTAL)
        crudo = pd.read_csv(archivo, dtype=str, encoding="utf-8-sig") if archivo else descargar_portal(d, hasta)
        filas, r = transformar_portal(crudo, hoy)
    else:
        if desde is None:
            ultimo = ultimo_dia_api(client)
            d = min(hoy - timedelta(days=DIAS_ATRAS_API), ultimo) if ultimo else INICIO
        else:
            d = desde
        filas, r = transformar_api(descargar_api(d, hasta), hoy)
    r.update(desde=str(d), hasta=str(hasta))
    return filas, r


def _tomar_candado_copias(client) -> str:
    """Anota en el control de Omnic_SMS que esta copia está cargando Raptor y devuelve la marca.
    Lanza sms_omnic.Ocupado si otra copia ya lo anotó (y no ha vencido) o lo anotó al mismo tiempo (etag)."""
    import socket
    import sms_omnic as so
    tabla = client.get_table(TABLA)
    registro = so.leer_registro(tabla)
    otro = registro.get(CLAVE_CANDADO) or {}
    ahora = datetime.now(_COLOMBIA)
    if otro:
        try:
            desde = datetime.fromisoformat(otro["desde"])
        except (KeyError, TypeError, ValueError):
            desde = None
        if desde and ahora - desde < CANDADO_VENCE:
            raise so.Ocupado(f"Otra copia de Omnic ({otro.get('pc', '?')}) está cargando Raptor desde las "
                             f"{desde.astimezone(_COLOMBIA):%H:%M}; se intenta en la próxima corrida.")
        log.warning(f"Raptor: se ignora un aviso de carga vencido de otra copia ({otro})")
    marca = uuid4().hex
    registro[CLAVE_CANDADO] = {"id": marca, "pc": socket.gethostname(), "desde": ahora.isoformat(timespec="seconds")}
    so._guardar(client, tabla, registro)    # etag: si otra copia cambió el control al mismo tiempo → Ocupado
    return marca


def _soltar_candado_copias(client, marca: str):
    """Quita el aviso de carga si sigue siendo el de esta copia (relee el control: otro pudo cambiarlo)."""
    import sms_omnic as so
    for _ in range(5):
        tabla = client.get_table(TABLA)
        registro = so.leer_registro(tabla)
        if (registro.get(CLAVE_CANDADO) or {}).get("id") != marca:
            return
        registro.pop(CLAVE_CANDADO)
        try:
            so._guardar(client, tabla, registro)
            return
        except so.Ocupado:
            time.sleep(2)
    log.warning(f"Raptor: no se pudo quitar el aviso de carga de Omnic_SMS; vence solo en {CANDADO_VENCE}.")


def correr(client, hoy: date, seco: bool = False, desde: date = None, hasta: date = None,
           fuentes=FUENTES, archivo: str = None):
    """Todo el flujo, con el candado entre copias de Omnic (si otra copia está cargando, lanza
    sms_omnic.Ocupado sin leer ni cargar nada). Devuelve los conteos y avisos. Si una fuente falla,
    carga la otra y avisa; si fallan todas, levanta el error."""
    import modo_prueba
    marca = None
    if not seco and not modo_prueba.es_copia_prueba():   # --seco y la copia de prueba no escriben en BigQuery
        marca = _tomar_candado_copias(client)
    try:
        return _correr(client, hoy, seco, desde, hasta, fuentes, archivo)
    finally:
        if marca:
            _soltar_candado_copias(client, marca)


def _correr(client, hoy: date, seco: bool, desde: date, hasta: date, fuentes, archivo: str):
    import modo_prueba
    t0 = time.time()
    hasta = hasta or hoy
    r = {"avisos": []}
    with _candado:
        partes, errores = [], []
        for fuente in fuentes:
            try:
                f, conteo = _leer_fuente(client, fuente, hoy, desde, hasta, archivo if fuente == "portal" else None)
                r[fuente] = conteo
                partes.append(f)
            except Exception as e:
                log.exception(f"Raptor {fuente}: no se pudo leer")
                errores.append(e)
                r["avisos"].append(f"No se pudo leer la fuente {fuente} de Raptor: {e}")
        if errores and len(errores) == len(fuentes):
            raise errores[0]
        filas = pd.concat([p for p in partes if not p.empty], ignore_index=True) if any(
            not p.empty for p in partes) else pd.DataFrame(columns=COLUMNAS)
        filas = filas.drop_duplicates(LLAVE)
        if filas.empty:
            r.update(nuevos=0, ya_estaban=0, segundos=round(time.time() - t0, 1))
            return r
        dias = sorted(filas["Done_At"].unique())
        cargados = registrados(client, dias)
        existentes = set(zip(cargados["To"].astype(int), cargados["Communication_Start_Date"],
                             cargados["Communication_Name"]))
        # un SMS de la API ya cargado se reconoce por teléfono + hora: su nombre pudo cambiar a la
        # campaña con que se envió desde Omnic (ver _datos_de_omnic)
        api_c = cargados[cargados["Traffic_Source"] == FUENTE_API]
        existentes_api = set(zip(api_c["To"].astype(int), api_c["Communication_Start_Date"]))
        llave = list(zip(filas["To"].astype(int), filas["Communication_Start_Date"], filas["Communication_Name"]))
        nuevo = pd.Series([(k[:2] not in existentes_api) if a else (k not in existentes)
                           for k, a in zip(llave, _es_api(filas))], index=filas.index)
        filas = filas[nuevo].copy()
        if not filas.empty:
            r["api_con_datos_de_omnic"] = _datos_de_omnic(client, filas)
        r["ya_estaban"] = int((~nuevo).sum())
        if filas.empty:
            r.update(nuevos=0, segundos=round(time.time() - t0, 1))
            return r

        es_api = _es_api(filas)
        nombres = sorted(filas.loc[~es_api, "Communication_Name"].unique())
        if nombres:
            ids = ids_por_campana(client, nombres, hoy)
            filas.loc[~es_api, "Id_campana"] = filas.loc[~es_api, "Communication_Name"].map(
                lambda n: ids.get(n, (pd.NA, pd.NA))[0])
            filas.loc[~es_api, "Id_Mensaje_"] = filas.loc[~es_api, "Communication_Name"].map(
                lambda n: ids.get(n, (pd.NA, pd.NA))[1])
            sin_id = [n for n in nombres if n not in ids]
            if sin_id:
                r["avisos"].append(f"Campañas del portal sin Id_campana / Id_Mensaje_ (nombre nuevo): {sin_id}")

        # el mismo SMS en las dos fuentes queda en UNA fila (ver planear)
        filas, cambios, union = planear(filas, cargados)
        r.update(union)
        es_api = _es_api(filas)
        r["nuevos"] = len(filas)
        r["nuevos_portal"] = int((~es_api).sum())
        r["nuevos_api"] = int(es_api.sum())
        r["nuevos_por_dia"] = {str(k): int(v) for k, v in filas.groupby("Done_At").size().items()}
        if not seco and not cambios.empty:
            if modo_prueba.es_copia_prueba():
                raise modo_prueba.AccionBloqueadaEnCopia("La copia de prueba no escribe en BigQuery.")
            r["filas_unidas_en_tabla"] = aplicar_cambios(client, cambios)
        if filas.empty:
            r["segundos"] = round(time.time() - t0, 1)
            return r

        if seco and modo_prueba.es_copia_prueba():
            r["avisos"].append("Copia de prueba: no se buscó cliente ni operador (necesitan tablas de paso).")
        else:
            tel10 = filas["To"].astype(str).str[-10:]
            mapa = clientes_por_telefono(client, tel10.tolist())
            filas["Contacto__c"] = tel10.map(mapa)
            bancos = bancos_por_cliente(client, filas["Contacto__c"].dropna().unique().tolist())
            filas["Nombre_Banco"] = filas["Contacto__c"].map(bancos)
            redes = operador_por_telefono(client, filas["To"].tolist(), hoy)
            filas["Network_Name"] = filas["To"].map(lambda t: redes.get(int(t), pd.NA))
            segs = segmento_por_telefono(client, filas, hoy)
            filas["Segmento"] = [segs.get((int(t), d), pd.NA) for t, d in zip(filas["To"], filas["Done_At"])]
        r["nuevos_con_cliente"] = int(filas["Contacto__c"].notna().sum())
        r["nuevos_con_operador"] = int(filas["Network_Name"].notna().sum())
        r["nuevos_con_segmento"] = int(filas["Segmento"].notna().sum())
        r["nuevos_con_banco"] = int(filas["Nombre_Banco"].notna().sum())
        r["nuevos_con_id"] = int(filas["Id_Mensaje_"].notna().sum())

        if not seco:
            if modo_prueba.es_copia_prueba():
                raise modo_prueba.AccionBloqueadaEnCopia("La copia de prueba no escribe en BigQuery.")
            cargar(client, filas)
        r["segundos"] = round(time.time() - t0, 1)
        return r


if __name__ == "__main__":
    import sys
    import pytz
    from conexion_bigquery import get_bigquery_client
    argv = sys.argv[1:]
    def valor(nombre):
        return argv[argv.index(nombre) + 1] if nombre in argv else None
    hoy_co = datetime.now(pytz.timezone("America/Bogota")).date()
    for opcion, funcion, que in [("--completar-operador", completar_operador, "operador"),
                                 ("--completar-segmento", completar_segmento, "segmento"),
                                 ("--completar-banco", completar_banco, "banco"),
                                 ("--completar-cliente", completar_cliente, "cliente")]:
        if opcion in argv:
            if "--seco" in argv:
                print(f"Leería {funcion(get_bigquery_client(), hoy_co, seco=True)} GB. No se cambió nada.")
                sys.exit(0)
            import modo_prueba
            if modo_prueba.es_copia_prueba():
                raise modo_prueba.AccionBloqueadaEnCopia("La copia de prueba no escribe en BigQuery.")
            n = funcion(get_bigquery_client(), hoy_co)
            print(f"SMS de Raptor con {que} completado: {n:,}".replace(",", "."))
            sys.exit(0)
    d, h, solo = valor("--desde"), valor("--hasta"), valor("--solo")
    if solo and solo not in FUENTES:
        sys.exit(f"--solo debe ser una de {FUENTES}")
    import sms_omnic
    try:
        res = correr(get_bigquery_client(), hoy_co, seco="--seco" in argv,
                     desde=date.fromisoformat(d) if d else None, hasta=date.fromisoformat(h) if h else None,
                     fuentes=(solo,) if solo else FUENTES, archivo=valor("--archivo"))
    except sms_omnic.Ocupado as e:
        sys.exit(str(e))
    for aviso in res.pop("avisos", []):
        print("AVISO:", aviso)
    print(res)
    print("Modo --seco: no se cargó nada." if "--seco" in argv else "Listo.")
