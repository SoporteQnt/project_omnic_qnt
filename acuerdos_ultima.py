"""
acuerdos_ultima.py — la última versión de cada acuerdo de Salesforce en una tabla chica
(jcdelgadillo 29/10/2026, issue #88).

SalesForce.Acuerdo_Pago__c guarda UNA FILA POR VERSIÓN (48 M filas, 46 GB, ~344 mil acuerdos).
Ciclo (conteos, evaluación, contactado hoy), Inbound, Bitácora y bases_positivos.py toman la
última versión de cada Id (SystemModstamp DESC, LastModifiedDate DESC) y después filtran, así
que cada consulta leía la tabla completa: 6–7 GB por vez, ~2,6 TB al día (29/10/2026). La
partición (Fecha_Acuerdo_de_Pago) no sirve ahí: hay acuerdos a los que les cambiaron la fecha
(85 de 343.713, 81 hacia atrás) y manda la de su última versión.

  Temporal.Omnic_Acuerdos_Ultima   una fila por Id: su última versión, solo las columnas que
                                   usan esas pantallas, agrupada (cluster) por Contacto__c.

Se rehace (CREATE OR REPLACE, ~10 GB, ~20 s) solo cuando Salesforce cargó algo nuevo: la
descripción de la tabla guarda la hora de modificación de Acuerdo_Pago__c con que se armó, y
leer esa hora no consulta datos. La tarea revisa cada 5 minutos (app.py), así que va como mucho
5 minutos atrás de Acuerdo_Pago__c. La copia de prueba no la escribe: solo la lee.

Da lo mismo que leer la tabla de Salesforce (validado 29/10/2026): ningún acuerdo cambia de
cliente entre versiones (filtrar por cliente antes o después de elegir la última versión da lo
mismo) y no hay versiones borradas (IsDeleted).

CLI: python acuerdos_ultima.py [--forzar]
"""

import logging
import threading
import time

P = "capable-arbor-209819"
FUENTE = f"{P}.SalesForce.Acuerdo_Pago__c"
TABLA = f"{P}.Temporal.Omnic_Acuerdos_Ultima"
COLUMNAS = ["Id", "Contacto__c", "Estado__c", "Fecha_Acuerdo_de_Pago", "Fecha_Acuerdo_de_Pago__c",
            "CreatedDate", "IsDeleted", "Vr_Cuota_1__c", "Vr_Cuota_Mensual__c", "Vr_Total_Acuerdo__c",
            "Canal_Acuerdo__c", "SystemModstamp", "LastModifiedDate"]

_candado = threading.Lock()
log = logging.getLogger(__name__)


def marca(modificada) -> str:
    """Texto que la descripción de la tabla guarda con la hora de la fuente."""
    return f"Ultima version por Id de SalesForce.Acuerdo_Pago__c; fuente modificada {modificada.isoformat()}"


def sql_reconstruir(modificada) -> str:
    return f"""
CREATE OR REPLACE TABLE `{TABLA}`
CLUSTER BY Contacto__c
OPTIONS (description = '{marca(modificada)}')
AS
SELECT {", ".join(COLUMNAS)}
FROM `{FUENTE}`
QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY SystemModstamp DESC, LastModifiedDate DESC) = 1"""


def al_dia(client):
    """(al día, hora de la fuente). Solo lee metadatos: no cuesta consulta."""
    from google.api_core.exceptions import NotFound
    fuente = client.get_table(FUENTE).modified
    try:
        return client.get_table(TABLA).description == marca(fuente), fuente
    except NotFound:
        return False, fuente


def actualizar(client, forzar=False):
    """Rehace la tabla si Salesforce cargó algo desde la última vez → None si ya estaba al
    día, o {segundos, gb, filas}. Una sola reconstrucción a la vez por proceso."""
    with _candado:
        ok, fuente = al_dia(client)
        if ok and not forzar:
            return None
        inicio = time.time()
        job = client.query(sql_reconstruir(fuente))
        job.result()
        filas = client.get_table(TABLA).num_rows
        return {"segundos": round(time.time() - inicio), "gb": round((job.total_bytes_processed or 0) / 1e9, 1),
                "filas": filas}


if __name__ == "__main__":
    import sys
    from conexion_bigquery import get_bigquery_client
    r = actualizar(get_bigquery_client(), forzar="--forzar" in sys.argv)
    print("Ya estaba al día." if r is None else f"Rehecha en {r['segundos']} s ({r['gb']} GB): {r['filas']:,} acuerdos.")
