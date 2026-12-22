"""
programaciones_dueno.py — Una programación corre en UN solo PC (bcrodriguez 17/11/2026).

Cada PC con Omnic corre las programaciones de su app.db. Si la misma programación quedó
en dos PCs (se copió el app.db o se creó igual en los dos), los dos llamarían o enviarían
a los mismos clientes. Antes de correr, cada PC pide ser el «dueño del día» de esa
programación en BigQuery (Temporal.Omnic_Programaciones_Dueno; _Prueba en la copia de
prueba): el primero que la pide la corre todo ese día y los demás la saltan, con un
«NO CORRIÓ» que dice qué PC la corre.

Misma programación = mismo canal, mismo nombre y misma consulta (huella), sin importar el
id ni la hora. Dos iguales en el MISMO PC no se frenan entre sí (las creó quien las ve).

Si dos PCs la piden a la vez, los dos escriben su fila; cada uno espera ESPERA segundos (a
que la del otro quede escrita) y lee todas: gana la más temprana y, si empatan, la del PC
de nombre menor. Los dos leen lo mismo, así que los dos eligen al mismo. Lo que se decide
queda en memoria hasta que cambie el día: cada vuelta no vuelve a preguntar a BigQuery.

Sin Flask: el cliente de BigQuery llega como parámetro.
"""
import hashlib
import threading
import time
from datetime import date

DATASET = "capable-arbor-209819.Temporal"
ESPERA = 6   # segundos para que la fila de otro PC que la pidió a la vez quede escrita

_memoria = {}   # (clave, día) → PC dueño
_candado = threading.Lock()
_lista = set()


def _sufijo() -> str:
    try:
        from modo_prueba import es_copia_prueba
        return "_Prueba" if es_copia_prueba() else ""
    except Exception:
        return ""


def tabla() -> str:
    return f"{DATASET}.Omnic_Programaciones_Dueno{_sufijo()}"


def huella(canal: str, nombre: str, consulta: str) -> str:
    """Misma programación en cualquier PC: canal + nombre + consulta (sin mayúsculas ni espacios de más)."""
    texto = "|".join((str(canal or "").lower(), " ".join(str(nombre or "").split()).upper(),
                      " ".join(str(consulta or "").split()).lower()))
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()[:24]


def elegir(filas) -> str:
    """El PC dueño entre las filas que la pidieron: la más temprana; si empatan, el nombre menor."""
    return min(filas, key=lambda f: (f["reservado"], f["copia"]))["copia"]


def asegurar(client):
    from google.cloud import bigquery
    nombre = tabla()
    if nombre in _lista:
        return
    T = bigquery.SchemaField
    obj = bigquery.Table(nombre, schema=[
        T("dia", "DATE", "REQUIRED"), T("clave", "STRING", "REQUIRED"), T("copia", "STRING", "REQUIRED"),
        T("canal", "STRING"), T("programacion_id", "STRING"), T("nombre", "STRING"), T("reservado", "DATETIME")])
    obj.description = ("Qué PC con Omnic corre cada programación cada día (programaciones_dueno.py): la misma "
                       "programación (canal + nombre + consulta) en dos PCs la corre solo el primero que la pide.")
    obj.time_partitioning = bigquery.TimePartitioning(type_=bigquery.TimePartitioningType.DAY, field="dia")
    obj.clustering_fields = ["clave"]
    client.create_table(obj, exists_ok=True)
    _lista.add(nombre)


def dueno_del_dia(client, copia: str, canal: str, prog_id, nombre: str, consulta: str, dia: date,
                  dormir=time.sleep) -> str:
    """PC que corre hoy esta programación (copia si es este). Puede lanzar el error de BigQuery."""
    from google.cloud import bigquery
    clave = huella(canal, nombre, consulta)
    with _candado:
        for k in [k for k in _memoria if k[1] != dia]:
            _memoria.pop(k, None)
        if (clave, dia) in _memoria:
            return _memoria[(clave, dia)]
    asegurar(client)
    parametros = [bigquery.ScalarQueryParameter("dia", "DATE", dia),
                  bigquery.ScalarQueryParameter("clave", "STRING", clave)]
    trabajo = client.query(f"""
        INSERT INTO `{tabla()}` (dia, clave, copia, canal, programacion_id, nombre, reservado)
        SELECT @dia, @clave, @copia, @canal, @pid, @nombre, CURRENT_DATETIME('America/Bogota')
        FROM UNNEST([1])
        WHERE NOT EXISTS (SELECT 1 FROM `{tabla()}` WHERE dia = @dia AND clave = @clave)""",
        job_config=bigquery.QueryJobConfig(query_parameters=parametros + [
            bigquery.ScalarQueryParameter("copia", "STRING", copia),
            bigquery.ScalarQueryParameter("canal", "STRING", canal),
            bigquery.ScalarQueryParameter("pid", "STRING", str(prog_id)),
            bigquery.ScalarQueryParameter("nombre", "STRING", str(nombre or "")[:200])]))
    trabajo.result()
    if trabajo.num_dml_affected_rows:
        dormir(ESPERA)   # otro PC pudo pedirla en el mismo momento: que su fila alcance a quedar
    filas = [dict(r.items()) for r in client.query(
        f"SELECT copia, reservado FROM `{tabla()}` WHERE dia = @dia AND clave = @clave",
        job_config=bigquery.QueryJobConfig(query_parameters=parametros)).result()]
    dueno = elegir(filas) if filas else copia
    with _candado:
        _memoria[(clave, dia)] = dueno
    return dueno
