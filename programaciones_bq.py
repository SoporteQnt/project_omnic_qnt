"""
programaciones_bq.py — Las programaciones de cada PC con Omnic, compartidas en BigQuery
para verlas desde cualquier PC (Programaciones › General; bcrodriguez 17/11/2026).

Cada PC sigue guardando y ejecutando SOLO las suyas en su app.db (si dos PCs leyeran
las mismas para ejecutarlas, saldrían SMS y cargues duplicados). Cada minuto (job
programaciones_bq_sync en app.py) sube lo que cambió:

  Temporal.Omnic_Programaciones              una fila por cambio de una programación
                                             (copia, canal, id; vale la última): sus datos
                                             en JSON (los de Programaciones › General, con
                                             las horas que le tocan hoy), borrada = ya no está.
  Temporal.Omnic_Programaciones_Ejecuciones  una fila por ejecución (los bloques de
                                             logs/envios con «programación automática #id»):
                                             resultado, clientes, motivo o error. Sin consulta
                                             ni datos de clientes (solo cantidades).
  Temporal.Omnic_Programaciones_Copias       latido de cada PC cada 10 minutos: si un PC deja
                                             de reportar, sus programaciones no están corriendo.

Solo se agregan filas (inserciones en streaming: sin el límite de 1.500 cargas por tabla
y día). La copia de prueba usa las tablas con sufijo _Prueba. El email de una vez ya vive
en BigQuery (Temporal.ProgramacionEmail) y no se sube; sí sus ejecuciones.

copia = config.json copia.nombre (p. ej. "PC jcdelgadillo (producción)") o el nombre del
equipo si no está.

Sin Flask: el cliente de BigQuery llega como parámetro.
"""
import hashlib
import json
import socket
import threading
import time
from datetime import date, datetime, timedelta

from google.cloud import bigquery

DATASET = "capable-arbor-209819.Temporal"
DIAS_EJECUCIONES = 60          # al arrancar se suben (si faltan) las ejecuciones de estos días
LATIDO = timedelta(minutes=10)
SIN_REPORTAR = timedelta(minutes=25)   # un PC sin latido desde hace más que esto: avisar
MEMORIA_LECTURA = 60           # segundos que se reusa la última lectura de los otros PCs

T = bigquery.SchemaField
ESQUEMA = [T("copia", "STRING", "REQUIRED"), T("canal", "STRING", "REQUIRED"), T("id", "STRING", "REQUIRED"),
           T("dia", "DATE"), T("datos", "STRING"), T("firma", "STRING"), T("borrada", "BOOL"),
           T("actualizado", "DATETIME")]
ESQUEMA_EJEC = [T("copia", "STRING", "REQUIRED"), T("canal", "STRING", "REQUIRED"), T("id", "STRING", "REQUIRED"),
                T("fecha", "DATETIME", "REQUIRED"), T("estado", "STRING"), T("resultado", "STRING"),
                T("total", "INT64"), T("clientes", "STRING"), T("campana", "STRING"), T("error", "STRING"),
                T("motivo", "STRING"), T("duracion", "FLOAT64"), T("origen", "STRING"), T("usuario", "STRING"),
                T("datos", "STRING"), T("subido", "DATETIME")]
ESQUEMA_COPIAS = [T("copia", "STRING", "REQUIRED"), T("actualizado", "DATETIME"), T("programaciones", "INT64")]

# Lo que se guarda de cada fila de Programaciones › General (lo demás se calcula al leer).
# acciones, editar y registro (lo que lee la ventana de Editar de su canal) dejan cambiarla desde
# otro PC (programaciones_remoto.py); un PC con una versión vieja no los sube.
CAMPOS = ("nombre", "tipo", "cuando", "horario", "vigencia", "hora", "desde", "hasta", "estado", "activa",
          "proxima", "ultima", "total", "destino", "mensaje", "consulta", "usuario", "creada", "ultimo_error",
          "horas_hoy", "hoy_motivo", "hechas", "acciones", "editar", "registro")

_lock = threading.Lock()
_listas = set()
_subido = {"iniciado": False, "firmas": {}, "ejecuciones": set(), "latido": None}
_lectura = {"clave": None, "cuando": 0.0, "datos": None}


def _sufijo() -> str:
    try:
        from modo_prueba import es_copia_prueba
        return "_Prueba" if es_copia_prueba() else ""
    except Exception:
        return ""


def tabla() -> str:
    return f"{DATASET}.Omnic_Programaciones{_sufijo()}"


def tabla_ejecuciones() -> str:
    return f"{DATASET}.Omnic_Programaciones_Ejecuciones{_sufijo()}"


def tabla_copias() -> str:
    return f"{DATASET}.Omnic_Programaciones_Copias{_sufijo()}"


def nombre_copia(config: dict = None) -> str:
    """config.json copia.nombre o, si no está, el nombre del equipo."""
    nombre = str(((config or {}).get("copia") or {}).get("nombre") or "").strip()
    nombre = nombre or socket.gethostname() or "Omnic"
    return (nombre + " (prueba)" if _sufijo() else nombre)[:100]


def asegurar(client):
    """Crea las tres tablas si no existen (una vez por arranque)."""
    for nombre, esquema, descripcion, particion in (
            (tabla(), ESQUEMA, "Programaciones de cada PC con Omnic (programaciones_bq.py): una fila por cambio, "
                               "vale la última por copia + canal + id. Cada PC ejecuta solo las suyas.", None),
            (tabla_ejecuciones(), ESQUEMA_EJEC, "Ejecuciones de las programaciones de cada PC con Omnic "
                                                "(logs/envios, programaciones_bq.py): solo cantidades, sin datos de clientes.",
             "fecha"),
            (tabla_copias(), ESQUEMA_COPIAS, "Latido de cada PC con Omnic (programaciones_bq.py), cada 10 minutos.", None)):
        if nombre in _listas:
            continue
        obj = bigquery.Table(nombre, schema=esquema)
        obj.description = descripcion
        if particion:
            obj.time_partitioning = bigquery.TimePartitioning(type_=bigquery.TimePartitioningType.DAY, field=particion)
            obj.clustering_fields = ["copia", "canal"]
        client.create_table(obj, exists_ok=True)
        _listas.add(nombre)


# ───────────────────────── Puro (sin BigQuery) ─────────────────────────

def _texto(v):
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    if isinstance(v, tuple):
        return list(v)
    return v


def datos_de_fila(fila: dict) -> dict:
    """Lo que se sube de una fila de Programaciones › General (fechas como texto)."""
    return {k: _texto(fila.get(k)) for k in CAMPOS}


def firma(datos: dict, dia: date) -> str:
    """Huella de una programación: si cambia, se sube. Las terminadas no dependen del día
    (las activas sí: cada día cambian las horas que le tocan hoy)."""
    texto = json.dumps({"d": datos, "dia": dia.isoformat() if datos.get("activa") else ""}, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(texto.encode("utf-8")).hexdigest()


def clave_ejecucion(canal: str, prog_id, fecha: datetime) -> tuple:
    return (str(canal), str(prog_id), fecha.strftime("%Y-%m-%d %H:%M:%S"))


def fila_ejecucion(copia: str, b: dict, ahora: datetime) -> dict:
    """Un bloque de logs/envios (historial_programaciones.leer_bloque) → fila de la tabla de ejecuciones."""
    datos = {k: str(v)[:1000] for k, v in (b.get("datos") or {}).items()}
    return {"copia": copia, "canal": b["canal"], "id": str(b["programacion"]),
            "fecha": b["fecha"].strftime("%Y-%m-%d %H:%M:%S"), "estado": b.get("estado"), "resultado": b.get("resultado"),
            "total": b.get("total"), "clientes": json.dumps(b.get("clientes") or {}, ensure_ascii=False),
            "campana": b.get("campana") or "", "error": (b.get("error") or "")[:2000],
            "motivo": datos.get("Motivo", ""), "duracion": b.get("duracion"), "origen": b.get("origen") or "",
            "usuario": b.get("usuario") or "", "datos": json.dumps(datos, ensure_ascii=False),
            "subido": ahora.strftime("%Y-%m-%d %H:%M:%S")}


def bloque_de_fila(r: dict) -> dict:
    """Fila de la tabla de ejecuciones → bloque como los de logs/envios (para historial_programaciones)."""
    def cargar(v):
        try:
            return json.loads(v) if v else {}
        except ValueError:
            return {}
    fecha = r["fecha"] if isinstance(r["fecha"], datetime) else datetime.fromisoformat(str(r["fecha"]))
    return {"fecha": fecha, "canal": r["canal"], "estado": r.get("estado") or "", "resultado": r.get("resultado") or "",
            "total": r.get("total"), "clientes": cargar(r.get("clientes")), "campana": r.get("campana") or "",
            "error": r.get("error") or "", "duracion": r.get("duracion"), "origen": r.get("origen") or "",
            "usuario": r.get("usuario") or "", "datos": cargar(r.get("datos")), "programacion": r["id"],
            "copia": r["copia"]}


def fila_de_datos(r: dict) -> dict:
    """Última fila de una programación de otro PC → fila de Programaciones › General (fechas como date)."""
    try:
        datos = json.loads(r.get("datos") or "{}")
    except ValueError:
        datos = {}
    fila = {k: datos.get(k) for k in CAMPOS}
    for k in ("desde", "hasta"):
        try:
            fila[k] = date.fromisoformat(str(fila[k])[:10]) if fila[k] else None
        except ValueError:
            fila[k] = None
    fila["horas_hoy"] = list(fila.get("horas_hoy") or [])
    fila["hechas"] = tuple(fila["hechas"]) if fila.get("hechas") else None
    fila["remota"] = isinstance(datos.get("acciones"), list)   # su PC acepta cambios pedidos desde otro
    fila["acciones"] = list(fila.get("acciones") or [])
    fila["editar"] = fila.get("editar") or ""
    dia = r.get("dia")
    fila.update(copia=r["copia"], canal=r["canal"], id=str(r["id"]),
                dia=dia.isoformat() if isinstance(dia, date) else str(dia or ""),
                reportado=r["actualizado"].strftime("%Y-%m-%d %H:%M") if isinstance(r.get("actualizado"), datetime) else "")
    return fila


# ───────────────────────── Subir (cada minuto) ─────────────────────────

def _insertar(client, nombre_tabla: str, filas: list, ids=None):
    for i in range(0, len(filas), 500):
        errores = client.insert_rows_json(nombre_tabla, filas[i:i + 500],
                                          row_ids=ids[i:i + 500] if ids else None)
        if errores:
            raise RuntimeError(f"BigQuery rechazó filas de {nombre_tabla}: {str(errores)[:300]}")


def _iniciar(client, copia: str, ahora: datetime):
    """Lo que este PC ya subió: la última firma de cada programación y las ejecuciones de los últimos días."""
    params = [bigquery.ScalarQueryParameter("copia", "STRING", copia)]
    firmas = {}
    for r in client.query(f"""SELECT canal, id, firma, borrada FROM `{tabla()}` WHERE copia = @copia
        QUALIFY ROW_NUMBER() OVER (PARTITION BY canal, id ORDER BY actualizado DESC) = 1""",
                          job_config=bigquery.QueryJobConfig(query_parameters=params)).result():
        firmas[(r["canal"], r["id"])] = None if r["borrada"] else r["firma"]
    params.append(bigquery.ScalarQueryParameter("desde", "DATETIME", ahora - timedelta(days=DIAS_EJECUCIONES + 1)))
    subidas = {clave_ejecucion(r["canal"], r["id"], r["fecha"]) for r in client.query(
        f"""SELECT canal, id, fecha FROM `{tabla_ejecuciones()}` WHERE copia = @copia AND fecha >= @desde""",
        job_config=bigquery.QueryJobConfig(query_parameters=params)).result()}
    _subido.update(iniciado=True, firmas=firmas, ejecuciones=subidas)


def sincronizar(client, copia: str, filas: list, bloques: list, ahora: datetime) -> dict:
    """
    Sube lo que cambió desde la última vez: filas = programaciones de este PC (las de
    Programaciones › General, sin las de email de una vez); bloques = ejecuciones de
    logs/envios (los que traen programación). Las que ya no están se marcan borradas.
    Devuelve cuántas filas subió de cada cosa.
    """
    asegurar(client)
    with _lock:
        if not _subido["iniciado"]:
            _iniciar(client, copia, ahora)
        hoy, marca = ahora.date(), ahora.strftime("%Y-%m-%d %H:%M:%S")
        nuevas, vistas = [], set()
        for f in filas:
            clave = (f["canal"], str(f["id"]))
            vistas.add(clave)
            datos = datos_de_fila(f)
            fir = firma(datos, hoy)
            if _subido["firmas"].get(clave) != fir:
                nuevas.append({"copia": copia, "canal": clave[0], "id": clave[1], "dia": hoy.isoformat(),
                               "datos": json.dumps(datos, ensure_ascii=False, default=str), "firma": fir,
                               "borrada": False, "actualizado": marca})
        for clave, fir in _subido["firmas"].items():
            if fir is not None and clave not in vistas:
                nuevas.append({"copia": copia, "canal": clave[0], "id": clave[1], "dia": hoy.isoformat(),
                               "datos": None, "firma": None, "borrada": True, "actualizado": marca})
        ejecuciones, ids = [], []
        for b in bloques:
            if b.get("programacion") is None:
                continue
            clave = clave_ejecucion(b["canal"], b["programacion"], b["fecha"])
            if clave not in _subido["ejecuciones"]:
                ejecuciones.append(fila_ejecucion(copia, b, ahora))
                ids.append(hashlib.sha1("|".join((copia,) + clave).encode("utf-8")).hexdigest())
        if nuevas:
            _insertar(client, tabla(), nuevas)
            for n in nuevas:
                _subido["firmas"][(n["canal"], n["id"])] = n["firma"]
        if ejecuciones:
            _insertar(client, tabla_ejecuciones(), ejecuciones, ids)
            _subido["ejecuciones"].update(clave_ejecucion(e["canal"], e["id"], datetime.fromisoformat(e["fecha"]))
                                          for e in ejecuciones)
        latido = False
        if _subido["latido"] is None or ahora - _subido["latido"] >= LATIDO or nuevas or ejecuciones:
            _insertar(client, tabla_copias(), [{"copia": copia, "actualizado": marca,
                                                "programaciones": sum(1 for f in filas if f.get("activa"))}])
            _subido["latido"], latido = ahora, True
    if nuevas or ejecuciones:
        _lectura["cuando"] = 0.0   # lo propio cambió: la próxima lectura vuelve a BigQuery
    return {"programaciones": len(nuevas), "ejecuciones": len(ejecuciones), "latido": latido}


def iniciado() -> bool:
    return _subido["iniciado"]


# ───────────────────────── Leer (Programaciones › General) ─────────────────────────

def leer_otras(client, copia: str, desde: date) -> dict:
    """
    Lo de los OTROS PCs (lo de este se arma de su app.db y sus logs, más fresco):
      filas: última versión de cada programación (sin las borradas), con copia, dia y reportado;
      ejecuciones: {(copia, canal, id): [bloques, el más reciente primero]} desde 'desde';
      copias: [{copia, actualizado, programaciones}] de todos los PCs (este incluido).
    Se reusa MEMORIA_LECTURA segundos.
    """
    clave = (copia, desde.isoformat())
    with _lock:
        if _lectura["clave"] == clave and time.time() - _lectura["cuando"] < MEMORIA_LECTURA:
            return _lectura["datos"]
    asegurar(client)
    params = [bigquery.ScalarQueryParameter("copia", "STRING", copia)]
    cfg = bigquery.QueryJobConfig(query_parameters=params)
    filas = [fila_de_datos(dict(r.items())) for r in client.query(f"""
        SELECT * FROM `{tabla()}` WHERE copia != @copia
        QUALIFY ROW_NUMBER() OVER (PARTITION BY copia, canal, id ORDER BY actualizado DESC) = 1""",
                                                                  job_config=cfg).result()
             if not r["borrada"]]
    cfg_e = bigquery.QueryJobConfig(query_parameters=params + [
        bigquery.ScalarQueryParameter("desde", "DATETIME", datetime.combine(desde, datetime.min.time()))])
    ejecuciones = {}
    for r in client.query(f"""
        SELECT * FROM `{tabla_ejecuciones()}` WHERE copia != @copia AND fecha >= @desde
        QUALIFY ROW_NUMBER() OVER (PARTITION BY copia, canal, id, fecha ORDER BY subido DESC) = 1
        ORDER BY fecha DESC""", job_config=cfg_e).result():
        b = bloque_de_fila(dict(r.items()))
        ejecuciones.setdefault((b["copia"], b["canal"], str(b["programacion"])), []).append(b)
    copias = [{"copia": r["copia"], "actualizado": r["actualizado"], "programaciones": r["programaciones"]}
              for r in client.query(f"""
        SELECT * FROM `{tabla_copias()}`
        QUALIFY ROW_NUMBER() OVER (PARTITION BY copia ORDER BY actualizado DESC) = 1
        ORDER BY copia""").result()]
    datos = {"filas": filas, "ejecuciones": ejecuciones, "copias": copias}
    with _lock:
        _lectura.update(clave=clave, cuando=time.time(), datos=datos)
    return datos
