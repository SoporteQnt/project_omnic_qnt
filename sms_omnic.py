"""
sms_omnic.py - Copia diaria de Mensajeria.Mensajeria_SMS a Mensajeria.Omnic_SMS (jtortiz 05/11/2026).

Mensajeria.Omnic_SMS es UNA sola tabla con los SMS de las dos plataformas:
  - COCOM: copia de Mensajeria.Mensajeria_SMS (lo que sube el Colab cada mañana).
  - Raptor: Traffic_Source = 'RAPTOR PORTAL' (informe del portal) o 'RAPTOR API' (detalle de la API), sms_raptor.py.
  - COCOM por la API de Infobip (días sin Colab, desde el 05/12/2026): Traffic_Source = 'COCOM API' /
    'COCOM PORTAL', sms_cocom_api.py. Entran de inmediato y no cuentan como Colab.
    REEMPLAZO (jtortiz 15/12/2026: «de la API se copia de inmediato a Omnic y, cuando el Colab traiga
    los SMS, se reemplaza con el Colab, que trae los clics»): el Colab trae TODO lo de la cuenta, también
    lo enviado por la API (Traffic_Source 'API'; validado: mismos SMS por día). Cuando el Colab trae un
    día completo (al menos UMBRAL_COLAB de los SMS de la API), en ese día: 1) se copia el Colab;
    2) a sus SMS 'API' (el Colab no les trae cliente, campaña, usuario ni hora) se les pasan esos datos
    del mismo SMS 'COCOM API' (mismo teléfono y día, uno de cada lado); 3) se borran las filas
    'COCOM API' / 'COCOM PORTAL' de ese día. Es lo ÚNICO que esta copia borra. Si el Colab trae menos,
    se espera y se avisa. Un día con API y sin Colab se sigue revisando DIAS_REEMPLAZO días.
Mismas 26 columnas que Mensajeria_SMS, partida por Done_At. Se creó el 05/11/2026 con una copia
completa de Mensajeria_SMS más los SMS de Raptor; desde el 09/11/2026 solo guarda desde el 01/09/2026
(lo anterior sigue en Mensajeria_SMS).

Regla: la parte COCOM de cada día de Omnic_SMS debe tener lo mismo que ese día de Mensajeria_SMS.
Ni de más (repetidos) ni de menos (faltantes). La copia nunca borra nada del Colab ni de Raptor (solo
las filas de la API de un día que el Colab ya trajo completo, ver REEMPLAZO). Cada corrida revisa los
días desde el último día ya verificado (o los últimos DIAS_ATRAS, si es más atrás):
  - filas de Mensajeria_SMS del día: metadatos de la partición (no cuesta);
  - filas COCOM de Omnic_SMS del día: una consulta de la columna Traffic_Source de esas
    particiones (unos MB);
  - día que falta entero → copia de partición (trabajo de COPIA: no cuesta lectura, agrega);
  - día al que le faltan algunas filas (el Colab subió más después) → agrega SOLO las que
    faltan: compara fila completa (TO_JSON_STRING) con conteo, así una fila que el Colab
    repitió también se repite aquí, igual que en la fuente. Lee esa partición de las dos
    tablas (~0,5 GB), solo cuando pasa;
  - día con MÁS filas COCOM que Mensajeria_SMS → solo avisa (alguien borró en la fuente).
  - Dos copias de Omnic no copian a la vez: antes de escribir se anota "copiando" en la
    descripción de la tabla con su etag; si otra la cambió, BigQuery lo rechaza y esta espera
    a la próxima corrida. No editar a mano esa descripción.
  - No escribe en modo copia de prueba (modo_prueba), salvo --seco.

CLI: python sms_omnic.py [--seco]
Job: sms_omnic_diario en app.py (cada hora al minuto 20, 7–21 h).
"""

import json
import logging
import threading
import time
from datetime import date, timedelta

P = "capable-arbor-209819"
FUENTE = f"{P}.Mensajeria.Mensajeria_SMS"
TABLA = f"{P}.Mensajeria.Omnic_SMS"
RAPTOR = "('RAPTOR PORTAL', 'RAPTOR API')"   # Traffic_Source de Raptor (= sms_raptor.EN_RAPTOR), para SQL
COCOM_API = "('COCOM API', 'COCOM PORTAL')"   # COCOM desde la API de Infobip (= sms_cocom_api.EN_COCOM_API)
NO_COLAB = "('RAPTOR PORTAL', 'RAPTOR API', 'COCOM API', 'COCOM PORTAL')"   # lo que NO viene del Colab
DIAS_ATRAS = 10          # días recientes que siempre se vuelven a revisar
DIAS_REEMPLAZO = 60      # un día con SMS de la API y sin Colab se sigue revisando hasta 60 días (Colab tardío)
UMBRAL_COLAB = 0.99      # el Colab reemplaza la API solo si trae al menos el 99 % de sus SMS (el reporte
                         # puede dejar por fuera unos pocos, p. ej. 29 Expired el 06/11/2026)
CLAVE_API = "cocom_api_cargando"   # candado de sms_cocom_api en el control
INICIO_REGISTRO = "control: "
DESCRIPCION = ("SMS de COCOM (copia diaria de Mensajeria.Mensajeria_SMS) y de Raptor (Traffic_Source = "
               "'RAPTOR PORTAL' / 'RAPTOR API'), mismas columnas que Mensajeria_SMS. Copia: sms_omnic.py. No editar el control.")

_candado = threading.Lock()
log = logging.getLogger(__name__)


class Ocupado(RuntimeError):
    """Otra copia de Omnic está escribiendo en este momento."""


def _particion(dia: date) -> str:
    return dia.strftime("%Y%m%d")


def filas_dia(client, tabla: str, dia: date) -> int:
    """Filas de una partición. Solo metadatos: no cuesta consulta."""
    from google.api_core.exceptions import NotFound
    try:
        return client.get_table(f"{tabla}${_particion(dia)}").num_rows or 0
    except NotFound:
        return 0


def cocom_en_omnic(client, desde: date, hasta: date) -> dict:
    """{día: filas que NO son de Raptor} en Omnic_SMS. Lee solo Traffic_Source de esas particiones."""
    from google.cloud import bigquery
    q = f"""SELECT Done_At AS d, COUNTIF(IFNULL(Traffic_Source, '') NOT IN {NO_COLAB}) AS n
            FROM `{TABLA}` WHERE Done_At BETWEEN @desde AND @hasta GROUP BY 1"""
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter("desde", "DATE", desde),
                                                    bigquery.ScalarQueryParameter("hasta", "DATE", hasta)])
    return {r.d: r.n for r in client.query(q, job_config=cfg).result()}


def api_en_omnic(client, desde: date, hasta: date) -> dict:
    """{día: filas de COCOM cargadas por la API de Infobip (sms_cocom_api)} en Omnic_SMS."""
    from google.cloud import bigquery
    q = f"""SELECT Done_At AS d, COUNT(*) AS n FROM `{TABLA}`
            WHERE Done_At BETWEEN @desde AND @hasta AND Traffic_Source IN {COCOM_API} GROUP BY 1"""
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter("desde", "DATE", desde),
                                                    bigquery.ScalarQueryParameter("hasta", "DATE", hasta)])
    return {r.d: r.n for r in client.query(q, job_config=cfg).result()}


def leer_registro(tabla) -> dict:
    texto = tabla.description or ""
    if INICIO_REGISTRO not in texto:
        return {}
    try:
        return json.loads(texto.split(INICIO_REGISTRO, 1)[1])
    except ValueError:
        return {}


def _guardar(client, tabla, registro: dict):
    """Escribe el registro en la descripción. Falla si otro cambió la tabla (etag)."""
    from google.api_core.exceptions import PreconditionFailed
    registro.pop("dias", None)                      # formato viejo: ya no se usa
    tabla.description = f"{DESCRIPCION}\n{INICIO_REGISTRO}{json.dumps(registro, sort_keys=True)}"
    try:
        return client.update_table(tabla, ["description"])   # manda el etag: If-Match
    except PreconditionFailed as e:
        raise Ocupado("Otra copia de Omnic cambió Omnic_SMS al mismo tiempo; se intenta en la próxima corrida.") from e


CLAVES_AJENAS = ("raptor_cargando", "cocom_api_cargando")   # del control: candados de sms_raptor y sms_cocom_api


def _con_claves_ajenas(registro: dict, actual: dict):
    """Toma del control actual las claves de sms_raptor: el registro se leyó antes de la copia y, si
    se guardara tal cual, borraría o reviviría el aviso de carga de Raptor puesto mientras tanto."""
    for k in CLAVES_AJENAS:
        if k in actual:
            registro[k] = actual[k]
        else:
            registro.pop(k, None)


def sql_faltantes(dia: date) -> str:
    """Las filas de Mensajeria_SMS del día que faltan en la parte COCOM de Omnic_SMS (con su conteo)."""
    d = dia.isoformat()
    return f"""
INSERT INTO `{TABLA}`
WITH s AS (
  SELECT x.*, TO_JSON_STRING(x) AS h, ROW_NUMBER() OVER (PARTITION BY TO_JSON_STRING(x)) AS k
  FROM `{FUENTE}` x WHERE x.Done_At = '{d}'
),
t AS (
  SELECT TO_JSON_STRING(y) AS h, COUNT(*) AS c
  FROM `{TABLA}` y WHERE y.Done_At = '{d}' AND IFNULL(y.Traffic_Source, '') NOT IN {NO_COLAB}
  GROUP BY 1
)
SELECT s.* EXCEPT (h, k) FROM s LEFT JOIN t USING (h) WHERE s.k > IFNULL(t.c, 0)"""


def revisar(client, registro: dict, hoy: date) -> list:
    """[(día, filas en Mensajeria_SMS, filas COCOM en Omnic_SMS)] de los días a revisar."""
    desde = hoy - timedelta(days=DIAS_ATRAS)
    if registro.get("hasta"):
        desde = min(desde, date.fromisoformat(registro["hasta"]) + timedelta(days=1))
    omnic = cocom_en_omnic(client, desde, hoy)
    dias, d = [], desde
    while d <= hoy:
        dias.append((d, filas_dia(client, FUENTE, d), omnic.get(d, 0)))
        d += timedelta(days=1)
    return dias


def _api_ocupada(registro: dict) -> str:
    """Aviso si sms_cocom_api está cargando ahora (su candado en el control, sin vencer); si no, ""."""
    from datetime import datetime, timezone
    otro = registro.get(CLAVE_API) or {}
    try:
        desde = datetime.fromisoformat(otro["desde"])
    except (KeyError, TypeError, ValueError):
        return ""
    if datetime.now(timezone.utc) - desde < timedelta(minutes=60):
        return f"La carga de COCOM por la API está escribiendo (desde {otro['desde']}); se intenta en la próxima corrida."
    return ""


def sql_completar_api(dia: date) -> str:
    """UPDATE: a los SMS 'API' del Colab de ese día (enviados desde Omnic; el Colab no les trae cliente,
    campaña, usuario ni hora) les pasa esos datos del mismo SMS 'COCOM API'. Mismo SMS = mismo teléfono y
    día, cuando hay UNO de cada lado (si un teléfono tuvo dos ese día no se sabe cuál es cuál: se dejan)."""
    d = dia.isoformat()
    return f"""
UPDATE `{TABLA}` t SET
  Contacto__c = COALESCE(NULLIF(t.Contacto__c, ''), s.Contacto__c),
  Communication_Name = COALESCE(NULLIF(t.Communication_Name, ''), s.Communication_Name),
  Communication_Start_Date = COALESCE(NULLIF(t.Communication_Start_Date, ''), s.Communication_Start_Date),
  User_Name = COALESCE(NULLIF(t.User_Name, ''), s.User_Name),
  Id_Mensaje_ = COALESCE(NULLIF(t.Id_Mensaje_, ''), s.Id_Mensaje_),
  Nombre_Banco = COALESCE(NULLIF(t.Nombre_Banco, ''), s.Nombre_Banco)
FROM (
  SELECT `To`, ANY_VALUE(Contacto__c) AS Contacto__c, ANY_VALUE(Communication_Name) AS Communication_Name,
         ANY_VALUE(Communication_Start_Date) AS Communication_Start_Date, ANY_VALUE(User_Name) AS User_Name,
         ANY_VALUE(Id_Mensaje_) AS Id_Mensaje_, ANY_VALUE(Nombre_Banco) AS Nombre_Banco
  FROM `{TABLA}` WHERE Done_At = '{d}' AND Traffic_Source = 'COCOM API' AND `To` IS NOT NULL
  GROUP BY `To` HAVING COUNT(*) = 1) s
WHERE t.Done_At = '{d}' AND t.Traffic_Source = 'API' AND t.`To` = s.`To`
  AND t.`To` IN (SELECT `To` FROM `{TABLA}` WHERE Done_At = '{d}' AND Traffic_Source = 'API'
                 GROUP BY 1 HAVING COUNT(*) = 1)"""


def sql_borrar_api(dia: date) -> str:
    return f"DELETE FROM `{TABLA}` WHERE Done_At = '{dia.isoformat()}' AND Traffic_Source IN {COCOM_API}"


def copiar(client, hoy: date, seco: bool = False) -> dict:
    """Pone al día la parte COCOM de Omnic_SMS y reemplaza por el Colab lo de la API de los días que el
    Colab ya trajo completos. Devuelve {copiados, completados, reemplazados, avisos, por_hacer, segundos}."""
    import modo_prueba
    from google.cloud import bigquery
    t0 = time.time()
    with _candado:
        tabla = client.get_table(TABLA)
        registro = leer_registro(tabla)
        if registro.get("copiando"):
            return {"copiados": {}, "completados": {}, "reemplazados": {}, "segundos": 0, "avisos": [
                f"Quedó a medias la copia del {registro['copiando']} (se cortó el proceso). Revisar a mano ese "
                f"día (python sms_omnic.py --seco) y quitar 'copiando' del control; mientras, no se copia nada."]}
        ocupada = _api_ocupada(registro)
        if ocupada and not seco:
            raise Ocupado(ocupada)
        dias = revisar(client, registro, hoy)
        dias_api = api_en_omnic(client, dias[0][0], hoy) if dias else {}
        resultado = {"copiados": {}, "completados": {}, "reemplazados": {}, "avisos": [], "por_hacer": {}}
        for d, fuente, omnic in dias:
            api, k = dias_api.get(d, 0), d.isoformat()
            if omnic > fuente:
                resultado["avisos"].append(f"{d}: Omnic_SMS tiene {omnic:,} filas de COCOM y Mensajeria_SMS "
                                           f"{fuente:,}; no se borra nada (revisar a mano).")
                continue
            if api and fuente and fuente < api * UMBRAL_COLAB:
                resultado["avisos"].append(f"{k}: el Colab trae {fuente:,} SMS y la API {api:,}; se espera a que "
                                           f"el Colab traiga el día completo para reemplazar lo de la API.")
                continue
            if omnic < fuente or (api and fuente):
                resultado["por_hacer"][k] = {"fuente": fuente, "en_omnic": omnic, "api_a_reemplazar": api}
        if seco or not resultado["por_hacer"]:
            if not seco:
                _actualizar_hasta(client, tabla, registro, dias, hoy, dias_api)
            resultado["segundos"] = round(time.time() - t0, 1)
            return resultado
        if modo_prueba.es_copia_prueba():
            raise modo_prueba.AccionBloqueadaEnCopia("La copia de prueba no escribe en BigQuery.")

        for d, fuente, omnic in dias:
            k = d.isoformat()
            if k not in resultado["por_hacer"]:
                continue
            registro["copiando"] = k
            tabla = _guardar(client, tabla, registro)        # candado entre copias de Omnic
            try:
                if omnic == 0:                               # el día entero: copia gratis
                    client.copy_table(f"{FUENTE}${_particion(d)}", f"{TABLA}${_particion(d)}",
                                      job_config=bigquery.CopyJobConfig(write_disposition="WRITE_APPEND")).result()
                    resultado["copiados"][k] = fuente
                elif omnic < fuente:                         # solo las filas que faltan
                    job = client.query(sql_faltantes(d))
                    job.result()
                    resultado["completados"][k] = job.num_dml_affected_rows or 0
                # REEMPLAZO: con el Colab completo, sus SMS 'API' toman los datos de la API y se borra lo de la API.
                if dias_api.get(d) and cocom_en_omnic(client, d, d).get(d, 0) >= fuente:
                    client.query(sql_completar_api(d)).result()
                    job = client.query(sql_borrar_api(d))
                    job.result()
                    resultado["reemplazados"][k] = job.num_dml_affected_rows or 0
            finally:
                registro.pop("copiando", None)
                tabla = client.get_table(TABLA)
                _con_claves_ajenas(registro, leer_registro(tabla))
                tabla = _guardar(client, tabla, registro)
        dias = revisar(client, registro, hoy)
        _actualizar_hasta(client, tabla, registro, dias, hoy,
                          api_en_omnic(client, dias[0][0], hoy) if dias else {})
        resultado["segundos"] = round(time.time() - t0, 1)
        return resultado


def _actualizar_hasta(client, tabla, registro, dias, hoy, dias_api=None):
    """'hasta' = último día viejo (antes de la ventana reciente) que ya cuadra, sin huecos antes. Un día
    con SMS de la API que espera al Colab no cuenta como listo hasta que pasen DIAS_REEMPLAZO días."""
    limite = hoy - timedelta(days=DIAS_ATRAS)
    limite_api = hoy - timedelta(days=DIAS_REEMPLAZO)
    hasta = registro.get("hasta")
    for d, fuente, omnic in dias:
        if d > limite or omnic != fuente:
            break
        if (dias_api or {}).get(d) and d > limite_api:
            break
        hasta = d.isoformat()
    if hasta and hasta != registro.get("hasta"):
        registro["hasta"] = hasta
        _guardar(client, tabla, registro)


if __name__ == "__main__":
    import sys
    import pytz
    from datetime import datetime
    from conexion_bigquery import get_bigquery_client
    hoy = datetime.now(pytz.timezone("America/Bogota")).date()
    r = copiar(get_bigquery_client(), hoy, seco="--seco" in sys.argv)
    for aviso in r["avisos"]:
        print("AVISO:", aviso)
    if "--seco" in sys.argv:
        print("Por completar (--seco, no se escribió nada):", r.get("por_hacer") or "nada")
    else:
        print("Días copiados:", r["copiados"] or "ninguno", "| Filas completadas:", r["completados"] or "ninguna",
              f"({r['segundos']} s)")
