"""
bases_positivos.py — Bases de clientes positivos del mes (SMS + Robot + IVR) por operación.

Lo usa el agente de estrategias (.claude/agents/estratega.md) y se puede correr a mano:

    python bases_positivos.py --hasta 2026-10-26
    python bases_positivos.py --hasta 2026-10-26 --sin-contacto RBK,DIGITAL,QNT_COBRO,JURIDICO \
        --una-base RBK,DIGITAL --excluir "C:\\...\\Positivos_Octubre_RBK_01.xlsx"

Reglas (definidas por jcdelgadillo 23–26/10/2026):
  - Positivos del mes hasta --hasta: SMS (positivos_sms: clic, inbound, WhatsApp, pago), Robot
    (positivos: COD_ACT 102) e IVR (ivr_positivos: escuchó o interactuó). Un renglón por cliente;
    teléfono = el del positivo más reciente que traiga teléfono.
  - Operación = Operado_Por__c del intradía de hoy agrupado con informe_marcador.operacion; los
    SATELITES (externos) van en un archivo por operador; OTROS no se exporta.
  - Se excluyen: clientes que no están en el intradía, operadores prohibidos, Altura_mora -99,
    recaudo del mes (intradía Recaudo_Mes_Actual o Registro_Pago__c) y acuerdo del mes (intradía
    o Acuerdo_Pago__c, sin anulados).
  - --sin-contacto: en esas operaciones/archivos solo quedan LOCALIZADO y PERDIDO sin contacto
    efectivo en el mes (salen los NO_LOCALIZADO y los ya contactados).
  - Bases de --tamano (3.000 = tope de una tarea predictiva, que vale la pena entre 1.500 y 3.000) en las de --sin-contacto; --una-base deja solo la primera.
  - Orden: más positivos primero, luego el positivo más reciente.
  - Cada Excel: hoja "Base" (Contacto__c, Telefono) y "Detalle". Más Resumen.xlsx con los conteos.

Solo lee BigQuery. El robot no trae positivos desde el 15/10/2026 (robot apagado por pruebas).
"""

import argparse
import os
from datetime import date

import pandas as pd
from google.cloud import bigquery

import contacto as ct
import informe_marcador as im
import ivr_positivos
import positivos
import positivos_sms

P = "capable-arbor-209819"
COLUMNAS_DETALLE = ["Contacto__c", "Telefono", "Operado_Por__c", "Canales", "Positivos", "Ultimo_positivo"]


def _tel10(valor) -> str:
    s = "".join(ch for ch in str(valor or "") if ch.isdigit())
    return s[-10:] if len(s) >= 10 else ""


def leer_positivos(client, desde: date, hasta: date) -> pd.DataFrame:
    """Un renglón por cliente con sus canales positivos, cuántos positivos tuvo y el teléfono."""
    filas = []
    rob = positivos.consultar_positivos(client, desde.isoformat(), hasta.isoformat(), usar_cache=False)
    for r in rob.itertuples():
        filas.append(("ROBOT", r.Contacto__c, _tel10(r.TELEPHONE), f"{r.Fecha_dia} {int(r.Hora):02d}:00"))
    ivr = ivr_positivos.consultar_positivos_dia(client, desde.isoformat(), hasta.isoformat(), usar_cache=False)
    for r in ivr.itertuples():
        filas.append(("IVR", r.Contacto__c, _tel10(r.Celular), f"{r.Fecha_dia} {r.Hora}"))
    sms = positivos_sms._consultar(client, desde, hasta, "", "", refrescar=True)["positivos"]
    for r in sms:
        filas.append(("SMS", r["Contacto__c"], _tel10(r["telefono"]), r["fecha_sms"] or ""))
    print(f"Positivos: robot {len(rob)}, IVR {len(ivr)}, SMS {len(sms)}")

    df = pd.DataFrame(filas, columns=["canal", "Contacto__c", "Telefono", "ts"])
    df["Contacto__c"] = df["Contacto__c"].fillna("").astype(str).str.strip()
    df = df[df["Contacto__c"] != ""].sort_values("ts", ascending=False)
    por_cliente = df.groupby("Contacto__c")
    tel = df[df["Telefono"] != ""].drop_duplicates("Contacto__c").set_index("Contacto__c")["Telefono"]
    return pd.concat([
        por_cliente["canal"].apply(lambda s: " + ".join(sorted(set(s)))).rename("Canales"),
        por_cliente.size().rename("Positivos"),
        por_cliente["ts"].max().rename("Ultimo_positivo"),
        tel,
    ], axis=1).reset_index()


def marcar_exclusiones(client, base: pd.DataFrame, mes_ini: date) -> pd.DataFrame:
    """Cruza con el intradía de hoy, acuerdos y pagos del mes; deja Motivo_exclusion ('' = entra)."""
    def q(sql):
        cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter("ini", "DATE", mes_ini)])
        return client.query(sql, job_config=cfg).result().to_dataframe()

    # Tablas completas y el cruce en pandas: pasar ~100 mil ids como parámetro deja la consulta colgada.
    info = q(f"""
      SELECT Contacto__c, Operado_Por__c, IFNULL(Recaudo_Mes_Actual, 0) AS recaudo, Altura_mora,
             DATE(Fecha_Acuerdo_de_Pago__c_1) AS f_acuerdo, localizado_historico,
             DATE(Fecha_Ultimo_contacto, 'America/Bogota') AS f_contacto
      FROM `{P}.Campanas.Campanas_intradia`
      QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1""")
    acuerdos = q(f"""
      SELECT DISTINCT Contacto__c FROM (
        SELECT Contacto__c, Estado__c, Fecha_Acuerdo_de_Pago__c, IsDeleted
        FROM `{P}.SalesForce.Acuerdo_Pago__c`
        QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY SystemModstamp DESC, LastModifiedDate DESC) = 1)
      WHERE NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO') AND NOT IFNULL(IsDeleted, FALSE)
        AND DATE(Fecha_Acuerdo_de_Pago__c) >= @ini""")
    pagos = q(f"""
      SELECT DISTINCT Contacto__c FROM (
        SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted
        FROM `{P}.SalesForce.Registro_Pago__c`
        QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
      WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND Valor_Pago__c > 0
        AND SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) >= @ini""")

    base = base.merge(info, on="Contacto__c", how="left")
    acuerdo_mes = (pd.to_datetime(base["f_acuerdo"]) >= pd.Timestamp(mes_ini)) | base["Contacto__c"].isin(set(acuerdos["Contacto__c"]))
    recaudo_mes = (base["recaudo"] > 0) | base["Contacto__c"].isin(set(pagos["Contacto__c"]))
    motivo = pd.Series("", index=base.index)
    reglas = [
        (base["Operado_Por__c"].isna(), "No está en el intradía"),
        (base["Operado_Por__c"].isin(ct.OPERADORES_PROHIBIDOS), "Operador prohibido"),
        (base["Altura_mora"] == -99, "Altura_mora -99"),
        (recaudo_mes, "Recaudo del mes"),
        (acuerdo_mes, "Acuerdo del mes"),
        (base["Telefono"].isna(), "Sin teléfono"),
    ]
    for condicion, texto in reglas:
        motivo[(motivo == "") & condicion.fillna(False)] = texto
    base["Motivo_exclusion"] = motivo
    base["Operacion"] = [im.operacion(o) if isinstance(o, str) else "" for o in base["Operado_Por__c"]]
    base["Archivo"] = [o if g == "SATELITES" else g for g, o in zip(base["Operacion"], base["Operado_Por__c"])]
    return base


def generar(hasta: date, salida: str, prefijo: str, sin_contacto=(), una_base=(), tamano=3000, excluir_archivos=()):
    client = __import__("conexion_bigquery").get_bigquery_client()
    mes_ini = hasta.replace(day=1)
    base = marcar_exclusiones(client, leer_positivos(client, mes_ini, hasta), mes_ini)
    ok = base[(base["Motivo_exclusion"] == "") & (base["Operacion"] != "OTROS")].copy()

    seg = ok["Archivo"].isin(sin_contacto)
    queda = ok["localizado_historico"].isin(["LOCALIZADO", "PERDIDO"]) & ~(pd.to_datetime(ok["f_contacto"]) >= pd.Timestamp(mes_ini))
    quitados = ok[seg & ~queda]
    ok = ok[~seg | queda]

    enviados = set()
    for ruta in excluir_archivos:
        enviados |= set(pd.read_excel(ruta, sheet_name="Base")["Contacto__c"])
    ok = ok[~ok["Contacto__c"].isin(enviados)]

    os.makedirs(salida, exist_ok=True)
    resumen = []
    for archivo, g in ok.groupby("Archivo"):
        g = g.sort_values(["Positivos", "Ultimo_positivo"], ascending=False)
        partes = [g.iloc[i:i + tamano] for i in range(0, len(g), tamano)] if archivo in sin_contacto else [g]
        if archivo in una_base:
            partes = partes[:1]
        for n, parte in enumerate(partes, 1):
            nombre = f"{archivo}_{n:02d}" if archivo in sin_contacto else archivo
            with pd.ExcelWriter(os.path.join(salida, f"{prefijo}_{nombre}.xlsx")) as w:
                parte[["Contacto__c", "Telefono"]].to_excel(w, sheet_name="Base", index=False)
                parte[COLUMNAS_DETALLE].to_excel(w, sheet_name="Detalle", index=False)
            resumen.append({"Archivo": nombre, "Operacion": g["Operacion"].iloc[0], "Clientes": len(parte),
                            **{c: int(parte["Canales"].str.contains(c).sum()) for c in ("SMS", "ROBOT", "IVR")}})

    res = pd.DataFrame(resumen).sort_values(["Operacion", "Archivo"])
    exc = base[base["Motivo_exclusion"] != ""]["Motivo_exclusion"].value_counts()
    exc = exc.rename_axis("Motivo").reset_index(name="Clientes")
    sin = quitados.assign(Motivo=["Ilocalizado" if l == "NO_LOCALIZADO" else "Contacto efectivo en el mes"
                                  for l in quitados["localizado_historico"]]).groupby(["Archivo", "Motivo"]).size()
    with pd.ExcelWriter(os.path.join(salida, "Resumen.xlsx")) as w:
        res.to_excel(w, sheet_name="Archivos", index=False)
        exc.to_excel(w, sheet_name="Excluidos", index=False)
        sin.reset_index(name="Clientes").to_excel(w, sheet_name="Filtro sin contacto", index=False)
    print(res.to_string(index=False))
    print(exc.to_string(index=False))
    print(f"Ya enviados quitados: {len(enviados)} en los archivos de --excluir")
    print("Salida:", salida)
    return res


def _lista(texto: str) -> tuple:
    return tuple(x.strip() for x in (texto or "").split(",") if x.strip())


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--hasta", required=True, help="Último día de positivos (AAAA-MM-DD); el mes sale de aquí")
    a.add_argument("--salida", help="Carpeta (por defecto Descargas\\Estrategias_<hasta>)")
    a.add_argument("--prefijo", help="Inicio del nombre de cada Excel (por defecto Positivos_<DD-MM>)")
    a.add_argument("--sin-contacto", default="", help="Archivos/operaciones con filtro localizado+perdido sin contacto del mes")
    a.add_argument("--una-base", default="", help="De estas, solo la primera base")
    a.add_argument("--tamano", type=int, default=3000, help="Registros por base (tarea predictiva: 1.500–3.000)")
    a.add_argument("--excluir", action="append", default=[], help="Excel ya enviado (hoja Base) cuyos clientes no se repiten")
    o = a.parse_args()
    h = date.fromisoformat(o.hasta)
    generar(h, o.salida or os.path.join(os.path.expanduser("~"), "Downloads", f"Estrategias_{h:%d-%m-%Y}"),
            o.prefijo or f"Positivos_{h:%d-%m}", _lista(o.sin_contacto), _lista(o.una_base), o.tamano, o.excluir)
