"""
bitacora_tareas.py — Bitácora de tareas de EstaQ: el diseño, la descripción y cómo va cada
campaña que el equipo sube a EstaQ (Marcador › Bitácora de tareas, /bitacora/tareas;
bcrodriguez 14/12/2026).

Entran TODAS las campañas que creó en EstaQ alguien del equipo (bitacora.avisos.usuarios; las
cargas de Omnic entran como Brayan.rodriguez), con cualquier nombre: la Bitácora de Analítica
(bitacora.py) solo mira las de nombre Analítica.

Por campaña:
  Diseño       de dónde salió y cómo se armó. Se busca en este orden (vale el primero que la tenga):
                 1. Ficha escrita a mano en esta página (Temporal.Omnic_Bitacora_Fichas): objetivo,
                    diseño y descripción. Si existe, manda sobre lo automático (se ve también lo
                    automático debajo).
                 2. Tarea del Ciclo / Terminator (Omnic_Ciclo_Cargas → Omnic_Ciclo_Tareas): etapas,
                    estrategia, canal, teléfono, registros, franja y, de Terminator, su descripción
                    completa (pedido.descripcion).
                 3. Programación de Omnic (Omnic_Programaciones_Ejecuciones con «EstaQ <id>» →
                    Omnic_Programaciones, la versión vigente ese día): nombre, tipo y consulta.
               Sin ninguna: «Sin diseño» (se puede escribir la ficha).
  Embudo       de bitacora.sql_bitacora sumado en todos los días que marcó: registros, procesados,
               contestados, con asesor, contactados (titular o tercero).
  KPI          nuevos localizados, acuerdos (y su valor), recaudo de esos acuerdos; % contactados.

Las fichas solo se agregan (una fila por cambio; vale la última). La copia de prueba usa
Omnic_Bitacora_Fichas_Prueba.

Cada carga de Omnic (Enviar, Ciclo, programaciones: app._ivr_guardar_cargue) agrega también una fila
con la hipótesis automática (hipotesis_bitacora), la descripción y el objetivo que se escribieron en
Enviar y quién cargó (jtortiz 14/12/2026). Esas filas llevan hipotesis (aunque sea ''); las de esta
página no (NULL). Al leer: la ficha es la última fila de esta página o la última carga con descripción
u objetivo; la hipótesis, la última no vacía; «cargó», el usuario de la primera carga.

Sin Flask: el cliente de BigQuery llega como parámetro.
"""
import json
import re
import threading
import time
from datetime import date, datetime

P = "capable-arbor-209819"
DATASET = f"{P}.Temporal"
CACHE_SEG = 600
CAMPOS_FICHA = ("objetivo", "diseno", "descripcion")
# Lo que se suma de bitacora.obtener por campaña (la base cuenta una vez: la mayor).
SUMAR = ["toma", "contestado", "intentos", "gestion_m", "tipificacion", "contactos", "localizacion",
         "cierre", "valor_acuerdos", "recaudo", "cierre_7d", "recaudo_7d"]
ORIGENES = {"ficha": "Ficha", "ciclo": "Ciclo", "terminator": "Terminator", "programacion": "Programación",
            "sin_diseno": "Sin diseño"}

_lock = threading.Lock()
_cache = {}
_listas = set()


def _sufijo() -> str:
    try:
        from modo_prueba import es_copia_prueba
        return "_Prueba" if es_copia_prueba() else ""
    except Exception:
        return ""


def tabla_fichas() -> str:
    return f"{DATASET}.Omnic_Bitacora_Fichas{_sufijo()}"


def _asegurar(client):
    from google.cloud import bigquery
    t = tabla_fichas()
    if t in _listas:
        return
    T = bigquery.SchemaField
    obj = bigquery.Table(t, schema=[T("campana", "STRING", "REQUIRED"), *[T(c, "STRING") for c in CAMPOS_FICHA],
                                    T("usuario", "STRING"), T("actualizado", "DATETIME"), T("hipotesis", "STRING")])
    obj.description = "Bitácora de tareas de EstaQ (bitacora_tareas.py): ficha de cada campaña, vale la última."
    client.create_table(obj, exists_ok=True)
    # Tablas de antes del 14/12/2026: sin hipótesis (la columna se agrega una vez).
    client.query(f"ALTER TABLE `{t}` ADD COLUMN IF NOT EXISTS hipotesis STRING").result()
    _listas.add(t)


# ─── Reglas puras ────────────────────────────────────────────────────────────

def limpiar_ficha(datos: dict) -> dict:
    """Solo los campos de la ficha, recortados (máx. 4.000 caracteres cada uno)."""
    return {c: str(datos.get(c) or "").strip()[:4000] for c in CAMPOS_FICHA}


def id_de_texto(texto: str) -> str:
    """«… (EstaQ 176411)» → '176411' ('' si no trae)."""
    m = re.search(r"EstaQ\D{0,3}(\d{4,})", texto or "", re.I)
    return m.group(1) if m else ""


def diseno_ciclo(t: dict) -> dict:
    """Fila de Omnic_Ciclo_Tareas → diseño. Terminator trae su descripción en pedido."""
    pedido = {}
    try:
        pedido = json.loads(t.get("pedido") or "{}") or {}
    except (TypeError, ValueError):
        pass
    lineas = []
    for g in pedido.get("descripcion") or []:
        if isinstance(g, dict):
            partes = [g.get("nombre"), g.get("quienes"), g.get("orden")]
            lineas.append(" · ".join(str(x) for x in partes if x))
        elif g:
            lineas.append(str(g))
    if not lineas:
        lineas = [x for x in [t.get("motivo"), t.get("estrategia")] if x]
    terminator = t.get("origen") == "terminator" or bool(pedido.get("terminator"))
    # La misma descripción del correo con los clientes (ciclo.descripcion_tarea): título · etapas · estrategia.
    try:
        import ciclo as _ci
        dc = _ci.descripcion_tarea({**t, "etapas": [e for e in str(t.get("etapas") or "").split(",") if e]})
        texto_ciclo = " · ".join(x for x in (dc.get("titulo"), dc.get("detalle")) if x)
    except Exception:
        texto_ciclo = ""
    return {
        "descripcion_ciclo": texto_ciclo,
        "origen": "terminator" if terminator else "ciclo",
        "tarea": t.get("nombre") or t.get("archivo") or "",
        "objetivo": t.get("etapas") or "",
        "diseno": " · ".join(x for x in [
            f"Canal {t['canal']}" if t.get("canal") else "",
            f"grupo {t['grupo']}" if t.get("grupo") else "",
            f"teléfono {t['telefono']}" if t.get("telefono") else "",
            f"{int(t['registros']):,} registros".replace(",", ".") if t.get("registros") else "",
            f"franja {t['franja']}" if t.get("franja") else "",
            f"envío {t['fecha_envio']}" if t.get("fecha_envio") else ""] if x),
        "descripcion": lineas,
        "autor": t.get("usuario") or "",
    }


def diseno_programacion(datos: dict, usuario: str = "") -> dict:
    d = datos or {}
    return {
        "origen": "programacion",
        "tarea": d.get("nombre") or "",
        "objetivo": d.get("tipo") or "",
        "diseno": " · ".join(str(x) for x in [d.get("tipo"), d.get("cuando"), d.get("horario"), d.get("destino")] if x),
        "descripcion": [f"Consulta: {d['consulta']}"] if d.get("consulta") else [],
        "autor": usuario or d.get("usuario") or "",
    }


def elegir_diseno(ficha: dict, automatico: dict) -> dict:
    """La ficha manda; lo automático queda en `automatico` para verlo debajo."""
    if ficha and any(ficha.get(c) for c in CAMPOS_FICHA):
        return {"origen": "ficha", "tarea": (automatico or {}).get("tarea", ""), "objetivo": ficha.get("objetivo", ""),
                "diseno": ficha.get("diseno", ""),
                "descripcion": [x for x in (ficha.get("descripcion") or "").splitlines() if x.strip()],
                "autor": ficha.get("usuario", ""), "actualizado": ficha.get("actualizado", ""),
                "automatico": automatico}
    if automatico:
        return {**automatico, "automatico": None}
    return {"origen": "sin_diseno", "tarea": "", "objetivo": "", "diseno": "", "descripcion": [], "autor": "",
            "automatico": None}


def por_campana(filas: list) -> list:
    """Filas día × campaña de bitacora.obtener → una por campaña (días que marcó, sumas)."""
    import bitacora as bi
    g = {}
    for f in filas:
        c = g.setdefault(str(f["campana"]), {"campana": str(f["campana"]), "nombre": f.get("nombre"), "tipo": f.get("tipo"),
                                             "operador": f.get("operador"), "operacion": f.get("operacion"),
                                             "base": 0, "dias": [], **{k: 0 for k in SUMAR}})
        c["dias"].append(f["fecha_corte"])
        c["base"] = max(c["base"], f.get("base") or 0)
        for k in SUMAR:
            c[k] += f.get(k) or 0
    out = []
    for c in g.values():
        c["dias"] = sorted(c["dias"])
        c["desde"], c["hasta"] = c["dias"][0], c["dias"][-1]
        c["pct_procesado"] = bi._pct(c["toma"], c["base"])
        c["pct_contestado"] = bi._pct(c["contestado"], c["toma"])
        c["pct_contacto_base"] = bi._pct(c["contactos"], c["base"])
        c["pct_acuerdo_contacto"] = bi._pct(c["cierre"], c["contactos"])
        out.append(c)
    return sorted(out, key=lambda c: (c["hasta"], c["campana"]), reverse=True)


# ─── BigQuery ────────────────────────────────────────────────────────────────

def leer_fichas(client, ids: list) -> dict:
    from google.cloud import bigquery
    if not ids:
        return {}
    _asegurar(client)
    # Ficha: la última fila de la página (hipotesis NULL) o de una carga con descripción u objetivo. Una
    # carga sin descripción no borra la ficha escrita antes.
    sql = f"""SELECT campana,
                ARRAY_AGG(IF(hipotesis IS NULL OR CONCAT(IFNULL(objetivo, ''), IFNULL(diseno, ''), IFNULL(descripcion, '')) != '',
                             STRUCT(objetivo, diseno, descripcion, usuario, actualizado), NULL)
                          IGNORE NULLS ORDER BY actualizado DESC LIMIT 1)[SAFE_OFFSET(0)] AS f,
                ARRAY_AGG(NULLIF(hipotesis, '') IGNORE NULLS ORDER BY actualizado DESC LIMIT 1)[SAFE_OFFSET(0)] AS hipotesis,
                ARRAY_AGG(IF(hipotesis IS NOT NULL, usuario, NULL) IGNORE NULLS ORDER BY actualizado LIMIT 1)[SAFE_OFFSET(0)] AS cargo,
                LOGICAL_OR(hipotesis IS NOT NULL) AS de_carga
              FROM `{tabla_fichas()}` WHERE campana IN UNNEST(@ids) GROUP BY campana"""
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ArrayQueryParameter("ids", "STRING", ids)])
    out = {}
    for r in client.query(sql, job_config=cfg).result():
        f = dict(r["f"].items()) if r["f"] else {}
        d = {"campana": r["campana"], **{c: f.get(c) for c in CAMPOS_FICHA}, "usuario": f.get("usuario") or "",
             "actualizado": f["actualizado"].strftime("%d/%m/%Y %H:%M") if f.get("actualizado") else "",
             "hipotesis": r["hipotesis"] or "", "cargo": r["cargo"] or "", "de_carga": bool(r["de_carga"])}
        out[d["campana"]] = d
    return out


def guardar_ficha(client, campana: str, datos: dict, usuario: str, ahora: datetime) -> dict:
    campana = str(campana or "").strip()
    if not campana.isdigit():
        raise ValueError("ID de campaña inválido")
    _asegurar(client)
    fila = {"campana": campana, **limpiar_ficha(datos), "usuario": usuario or "",
            "actualizado": ahora.replace(microsecond=0, tzinfo=None).isoformat()}
    errores = client.insert_rows_json(tabla_fichas(), [fila])
    if errores:
        raise RuntimeError(f"BigQuery no guardó la ficha: {errores}")
    with _lock:
        _cache.clear()
    return fila


def guardar_carga(client, campana: str, datos: dict, hipotesis: str, usuario: str, ahora: datetime) -> dict:
    """Fila de una carga de Omnic: descripción y objetivo de Enviar (pueden ir vacíos), la hipótesis
    automática ('' si no hubo parecidas) y quién cargó. Con un job de carga (no streaming): así ve la
    columna hipotesis aunque se acabe de agregar."""
    from google.cloud import bigquery
    campana = str(campana or "").strip()
    if not campana.isdigit():
        raise ValueError("ID de campaña inválido")
    _asegurar(client)
    fila = {"campana": campana, **limpiar_ficha(datos or {}), "usuario": usuario or "",
            "actualizado": ahora.replace(microsecond=0, tzinfo=None).isoformat(), "hipotesis": str(hipotesis or "")[:4000]}
    job = client.load_table_from_json([fila], tabla_fichas(), job_config=bigquery.LoadJobConfig(
        write_disposition="WRITE_APPEND", schema=client.get_table(tabla_fichas()).schema))
    job.result(timeout=120)
    with _lock:
        _cache.clear()
    return fila


def leer_automaticos(client, ids: list) -> dict:
    """{campaña: diseño} del Ciclo/Terminator y, si no, de las programaciones."""
    import ciclo_bq
    import programaciones_bq as pb
    from google.cloud import bigquery
    if not ids:
        return {}
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ArrayQueryParameter("ids", "STRING", ids)])
    out = {}
    try:
        sql = f"""SELECT c.campana_id, t.* FROM `{ciclo_bq.tabla('Cargas')}` c
                  JOIN `{ciclo_bq.tabla('Tareas')}` t ON t.id = c.tarea_id
                  WHERE c.campana_id IN UNNEST(@ids)
                  QUALIFY ROW_NUMBER() OVER (PARTITION BY c.campana_id ORDER BY c.cuando DESC) = 1"""
        for r in client.query(sql, job_config=cfg).result():
            d = dict(r.items())
            d["fecha_envio"] = d["fecha_envio"].isoformat() if d.get("fecha_envio") else ""
            out[str(d["campana_id"])] = diseno_ciclo(d)
    except Exception:
        pass   # sin tablas del Ciclo (copia nueva): se sigue con las programaciones
    try:
        sql = f"""WITH e AS (
                    SELECT REGEXP_EXTRACT(CONCAT(IFNULL(campana, ''), ' ', IFNULL(resultado, '')), r'(?i)EstaQ\\D{{0,3}}(\\d{{4,}})') AS cid,
                           copia, canal, id, fecha, usuario
                    FROM `{pb.tabla_ejecuciones()}`
                    WHERE fecha >= DATETIME_SUB(CURRENT_DATETIME('America/Bogota'), INTERVAL 70 DAY))
                  SELECT e.cid, e.usuario, p.datos FROM e
                  JOIN `{pb.tabla()}` p
                    ON p.copia = e.copia AND p.canal = e.canal AND p.id = e.id AND p.actualizado <= e.fecha
                  WHERE e.cid IN UNNEST(@ids)
                  QUALIFY ROW_NUMBER() OVER (PARTITION BY e.cid ORDER BY e.fecha DESC, p.actualizado DESC) = 1"""
        for r in client.query(sql, job_config=cfg).result():
            if str(r["cid"]) in out:
                continue
            try:
                datos = json.loads(r["datos"] or "{}")
            except ValueError:
                datos = {}
            out[str(r["cid"])] = diseno_programacion(datos, r["usuario"] or "")
    except Exception:
        pass
    return out


def obtener(client, corte: date, ahora: datetime, usuarios: list, refrescar: bool = False) -> dict:
    """Mes del corte: una fila por campaña con diseño, embudo y KPI (caché 10 min)."""
    import bitacora as bi
    clave = corte.isoformat()
    with _lock:
        hit = _cache.get(clave)
        if hit and not refrescar and time.time() - hit[0] < CACHE_SEG:
            return hit[1]
    filas = bi.obtener(client, corte, ahora, refrescar, usuarios=usuarios, solo_analitica=False)
    tareas = por_campana(filas)
    ids = [t["campana"] for t in tareas]
    autos, fichas = leer_automaticos(client, ids), leer_fichas(client, ids)
    for t in tareas:
        t["diseno"] = elegir_diseno(fichas.get(t["campana"]), autos.get(t["campana"]))
        t["origen"] = ORIGENES[t["diseno"]["origen"]]
    total = {k: sum(t[k] for t in tareas) for k in ["base", *SUMAR]}
    total.update(campanas=len(tareas), sin_diseno=sum(1 for t in tareas if t["diseno"]["origen"] == "sin_diseno"),
                 pct_contacto_base=bi._pct(total["contactos"], total["base"]),
                 pct_acuerdo_contacto=bi._pct(total["cierre"], total["contactos"]))
    r = {"tareas": tareas, "total": total, "desde": corte.replace(day=1).isoformat(), "corte": clave,
         "generado": ahora.strftime("%d/%m/%Y %H:%M")}
    with _lock:
        _cache[clave] = (time.time(), r)
    return r
