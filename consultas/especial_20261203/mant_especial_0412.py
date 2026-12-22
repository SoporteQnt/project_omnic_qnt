"""Mantenimiento especial y moras altas, predictivo 04/12/2026 AM (jcdelgadillo 03/12/2026).

Universo: QNT_Comercial.Intradia_Mantenimiento de hoy con Operado_Por__c MANTENIMIENTO-ESP-QNT o
MANTENIMIENTO-QNT-MORAS-ALTAS, sin AsesorConfirmacion, mora != -99; salen los que firmaron acuerdo (no anulado) o
pagaron desde el 01/11/2026. Encima, las reglas de Terminator (etapa judicial cerrada, pagó este mes, acuerdo al día,
paz y salvo, Renuente/No interesado nunca a predictivo, contactados hoy si la tarea es hoy...).
  Tarea 1: llamada del marcador en el skill 9028 de los últimos 3 meses con más de 20 s hablados cuya gestión de ESA
           llamada (regla de tipificacion_marcador) es NO CONTESTA. Orden: la llamada más reciente primero.
  Tarea 2: contacto efectivo en septiembre 2026 (gestiones, sin web/FB/IG) y ninguno en diciembre (gestiones o
           intradía). Quien cumple las dos va en la tarea 2 (jcdelgadillo 03/12/2026). Orden: el contacto de septiembre más reciente primero.
Teléfono: estrategia de Esteban (bases.telefonos); si no trae, el de Terminator.
Uso: python consultas/especial_20261203/mant_especial_0412.py armar | subir
"""
import os
import sys
from datetime import date, datetime

RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, RAIZ)
sys.path.insert(0, os.path.join(RAIZ, "consultas", "catalogo"))
os.chdir(RAIZ)
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import pandas as pd
import pytz
from google.cloud import bigquery
from conexion_bigquery import get_bigquery_client
import terminator as tm
import ciclo as ci
import bases as bs

P = "capable-arbor-209819"
ENVIO, FRANJA, ARCHIVO = date(2026, 12, 4), "AM", "MANTENIMIENTO"
DESDE_ACU, DESDE_LLAM, SKILL = date(2026, 11, 1), date(2026, 9, 3), "9028"

UNIVERSO = f"""
m AS (
  SELECT Contacto__c FROM `{P}.QNT_Comercial.Intradia_Mantenimiento`
  WHERE Operado_Por__c IN ('MANTENIMIENTO-ESP-QNT', 'MANTENIMIENTO-QNT-MORAS-ALTAS')
    AND AsesorConfirmacion IS NULL AND (Altura_mora <> -99 OR Altura_mora IS NULL)
  GROUP BY 1
),
acu AS (
  SELECT DISTINCT Contacto__c FROM `{P}.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO')
    AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC' AND Fecha_Acuerdo_de_Pago >= @desde_acu
),
pag AS (
  SELECT DISTINCT Contacto__c FROM (
    SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted FROM `{P}.SalesForce.Registro_Pago__c`
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND SAFE_CAST(Valor_Pago__c AS FLOAT64) > 0
    AND SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) >= @desde_acu
),
u AS (SELECT Contacto__c AS cli FROM m WHERE Contacto__c NOT IN (SELECT Contacto__c FROM acu)
                                        AND Contacto__c NOT IN (SELECT Contacto__c FROM pag))"""

SQL_T1 = f"""
WITH {UNIVERSO},
llam0 AS (
  SELECT DISTINCT TRIM(Info1) AS cli, Fecha AS dia,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) AS t,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', Fecha_Llamada) AS colgo,
         SAFE_CAST(Tiempo_Hablado AS INT64) AS seg, NULLIF(TRIM(user_RBK), '') AS usr
  FROM `{P}.SalesForce.Campanas_Marcador`
  WHERE TRIM(CAST(Skill AS STRING)) = @skill AND Fecha >= @desde_llam AND SAFE_CAST(Tiempo_Hablado AS INT64) > 20
    AND TRIM(Info1) IN (SELECT cli FROM u) AND SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) IS NOT NULL
),
llam AS (
  SELECT *,
         COALESCE(IF(siguiente > t, siguiente, NULL), DATETIME(DATE_ADD(dia, INTERVAL 1 DAY))) AS fin,
         LEAST(COALESCE(IF(siguiente > t, siguiente, NULL), DATETIME(DATE_ADD(dia, INTERVAL 1 DAY))),
               DATETIME_ADD(COALESCE(IF(colgo >= t, colgo, NULL), DATETIME_ADD(t, INTERVAL seg SECOND)), INTERVAL 3 MINUTE)) AS cerca
  FROM (SELECT *, ROW_NUMBER() OVER () AS id, LEAD(t) OVER (PARTITION BY cli, dia ORDER BY t) AS siguiente FROM llam0)
),
g AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f, ges_resultadoPrincipal AS res,
         ges_estadoContacto AS est, NULLIF(TRIM(ges_userRbk), '') AS usr
  FROM `{P}.MySql.qnt_GestionOportunidad`
  WHERE ges_fechaGestion >= DATETIME_SUB(DATETIME(@desde_llam), INTERVAL 1 DAY) AND ID_ContactoSalesforce IN (SELECT cli FROM llam)
),
tip AS (
  SELECT l.id, ANY_VALUE(l.cli) AS cli, ANY_VALUE(l.t) AS t, ANY_VALUE(l.seg) AS seg,
         ARRAY_AGG(STRUCT(g.res AS res, g.est AS est)
                   ORDER BY (g.f < l.cerca) DESC,
                            IF(g.f < l.cerca, IFNULL(g.usr = l.usr, FALSE), FALSE) DESC,
                            IF(g.f < l.cerca, CASE UPPER(TRIM(g.est)) WHEN 'CLIENTE CONTACTADO' THEN 3
                                                   WHEN 'CONTACTO CON TERCERO' THEN 2 ELSE 1 END, 0) DESC,
                            IF(g.f < l.cerca, DATETIME_DIFF(l.t, g.f, SECOND), DATETIME_DIFF(g.f, l.t, SECOND))
                   LIMIT 1)[OFFSET(0)] AS gestion
  FROM llam l JOIN g ON g.cli = l.cli AND g.f >= DATETIME_SUB(l.t, INTERVAL 2 MINUTE) AND g.f < l.fin
  GROUP BY l.id
)
SELECT cli, DATE(t) AS fecha_llamada, t AS momento, seg AS segundos_hablados, COUNT(*) OVER (PARTITION BY cli) AS llamadas_nc
FROM tip WHERE UPPER(TRIM(gestion.res)) = 'NO CONTESTA'
QUALIFY ROW_NUMBER() OVER (PARTITION BY cli ORDER BY t DESC) = 1"""

SQL_T2 = f"""
WITH {UNIVERSO},
g AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f FROM `{P}.MySql.qnt_GestionOportunidad`
  WHERE ges_fechaGestion >= '2026-09-01' AND ID_ContactoSalesforce IN (SELECT cli FROM u)
    AND UPPER(ges_estadoContacto) IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO')
    AND UPPER(IFNULL(ges_canal, '')) NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM')
),
dic AS (
  SELECT cli FROM g WHERE f >= '2026-12-01'
  UNION DISTINCT
  SELECT Contacto__c FROM `{P}.Campanas.Campanas_intradia` WHERE DATE(Fecha_Ultimo_contacto) >= '2026-12-01'
    AND UPPER(IFNULL(Canal_Ult_Contacto, '')) NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM')
)
SELECT cli, MAX(f) AS momento, DATE(MAX(f)) AS contacto_sept, COUNT(DISTINCT DATE(f)) AS dias_contacto_sept
FROM g WHERE f >= '2026-09-01' AND f < '2026-10-01' AND cli NOT IN (SELECT cli FROM dic)
GROUP BY cli"""


def main():
    accion = sys.argv[1]
    client = get_bigquery_client()
    hoy = datetime.now(pytz.timezone(ci.TZ)).date()
    params = [bigquery.ScalarQueryParameter("desde_acu", "DATE", DESDE_ACU),
              bigquery.ScalarQueryParameter("desde_llam", "DATE", DESDE_LLAM),
              bigquery.ScalarQueryParameter("skill", "STRING", SKILL)]
    cfg = lambda: bigquery.QueryJobConfig(query_parameters=params)
    j1 = client.query(SQL_T1, job_config=cfg()); l1 = j1.to_dataframe()
    j2 = client.query(SQL_T2, job_config=cfg()); l2 = j2.to_dataframe()
    print(f"Consulta: tarea 1 {len(l1)} clientes ({bs._gb(j1)} GB) · tarea 2 {len(l2)} clientes ({bs._gb(j2)} GB)")
    en_ambas = l1["cli"].isin(l2["cli"])   # jcdelgadillo 03/12: los que cumplen las dos van en la de septiembre
    print(f"  en las dos: {en_ambas.sum()} (van en la tarea 2, septiembre)")
    l1 = l1[~en_ambas]

    df = tm.leer_con_cache(client, hoy, ENVIO, fresco=accion == "subir")
    ocupados = tm.en_tareas(client, ENVIO)
    print("ya en llamadas del Ciclo el 04/12:", len(ocupados))

    tareas = []
    for k, lista, cond, motivo in (
        (1, l1, f"tiempo hablado con tipificación NO CONTESTA: llamada del marcador en el skill {SKILL} desde el "
                f"{DESDE_LLAM.strftime('%d/%m/%Y')} con más de 20 s hablados y la gestión de esa llamada NO CONTESTA; "
                "Mantenimiento especial y moras altas (Intradia_Mantenimiento sin asesor de confirmación); sin acuerdo ni pago "
                "desde 01/11/2026; sin los que tuvieron contacto en septiembre y ninguno en diciembre (van en esa tarea); la llamada más reciente primero; teléfono de la estrategia de Esteban",
         "Mant. especial y moras altas 04/12 AM: tiempo hablado tipificado NO CONTESTA (últimos 3 meses)"),
        (2, l2, "contacto efectivo en septiembre 2026 y ninguno en diciembre; Mantenimiento especial y moras altas "
                "(Intradia_Mantenimiento sin asesor de confirmación); sin acuerdo ni pago desde 01/11/2026; incluye a los que también tienen "
                "tiempo hablado tipificado NO CONTESTA; el contacto de septiembre más reciente primero; teléfono de la estrategia de Esteban",
         "Mant. especial y moras altas 04/12 AM: contacto de septiembre sin contacto en diciembre"),
    ):
        d = df[df["cli"].isin(lista["cli"]) & (df["archivo"] == ARCHIVO)]
        fuera_tm = df[df["cli"].isin(lista["cli"]) & (df["archivo"] != ARCHIVO)]
        motivos = fuera_tm["fuera"].fillna("otra operación en el intradía de hoy").value_counts().to_dict()
        no_intra = len(lista) - len(d) - len(fuera_tm)
        camps = [c for c in tm.ORDEN if (d["campana"] == c).any()]
        print(f"\nTarea {k}: {len(lista)} de la consulta → {len(d)} en {ARCHIVO} de Terminator · fuera {motivos}"
              + (f" · {no_intra} no están en el intradía" if no_intra else ""))
        print("  por campaña:", d.groupby(["campana", "sub"]).size().to_dict(), "· fuera en Terminator:",
              d[d["campana"].isna()]["fuera"].value_counts().to_dict())
        b = tm.base_mixta(d, camps, ARCHIVO, "Predictivo", 5000, ocupados, hoy, ENVIO, "reciente")
        t, j = bs.telefonos(client, b["cli"].tolist())
        t = t.rename(columns={"Contacto__c": "cli", "Telefono": "TelE"})[["cli", "TelE", "Tipo_telefono"]]
        attrs = dict(b.attrs)
        b = b.merge(t, on="cli", how="left").merge(lista[["cli", "momento"]], on="cli", how="left")
        usa = b["TelE"].notna()
        b.loc[usa, "Origen"] = "Estrategia Esteban: " + b.loc[usa, "Tipo_telefono"].astype(str)
        b.loc[usa, "Telefono"] = b.loc[usa, "TelE"]
        b = b.sort_values(["momento", "cli"], ascending=[False, True]).drop(columns=["TelE", "Tipo_telefono", "momento"])
        attrs["universo"] = len(lista)
        attrs["fuera_previo"] = {**{f"{v} {m}": 0 for m, v in []},
                                 **({"son de otra operación hoy o quedan fuera por las reglas de Terminator": len(lista) - len(d[d["campana"].notna()])}
                                    if len(lista) > len(d[d["campana"].notna()]) else {})}
        attrs["orden"] = ""
        b.attrs = attrs
        print(f"  entran {len(b)} · teléfono: {b['Origen'].value_counts().to_dict()} · fuera en la base {attrs.get('fuera')}")
        ocupados |= set(b["cli"])
        tareas.append((k, b, cond, motivo))

    for k, b, cond, motivo in tareas:
        desc = tm.describir_mixta(b, "Predictivo", FRANJA, ENVIO, cond, tm.estados_telefono(client, b))
        desc[0]["orden"] = "la llamada NO CONTESTA más reciente primero" if k == 1 else "el contacto de septiembre más reciente primero"
        if accion == "armar":
            b.attrs["intensidad"] = ""
            print(f"Tarea {k}:", tm.guardar_excel(b, f"mant_especial_t{k}", ARCHIVO, "Predictivo", ENVIO, FRANJA, desc))
        else:
            r = tm.subir(client, b, "mixta", ARCHIVO, "Predictivo", ENVIO, FRANJA, "jcdelgadillo@qnt.com.co", motivo, cond, desc)
            print(f"SUBIDA tarea {k}: {r['id']} · {r['nombre']} · {r['registros']} registros", flush=True)


if __name__ == "__main__":
    main()
