"""
cargue_sms_raptor.py — SMS de Raptor a BigQuery (tabla Temporal.Omnic_SMS_Raptor).

QNT envía SMS por dos plataformas: COCOM (su informe "Detallada" se sube a
Mensajeria.Mensajeria_SMS con el Colab del equipo) y Raptor (proveedor Signos
Tech), cuyos envíos no llegaban a BigQuery. Este script deja el informe de Raptor
con las mismas columnas de Mensajeria_SMS y lo carga en una tabla temporal
(bcrodriguez 03/11/2026). Mensajeria_historico y Embudo_Diario_Sms_Mes no se
tocan por ahora.

Fuente: el CSV que se descarga a mano del portal de Raptor (Campaña, campaign_id,
Centro de Costo, Telefono, custom_data, FechaProcesamiento, Enviado, Sms,
EstadoNotificacion). Cuando Raptor dé el endpoint del informe, `leer_informe` se
cambia por la descarga y el resto queda igual.

Reglas (definidas con el equipo, 03/11/2026):
  - Solo SMS de QNT: Centro de Costo signostech_q (los demás centros son de otras
    empresas: solo el 3-11 % de sus teléfonos están en la cartera) y Enviado = SI.
    Filas repetidas exactas, una sola vez. Teléfonos que no son 57 + 10 dígitos, fuera.
  - Done_At = día de FechaProcesamiento; Communication_Start_Date = FechaProcesamiento
    con el formato de COCOM (dd/mm/aaaa hh:mm:ss, como lo leen positivos_sms e inbound).
  - Status: DELIVRD → Delivered, EXPIRED → Expired, REJECTD → Rejected, UNDELIV → Undeliverable.
  - Traffic_Source 'API RATOR', From 89892 (código corto de Raptor), User_Name 'Brayan Rodriguez'.
  - Contacto__c: el teléfono se busca en la intradía de hoy en orden Telefono_1 →
    Telefono_2 → Telefono_3 → Tel_Prioridad_4 → Tel_Prioridad_5; vale la primera
    columna donde aparece y, si ahí tiene más de un cliente, queda vacío.
  - Id_campana / Id_Mensaje_: por nombre de campaña, de cache/sms_raptor_campanas.json
    (los asigna el equipo, mientras se define otra tabla). Una campaña sin Id se carga
    sin Id y el script la nombra al final.
  - Raptor no trae texto, operador, clics ni costo: esas columnas van vacías.

Cada cargue reemplaza en la tabla los días que trae el archivo (un día descargado a
medias se completa con el archivo siguiente), así que cargar dos veces no duplica.

Sin Flask: el cliente de BigQuery llega como parámetro. Escribe en BigQuery, así que
no corre en la copia de prueba.
    python cargue_sms_raptor.py <informe.csv>          # carga
    python cargue_sms_raptor.py <informe.csv> --seco   # arma todo y muestra los conteos, sin cargar
"""

import json
import os
import re
import sys
import time

import pandas as pd

import contacto as ct
import dashboard_marcador as dm
from ciclo import _tel

P = ct.P
TABLA = f"{P}.Temporal.Omnic_SMS_Raptor"
TABLA_SMS = f"{P}.Mensajeria.Mensajeria_SMS"  # de aquí sale el esquema de la tabla
TABLA_INTRADIA = dm.TABLA_INTRADIA
CACHE_IDS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache", "sms_raptor_campanas.json")

CENTRO_QNT = "signostech_q"
TRAFFIC_SOURCE = "API RATOR"
FROM_RAPTOR = 89892
USUARIO = "Brayan Rodriguez"
ESTADOS = {"DELIVRD": "Delivered", "EXPIRED": "Expired", "REJECTD": "Rejected", "UNDELIV": "Undeliverable"}
# Columnas de la intradía donde se busca el teléfono, en orden de prioridad.
COLUMNAS_TELEFONO = ["Telefono_1", "Telefono_2", "Telefono_3", "Tel_Prioridad_4", "Tel_Prioridad_5"]
LOTE_TELEFONOS = 20000  # teléfonos por consulta (van como parámetro; 100 mil colgaron BigQuery)

COLUMNAS_INFORME = ["Campaña", "campaign_id", "Centro de Costo", "Telefono", "custom_data",
                    "FechaProcesamiento", "Enviado", "Sms", "EstadoNotificacion"]


def leer_informe(ruta: str) -> pd.DataFrame:
    """CSV del portal de Raptor, todo como texto (el teléfono no se vuelve número)."""
    df = pd.read_csv(ruta, dtype=str, encoding="utf-8-sig", keep_default_na=False)
    df.columns = [str(c).strip() for c in df.columns]
    faltan = [c for c in COLUMNAS_INFORME if c not in df.columns]
    if faltan:
        raise ValueError(f"Al informe le faltan columnas: {faltan}")
    return df[COLUMNAS_INFORME]


def limpiar(df: pd.DataFrame) -> tuple:
    """Deja los SMS de QNT que salieron, una vez cada fila. Devuelve (df, {motivo: filas descartadas})."""
    descartes = {}

    def quitar(motivo, filtro):
        nonlocal df
        descartes[motivo] = int((~filtro).sum())
        df = df[filtro]

    quitar("otros centros de costo", df["Centro de Costo"].str.strip() == CENTRO_QNT)
    quitar("no enviados", df["Enviado"].str.strip().str.upper() == "SI")
    quitar("filas repetidas", ~df.duplicated())
    df = df.assign(Telefono=df["Telefono"].str.replace(r"\D", "", regex=True))
    quitar("teléfono no válido", df["Telefono"].str.fullmatch(r"57\d{10}"))
    quitar("sin fecha de procesamiento", pd.to_datetime(df["FechaProcesamiento"], errors="coerce").notna())
    return df.reset_index(drop=True), descartes


def norm_nombre(nombre) -> str:
    """Nombre de campaña para buscar su Id: mayúsculas y espacios sencillos."""
    return re.sub(r"\s+", " ", str(nombre)).strip().upper()


def ids_campanas(ruta: str = CACHE_IDS) -> dict:
    """{nombre normalizado: (Id_campana, Id_Mensaje_)} del caché local."""
    if not os.path.exists(ruta):
        return {}
    with open(ruta, encoding="utf-8") as fh:
        datos = json.load(fh)
    return {norm_nombre(nombre): (v.get("Id_campana") or None, v.get("Id_Mensaje_") or None)
            for nombre, v in datos.get("campanas", {}).items()}


def sql_cruce() -> str:
    """Cliente de cada teléfono de @tels en la intradía de hoy: la primera columna de
    COLUMNAS_TELEFONO donde aparece; `clientes` > 1 = varios clientes en esa columna."""
    pares = ", ".join(f"STRUCT({_tel(col)} AS tel, {i} AS prioridad)" for i, col in enumerate(COLUMNAS_TELEFONO, 1))
    return f"""
WITH t AS (
  SELECT Contacto__c, x.tel, x.prioridad
  FROM `{TABLA_INTRADIA}`, UNNEST([{pares}]) x
  WHERE IFNULL(Contacto__c, '') != '' AND x.tel IN UNNEST(@tels))
SELECT tel, COUNT(DISTINCT Contacto__c) AS clientes, ANY_VALUE(Contacto__c) AS cliente
FROM t GROUP BY tel, prioridad
QUALIFY ROW_NUMBER() OVER (PARTITION BY tel ORDER BY prioridad) = 1"""


def clientes_por_telefono(client, telefonos) -> tuple:
    """({teléfono de 10 dígitos: Contacto__c}, teléfonos con varios clientes, GB leídos)."""
    from google.cloud import bigquery
    sql, telefonos = sql_cruce(), sorted(set(telefonos))
    clientes, varios, gb = {}, 0, 0.0
    for k in range(0, len(telefonos), LOTE_TELEFONOS):
        cfg = bigquery.QueryJobConfig(query_parameters=[
            bigquery.ArrayQueryParameter("tels", "STRING", telefonos[k:k + LOTE_TELEFONOS])])
        job = client.query(sql, job_config=cfg)
        for r in job.result():
            if r["clientes"] == 1:
                clientes[r["tel"]] = r["cliente"]
            else:
                varios += 1
        gb += (job.total_bytes_processed or 0) / 1e9
    return clientes, varios, gb


def armar(df: pd.DataFrame, clientes: dict, ids: dict, columnas: list) -> pd.DataFrame:
    """Filas con las columnas de Mensajeria_SMS (`columnas`, en su orden); lo que Raptor no trae va vacío."""
    fecha = pd.to_datetime(df["FechaProcesamiento"])
    id_camp = [ids.get(norm_nombre(n), (None, None)) for n in df["Campaña"]]
    estado = df["EstadoNotificacion"].str.strip().str.upper()
    valores = {
        "Contacto__c": df["Telefono"].str[2:].map(clientes),
        "Traffic_Source": TRAFFIC_SOURCE,
        "Communication_Name": df["Campaña"].str.strip(),
        "Communication_Start_Date": fecha.dt.strftime("%d/%m/%Y %H:%M:%S"),
        "From": FROM_RAPTOR,
        "To": df["Telefono"].astype("int64"),
        "Status": estado.map(ESTADOS).fillna(estado.replace("", None)),
        "Done_At": fecha.dt.date,
        "Messages_Count": pd.to_numeric(df["Sms"], errors="coerce").astype("Int64"),
        "User_Name": USUARIO,
        "Id_campana": [i for i, _ in id_camp],
        "Id_Mensaje_": [m for _, m in id_camp],
    }
    return pd.DataFrame({c: valores.get(c) for c in columnas}, index=df.index)


def asegurar_tabla(client) -> list:
    """Crea la tabla (esquema de Mensajeria_SMS, partida por Done_At) si no existe. Devuelve su esquema."""
    from google.api_core.exceptions import NotFound
    from google.cloud import bigquery
    try:
        return client.get_table(TABLA).schema
    except NotFound:
        tabla = bigquery.Table(TABLA, schema=client.get_table(TABLA_SMS).schema)
        tabla.time_partitioning = bigquery.TimePartitioning(field="Done_At")
        tabla.description = ("SMS de Raptor con las columnas de Mensajeria.Mensajeria_SMS "
                             "(cargue_sms_raptor.py; Traffic_Source = 'API RATOR').")
        return client.create_table(tabla).schema


def resumen(filas: pd.DataFrame) -> pd.DataFrame:
    """Por campaña: SMS, entregados, con cliente e Id asignado."""
    g = filas.assign(entregado=filas["Status"] == "Delivered", con_cliente=filas["Contacto__c"].notna())
    return (g.groupby("Communication_Name", sort=False)
            .agg(dia=("Done_At", "min"), sms=("To", "size"), entregados=("entregado", "sum"),
                 con_cliente=("con_cliente", "sum"), Id_campana=("Id_campana", "first"),
                 Id_Mensaje_=("Id_Mensaje_", "first"))
            .sort_values("dia"))


def cargar(client, ruta: str, seco: bool = False) -> dict:
    """Lee el informe, cruza con la intradía, arma las filas y (si no es seco) reemplaza sus días en TABLA."""
    import modo_prueba
    from google.cloud import bigquery
    if not seco and modo_prueba.es_copia_prueba():
        raise modo_prueba.AccionBloqueadaEnCopia("La copia de prueba no escribe en BigQuery.")
    t0 = time.time()
    leidas = leer_informe(ruta)
    df, descartes = limpiar(leidas)
    clientes, varios, gb = clientes_por_telefono(client, df["Telefono"].str[2:])
    esquema = client.get_table(TABLA_SMS).schema if seco else asegurar_tabla(client)
    filas = armar(df, clientes, ids_campanas(), [c.name for c in esquema])
    dias = sorted(filas["Done_At"].unique())
    if not seco:
        cfg = bigquery.LoadJobConfig(schema=esquema, write_disposition="WRITE_TRUNCATE")
        for dia, g in filas.groupby("Done_At"):
            # El decorador $AAAAMMDD reemplaza solo ese día de la tabla.
            client.load_table_from_dataframe(g, f"{TABLA}${dia:%Y%m%d}", job_config=cfg).result()
    sin_id = filas.loc[filas["Id_campana"].isna(), "Communication_Name"].unique().tolist()
    estados_raros = sorted(set(filas["Status"].dropna()) - set(ESTADOS.values()))
    return {
        "leidas": len(leidas), "descartes": descartes, "cargadas" if not seco else "por_cargar": len(filas),
        "dias": f"{dias[0]} a {dias[-1]} ({len(dias)} días)" if dias else "ninguno",
        "con_cliente": int(filas["Contacto__c"].notna().sum()), "telefonos_varios_clientes": varios,
        "campanas_sin_id": sin_id, "estados_sin_traducir": estados_raros,
        "gb": round(gb, 2), "segundos": round(time.time() - t0, 1), "por_campana": resumen(filas),
    }


if __name__ == "__main__":
    from conexion_bigquery import get_bigquery_client
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.exit("Uso: python cargue_sms_raptor.py <informe.csv> [--seco]")
    r = cargar(get_bigquery_client(), args[0], seco="--seco" in sys.argv)
    por_campana = r.pop("por_campana")
    for k, v in r.items():
        print(f"{k}: {v}")
    print(por_campana.to_string())
