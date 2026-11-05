"""
sms_omnic.py - Copia diaria de Mensajeria.Mensajeria_SMS a Temporal.Omnic_SMS (jtortiz 05/11/2026).

Temporal.Omnic_SMS es UNA sola tabla con los SMS de las dos plataformas:
  - COCOM: copia de Mensajeria.Mensajeria_SMS (lo que sube el Colab cada mañana).
  - Raptor: Traffic_Source = 'API RATOR'.
Mismas 26 columnas que Mensajeria_SMS, partida por Done_At. Se creó el 05/11/2026 con una copia
completa de Mensajeria_SMS (días hasta el 04/11) más los SMS de Raptor del 06, 15 y 21/10.

Cada corrida copia de Mensajeria_SMS los días que todavía no estén en Omnic_SMS:
  - Sin costo de lectura: copia la partición del día (trabajo de COPIA, no consulta) y
    cuenta filas con metadatos (get_table de la partición). No consulta datos.
  - Sin borrar nada: agrega la partición (WRITE_APPEND); los SMS de Raptor de ese día quedan.
  - Cada día una sola vez: los días copiados quedan anotados en la descripción de la tabla
    (registro "control"). Antes de copiar se anota el día como "copiando" con el etag de la
    tabla: si otra copia de Omnic la cambió en ese momento, BigQuery rechaza la anotación y
    este proceso no copia (así dos copias de la app nunca copian el mismo día dos veces).
  - Si Mensajeria_SMS tiene MÁS filas de un día que las que se copiaron (el Colab subió algo
    tarde), solo avisa: no se recopia ni se borra nada.
  - No escribe en modo copia de prueba (modo_prueba), salvo --seco.

CLI: python sms_omnic.py [--seco]
Job: sms_omnic_diario en app.py (cada hora en punto + 20 min, 7–21 h).
"""

import json
import logging
import threading
import time
from datetime import date, timedelta

P = "capable-arbor-209819"
FUENTE = f"{P}.Mensajeria.Mensajeria_SMS"
TABLA = f"{P}.Temporal.Omnic_SMS"
DIAS_ATRAS = 10          # ventana de días que se revisan en cada corrida
DIAS_REGISTRO = 60       # días que se guardan en el registro (los más viejos quedan en "hasta")
INICIO_REGISTRO = "control: "
DESCRIPCION = ("SMS de COCOM (copia diaria de Mensajeria.Mensajeria_SMS) y de Raptor (Traffic_Source = "
               "'API RATOR'), mismas columnas que Mensajeria_SMS. Copia: sms_omnic.py. No editar el control.")

_candado = threading.Lock()
log = logging.getLogger(__name__)


class Ocupado(RuntimeError):
    """Otra copia de Omnic está copiando en este momento."""


def _particion(dia: date) -> str:
    return dia.strftime("%Y%m%d")


def filas_dia(client, tabla: str, dia: date) -> int:
    """Filas de una partición. Solo metadatos: no cuesta consulta."""
    from google.api_core.exceptions import NotFound
    try:
        return client.get_table(f"{tabla}${_particion(dia)}").num_rows or 0
    except NotFound:
        return 0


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
    dias = registro.get("dias", {})
    if len(dias) > DIAS_REGISTRO:
        viejos = sorted(dias)[:-DIAS_REGISTRO]
        registro["hasta"] = max([registro.get("hasta", "")] + viejos)
        registro["dias"] = {d: n for d, n in dias.items() if d not in viejos}
    tabla.description = f"{DESCRIPCION}\n{INICIO_REGISTRO}{json.dumps(registro, sort_keys=True)}"
    try:
        return client.update_table(tabla, ["description"])   # manda el etag: If-Match
    except PreconditionFailed as e:
        raise Ocupado("Otra copia de Omnic cambió Omnic_SMS al mismo tiempo; se intenta en la próxima corrida.") from e


def iniciar(client, hoy: date) -> dict:
    """Primer registro: días de la ventana en que Omnic_SMS ya tiene lo mismo que Mensajeria_SMS
    (la copia completa del 05/11/2026). Raptor no tiene días en esa ventana, así que cuadran."""
    hasta = None
    for k in range(DIAS_ATRAS, 0, -1):
        dia = hoy - timedelta(days=k)
        fuente = filas_dia(client, FUENTE, dia)
        if fuente and filas_dia(client, TABLA, dia) == fuente:
            hasta = dia.isoformat()
    if hasta is None:
        raise RuntimeError("No se pudo iniciar el control de Omnic_SMS: ningún día reciente cuadra con "
                           "Mensajeria_SMS. Revisar a mano antes de copiar.")
    return {"hasta": hasta, "dias": {}}


def pendientes(client, registro: dict, hoy: date) -> list:
    """[(día, filas en Mensajeria_SMS)] por copiar, y avisos de días que cambiaron después."""
    por_copiar, avisos = [], []
    for k in range(DIAS_ATRAS, -1, -1):
        dia = hoy - timedelta(days=k)
        clave = dia.isoformat()
        fuente = filas_dia(client, FUENTE, dia)
        if not fuente:
            continue
        if clave in registro["dias"]:
            if fuente != registro["dias"][clave]:
                avisos.append(f"{clave}: Mensajeria_SMS tiene {fuente:,} filas y se copiaron "
                              f"{registro['dias'][clave]:,}; no se recopia (revisar a mano).")
            continue
        if clave <= registro["hasta"]:
            continue
        por_copiar.append((dia, fuente))
    return por_copiar, avisos


def copiar(client, hoy: date, seco: bool = False) -> dict:
    """Copia los días que falten. Devuelve {copiados: {día: filas}, avisos: [...], segundos}."""
    import modo_prueba
    from google.cloud import bigquery
    t0 = time.time()
    with _candado:
        tabla = client.get_table(TABLA)
        registro = leer_registro(tabla)
        if registro.get("copiando"):
            return {"copiados": {}, "segundos": 0, "avisos": [
                f"Quedó a medias la copia del {registro['copiando']} (se cortó el proceso). Revisar a "
                f"mano si ese día está en Omnic_SMS antes de seguir; no se copia nada hasta entonces."]}
        if not registro:
            registro = iniciar(client, hoy)
            if not seco:
                tabla = _guardar(client, tabla, registro)
        por_copiar, avisos = pendientes(client, registro, hoy)
        resultado = {"copiados": {}, "avisos": avisos, "por_copiar": {d.isoformat(): n for d, n in por_copiar}}
        if seco or not por_copiar:
            resultado["segundos"] = round(time.time() - t0, 1)
            return resultado
        if modo_prueba.es_copia_prueba():
            raise modo_prueba.AccionBloqueadaEnCopia("La copia de prueba no escribe en BigQuery.")
        for dia, fuente in por_copiar:
            clave = dia.isoformat()
            registro["copiando"] = clave
            tabla = _guardar(client, tabla, registro)        # el candado entre copias de Omnic
            try:
                client.copy_table(f"{FUENTE}${_particion(dia)}", f"{TABLA}${_particion(dia)}",
                                  job_config=bigquery.CopyJobConfig(write_disposition="WRITE_APPEND")).result()
            except Exception:
                registro.pop("copiando", None)
                _guardar(client, client.get_table(TABLA), registro)
                raise
            registro.pop("copiando", None)
            registro["dias"][clave] = fuente
            tabla = _guardar(client, client.get_table(TABLA), registro)
            resultado["copiados"][clave] = fuente
        resultado["segundos"] = round(time.time() - t0, 1)
        return resultado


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
        print("Por copiar (--seco, no se copió nada):", r.get("por_copiar") or "nada")
    else:
        print("Copiados:", r["copiados"] or "nada nuevo", f"({r['segundos']} s)")
