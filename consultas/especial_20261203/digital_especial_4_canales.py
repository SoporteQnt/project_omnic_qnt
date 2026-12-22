"""DIGITAL_ESPECIAL (base que se vende), SIN oferta especial (decidido 03/12/2026): bases de MAIL, SMS, IVR (Signostech) y PREDICTIVO (jcdelgadillo 03/12/2026).

Quiénes (intradía de hoy, Operado_Por__c = DIGITAL_ESPECIAL), decidido el 03/12/2026:
  - Salen de las 4: paz y salvo / PYS, mora -99, saldo 0, acuerdo abierto hoy (último acuerdo VIGENTE / PENDIENTE
    APROBACION / GENERADO), acuerdo firmado este mes (no anulado), pago este mes, contacto efectivo hoy y el filtro
    de cartera de Omnic (etapas judiciales cerradas, recaudo del mes…).
  - MAIL: localizados + perdidos con correo válido (email_1, si no 2, si no 3).
  - SMS: toda la base con celular. Dos textos: SMS_CON_MAIL (recibieron MAIL; lleva el correo enmascarado) y SMS_SIN_MAIL.
  - IVR: no localizados, la base completa todos los días (sin partes).
  - PREDICTIVO: localizados.
Teléfono: estrategia de Esteban (consultas/telefonos_intradia_simulacion.py, sin tutela ni lista negra). Llamadas = n1
(incluye relleno «solo llamada»); SMS = primer celular (3XXXXXXXXX) entre n1, n2, n3, nunca el relleno.
Uso: python consultas/especial_20261203/digital_especial_4_canales.py   (solo lee BigQuery; deja los Excel en Descargas)
"""
import os
import re
import sys
from datetime import date

RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, RAIZ)
sys.path.insert(0, os.path.join(RAIZ, "consultas", "catalogo"))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import importlib.util
import pandas as pd
from google.cloud import bigquery
from conexion_bigquery import get_bigquery_client
import bases as B
import filtro_cartera

P = "capable-arbor-209819"
OPERADOR = "DIGITAL_ESPECIAL"
BANCOS = {"Banco de Bogota": "Banco de Bogotá", "Bancamia": "Bancamía", "Itau": "Itaú", "Bbva": "BBVA",
          "Av Villas": "AV Villas", "Banco Union": "Banco Unión", "Fga": "FGA"}

SQL = f"""
WITH i AS (
  SELECT * FROM `{P}.Campanas.Campanas_intradia` WHERE Operado_Por__c = @operador
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
ult AS (
  SELECT Contacto__c, UPPER(IFNULL(Estado__c, '')) AS est FROM `{P}.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC'
    AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO PROPUESTA') AND Contacto__c IN (SELECT Contacto__c FROM i)
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Fecha_Acuerdo_de_Pago DESC, CreatedDate DESC) = 1
),
acu_mes AS (
  SELECT DISTINCT Contacto__c FROM `{P}.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO')
    AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC' AND Fecha_Acuerdo_de_Pago >= @ini
),
pys AS (SELECT DISTINCT Contacto__c FROM `{P}.Temporal.Omnic_Acuerdos_Ultima` WHERE UPPER(IFNULL(Estado__c, '')) LIKE '%PYS%'),
pag AS (
  SELECT DISTINCT Contacto__c FROM (
    SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted FROM `{P}.SalesForce.Registro_Pago__c`
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND SAFE_CAST(Valor_Pago__c AS FLOAT64) > 0
    AND SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) >= @ini
),
hoy AS (
  SELECT DISTINCT ID_ContactoSalesforce AS cli FROM `{P}.MySql.qnt_GestionOportunidad`
  WHERE DATE(ges_fechaGestion) = @hoy AND UPPER(ges_estadoContacto) IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO')
    AND UPPER(IFNULL(ges_canal, '')) NOT IN {B.WEB} AND ID_ContactoSalesforce IN (SELECT Contacto__c FROM i)
)
SELECT i.Contacto__c, i.Name AS Nombre, i.NombreCompleto AS Nombre_completo, i.Entidad_principal AS Entidad,
  i.localizado_historico AS Estado_localizacion, i.Saldo_Capital_cliente AS Saldo_capital, i.Saldo_Total_cliente AS Saldo_total,
  i.Altura_mora, i.Operado_Por__c AS Operador, i.email_1, i.email_2, i.email_3,
  CASE
    WHEN pys.Contacto__c IS NOT NULL OR UPPER(IFNULL(i.Estado_Acuerdo_Pago_1, '')) LIKE '%PYS%' THEN 'paz y salvo / PYS'
    WHEN IFNULL(i.Altura_mora, 0) = -99 THEN 'mora -99'
    WHEN IFNULL(i.Saldo_Capital_cliente, 0) <= 0 THEN 'saldo 0'
    WHEN ult.est IN ('VIGENTE', 'PENDIENTE APROBACION', 'GENERADO') THEN 'acuerdo abierto (' || ult.est || ')'
    WHEN acu_mes.Contacto__c IS NOT NULL
      OR IFNULL(SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) >= @ini, FALSE) THEN 'acuerdo firmado este mes'
    WHEN pag.Contacto__c IS NOT NULL OR IFNULL(i.Recaudo_Mes_Actual, 0) > 0 THEN 'pago este mes'
    WHEN hoy.cli IS NOT NULL OR (DATE(i.Fecha_Ultimo_contacto) = @hoy AND UPPER(IFNULL(i.Canal_Ult_Contacto, '')) NOT IN {B.WEB})
      THEN 'contacto efectivo hoy'
  END AS Motivo_exclusion
FROM i
LEFT JOIN ult USING (Contacto__c) LEFT JOIN acu_mes USING (Contacto__c) LEFT JOIN pys USING (Contacto__c)
LEFT JOIN pag USING (Contacto__c) LEFT JOIN hoy ON hoy.cli = i.Contacto__c
"""

RE_MAIL = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
MAIL_BASURA = ("notiene", "no tiene", "sincorreo", "noaplica", "correo@", "prueba@", "@qnt.com.co", "xxx")


def correo(r):
    for c in ("email_1", "email_2", "email_3"):
        v = str(r[c] or "").strip().lower() if r[c] == r[c] else ""
        if v and RE_MAIL.match(v) and not any(b in v for b in MAIL_BASURA):
            return v
    return None


def enmascarar(m):
    """juanperez@gmail.com -> ju*******@gmail.com"""
    if not isinstance(m, str):
        return None
    u, d = m.split("@", 1)
    vis = 2 if len(u) > 3 else 1
    return u[:vis] + "*" * 5 + "@" + d


def telefonos(client, clis):
    """Como bases.telefonos pero con n1, n2, n3 (para buscar celular para SMS)."""
    argv, sys.argv = sys.argv, [sys.argv[0]]
    spec = importlib.util.spec_from_file_location("sim", os.path.join(RAIZ, "consultas", "telefonos_intradia_simulacion.py"))
    sim = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sim)
    sys.argv = argv
    sql = "WITH i AS" + sim.SQL.split(" AS\nWITH i AS", 1)[1]
    sql = sql.replace(f"FROM `{sim.P}.Campanas.Campanas_intradia` GROUP BY 1",
                      f"FROM `{sim.P}.Campanas.Campanas_intradia` WHERE Operado_Por__c = '{OPERADOR}' GROUP BY 1", 1)
    assert f"Operado_Por__c = '{OPERADOR}' GROUP BY 1" in sql
    t, j = B.traer(client, sql, [])
    t = t[t["Contacto__c"].isin(set(clis))]
    si = lambda x: bool(x) if x is not None and x == x and str(x) != "<NA>" else False
    t["Tipo_telefono"] = ["relleno (solo llamada)" if si(r) else (f"contacto {tt}" if si(tc) else "modelo")
                          for r, tc, tt in zip(t["n1_relleno"], t["n1_es_tc"], t["tc_tipo"])]

    def cel(row):
        cands = [row["n2"], row["n3"]] if si(row["n1_relleno"]) else [row["n1"], row["n2"], row["n3"]]
        for x in cands:
            if isinstance(x, str) and re.fullmatch(r"3\d{9}", x):
                return x
        return None
    t["Celular_SMS"] = t.apply(cel, axis=1)
    return t.rename(columns={"n1": "Telefono"})[["Contacto__c", "Telefono", "Tipo_telefono", "Celular_SMS"]], j


def main():
    hoy = date.today()
    client = get_bigquery_client()
    params = [bigquery.ScalarQueryParameter("operador", "STRING", OPERADOR),
              bigquery.ScalarQueryParameter("ini", "DATE", hoy.replace(day=1)),
              bigquery.ScalarQueryParameter("hoy", "DATE", hoy)]
    d, j = B.traer(client, SQL, params)
    print(f"{OPERADOR} en el intradía hoy: {len(d)} (leyó {B._gb(j)} GB) · "
          + " · ".join(f"{k} {v}" for k, v in d["Estado_localizacion"].value_counts().items()))

    # filtro de cartera de Omnic (obligatorio en toda base que se carga o envía)
    exc = filtro_cartera.cargar_excluidos(client, hoy)
    m = d["Contacto__c"].map(lambda c: exc.get(str(c).strip()))
    d.loc[d["Motivo_exclusion"].isna() & m.notna(), "Motivo_exclusion"] = "filtro de cartera: " + m.astype(str)

    excluidos = d[d["Motivo_exclusion"].notna()].copy()
    d = d[d["Motivo_exclusion"].isna()].copy()
    print("Salen:")
    for k, v in excluidos["Motivo_exclusion"].value_counts().items():
        print(f"  {k}: {v}")
    print(f"Quedan: {len(d)} · " + " · ".join(f"{k} {v}" for k, v in d["Estado_localizacion"].value_counts().items()))

    t, jt = telefonos(client, d["Contacto__c"].tolist())
    d = d.merge(t, on="Contacto__c", how="left")
    d["Correo"] = d.apply(correo, axis=1)
    d["Correo_enmascarado"] = d["Correo"].map(enmascarar)
    pesos = lambda v: f"{v:,.0f}".replace(",", ".") if v == v and v is not None and v > 0 else None
    d["NombreBanco"] = (d["Entidad"].fillna("").str.upper().str.replace(r"\s*\d+(P\d+)?$", "", regex=True)
                        .str.strip().str.title().str.replace(" De ", " de ").str.replace(" Y ", " y ")
                        .replace(BANCOS))
    d["Saldtototal"] = d["Saldo_total"].astype(float).map(pesos)

    d["Nombre"] = d["Nombre"].fillna("").str.strip().str.title()
    print(f"Teléfonos (leyó {B._gb(jt)} GB): " + " · ".join(f"{k} {v}" for k, v in d["Tipo_telefono"].value_counts().items())
          + f" · sin teléfono {int(d['Telefono'].isna().sum())} · con celular para SMS {int(d['Celular_SMS'].notna().sum())}")
    d = d.sort_values(["Estado_localizacion", "Saldo_capital"], ascending=[True, False]).reset_index(drop=True)

    det = ["Contacto__c", "Nombre", "Nombre_completo", "Entidad", "Estado_localizacion", "Saldo_capital", "Saldo_total",
           "Altura_mora", "Operador"]
    loc_perd = d["Estado_localizacion"].isin(["LOCALIZADO", "PERDIDO"])

    # MAIL
    mail = d[loc_perd & d["Correo"].notna()].copy()
    # SMS
    con_cel = d[d["Celular_SMS"].notna()].copy()
    con_cel["Recibe_mail"] = con_cel["Contacto__c"].isin(mail["Contacto__c"])
    sms_mail = con_cel[con_cel["Recibe_mail"]].copy()
    sms_sin = con_cel[~con_cel["Recibe_mail"]].copy()
    # IVR y PREDICTIVO
    ivr = d[(d["Estado_localizacion"] == "NO_LOCALIZADO") & d["Telefono"].notna()].copy()
    pred = d[(d["Estado_localizacion"] == "LOCALIZADO") & d["Telefono"].notna()].copy()

    carpeta = os.path.join(os.path.expanduser("~"), "Downloads", f"DIGITAL_ESPECIAL_4_canales_{hoy.strftime('%d-%m-%Y')}")
    os.makedirs(carpeta, exist_ok=True)

    def guardar(nombre, hojas):
        ruta = os.path.join(carpeta, nombre)
        with pd.ExcelWriter(ruta) as w:
            for h, df in hojas:
                df.to_excel(w, sheet_name=h, index=False)
        return ruta

    def numerar(df):
        df = df.reset_index(drop=True)
        df.insert(0, "Consecutivo", range(1, len(df) + 1))
        return df

    mail_x = numerar(mail[["Correo", "Nombre", "NombreBanco", "Saldtototal", "Contacto__c", "Estado_localizacion"]])
    guardar("1_MAIL.xlsx", [("MAIL", mail_x)])

    cols_sms = ["Celular_SMS", "Nombre", "NombreBanco", "Saldtototal", "Contacto__c", "Estado_localizacion"]
    sms_mail_x = numerar(sms_mail[cols_sms + ["Correo_enmascarado"]].rename(columns={"Celular_SMS": "Telefono"}))
    sms_sin_x = numerar(sms_sin[cols_sms].rename(columns={"Celular_SMS": "Telefono"}))
    guardar("2_SMS.xlsx", [("SMS_CON_MAIL", sms_mail_x), ("SMS_SIN_MAIL", sms_sin_x)])

    cols_voz = ["Telefono", "Nombre", "NombreBanco", "Saldtototal", "Contacto__c", "Estado_localizacion", "Tipo_telefono"]
    ivr_x = numerar(ivr[cols_voz])
    guardar("3_IVR_Signostech.xlsx", [("IVR", ivr_x)])

    pred_x = numerar(pred[cols_voz])
    guardar("4_PREDICTIVO.xlsx", [("PREDICTIVO", pred_x)])

    resumen = pd.DataFrame([
        ("DIGITAL_ESPECIAL en el intradía", len(d) + len(excluidos)),
        ("Excluidos (ver hoja Excluidos)", len(excluidos)),
        ("Quedan", len(d)),
        ("MAIL (localizados + perdidos con correo)", len(mail_x)),
        ("SMS con MAIL (texto «se envió al correo …»)", len(sms_mail_x)),
        ("SMS sin MAIL", len(sms_sin_x)),
        ("SMS total", len(sms_mail_x) + len(sms_sin_x)),
        ("Sin celular (no reciben SMS)", len(d) - len(con_cel)),
        ("IVR no localizados", len(ivr_x)),
        ("PREDICTIVO localizados", len(pred_x)),
    ], columns=["Concepto", "Clientes"])
    d["En_MAIL"] = d["Contacto__c"].isin(mail["Contacto__c"])
    d["En_SMS"] = d["Contacto__c"].isin(con_cel["Contacto__c"])
    d["En_IVR"] = d["Contacto__c"].isin(ivr["Contacto__c"])
    d["En_PREDICTIVO"] = d["Contacto__c"].isin(pred["Contacto__c"])
    guardar("0_Resumen_y_detalle.xlsx", [
        ("Resumen", resumen),
        ("Detalle", d[det + ["NombreBanco", "Saldtototal", "Telefono", "Tipo_telefono", "Celular_SMS", "Correo", "En_MAIL", "En_SMS", "En_IVR", "En_PREDICTIVO"]]),
        ("Excluidos", excluidos[det + ["Motivo_exclusion"]]),
    ])
    print(resumen.to_string(index=False))
    print(f"Carpeta: {carpeta}")


if __name__ == "__main__":
    main()
