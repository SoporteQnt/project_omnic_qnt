"""
Campañas que salieron de una tarea de Analítica (Ciclo / Terminator / Excel manual): se reconocen
cruzando los clientes de la campaña con la base guardada de cada tarea (Temporal.Omnic_Ciclo_Clientes,
tareas de hasta 7 días antes de la campaña). Si al menos MINIMO % de la campaña está en una tarea,
la campaña es de esa tarea y su descripción es la que se aprobó (condiciones del pedido + bloques),
no una deducción.
"""
import json
import re

import pandas as pd

P = "capable-arbor-209819"
MINIMO = 90.0   # % de la campaña dentro de la tarea para decir que salió de ella

SQL = f"""
WITH base AS (
  SELECT CodCampanna AS id, MIN(Fecha) OVER (PARTITION BY CodCampanna) AS d, TRIM(Info1) AS c
  FROM `{P}.SalesForce.Campanas_Marcador` WHERE Fecha >= @desde AND CodCampanna IN UNNEST(@ids)
),
b AS (SELECT DISTINCT id, d, c FROM base),
tam AS (SELECT id, COUNT(*) n FROM b GROUP BY 1),
cl AS (SELECT DISTINCT tarea_id, fecha_envio, Contacto__c AS c, IFNULL(NULLIF(TRIM(Bloque), ''), '') AS bloque
       FROM `{P}.Temporal.Omnic_Ciclo_Clientes` WHERE fecha_envio >= DATE_SUB(@desde, INTERVAL 7 DAY)),
tc AS (SELECT tarea_id, COUNT(DISTINCT c) nt FROM cl GROUP BY 1),
t AS (SELECT * FROM `{P}.Temporal.Omnic_Ciclo_Tareas` WHERE fecha_envio >= DATE_SUB(@desde, INTERVAL 7 DAY)
      QUALIFY ROW_NUMBER() OVER (PARTITION BY id ORDER BY creada DESC) = 1),
k AS (
  SELECT b.id, cl.tarea_id, cl.bloque, COUNT(DISTINCT b.c) AS k
  FROM b JOIN cl ON cl.c = b.c AND cl.fecha_envio BETWEEN DATE_SUB(b.d, INTERVAL 7 DAY) AND b.d
  GROUP BY 1, 2, 3
)
SELECT k.id AS campana_id, k.tarea_id, k.bloque, k.k, tam.n, tc.nt, t.nombre AS tarea, t.usuario, t.origen,
       t.estado, CAST(t.fecha_envio AS STRING) AS fecha_envio, t.franja, t.estrategia, t.pedido
FROM k JOIN tam ON tam.id = k.id JOIN tc ON tc.tarea_id = k.tarea_id JOIN t ON t.id = k.tarea_id
"""


SQL_RECICLADAS = f"""
WITH b AS (SELECT CodCampanna AS id, MIN(Fecha) OVER (PARTITION BY CodCampanna) AS d, TRIM(Info1) AS c
           FROM `{P}.SalesForce.Campanas_Marcador` WHERE Fecha >= @desde AND CodCampanna IN UNNEST(@ids)),
t AS (SELECT id, nombre, CAST(fecha_envio AS STRING) AS f FROM `{P}.Temporal.Omnic_Ciclo_Tareas`
      QUALIFY ROW_NUMBER() OVER (PARTITION BY id ORDER BY creada DESC) = 1)
SELECT DISTINCT b.id AS campana_id, b.c, cl.tarea_id, t.nombre AS tarea, t.f
FROM (SELECT DISTINCT id, d, c FROM b) b
LEFT JOIN `{P}.Temporal.Omnic_Ciclo_Clientes` cl
  ON cl.Contacto__c = b.c AND cl.fecha_envio BETWEEN DATE_SUB(b.d, INTERVAL 45 DAY) AND b.d
LEFT JOIN t ON t.id = cl.tarea_id
"""


def recicladas(client, ids, desde) -> pd.DataFrame:
    """Campañas que juntan clientes de hasta 3 tareas de Analítica de los últimos 45 días (la operación
    reutiliza bases ya armadas). Voraz: la tarea que más clientes aporta, luego la que más agrega."""
    from google.cloud import bigquery
    if not ids:
        return pd.DataFrame()
    df = client.query(SQL_RECICLADAS, job_config=bigquery.QueryJobConfig(query_parameters=[
        bigquery.ArrayQueryParameter("ids", "STRING", list(ids)),
        bigquery.ScalarQueryParameter("desde", "DATE", desde)])).to_dataframe()
    salida = []
    for cid, g in df.groupby("campana_id"):
        todos = set(g.c)
        por_tarea = {t: set(x.c) for t, x in g.dropna(subset=["tarea_id"]).groupby("tarea_id")}
        info = g.dropna(subset=["tarea_id"]).drop_duplicates("tarea_id").set_index("tarea_id")
        cubiertos, partes = set(), []
        for _ in range(3):
            if not por_tarea:
                break
            t = max(por_tarea, key=lambda x: len(por_tarea[x] - cubiertos))
            nuevos = por_tarea.pop(t) - cubiertos
            if len(nuevos) < 0.05 * len(todos):
                break
            cubiertos |= nuevos
            partes.append(f"{_titulo(info.loc[t, 'tarea'])} del {info.loc[t, 'f']} ({100 * len(nuevos) / len(todos):.0f}%)")
        pct = 100 * len(cubiertos) / max(len(todos), 1)
        salida.append({"campana_id": cid, "pct_reciclado": round(pct, 1),
                       "descripcion_reciclada": "Reutiliza bases de Analítica: " + " + ".join(partes) if partes else ""})
    return pd.DataFrame(salida)


def _pedido(txt):
    try:
        return json.loads(txt or "{}")
    except ValueError:
        return {}


def _titulo(tarea: str) -> str:
    """'JURIDICO · Mañana · Contacto PERDIDO · Predictivo (Terminator)' → 'Contacto PERDIDO'."""
    partes = [p.strip() for p in str(tarea or "").split("·")]
    partes = [p for p in partes[1:] if not re.match(r"^(Mañana|Tarde)\b", p) and not re.search(r"\((Terminator|manual|Ciclo)\)$", p)]
    return " · ".join(partes) or str(tarea)


def _descripcion(g: pd.DataFrame) -> str:
    r = g.iloc[0]
    ped = _pedido(r.pedido)
    op = str(r.tarea).split("·")[0].strip()
    texto = [op, _titulo(r.tarea)]
    cond = (ped.get("condiciones") or "").strip()
    if cond:
        texto.append(cond)
    bloques = g[g.bloque != ""].sort_values("k", ascending=False)
    if len(bloques) > 1:   # tarea mixta: qué bloques trae esta campaña y cuántos
        nombres = {d.get("nombre"): d.get("quienes") for d in ped.get("descripcion") or [] if isinstance(d, dict)}
        texto.append("bloques: " + " + ".join(f"{b.bloque} ({b.k:,})" for b in bloques.itertuples()))
        del nombres
    elif not cond:
        est = re.split(r"[:·]", str(r.estrategia or ""), maxsplit=1)
        if len(est) > 1:
            texto.append(est[1].strip()[:220])
    return " · ".join(t for t in texto if t)


def de_tareas(client, ids, desde) -> pd.DataFrame:
    from google.cloud import bigquery
    df = client.query(SQL, job_config=bigquery.QueryJobConfig(query_parameters=[
        bigquery.ArrayQueryParameter("ids", "STRING", list(ids)),
        bigquery.ScalarQueryParameter("desde", "DATE", desde)])).to_dataframe()
    salida = []
    for cid, g in df.groupby("campana_id"):
        por_tarea = g.groupby("tarea_id").agg(k=("k", "sum"), n=("n", "first"), nt=("nt", "first"),
                                              estado=("estado", "first")).reset_index()
        # aprobadas primero; a igualdad, la que más clientes de la campaña tiene
        por_tarea["orden"] = por_tarea.estado.eq("aprobada").astype(int)
        mejor = por_tarea.sort_values(["k", "orden"], ascending=False).iloc[0]
        pct = 100 * mejor.k / mejor.n
        gt = g[g.tarea_id == mejor.tarea_id]
        r = gt.iloc[0]
        salida.append({
            "campana_id": cid, "tarea_id": mejor.tarea_id, "tarea": r.tarea, "tarea_origen": r.origen,
            "tarea_usuario": r.usuario, "tarea_fecha": r.fecha_envio, "tarea_estado": r.estado,
            "pct_campana_en_tarea": round(pct, 1), "pct_tarea_cargada": round(100 * mejor.k / mejor.nt, 1),
            "es_de_analitica": pct >= MINIMO, "descripcion_tarea": _descripcion(gt),
        })
    return pd.DataFrame(salida)
