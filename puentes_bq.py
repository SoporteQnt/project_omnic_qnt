"""
puentes_bq.py — Los puentes en vivo de cada PC con Omnic, compartidos en BigQuery para verlos y
cambiarlos desde cualquier PC (Marcador › Puente en vivo; bcrodriguez 03/12/2026).

Como las programaciones (programaciones_bq.py): cada PC sigue guardando y corriendo SOLO sus
puentes en su app.db (si dos PCs corrieran el mismo, cada positivo iría dos veces a la campaña
destino). Cada minuto (programaciones_bq_sync de app.py) sube los que cambiaron:

  Temporal.Omnic_Puentes   una fila por cambio de un puente (copia, id; vale la última): lo que
                           muestra su tarjeta y lo que lee la ventana de Editar, en JSON;
                           borrada = ya no está en ese PC. Solo cantidades, nunca datos de
                           clientes (la respuesta de la API se recorta a «HTTP nnn»).

Para cambiar el de otro PC, la página deja una orden en Temporal.Omnic_Programaciones_Ordenes
(programaciones_remoto.py, canal «puente») y el PC dueño la aplica contra sus propias rutas.

Solo se agregan filas (inserciones en streaming). La copia de prueba usa la tabla con sufijo
_Prueba. El latido de cada PC sale de Temporal.Omnic_Programaciones_Copias.

Sin Flask: el cliente de BigQuery llega como parámetro.
"""
import hashlib
import json
import re
import threading
import time
from datetime import datetime

from google.cloud import bigquery

import programaciones_bq as pbq

DATASET = "capable-arbor-209819.Temporal"
VERSION = 1                 # en los datos: el PC de esa fila recibe cambios pedidos desde otro
MEMORIA_LECTURA = 60        # segundos que se reusa la lectura de los otros PCs
MEMORIA_MAXIMA = 600        # aunque la tabla no cambie, se vuelve a leer (latidos) tras esto
SIN_REPORTAR = pbq.SIN_REPORTAR

T = bigquery.SchemaField
ESQUEMA = [T("copia", "STRING", "REQUIRED"), T("id", "STRING", "REQUIRED"), T("datos", "STRING"),
           T("firma", "STRING"), T("borrada", "BOOL"), T("actualizado", "DATETIME")]

# Lo que se sube de cada puente (lo de su tarjeta y su ventana de Editar).
CAMPOS = ("id", "nombre", "fuente", "consulta_sql", "origen_ids", "origen_nombre", "campana_destino", "rutas",
          "destino_texto", "enviados_por_destino", "resultados", "cada_minutos", "hora_inicio", "hora_fin",
          "max_por_vuelta", "activo", "enviados_hoy", "ultima_vuelta", "resumen_vuelta", "ultimo_error",
          "ultima_respuesta", "proxima", "usuario", "conteo")
# Cambian solos cada pocos minutos aunque el puente no haga nada (la próxima vuelta): no cuentan
# para decidir si se sube otra fila.
FUERA_DE_FIRMA = ("proxima",)

_lock = threading.Lock()
_listas = set()
_subido = {"iniciado": False, "firmas": {}}
_lectura = {"copia": None, "modificada": None, "cuando": 0.0, "datos": None}


def _sufijo() -> str:
    try:
        from modo_prueba import es_copia_prueba
        return "_Prueba" if es_copia_prueba() else ""
    except Exception:
        return ""


def tabla() -> str:
    return f"{DATASET}.Omnic_Puentes{_sufijo()}"


def asegurar(client):
    nombre = tabla()
    if nombre in _listas:
        return
    obj = bigquery.Table(nombre, schema=ESQUEMA)
    obj.description = ("Puentes en vivo de cada PC con Omnic (puentes_bq.py): una fila por cambio, vale la "
                       "última por copia + id. Cada PC corre solo los suyos.")
    obj.clustering_fields = ["copia"]
    client.create_table(obj, exists_ok=True)
    _listas.add(nombre)


# ───────────────────────── Puro (sin BigQuery) ─────────────────────────

def respuesta_corta(texto) -> str:
    """«HTTP 200: …» → «HTTP 200»: el texto de la API no se sube (podría traer datos de un registro)."""
    m = re.match(r"\s*(HTTP \d{3})", str(texto or ""))
    return m.group(1) if m else ""


def datos_de_puente(p: dict, dia) -> dict:
    """Lo que se sube de un puente (el dict de su tarjeta, puente_ivr_web._a_dict)."""
    datos = {k: p.get(k) for k in CAMPOS}
    datos["ultima_respuesta"] = respuesta_corta(datos.get("ultima_respuesta"))
    datos.update(dia=dia.isoformat(), v=VERSION)
    return datos


def firma(datos: dict) -> str:
    """Huella de un puente: si cambia, se sube otra fila."""
    base = {k: v for k, v in datos.items() if k not in FUERA_DE_FIRMA}
    texto = json.dumps(base, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(texto.encode("utf-8")).hexdigest()


def fila_de_datos(r: dict, ahora: datetime) -> dict:
    """
    Última fila de un puente de otro PC → el dict de su tarjeta, con copia, reportado y remota.
    Si lo último que subió es de otro día, sus cifras de «hoy» no son de hoy: van en cero.
    """
    try:
        datos = json.loads(r.get("datos") or "{}")
    except ValueError:
        datos = {}
    p = {k: datos.get(k) for k in CAMPOS}
    for k in ("nombre", "fuente", "consulta_sql", "origen_ids", "origen_nombre", "campana_destino", "destino_texto",
              "hora_inicio", "hora_fin", "ultima_vuelta", "resumen_vuelta", "ultimo_error", "ultima_respuesta",
              "proxima", "usuario"):
        p[k] = str(p.get(k) or "")
    p["fuente"] = p["fuente"] or "ivr"
    p["rutas"] = list(p.get("rutas") or [])
    p["resultados"] = list(p.get("resultados") or [])
    p["enviados_por_destino"] = dict(p.get("enviados_por_destino") or {})
    p["activo"] = bool(p.get("activo"))
    p["enviados_hoy"] = int(p.get("enviados_hoy") or 0)
    p["id"] = int(r["id"]) if str(r.get("id") or "").isdigit() else r.get("id")
    hoy = ahora.date().isoformat()
    if datos.get("dia") != hoy:
        p["enviados_hoy"], p["enviados_por_destino"] = 0, {}
    # Cuentas de la última vuelta (faltan por enviar…): solo las de hoy.
    conteo = p.get("conteo")
    p["conteo"] = conteo if isinstance(conteo, dict) and conteo.get("dia") == hoy else None
    # La próxima vuelta que reportó ya pasó (o es de otro día): no se muestra.
    if datos.get("dia") != hoy or not p["proxima"] or p["proxima"] < ahora.strftime("%H:%M:%S"):
        p["proxima"] = ""
    actualizado = r.get("actualizado")
    p.update(copia=r["copia"], propia=False, corriendo=False,
             remota=int(datos.get("v") or 0) >= VERSION,
             reportado=actualizado.strftime("%Y-%m-%d %H:%M") if isinstance(actualizado, datetime) else "")
    return p


# ───────────────────────── Subir (cada minuto) ─────────────────────────

def _iniciar(client, copia: str):
    """La última firma que este PC subió de cada puente (para no repetir ni olvidar los borrados)."""
    firmas = {}
    for r in client.query(f"""SELECT id, firma, borrada FROM `{tabla()}` WHERE copia = @copia
        QUALIFY ROW_NUMBER() OVER (PARTITION BY id ORDER BY actualizado DESC) = 1""",
                          job_config=bigquery.QueryJobConfig(query_parameters=[
                              bigquery.ScalarQueryParameter("copia", "STRING", copia)])).result():
        firmas[str(r["id"])] = None if r["borrada"] else r["firma"]
    _subido.update(iniciado=True, firmas=firmas)


def sincronizar(client, copia: str, puentes: list, ahora: datetime) -> int:
    """
    Sube los puentes de este PC que cambiaron (puentes = los dicts de sus tarjetas) y marca
    borrados los que ya no están. Devuelve cuántas filas subió.
    """
    asegurar(client)
    with _lock:
        if not _subido["iniciado"]:
            _iniciar(client, copia)
        marca = ahora.strftime("%Y-%m-%d %H:%M:%S")
        nuevas, vistos = [], set()
        for p in puentes:
            pid = str(p["id"])
            vistos.add(pid)
            datos = datos_de_puente(p, ahora.date())
            fir = firma(datos)
            if _subido["firmas"].get(pid) != fir:
                nuevas.append({"copia": copia, "id": pid, "datos": json.dumps(datos, ensure_ascii=False, default=str),
                               "firma": fir, "borrada": False, "actualizado": marca})
        for pid, fir in _subido["firmas"].items():
            if fir is not None and pid not in vistos:
                nuevas.append({"copia": copia, "id": pid, "datos": None, "firma": None, "borrada": True,
                               "actualizado": marca})
        for i in range(0, len(nuevas), 500):
            errores = client.insert_rows_json(tabla(), nuevas[i:i + 500])
            if errores:
                raise RuntimeError(f"BigQuery rechazó filas de {tabla()}: {str(errores)[:300]}")
        for n in nuevas:
            _subido["firmas"][n["id"]] = n["firma"]
    return len(nuevas)


# ───────────────────────── Leer (los de los otros PCs) ─────────────────────────

def olvidar_lectura():
    """La próxima lectura vuelve a BigQuery (después de pedir un cambio)."""
    with _lock:
        _lectura["cuando"] = 0.0


def leer_otros(client, copia: str, ahora: datetime) -> dict:
    """
    Lo de los OTROS PCs: {"puentes": [tarjetas, con copia], "copias": {copia: último latido}}.
    Se reusa MEMORIA_LECTURA segundos; pasado eso, si la tabla no cambió (leer sus metadatos no
    cuesta) se sigue usando hasta MEMORIA_MAXIMA.
    """
    asegurar(client)
    with _lock:
        guardado = dict(_lectura)
    edad = time.time() - guardado["cuando"]
    if guardado["datos"] is not None and guardado["copia"] == copia and edad < MEMORIA_LECTURA:
        return guardado["datos"]
    modificada = client.get_table(tabla()).modified
    if (guardado["datos"] is not None and guardado["copia"] == copia and guardado["modificada"] == modificada
            and 0 < edad < MEMORIA_MAXIMA):
        return guardado["datos"]
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter("copia", "STRING", copia)])
    puentes = [fila_de_datos(dict(r.items()), ahora) for r in client.query(f"""
        SELECT * FROM `{tabla()}` WHERE copia != @copia
        QUALIFY ROW_NUMBER() OVER (PARTITION BY copia, id ORDER BY actualizado DESC) = 1""",
                                                                         job_config=cfg).result()
               if not r["borrada"]]
    puentes.sort(key=lambda p: (p["copia"], p["id"] if isinstance(p["id"], int) else 0))
    copias = {}
    try:
        for r in client.query(f"""SELECT copia, MAX(actualizado) AS actualizado FROM `{pbq.tabla_copias()}`
                GROUP BY copia""").result():
            copias[r["copia"]] = r["actualizado"]
    except Exception:
        pass   # sin latidos la página sigue: solo no puede avisar de un PC apagado
    datos = {"puentes": puentes, "copias": copias}
    with _lock:
        _lectura.update(copia=copia, modificada=modificada, cuando=time.time(), datos=datos)
    return datos


def sin_reportar(latido, ahora: datetime) -> bool:
    return isinstance(latido, datetime) and ahora - latido > SIN_REPORTAR


def latido_texto(latido) -> str:
    return latido.strftime("%Y-%m-%d %H:%M") if isinstance(latido, datetime) else ""

