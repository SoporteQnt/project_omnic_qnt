"""RBK, predictivo 04/12/2026 AM (jcdelgadillo 03/12/2026). Teléfono: estrategia de Esteban.

Universo: intradía de hoy, operación RBK (reglas de Terminator: etapa judicial, pagó este mes, acuerdo al día, paz y
salvo, Renuente/No interesado nunca a predictivo...); salen los que firmaron acuerdo (no anulado) o pagaron desde el 01/11/2026.
  Tarea 1: contacto efectivo en noviembre 2026 (gestiones, sin web/FB/IG) y ninguno en diciembre (gestiones o intradía).
           Orden: el contacto de noviembre más reciente primero.
  Tarea 2: pasan a PERDIDO el 01/01/2027 si no se contactan en diciembre: localizado_historico LOCALIZADO con el último
           contacto en junio 2026 y, desde el 03/12 a pedido de jcdelgadillo, también julio 2026 (pasan el 01/02/2027) (localizado = último contacto desde el 1.º del mes de hace 6 meses). Orden: el
           contacto más antiguo primero.
Uso: python consultas/especial_20261203/rbk_0412.py armar | subir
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
ENVIO, FRANJA, ARCHIVO = date(2026, 12, 4), "AM", "RBK"
DESDE_ACU, DESDE_LLAM, SKILL = date(2026, 11, 1), date(2026, 9, 3), ""
GRUPO = ci._sql_grupo("Operado_Por__c")

UNIVERSO = f"""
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
i AS (
  SELECT Contacto__c, ANY_VALUE(localizado_historico) AS loc, ANY_VALUE(Fecha_Ultimo_contacto) AS fuc,
         ANY_VALUE(Canal_Ult_Contacto) AS canal
  FROM `{P}.Campanas.Campanas_intradia` WHERE {GRUPO} = 'RBK' GROUP BY 1
),
u AS (SELECT Contacto__c AS cli, loc, fuc, canal FROM i WHERE Contacto__c NOT IN (SELECT Contacto__c FROM acu)
                                                       AND Contacto__c NOT IN (SELECT Contacto__c FROM pag))"""

SQL_T1 = f"""
WITH {UNIVERSO},
g AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f FROM `{P}.MySql.qnt_GestionOportunidad`
  WHERE ges_fechaGestion >= '2026-11-01' AND ID_ContactoSalesforce IN (SELECT cli FROM u)
    AND UPPER(ges_estadoContacto) IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO')
    AND UPPER(IFNULL(ges_canal, '')) NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM')
),
dic AS (
  SELECT cli FROM g WHERE f >= '2026-12-01'
  UNION DISTINCT
  SELECT cli FROM u WHERE DATE(fuc) >= '2026-12-01' AND UPPER(IFNULL(canal, '')) NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM')
)
SELECT cli, MAX(f) AS momento FROM g WHERE f < '2026-12-01' AND cli NOT IN (SELECT cli FROM dic) GROUP BY cli"""

SQL_T2 = f"""
WITH {UNIVERSO}
SELECT cli, fuc AS momento FROM u
WHERE loc = 'LOCALIZADO' AND DATE(fuc) BETWEEN '2026-06-01' AND '2026-07-31'"""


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
    en_ambas = l2["cli"].isin(l1["cli"])
    print(f"  en las dos: {en_ambas.sum()} (van en la tarea 1)")
    l2 = l2[~en_ambas]

    df = tm.leer_con_cache(client, hoy, ENVIO, fresco=accion == "subir")
    ocupados = tm.en_tareas(client, ENVIO)
    print("ya en llamadas del Ciclo el 04/12:", len(ocupados))

    tareas = []
    for k, lista, cond, motivo in (
        (1, l1, "contacto efectivo en noviembre 2026 y ninguno en diciembre; RBK; sin acuerdo ni pago desde 01/11/2026; "
                "el contacto de noviembre más reciente primero; teléfono de la estrategia de Esteban",
         "RBK 04/12 AM: contacto de noviembre sin contacto en diciembre"),
        (2, l2, "pasan a perdidos el 01/01/2027 si no se contactan en diciembre: LOCALIZADO con el último contacto en junio "
                "2026 (pasan el 01/01/2027) o julio 2026 (pasan el 01/02/2027; jcdelgadillo 03/12: «está muy pequeña»); RBK; sin acuerdo ni pago desde 01/11/2026; el contacto más antiguo primero; teléfono de la estrategia de Esteban",
         "RBK 04/12 AM: localizados que pasan a perdidos (último contacto en junio y julio)"),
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
        b = b.sort_values(["momento", "cli"], ascending=[k == 2, True]).drop(columns=["TelE", "Tipo_telefono", "momento"])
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
        desc[0]["orden"] = "el contacto de noviembre más reciente primero" if k == 1 else "el último contacto más antiguo primero (el primero en volverse perdido)"
        if accion == "armar":
            b.attrs["intensidad"] = ""
            print(f"Tarea {k}:", tm.guardar_excel(b, f"rbk_t{k}", ARCHIVO, "Predictivo", ENVIO, FRANJA, desc))
        else:
            r = tm.subir(client, b, "mixta", ARCHIVO, "Predictivo", ENVIO, FRANJA, "jcdelgadillo@qnt.com.co", motivo, cond, desc)
            print(f"SUBIDA tarea {k}: {r['id']} · {r['nombre']} · {r['registros']} registros", flush=True)


if __name__ == "__main__":
    main()
