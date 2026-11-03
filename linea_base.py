"""
linea_base.py — Punto de partida del Agente del marcador (paso 2 del recorrido, jcdelgadillo 03/11/2026):
cuántos clientes contactan por día los predictivos de Analítica ANTES del agente, para comparar
después con lo que logra el agente.

Misma regla que la Bitácora de Analítica (bitacora.py), para que las cifras cuadren con las que ya
conoce el equipo:
  Campañas      predictivas (Tipo «Predictivo…») con nombre de Analítica (aviso_campanas.PATRON_ANALITICA)
                o cargadas por el Ciclo (Omnic_Ciclo_Cargas: sus nombres no siempre dicen «ANA»).
                No se filtra por creador (eso solo está en el listado de EstaQ del día): una campaña
                de Comercial con «ANA» en el nombre entraría; el detalle por campaña permite revisarlo.
  Marcados      clientes que el marcador tomó (ciclo_bq._MARCADO = bitacora._PROCESADO).
  Contactados   clientes con gestión CLIENTE CONTACTADO (titular) ese día, desde la primera llamada de la
                campaña (-10 min; la Bitácora no lo exige y cuenta contactos previos), asignada a la campaña que
                lo llamó por última vez (+10 min) entre TODAS las del marcador, sin web/redes ni
                WhatsApp (bitacora: «asignada»). Terceros (CONTACTO CON TERCERO) aparte.
  Cualquier    además, como la evaluación del Ciclo (contactados_tarea): el cliente marcado contactado
  canal         ese día por cualquier canal desde que la campaña empezó, aunque lo gestionara otra campaña
                o un asesor (incluye lo de la campaña). Comparable con la evaluación del Ciclo, pero el Ciclo
                toma el inicio de FechaInicioMarcacion (que se reescribe) y por eso puede contar menos.
  Días          los que Campanas_Marcador trae sin Nombre/Tipo (30/09, 31/10/2026) no cuentan.
  Días          solo días hábiles (ciclo.dia_habil: sin domingos ni festivos); sábado aparte.

Una consulta (solo lectura, ~unos GB por mes: `python linea_base.py estimar …` lo dice antes) devuelve
una fila por día × campaña; `resumir` saca el punto de partida (promedio por día hábil, entre semana y
sábado, por operación, Ciclo vs otras cargas) sin BigQuery.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

P = "capable-arbor-209819"
TZ = "America/Bogota"
CARPETA = Path(__file__).resolve().parent / "modelos"
ARCHIVO_PUNTO = CARPETA / "punto_partida.json"        # el punto de partida fijado (antes del agente)
ARCHIVO_RECIENTE = CARPETA / "linea_base_reciente.json"  # la última medición para comparar contra él
SEMANAS_PUNTO = 4
DIAS_PARA_CONCLUIR = 10   # con menos días hábiles, una diferencia es un indicio, no una conclusión
# Estimación de lo que suma el agente (estimar_suma): un relleno marca hasta la hora de cierre de los
# asesores y rinde RENDIMIENTO_RELLENO de lo que rendía la base que se acabó (es de menor prioridad);
# el rango va de la cuarta parte a todo ese rendimiento.
CIERRE_SEMANA, CIERRE_SABADO = 17.0, 13.0
RENDIMIENTO_RELLENO = 0.5
MARCADA_TODA = 0.95       # una base con el 95 % marcado se acabó
# = ciclo_bq._MARCADO (sobre las columnas de `crudo`)
_MARCADO = ("(NOT STARTS_WITH(resultado, 'No Marcado') AND (intentos > 0 "
            "OR NOT STARTS_WITH(resultado, 'Pendiente Marcar')))")


def sql_linea_base(grupo_sql: str, tabla_cargas: str) -> str:
    """Día × campaña predictiva de Analítica entre @desde y @hasta: clientes, marcados, contactados
    (titular), terceros, intentos, operación (mayoría de sus clientes), hora de inicio y si la cargó
    el Ciclo de clientes (tabla_cargas = ciclo_bq.tabla('Cargas')). grupo_sql = ciclo._sql_grupo('Operado_Por__c')."""
    from aviso_campanas import PATRON_ANALITICA
    return f"""
WITH crudo AS (   -- Campanas_Marcador a veces repite cada registro idéntico: DISTINCT
  SELECT DISTINCT Fecha AS dia, CodCampanna AS id, TRIM(REGEXP_REPLACE(Nombre, r'\\s+', ' ')) AS nombre, Tipo AS tipo,
         TRIM(Info1) AS c, IFNULL(resultado, 'No Marcado') AS resultado,
         IFNULL(SAFE_CAST(conteo_llamadas AS INT64), 0) AS intentos,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) AS modif,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaInicioMarcacion) AS ini,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', Fecha_Llamada) AS llamada
  FROM `{P}.SalesForce.Campanas_Marcador`
  WHERE Fecha BETWEEN @desde AND @hasta AND IFNULL(TRIM(Info1), '') != ''
),
ciclo AS (SELECT campana_id, ANY_VALUE(nombre) AS nombre FROM `{tabla_cargas}` GROUP BY 1),
dias AS (   -- algunos días Campanas_Marcador llega sin Nombre/Tipo/inicio (p. ej. 30/09 y 31/10): incompletos
  SELECT dia, COUNTIF(tipo IS NULL) / COUNT(*) > 0.5 AS incompleto FROM crudo GROUP BY 1
),
m AS (   -- predictivas de Analítica: nombre de Analítica o cargada por el Ciclo (sus nombres no siempre dicen ANA)
  SELECT crudo.* REPLACE (COALESCE(crudo.nombre, k.nombre) AS nombre), k.campana_id IS NOT NULL AS del_ciclo
  FROM crudo LEFT JOIN ciclo k ON k.campana_id = crudo.id
  WHERE (STARTS_WITH(IFNULL(tipo, ''), 'Predictivo') OR (tipo IS NULL AND k.campana_id IS NOT NULL))
    AND (REGEXP_CONTAINS(UPPER(IFNULL(crudo.nombre, '')), r'{PATRON_ANALITICA.pattern}') OR k.campana_id IS NOT NULL)
),
-- la campaña empezó a marcar = su primera llamada (Fecha_Llamada). FechaInicioMarcacion NO sirve: se reescribe
-- cuando la campaña se reinicia o edita (21/10/2026: dice 17:53 y llamó desde las 07:00).
inicio AS (SELECT dia, id, COALESCE(MIN(llamada), MIN(modif), MIN(ini)) AS ini, MAX(llamada) AS fin FROM m GROUP BY 1, 2),
clientes AS (SELECT DISTINCT c FROM m),
llamadas AS (   -- de TODAS las campañas: la gestión va a la que llamó por última vez
  SELECT dia, id, c, MAX(IFNULL(modif, ini)) AS t FROM crudo WHERE c IN (SELECT c FROM clientes) GROUP BY 1, 2, 3
),
ges AS (
  SELECT Contacto__c AS c, DATETIME(Fecha_Gestion__c, '{TZ}') AS f, UPPER(TRIM(Estado_Contacto__c)) AS e,
         UPPER(TRIM(IFNULL(Canal__c, ''))) AS canal
  FROM `{P}.SalesForce.Gestion_Oportunidad__c`
  WHERE Fecha_Gestion__c >= TIMESTAMP(DATETIME(DATE_TRUNC(@desde, MONTH)), '{TZ}')   -- desde el 1 del mes: primer contacto del mes
    AND Fecha_Gestion__c < TIMESTAMP(DATETIME(DATE_ADD(@hasta, INTERVAL 1 DAY)), '{TZ}')
    AND Contacto__c IN (SELECT c FROM clientes) AND NOT IFNULL(IsDeleted, FALSE)
    AND UPPER(TRIM(IFNULL(Canal__c, ''))) NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM')
),
asignada AS (
  SELECT l.dia, l.id, g.c, g.e, g.f
  FROM ges g JOIN llamadas l ON l.c = g.c AND l.dia = DATE(g.f) AND l.t <= DATETIME_ADD(g.f, INTERVAL 10 MINUTE)
  WHERE l.t IS NOT NULL AND NOT STARTS_WITH(g.canal, 'WHATSAPP')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY g.c, g.f, g.e ORDER BY l.t DESC, l.id DESC) = 1
),
contacto AS (   -- solo lo que pasó desde que la campaña empezó a marcar (-10 min): lo de antes no lo trajo ella
  SELECT a.dia, a.id, a.c, LOGICAL_OR(a.e IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO')) AS titular,
         LOGICAL_OR(a.e IN ('CONTACTO CON TERCERO', 'CONTACTO_CON_TERCERO')) AS tercero
  FROM asignada a JOIN inicio i USING (dia, id)
  WHERE a.f >= DATETIME_SUB(IFNULL(i.ini, DATETIME(a.dia)), INTERVAL 10 MINUTE)
  GROUP BY 1, 2, 3
),
cli AS (
  SELECT dia, id, c, ANY_VALUE(nombre) AS nombre, LOGICAL_OR({_MARCADO}) AS marcado, SUM(intentos) AS intentos,
         MIN(ini) AS ini, LOGICAL_OR(del_ciclo) AS del_ciclo
  FROM m GROUP BY 1, 2, 3
),
libre AS (   -- como el Ciclo (contactados_tarea): contactado ese día por CUALQUIER canal (sin web) desde que la
             -- campaña empezó a marcar, aunque la gestión la haya hecho otra campaña o un asesor por su lado
  SELECT DISTINCT cli.dia, cli.id, cli.c
  FROM cli JOIN inicio USING (dia, id)
  JOIN ges g ON g.c = cli.c AND DATE(g.f) = cli.dia AND g.f >= DATETIME_SUB(IFNULL(inicio.ini, DATETIME(cli.dia)), INTERVAL 10 MINUTE)
  WHERE g.e IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO')
),
primero AS (   -- el día del primer contacto del titular en el mes (el «Primer contacto en el mes» del comité)
  SELECT c, DATE_TRUNC(DATE(f), MONTH) AS mes, MIN(DATE(f)) AS dia FROM ges
  WHERE e IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO') GROUP BY 1, 2
),
op AS (
  SELECT Contacto__c AS c, ANY_VALUE({grupo_sql}) AS grupo
  FROM `{P}.Campanas.Campanas_intradia` WHERE Contacto__c IN (SELECT c FROM clientes) GROUP BY 1
)
SELECT cli.dia, cli.id, ANY_VALUE(cli.nombre) AS nombre, COUNT(*) AS clientes, COUNTIF(cli.marcado) AS marcados,
       COUNTIF(cli.marcado AND IFNULL(k.titular, FALSE)) AS contactados,
       COUNTIF(cli.marcado AND IFNULL(k.tercero, FALSE) AND NOT IFNULL(k.titular, FALSE)) AS terceros,
       COUNTIF(cli.marcado AND (l.c IS NOT NULL OR IFNULL(k.titular, FALSE))) AS contactados_cualquier_canal,   -- incluye lo de la campaña
       COUNTIF(cli.marcado AND IFNULL(k.titular, FALSE) AND p.dia = cli.dia) AS primer_contacto_mes,   -- lo de la campaña que fue el primero del mes
       SUM(cli.intentos) AS intentos, EXTRACT(HOUR FROM ANY_VALUE(ii.ini)) AS hora_inicio,
       ANY_VALUE(ii.ini) AS ini, ANY_VALUE(ii.fin) AS fin,   -- primera y última llamada
       APPROX_TOP_COUNT(IFNULL(op.grupo, 'OTROS'), 1)[OFFSET(0)].value AS grupo,
       LOGICAL_OR(cli.del_ciclo) AS del_ciclo, ANY_VALUE(d.incompleto) AS dia_incompleto
FROM cli
LEFT JOIN contacto k ON k.dia = cli.dia AND k.id = cli.id AND k.c = cli.c
LEFT JOIN libre l ON l.dia = cli.dia AND l.id = cli.id AND l.c = cli.c
LEFT JOIN inicio ii ON ii.dia = cli.dia AND ii.id = cli.id
LEFT JOIN primero p ON p.c = cli.c AND p.mes = DATE_TRUNC(cli.dia, MONTH)
LEFT JOIN op ON op.c = cli.c
JOIN dias d ON d.dia = cli.dia
GROUP BY cli.dia, cli.id
UNION ALL   -- los días incompletos sin ninguna campaña reconocida también se marcan
SELECT d.dia, NULL, NULL, 0, 0, 0, 0, 0, 0, 0, NULL, NULL, NULL, NULL, FALSE, TRUE
FROM dias d WHERE d.incompleto AND d.dia NOT IN (SELECT dia FROM cli)"""


def sql_empresa() -> str:
    """Primer contacto en el mes de TODA la empresa por día (la tabla del comité, Contactos_Dias_Habiles_2,
    sin filtro de prohibidos; Performance › Diario quita además operadores y por eso muestra algo menos)."""
    return f"""
SELECT Fecha_Gestion__c AS dia, SUM(Contactos) AS contactos
FROM `{P}.Tablas_Reporteria.Contactos_Dias_Habiles_2`
WHERE Fecha_Gestion__c BETWEEN @desde AND @hasta GROUP BY 1"""


def leer(client, sql: str, params: dict, estimar: bool = False):
    """Filas (dicts) de la consulta; con estimar = solo los GB que leería (dry run, gratis)."""
    from google.cloud import bigquery
    cfg = bigquery.QueryJobConfig(
        query_parameters=[bigquery.ScalarQueryParameter(k, "DATE", v) for k, v in params.items()],
        dry_run=estimar, use_query_cache=not estimar)
    job = client.query(sql, job_config=cfg)
    if estimar:
        return job.total_bytes_processed / 1e9
    return [dict(r.items()) for r in job.result()]


# ─── Resumen (sin BigQuery) ─────────────────────────────────────────────────────

def _suma(filas: list) -> dict:
    s = {k: sum(int(f.get(k) or 0) for f in filas)
         for k in ("clientes", "marcados", "contactados", "terceros", "contactados_cualquier_canal", "primer_contacto_mes",
                   "intentos")}
    s["campanas"] = len(filas)
    s["tasa"] = s["contactados"] / s["marcados"] if s["marcados"] else 0.0
    return s


def _por_dia(filas: list, dias: list) -> dict:
    """Totales y promedio por día de un grupo de filas sobre `dias` (los días hábiles del tipo)."""
    s = _suma(filas)
    n = len(dias) or 1
    s.update(dias=len(dias), contactados_dia=s["contactados"] / n, marcados_dia=s["marcados"] / n,
             campanas_dia=s["campanas"] / n, cualquier_canal_dia=s["contactados_cualquier_canal"] / n,
             tasa_cualquier_canal=s["contactados_cualquier_canal"] / s["marcados"] if s["marcados"] else 0.0,
             primer_mes_dia=s["primer_contacto_mes"] / n)
    return s


def resumir(filas: list, desde: date, hasta: date, dia_habil, empresa: dict = None, reporte_modelo: dict = None) -> dict:
    """Punto de partida de `filas` (las de sql_linea_base). dia_habil(d) = ciclo.dia_habil. Los días
    hábiles sin ninguna campaña cuentan (con cero): así un día flojo baja el promedio. Los días que
    Campanas_Marcador trae incompletos (sin Nombre/Tipo) NO cuentan: no se sabe qué era de Analítica.
    empresa = {día: primer contacto del mes de toda la empresa} (sql_empresa) para saber qué parte de ese
    KPI del comité trajeron estos predictivos."""
    incompletos = sorted({f["dia"] for f in filas if f.get("dia_incompleto")})
    habiles = [desde + timedelta(days=i) for i in range((hasta - desde).days + 1)]
    habiles = [d for d in habiles if dia_habil(d) and d not in incompletos]
    semana = [d for d in habiles if d.weekday() < 5]
    sabados = [d for d in habiles if d.weekday() == 5]
    filas = [f for f in filas if f["dia"] in set(habiles) and f.get("id")]
    en = lambda dias: [f for f in filas if f["dia"] in set(dias)]
    out = {"desde": desde.isoformat(), "hasta": hasta.isoformat(),
           "dias_incompletos": [d.isoformat() for d in incompletos],
           "total": _por_dia(filas, habiles), "entre_semana": _por_dia(en(semana), semana),
           "sabado": _por_dia(en(sabados), sabados)}
    # antes y después de que el Ciclo empezara a cargar (su primer día con campaña en el rango)
    inicio = min((f["dia"] for f in filas if f["del_ciclo"]), default=None)
    out["inicio_ciclo"] = inicio.isoformat() if inicio else None
    if inicio:
        antes, con = [d for d in habiles if d < inicio], [d for d in habiles if d >= inicio]
        out["antes_ciclo"], out["con_ciclo"] = _por_dia(en(antes), antes), _por_dia(en(con), con)
        out["con_ciclo_solo_ciclo"] = _por_dia([f for f in en(con) if f["del_ciclo"]], con)
        out["con_ciclo_otras"] = _por_dia([f for f in en(con) if not f["del_ciclo"]], con)
        out["ciclo_provisional"] = len(con) < DIAS_PARA_CONCLUIR
    grupos = sorted({f["grupo"] for f in filas})
    out["por_operacion"] = sorted(({"grupo": g, **_por_dia([f for f in filas if f["grupo"] == g], habiles)} for g in grupos),
                                  key=lambda r: -r["contactados"])
    out["por_dia"] = [{"dia": d.isoformat(), **_suma([f for f in filas if f["dia"] == d])} for d in habiles]
    # semana a semana (lunes): para ver si el punto de partida es estable
    semanas = {}
    for d in habiles:
        semanas.setdefault(d - timedelta(days=d.weekday()), []).append(d)
    out["por_semana"] = []
    for l, ds in sorted(semanas.items()):
        ls = [d for d in ds if d.weekday() < 5]
        out["por_semana"].append({"semana": l.isoformat(), **_por_dia(en(ds), ds),
                                  "entre_semana": _por_dia(en(ls), ls)})
    # qué tanto se mueve de una semana a otra, de lunes a viernes (semanas con al menos 4 de esos días):
    # una semana fuera de este rango sí dice algo; dentro de él puede ser solo la variación normal
    llenas = [s["entre_semana"]["contactados_dia"] for s in out["por_semana"] if s["entre_semana"]["dias"] >= 4]
    out["rango_semanal"] = {"min": min(llenas), "max": max(llenas)} if llenas else None
    if empresa is not None:   # qué parte del primer contacto del mes de toda la empresa trajeron estos predictivos
        out["empresa"] = {}
        for k, ds in (("total", habiles), ("entre_semana", semana), ("sabado", sabados)):
            v = sum(int(empresa.get(d) or 0) for d in ds)
            out["empresa"][k] = {"dias": len(ds), "total": v, "primer_contacto_dia": v / len(ds) if ds else 0.0,
                                 "parte_analitica": out[k]["primer_contacto_mes"] / v if v else None}
        for d in out["por_dia"]:
            d["empresa"] = int(empresa.get(date.fromisoformat(d["dia"])) or 0)
    out["suma_agente"] = estimar_suma(filas, habiles, reporte_modelo)
    return out


def _curva(deciles: list):
    """Parte acumulada de los contactos al marcar la fracción x de la base, en ese orden (deciles del
    reporte del modelo de contacto: deciles_modelo o deciles_regla)."""
    xs, ys, f, c = [0.0], [0.0], 0.0, 0.0
    tf, tc = sum(d["filas"] for d in deciles) or 1, sum(d["contactos"] for d in deciles) or 1
    for d in deciles:
        f, c = f + d["filas"], c + d["contactos"]
        xs.append(f / tf)
        ys.append(c / tc)
    def en(x):
        for i in range(1, len(xs)):
            if x <= xs[i]:
                return ys[i - 1] + (ys[i] - ys[i - 1]) * (x - xs[i - 1]) / ((xs[i] - xs[i - 1]) or 1)
        return 1.0
    return en


def _hora(v) -> float | None:
    if v is None:
        return None
    if isinstance(v, str):
        v = datetime.fromisoformat(v)
    return v.hour + v.minute / 60


def estimar_suma(filas: list, dias: list, reporte_modelo: dict = None) -> dict:
    """Primeros contactos del mes por día hábil que el agente puede sumar (sin BigQuery):
      rellenos  las campañas que marcaron toda su base (MARCADA_TODA) y terminaron con al menos una hora
                antes del cierre de los asesores: en ese tiempo un relleno sigue marcando, a
                RENDIMIENTO_RELLENO de lo que rendía la campaña por hora;
      ordenar   en las que quedaron a medias, el modelo de contacto pone primero a quienes más contestan:
                lo que se alcanza a marcar trae curva_modelo(x) / curva_regla(x) − 1 más (x = parte marcada).
    `filas` = las de sql_linea_base de `dias`; reporte_modelo = el reporte guardado del modelo (sin él, ordenar = 0)."""
    cm = cr = None
    if reporte_modelo and reporte_modelo.get("prueba"):
        cm, cr = _curva(reporte_modelo["prueba"]["deciles_modelo"]), _curva(reporte_modelo["prueba"]["deciles_regla"])
    dset, rellenos, ordenar, campanas_relleno = set(dias), 0.0, 0.0, 0
    for f in filas:
        if f["dia"] not in dset or not f.get("id") or not f["clientes"]:
            continue
        x, nuevos = f["marcados"] / f["clientes"], f.get("primer_contacto_mes") or 0
        ini, fin = _hora(f.get("ini")), _hora(f.get("fin"))
        if x >= MARCADA_TODA and ini is not None and fin is not None:
            libres = (CIERRE_SABADO if f["dia"].weekday() == 5 else CIERRE_SEMANA) - fin
            if fin - ini >= 0.5 and libres >= 1:
                rellenos += nuevos / (fin - ini) * libres * RENDIMIENTO_RELLENO
                campanas_relleno += 1
        elif 0 < x < MARCADA_TODA and cm:
            ordenar += nuevos * (cm(x) / max(cr(x), 1e-9) - 1)
    n = len(dias) or 1
    return {"rellenos_dia": rellenos / n, "ordenar_dia": ordenar / n, "total_dia": (rellenos + ordenar) / n,
            "min_dia": (rellenos / 2 + ordenar) / n, "max_dia": (rellenos * 2 + ordenar) / n,
            "campanas_relleno": campanas_relleno, "dias": len(dias)}


def comparar(actual: dict, base: dict) -> dict:
    """Cambio de `actual` frente a `base` (dos resúmenes): contactados por día y tasa, en total, lunes a
    viernes, sábado y por operación. cambio = actual / base − 1 (None si la base es 0)."""
    def uno(a, b):
        if not a or not b or not a.get("dias") or not b.get("dias"):   # sin días que comparar
            return None
        cd = lambda x, y: (x / y - 1) if y else None
        return {"contactados_dia": a["contactados_dia"], "base_contactados_dia": b["contactados_dia"],
                "cambio_contactados": cd(a["contactados_dia"], b["contactados_dia"]),
                "tasa": a["tasa"], "base_tasa": b["tasa"], "cambio_tasa": cd(a["tasa"], b["tasa"]),
                "marcados_dia": a["marcados_dia"], "base_marcados_dia": b["marcados_dia"], "dias": a["dias"],
                "primer_mes_dia": a.get("primer_mes_dia"), "base_primer_mes_dia": b.get("primer_mes_dia"),
                "cambio_primer_mes": cd(a.get("primer_mes_dia") or 0, b.get("primer_mes_dia") or 0)}
    ops_b = {o["grupo"]: o for o in base.get("por_operacion", [])}
    rango = base.get("rango_semanal") or {}
    total = actual["entre_semana"]["contactados_dia"] if actual["entre_semana"]["dias"] else None
    return {"total": uno(actual["total"], base["total"]), "entre_semana": uno(actual["entre_semana"], base["entre_semana"]),
            "sabado": uno(actual["sabado"], base["sabado"]),
            "por_operacion": [{"grupo": o["grupo"], **(uno(o, ops_b.get(o["grupo"])) or {})} for o in actual.get("por_operacion", [])],
            "provisional": actual["entre_semana"]["dias"] < DIAS_PARA_CONCLUIR // 2,
            "fuera_de_rango": (None if not rango or total is None else "arriba" if total > rango["max"] else "abajo" if total < rango["min"] else "")}


def guardar(resumen: dict, filas: list, ruta: Path = None) -> Path:
    """JSON con el resumen y el detalle por día × campaña (sin clientes). Por defecto
    modelos/linea_base_<desde>_<hasta>.json."""
    ruta = ruta or CARPETA / f"linea_base_{resumen['desde']}_{resumen['hasta']}.json"
    ruta.parent.mkdir(parents=True, exist_ok=True)
    detalle = [{**f, "dia": f["dia"].isoformat()} for f in filas]
    ruta.write_text(json.dumps({"resumen": resumen, "campanas": detalle}, indent=1, ensure_ascii=False, default=str),
                    encoding="utf-8")
    return ruta


def leer_guardado(ruta: Path) -> dict | None:
    """El resumen guardado en `ruta` o None."""
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))["resumen"]
    except (OSError, ValueError, KeyError):
        return None


def medir(client, desde: date, hasta: date) -> tuple:
    """(resumen, filas) de desde..hasta, leyendo BigQuery (~0,5 GB por 4 semanas)."""
    import ciclo as ci
    import ciclo_bq as cb
    params = {"desde": desde, "hasta": hasta}
    filas = leer(client, sql_linea_base(ci._sql_grupo("Operado_Por__c"), cb.tabla("Cargas")), params)
    empresa = {f["dia"]: f["contactos"] for f in leer(client, sql_empresa(), params)}
    try:   # el reporte del modelo de contacto, para lo que suma ordenar (sin él solo cuentan los rellenos)
        import modelo_contacto as mc
        g = mc.cargar()
        reporte = g["reporte"] if g else None
    except Exception:
        reporte = None
    return resumir(filas, desde, hasta, ci.dia_habil, empresa, reporte), filas


# ─── Consola ────────────────────────────────────────────────────────────────────

def _n(v) -> str:
    return f"{int(round(v or 0)):,}".replace(",", ".")


def _pc(v) -> str:
    return f"{(v or 0) * 100:.2f} %".replace(".", ",")


def _imprimir(r: dict) -> None:
    t = r["total"]
    print(f"Punto de partida {r['desde']} a {r['hasta']} ({t['dias']} días hábiles con datos completos):")
    if r["dias_incompletos"]:
        print(f"  Sin contar (Campanas_Marcador incompleto): {', '.join(r['dias_incompletos'])}")
    for nombre, k in (("Todos los días hábiles", "total"), ("Lunes a viernes", "entre_semana"), ("Sábados", "sabado"),
                      (f"Antes del Ciclo (< {r['inicio_ciclo']})", "antes_ciclo"), ("Con el Ciclo", "con_ciclo"),
                      ("  · cargadas por el Ciclo", "con_ciclo_solo_ciclo"), ("  · otras cargas", "con_ciclo_otras")):
        s = r.get(k)
        if not s:
            continue
        if k == "con_ciclo" and r.get("ciclo_provisional"):
            nombre = f"Con el Ciclo ({s['dias']} días: indicio)"
        print(f"  {nombre:24} {_n(s['contactados_dia']):>6} contactados/día · {_n(s['marcados_dia']):>7} marcados/día · "
              f"tasa {_pc(s['tasa'])} · {_n(s['campanas_dia'])} campañas/día")
    if r.get("empresa"):
        print("  Primer contacto del mes (el KPI del comité): de la empresa y lo que trajeron estos predictivos:")
        for nombre, k in (("Lunes a viernes", "entre_semana"), ("Sábados", "sabado")):
            e = r["empresa"][k]
            if e["dias"]:
                print(f"    {nombre:16} empresa {_n(e['primer_contacto_dia']):>5}/día · predictivos de Analítica "
                      f"{_n(r[k]['primer_mes_dia']):>4}/día ({_pc(e['parte_analitica'])})")
    if r.get("suma_agente"):
        s = r["suma_agente"]
        print(f"  Lo que puede sumar el agente: {s['total_dia']:.1f} primeros contactos por día hábil "
              f"(rellenos {s['rellenos_dia']:.1f}, ordenar {s['ordenar_dia']:.1f}; rango {s['min_dia']:.1f}–{s['max_dia']:.1f})")
    print("  Contando el contacto por cualquier canal (como la evaluación del Ciclo):")
    for nombre, k in (("Lunes a viernes", "entre_semana"), ("Antes del Ciclo", "antes_ciclo"), ("Con el Ciclo", "con_ciclo")):
        if r.get(k):
            print(f"    {nombre:16} {_n(r[k]['cualquier_canal_dia']):>5} contactados/día · tasa {_pc(r[k]['tasa_cualquier_canal'])}")
    print("  Por operación (contactados/día · tasa):")
    for g in r["por_operacion"]:
        print(f"    {g['grupo']:14} {_n(g['contactados_dia']):>5} · {_pc(g['tasa'])}  ({_n(g['marcados'])} marcados en total)")
    if r.get("rango_semanal"):
        print(f"  De una semana a otra (lunes a viernes) se mueve entre {_n(r['rango_semanal']['min'])} y "
              f"{_n(r['rango_semanal']['max'])} contactados/día.")
    print("  Semana a semana (contactados/día · tasa):")
    for s in r["por_semana"]:
        e = s["entre_semana"]
        print(f"    {s['semana']}  {_n(s['contactados_dia']):>5} · {_pc(s['tasa'])}  ({s['dias']} días) · "
              f"lunes a viernes {_n(e['contactados_dia'])}")


def main(argv=None):
    import argparse
    import sys
    ap = argparse.ArgumentParser(description="Punto de partida del Agente del marcador")
    ap.add_argument("accion", choices=("estimar", "medir", "fijar"),
                    help="fijar = medir y dejarlo como el punto de partida contra el que se compara el agente")
    ap.add_argument("--desde", required=True, type=date.fromisoformat)
    ap.add_argument("--hasta", required=True, type=date.fromisoformat)
    a = ap.parse_args(argv)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from conexion_bigquery import get_bigquery_client
    import ciclo as ci
    import ciclo_bq as cb
    client = get_bigquery_client()
    gb = leer(client, sql_linea_base(ci._sql_grupo("Operado_Por__c"), cb.tabla("Cargas")),
              {"desde": a.desde, "hasta": a.hasta}, estimar=True)
    print(f"La consulta leería {gb:.1f} GB.")
    if a.accion == "estimar":
        return
    r, filas = medir(client, a.desde, a.hasta)
    _imprimir(r)
    print("Guardado:", guardar(r, filas))
    if a.accion == "fijar":
        print("Punto de partida:", guardar(r, filas, ARCHIVO_PUNTO))


if __name__ == "__main__":
    main()
