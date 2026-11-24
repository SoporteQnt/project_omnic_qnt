"""
sms_omnic.py - Copia diaria de Mensajeria.Mensajeria_SMS a Mensajeria.Omnic_SMS (jtortiz 05/11/2026).

Mensajeria.Omnic_SMS es UNA sola tabla con los SMS de las dos plataformas:
  - COCOM: copia de Mensajeria.Mensajeria_SMS (lo que sube el Colab cada mañana).
  - Raptor: Traffic_Source = 'RAPTOR PORTAL' (informe del portal) o 'RAPTOR API' (detalle de la API), sms_raptor.py.
Mismas 26 columnas que Mensajeria_SMS, partida por Done_At. Se creó el 05/11/2026 con una copia
completa de Mensajeria_SMS más los SMS de Raptor; desde el 09/11/2026 solo guarda desde el 01/09/2026
(lo anterior sigue en Mensajeria_SMS).

Regla: la parte COCOM de cada día de Omnic_SMS debe tener lo mismo que ese día de Mensajeria_SMS.
Ni de más (repetidos) ni de menos (faltantes). La copia nunca borra nada. Cada corrida revisa los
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
DIAS_ATRAS = 10          # días recientes que siempre se vuelven a revisar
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
    q = f"""SELECT Done_At AS d, COUNTIF(IFNULL(Traffic_Source, '') NOT IN {RAPTOR}) AS n
            FROM `{TABLA}` WHERE Done_At BETWEEN @desde AND @hasta GROUP BY 1"""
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


CLAVES_AJENAS = ("raptor_cargando",)   # del control, las escribe sms_raptor (su candado entre copias)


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
  FROM `{TABLA}` y WHERE y.Done_At = '{d}' AND IFNULL(y.Traffic_Source, '') NOT IN {RAPTOR}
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


def copiar(client, hoy: date, seco: bool = False) -> dict:
    """Pone al día la parte COCOM de Omnic_SMS. Devuelve {copiados, completados, avisos, por_hacer, segundos}."""
    import modo_prueba
    from google.cloud import bigquery
    t0 = time.time()
    with _candado:
        tabla = client.get_table(TABLA)
        registro = leer_registro(tabla)
        if registro.get("copiando"):
            return {"copiados": {}, "completados": {}, "segundos": 0, "avisos": [
                f"Quedó a medias la copia del {registro['copiando']} (se cortó el proceso). Revisar a mano ese "
                f"día (python sms_omnic.py --seco) y quitar 'copiando' del control; mientras, no se copia nada."]}
        dias = revisar(client, registro, hoy)
        resultado = {"copiados": {}, "completados": {}, "avisos": [], "por_hacer": {}}
        for d, fuente, omnic in dias:
            if omnic > fuente:
                resultado["avisos"].append(f"{d}: Omnic_SMS tiene {omnic:,} filas de COCOM y Mensajeria_SMS "
                                           f"{fuente:,}; no se borra nada (revisar a mano).")
            elif omnic < fuente:
                resultado["por_hacer"][d.isoformat()] = {"fuente": fuente, "en_omnic": omnic}
        if seco or not resultado["por_hacer"]:
            if not seco:
                _actualizar_hasta(client, tabla, registro, dias, hoy)
            resultado["segundos"] = round(time.time() - t0, 1)
            return resultado
        if modo_prueba.es_copia_prueba():
            raise modo_prueba.AccionBloqueadaEnCopia("La copia de prueba no escribe en BigQuery.")

        for d, fuente, omnic in dias:
            if omnic >= fuente:
                continue
            registro["copiando"] = d.isoformat()
            tabla = _guardar(client, tabla, registro)        # candado entre copias de Omnic
            try:
                if omnic == 0:                               # el día entero: copia gratis
                    client.copy_table(f"{FUENTE}${_particion(d)}", f"{TABLA}${_particion(d)}",
                                      job_config=bigquery.CopyJobConfig(write_disposition="WRITE_APPEND")).result()
                    resultado["copiados"][d.isoformat()] = fuente
                else:                                        # solo las filas que faltan
                    job = client.query(sql_faltantes(d))
                    job.result()
                    resultado["completados"][d.isoformat()] = job.num_dml_affected_rows or 0
            finally:
                registro.pop("copiando", None)
                tabla = client.get_table(TABLA)
                _con_claves_ajenas(registro, leer_registro(tabla))
                tabla = _guardar(client, tabla, registro)
        _actualizar_hasta(client, tabla, registro, revisar(client, registro, hoy), hoy)
        resultado["segundos"] = round(time.time() - t0, 1)
        return resultado


def _actualizar_hasta(client, tabla, registro, dias, hoy):
    """'hasta' = último día viejo (antes de la ventana reciente) que ya cuadra, sin huecos antes."""
    limite = hoy - timedelta(days=DIAS_ATRAS)
    hasta = registro.get("hasta")
    for d, fuente, omnic in dias:
        if d > limite or omnic != fuente:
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
