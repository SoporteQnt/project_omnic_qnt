"""
sms_cocom_api.py — Agrega a Mensajeria.Omnic_SMS los SMS de COCOM que trae la API de Infobip
(Temporal.SmsInfobip), para los días que no tiene el Colab (jtortiz 15/12/2026: «mi compañera renunció,
toca solo por la API por el momento; que funcione de los dos, del Colab o de la API»).

El Colab (Mensajeria.Mensajeria_SMS → sms_omnic.py) quedó en el 04/12/2026. SmsInfobip es la cuenta
Infobip de QNT completa (portal de COCOM y Omnic), la llena sms_infobip_sync cada 5 min y borra a los
90 días: copiarla a Omnic_SMS la deja para siempre y la ven todos los que leen Omnic_SMS.
Validado 15/12/2026: del 24/11 al 04/12, los message_id distintos de SmsInfobip de cada día = los SMS
del Colab, y los estados cuadran uno a uno.

Reglas:
  - Un SMS = un message_id. SmsInfobip trae filas repetidas del mismo message_id: se toma la más
    reciente (estado actualizado). Nunca entra dos veces: el message_id queda en Id_Mensaje_ y un
    message_id que ya está en Omnic_SMS no se vuelve a agregar. El mismo teléfono a otra hora es otro SMS.
  - Solo días SIN Colab: si Omnic_SMS ya tiene COCOM del Colab ese día, no se toca (no se mezcla).
  - Cuando el Colab traiga el día, sms_omnic lo REEMPLAZA (jtortiz 15/12/2026): copia el Colab (que trae
    los clics y también lo enviado por la API, como 'API'), les pasa a esos SMS 'API' cliente, campaña,
    usuario y hora de las filas 'COCOM API', y borra las filas 'COCOM API' / 'COCOM PORTAL' de ese día.
    Mientras sms_omnic copia ("copiando" en el control), esta carga no escribe.
  - Estado final (Delivered, Undeliverable, Expired, Rejected) o, si sigue pendiente después de
    DIAS_ESPERA días, entra como 'Pending'. Una vez cargado no se actualiza (nunca cambia ni borra filas).
  - Traffic_Source: 'COCOM API' si salió desde Omnic (su message_id está en Temporal.SmsLog: trae
    campaña y usuario), 'COCOM PORTAL' lo demás (Communication_Name 'Portal COCOM · lote <bulk_id>',
    User_Name 'Portal COCOM'). Ninguna fuente de Raptor ni del Colab usa esos nombres.
  - Contacto__c: el teléfono en la intradía de HOY (misma regla de sms_raptor: Telefono_1 … Todos_telefonos);
    Nombre_Banco: Entidad_principal sin sufijo. Network_Name: el operador de Infobip con el nombre del Colab.
  - Sin clics (los logs de Infobip no los traen) ni Segmento / Id_campana.
  - Candado entre copias de Omnic: clave CLAVE_CANDADO en el control de Omnic_SMS (como sms_raptor).
  - No escribe en modo copia de prueba (modo_prueba), salvo --seco.

CLI:
  python sms_cocom_api.py --seco                                   # cuántos SMS agregaría por día (no escribe)
  python sms_cocom_api.py                                          # agrega los de los últimos DIAS_ATRAS días
  python sms_cocom_api.py --desde 2026-12-05 [--hasta AAAA-MM-DD] [--seco]
Job: NINGUNO todavía (jtortiz 15/12/2026: «no aún, esperemos que resuelvan lo de SMS»). Para prenderlo,
  registrar en app.py una tarea cada hora que llame correr() (como sms_raptor_programado) y cargar antes
  lo atrasado con --desde 2026-12-05.
"""

import logging
import socket
import time
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

P = "capable-arbor-209819"
TABLA = f"{P}.Mensajeria.Omnic_SMS"
INFOBIP = f"{P}.Temporal.SmsInfobip"
SMS_LOG = f"{P}.Temporal.SmsLog"
INTRADIA = f"{P}.Campanas.Campanas_intradia"
TZ = "America/Bogota"
FUENTE_OMNIC = "COCOM API"
FUENTE_PORTAL = "COCOM PORTAL"
EN_COCOM_API = f"('{FUENTE_OMNIC}', '{FUENTE_PORTAL}')"     # para SQL (= sms_omnic.COCOM_API)
PORTAL = "Portal COCOM"
INICIO = date(2026, 12, 5)      # primer día sin Colab (Mensajeria_SMS llega hasta el 04/12/2026)
DIAS_ATRAS = 3                  # cada corrida revisa hoy y los 3 días anteriores (estados que tardan)
DIAS_ESPERA = 2                 # un SMS sin estado final más viejo que esto entra como 'Pending'
FINALES = ("DELIVERED", "UNDELIVERABLE", "EXPIRED", "REJECTED")
# Operador de Infobip → Network_Name como lo trae el Colab (validado 04/12/2026: mismos conteos).
REDES = {
    "Claro": "Claro (Comcel - Comunicacion Celular S.A.)",
    "Tigo/Une": "Tigo (Colombia Movil S.A.)",
    "Movistar": "Movistar (Telefonica Moviles Colombia S.A.)",
    "WOM": "WOM (Partners Telecom Colombia SAS)",
    "Virgin": "Virgin Mobile (Movistar MVNO)",
    "732187": "ETB (Tigo MVNO)",
    "732999": "Exito (Tigo MVNO)",
}
COLUMNAS = [
    "Contacto__c", "Traffic_Source", "Communication_Name", "Communication_Start_Date", "From", "To",
    "Network_Name", "Status", "Done_At", "Text", "Message_Length", "Messages_Count", "User_Name", "Clicks",
    "Data_Payload", "Segmento", "Id_campana", "Id_Mensaje_", "Nombre_Banco", "fecha_localizacion",
    "fecha_acuerdo", "fecha_pago", "saldo_capital", "valor_pago", "valor_acuerdo", "DESCRIPCION_CAMPANA",
]

CLAVE_CANDADO = "cocom_api_cargando"
CANDADO_VENCE = timedelta(minutes=60)
_COLOMBIA = timezone(timedelta(hours=-5))
log = logging.getLogger(__name__)


def _red_sql() -> str:
    casos = " ".join(f"WHEN '{k}' THEN '{v}'" for k, v in REDES.items())
    return f"CASE n.operador {casos} ELSE n.operador END"


def sql_nuevos() -> str:
    """SELECT de las filas (columnas de Omnic_SMS) que faltan, para @desde–@hasta. Parámetros:
    @desde, @hasta (DATE) y @limite_pendiente (TIMESTAMP: antes de esto un pendiente entra como Pending)."""
    import sms_omnic as so
    import sms_raptor as sr
    tel = sr._sql_cliente_por_telefono("SELECT tel FROM tels")
    return f"""
WITH colab AS (   -- días que ya tienen COCOM del Colab: no se tocan
  SELECT DISTINCT Done_At AS dia FROM `{TABLA}`
  WHERE Done_At BETWEEN @desde AND @hasta AND IFNULL(Traffic_Source, '') NOT IN {so.NO_COLAB}),
ya AS (           -- message_id ya cargados por la API
  SELECT DISTINCT Id_Mensaje_ AS message_id FROM `{TABLA}`
  WHERE Done_At BETWEEN DATE_SUB(@desde, INTERVAL 1 DAY) AND DATE_ADD(@hasta, INTERVAL 1 DAY)
    AND Traffic_Source IN {EN_COCOM_API} AND Id_Mensaje_ IS NOT NULL),
api AS (          -- un SMS por message_id: la fila más reciente (estado al día)
  SELECT message_id,
         ARRAY_AGG(STRUCT(bulk_id, sender, destino, sent_at, operador, estado, texto, partes)
                   ORDER BY fecha_actualizacion DESC LIMIT 1)[OFFSET(0)] AS s
  FROM `{INFOBIP}`
  WHERE sent_at >= TIMESTAMP(@desde, '{TZ}') AND sent_at < TIMESTAMP(DATE_ADD(@hasta, INTERVAL 1 DAY), '{TZ}')
  GROUP BY 1),
n AS (
  SELECT message_id, s.* FROM api
  WHERE DATE(s.sent_at, '{TZ}') NOT IN (SELECT dia FROM colab)
    AND message_id NOT IN (SELECT message_id FROM ya)
    AND (s.estado IN UNNEST({list(FINALES)}) OR s.sent_at < @limite_pendiente)),
lg AS (           -- lo que salió desde Omnic: campaña y usuario
  SELECT message_id, ANY_VALUE(NULLIF(TRIM(campana), '')) AS campana, ANY_VALUE(NULLIF(TRIM(usuario), '')) AS usuario
  FROM `{SMS_LOG}` WHERE message_id IN (SELECT message_id FROM n) GROUP BY 1),
tels AS (SELECT DISTINCT RIGHT(destino, 10) AS tel FROM n WHERE destino IS NOT NULL),
cli AS ({tel}),
banco AS (
  SELECT i.Contacto__c, ANY_VALUE({sr.SQL_BANCO}) AS banco FROM `{INTRADIA}` i
  WHERE i.Contacto__c IN (SELECT c.cli FROM cli c WHERE c.cli IS NOT NULL) GROUP BY 1)
SELECT
  c.cli AS Contacto__c,
  IF(lg.message_id IS NOT NULL, '{FUENTE_OMNIC}', '{FUENTE_PORTAL}') AS Traffic_Source,
  COALESCE(lg.campana, CONCAT('{PORTAL} · lote ', IFNULL(NULLIF(n.bulk_id, ''), 'sin lote'))) AS Communication_Name,
  FORMAT_DATETIME('%d/%m/%Y %H:%M:%S', DATETIME(n.sent_at, '{TZ}')) AS Communication_Start_Date,
  SAFE_CAST(n.sender AS INT64) AS `From`,
  SAFE_CAST(n.destino AS INT64) AS `To`,
  {_red_sql()} AS Network_Name,
  INITCAP(IFNULL(NULLIF(n.estado, ''), 'PENDING')) AS Status,
  DATE(n.sent_at, '{TZ}') AS Done_At,
  n.texto AS Text,
  LENGTH(n.texto) AS Message_Length,
  n.partes AS Messages_Count,
  COALESCE(lg.usuario, '{PORTAL}') AS User_Name,
  CAST(NULL AS FLOAT64) AS Clicks,
  TO_JSON_STRING(STRUCT('API Infobip' AS fuente, n.message_id AS message_id, n.bulk_id AS bulk_id)) AS Data_Payload,
  CAST(NULL AS STRING) AS Segmento,
  CAST(NULL AS STRING) AS Id_campana,
  n.message_id AS Id_Mensaje_,
  b.banco AS Nombre_Banco,
  CAST(NULL AS DATE) AS fecha_localizacion, CAST(NULL AS DATE) AS fecha_acuerdo, CAST(NULL AS DATE) AS fecha_pago,
  CAST(NULL AS INT64) AS saldo_capital, CAST(NULL AS INT64) AS valor_pago, CAST(NULL AS INT64) AS valor_acuerdo,
  CAST(NULL AS STRING) AS DESCRIPCION_CAMPANA
FROM n
LEFT JOIN lg USING (message_id)
LEFT JOIN cli c ON c.tel = RIGHT(n.destino, 10)
LEFT JOIN banco b ON b.Contacto__c = c.cli"""


def _parametros(desde: date, hasta: date, ahora: datetime) -> list:
    from google.cloud import bigquery
    return [bigquery.ScalarQueryParameter("desde", "DATE", desde),
            bigquery.ScalarQueryParameter("hasta", "DATE", hasta),
            bigquery.ScalarQueryParameter("limite_pendiente", "TIMESTAMP", ahora - timedelta(days=DIAS_ESPERA))]


def _tomar_candado(client) -> str:
    """Anota en el control de Omnic_SMS que esta copia está cargando (como sms_raptor). sms_omnic.Ocupado si otra ya."""
    import sms_omnic as so
    tabla = client.get_table(TABLA)
    registro = so.leer_registro(tabla)
    if registro.get("copiando"):
        raise so.Ocupado(f"La copia del Colab (sms_omnic) está escribiendo el {registro['copiando']}; "
                         f"se intenta en la próxima corrida.")
    otro = registro.get(CLAVE_CANDADO) or {}
    ahora = datetime.now(_COLOMBIA)
    if otro:
        try:
            desde = datetime.fromisoformat(otro["desde"])
        except (KeyError, TypeError, ValueError):
            desde = None
        if desde and ahora - desde < CANDADO_VENCE:
            raise so.Ocupado(f"Otra copia de Omnic ({otro.get('pc', '?')}) está cargando COCOM por la API desde "
                             f"las {desde.astimezone(_COLOMBIA):%H:%M}; se intenta en la próxima corrida.")
        log.warning(f"COCOM API: se ignora un aviso de carga vencido de otra copia ({otro})")
    marca = uuid4().hex
    registro[CLAVE_CANDADO] = {"id": marca, "pc": socket.gethostname(), "desde": ahora.isoformat(timespec="seconds")}
    so._guardar(client, tabla, registro)
    return marca


def _soltar_candado(client, marca: str):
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
    log.warning(f"COCOM API: no se pudo quitar el aviso de carga de Omnic_SMS; vence solo en {CANDADO_VENCE}.")


def contar(client, desde: date, hasta: date, ahora: datetime = None) -> dict:
    """En seco: {por_dia: {día: {fuente: n}}, nuevos, con_cliente, gb}. No escribe."""
    from google.cloud import bigquery
    ahora = ahora or datetime.now(timezone.utc)
    q = f"""SELECT Done_At AS d, Traffic_Source AS f, COUNT(*) AS n, COUNTIF(Contacto__c IS NOT NULL) AS cli
            FROM ({sql_nuevos()}) GROUP BY 1, 2 ORDER BY 1, 2"""
    job = client.query(q, job_config=bigquery.QueryJobConfig(query_parameters=_parametros(desde, hasta, ahora)))
    por_dia, nuevos, con_cliente = {}, 0, 0
    for r in job.result():
        por_dia.setdefault(r.d.isoformat(), {})[r.f] = r.n
        nuevos += r.n
        con_cliente += r.cli
    return {"por_dia": por_dia, "nuevos": nuevos, "con_cliente": con_cliente,
            "gb": round((job.total_bytes_billed or job.total_bytes_processed or 0) / 1e9, 2)}


def correr(client, hoy: date, seco: bool = False, desde: date = None, hasta: date = None) -> dict:
    """Agrega los SMS de la API que faltan de desde–hasta (por defecto hoy − DIAS_ATRAS … hoy, no antes
    de INICIO). En seco solo cuenta. Devuelve {nuevos, por_dia, con_cliente, gb, segundos}."""
    import modo_prueba
    from google.cloud import bigquery
    t0 = time.time()
    hasta = hasta or hoy
    desde = max(desde or (hoy - timedelta(days=DIAS_ATRAS)), INICIO)
    if desde > hasta:
        return {"nuevos": 0, "por_dia": {}, "con_cliente": 0, "gb": 0, "segundos": 0}
    if seco:
        r = contar(client, desde, hasta)
        r["segundos"] = round(time.time() - t0, 1)
        return r
    if modo_prueba.es_copia_prueba():
        raise modo_prueba.AccionBloqueadaEnCopia("La copia de prueba no escribe en BigQuery.")
    marca = _tomar_candado(client)
    try:
        ahora = datetime.now(timezone.utc)
        q = f"INSERT INTO `{TABLA}` ({', '.join('`' + c + '`' for c in COLUMNAS)})\n{sql_nuevos()}"
        job = client.query(q, job_config=bigquery.QueryJobConfig(query_parameters=_parametros(desde, hasta, ahora)))
        job.result()
        nuevos = job.num_dml_affected_rows or 0
        gb = round((job.total_bytes_billed or 0) / 1e9, 2)
    finally:
        _soltar_candado(client, marca)
    return {"nuevos": nuevos, "desde": desde.isoformat(), "hasta": hasta.isoformat(), "gb": gb,
            "segundos": round(time.time() - t0, 1)}


if __name__ == "__main__":
    import argparse
    import pytz
    from conexion_bigquery import get_bigquery_client
    ap = argparse.ArgumentParser()
    ap.add_argument("--seco", action="store_true")
    ap.add_argument("--desde")
    ap.add_argument("--hasta")
    a = ap.parse_args()
    hoy = datetime.now(pytz.timezone(TZ)).date()
    r = correr(get_bigquery_client(), hoy, seco=a.seco,
               desde=date.fromisoformat(a.desde) if a.desde else None,
               hasta=date.fromisoformat(a.hasta) if a.hasta else None)
    for k, v in r.items():
        print(f"{k}: {v}")
