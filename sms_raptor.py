"""
sms_raptor.py - Baja el informe de SMS de Raptor y agrega a Mensajeria.Omnic_SMS los que falten
(jtortiz 05/11/2026). La tabla tiene los SMS de COCOM y de Raptor juntos (ver sms_omnic.py).

Cada corrida:
  1. Descarga el informe del portal de Raptor (pruebaApiR.py: inicio de sesión con usuario y
     clave de la sección "Raptor" de config.json) de los últimos DIAS_ATRAS días hasta hoy.
  2. Lo pasa a las 26 columnas de Mensajeria_SMS con las reglas de cargue_sms_raptor.py
     (bcrodriguez, 03/11/2026):
       - solo centro de costo signostech_q (lo de QNT) y Enviado = SI;
       - Status: DELIVRD→Delivered, EXPIRED→Expired, REJECTD→Rejected, UNDELIV→Undeliverable;
       - Done_At y Communication_Start_Date (dd/mm/aaaa hh:mm:ss) = FechaProcesamiento tal cual;
       - Traffic_Source 'API RATOR', From 89892, User_Name 'Brayan Rodriguez';
       - Communication_Name = Campaña, To = Telefono, Messages_Count = Sms (partes del mensaje);
       - sin costo, clics ni texto: el informe no los trae.
  3. Se queda solo con los SMS que NO estén ya registrados. Un SMS de Raptor = teléfono (To) +
     Communication_Start_Date + Communication_Name: esa llave es única en todo lo cargado
     (210.397 de 210.397, validado 05/11/2026). Nunca borra ni cambia filas existentes.
  4. Un SMS sin estado final (el operador aún no lo confirma) no se carga todavía: se toma en
     una corrida siguiente, ya con su estado, porque el informe cubre DIAS_ATRAS (7) días hacia
     atrás. Si a los DIAS_ESPERA (3) días sigue sin estado, entra como 'Pending' para no perderlo.
     Si Omnic estuvo apagado más de 7 días: python sms_raptor.py --desde AAAA-MM-DD.
  5. Solo para los nuevos busca:
       - Contacto__c: el teléfono en la intradía de HOY, en orden Telefono_1 → Telefono_2 →
         Telefono_3 → Tel_Prioridad_4 → Tel_Prioridad_5 (normalizado con ciclo._tel); vale el
         primer campo donde aparece y queda vacío si ahí hay varios clientes. Los teléfonos van
         en una tabla de paso (carga gratuita), nunca como lista en la consulta.
       - Id_campana e Id_Mensaje_: los que ya tiene en Omnic_SMS una campaña con el mismo
         nombre (primero las de Raptor, después las de COCOM). Si el nombre es nuevo quedan
         vacíos y se avisa: Raptor no trae esos Ids en su informe (custom_data viene vacío).
  6. Los agrega con una carga (WRITE_APPEND, no consulta).
  - No escribe en modo copia de prueba (modo_prueba), salvo --seco.

CLI:
  python sms_raptor.py --seco                        # baja el informe y dice cuántos son nuevos
  python sms_raptor.py                               # baja y carga los nuevos
  python sms_raptor.py --archivo informe.csv --seco  # con un informe ya descargado
  python sms_raptor.py --desde AAAA-MM-DD --hasta AAAA-MM-DD [--seco]
Job: sms_raptor_cada_3h en app.py.
"""

import io
import logging
import threading
import time
from datetime import date, datetime, timedelta
from uuid import uuid4

import pandas as pd

P = "capable-arbor-209819"
TABLA = f"{P}.Mensajeria.Omnic_SMS"
INTRADIA = f"{P}.Campanas.Campanas_intradia"
CENTRO_COSTO = "signostech_q"
DIAS_ATRAS = 7                       # el informe cubre de hoy − 7 a hoy (si Omnic estuvo apagado, se pone al día)
DIAS_ESPERA = 3                      # un SMS sin estado final más viejo que esto entra como 'Pending'
DIAS_IDS = 120                       # ventana donde se buscan los Ids por nombre de campaña
ESTADOS = {"DELIVRD": "Delivered", "EXPIRED": "Expired", "REJECTD": "Rejected", "UNDELIV": "Undeliverable"}
TELEFONOS = ["Telefono_1", "Telefono_2", "Telefono_3", "Tel_Prioridad_4", "Tel_Prioridad_5"]
COLUMNAS = [
    "Contacto__c", "Traffic_Source", "Communication_Name", "Communication_Start_Date", "From", "To",
    "Network_Name", "Status", "Done_At", "Text", "Message_Length", "Messages_Count", "User_Name", "Clicks",
    "Data_Payload", "Segmento", "Id_campana", "Id_Mensaje_", "Nombre_Banco", "fecha_localizacion",
    "fecha_acuerdo", "fecha_pago", "saldo_capital", "valor_pago", "valor_acuerdo", "DESCRIPCION_CAMPANA",
]
LLAVE = ["To", "Communication_Start_Date", "Communication_Name"]

_candado = threading.Lock()
log = logging.getLogger(__name__)


# ---------------------------------------------------------------- descarga

MAX_DIAS_INFORME = 35                # Raptor rechaza un informe de más de 35 días (HTTP 400)


def descargar(desde: date, hasta: date) -> pd.DataFrame:
    """El informe de Raptor del rango, en memoria (no deja archivos con datos de clientes).
    Un rango de más de 35 días se pide en tramos (Raptor no acepta más ni dos informes a la vez)."""
    tramos, d = [], desde
    while d <= hasta:
        fin = min(hasta, d + timedelta(days=MAX_DIAS_INFORME))   # Raptor mide fin − inicio ≤ 35
        tramos.append(_descargar_tramo(d, fin))
        d = fin + timedelta(days=1)
    return pd.concat(tramos, ignore_index=True)


def _descargar_tramo(desde: date, hasta: date) -> pd.DataFrame:
    import requests
    import pruebaApiR as raptor
    a, b = desde.isoformat(), hasta.isoformat()
    raptor.iniciar_sesion()
    ignorar = raptor.generar_reporte(a, b)
    link = raptor.esperar_reporte(a, b, ignorar_id=ignorar)
    for intento in range(3):
        try:
            r = requests.get(link, timeout=900)      # el link de S3 trae su firma: sin la sesión
            r.raise_for_status()
            break
        except requests.RequestException:
            if intento == 2:
                raise
            time.sleep(10 * (intento + 1))
    return pd.read_csv(io.BytesIO(r.content), dtype=str, encoding="utf-8-sig")


# ---------------------------------------------------------------- formato

def transformar(df: pd.DataFrame, hoy: date = None):
    """(filas listas sin Contacto ni Ids, conteos). Solo QNT y enviados. Sin estado final: se
    esperan DIAS_ESPERA días (llegará en otra corrida); después entran como 'Pending' para no perderlos."""
    faltan = [c for c in ["Campaña", "Centro de Costo", "Telefono", "FechaProcesamiento", "Enviado", "Sms",
                          "EstadoNotificacion"] if c not in df.columns]
    if faltan:
        raise ValueError(f"Al informe de Raptor le faltan columnas: {faltan}")
    conteo = {"leidas": len(df)}
    df = df[df["Centro de Costo"].str.strip() == CENTRO_COSTO]
    conteo["qnt"] = len(df)
    df = df[df["Enviado"].str.strip().str.upper() == "SI"]
    conteo["enviados"] = len(df)
    estado = df["EstadoNotificacion"].fillna("").str.strip().str.upper().map(ESTADOS)
    fecha = pd.to_datetime(df["FechaProcesamiento"].str.strip(), format="%Y-%m-%d %H:%M:%S", errors="coerce")
    viejo = fecha.dt.date < ((hoy or date.today()) - timedelta(days=DIAS_ESPERA))
    estado = estado.where(estado.notna() | ~viejo, "Pending")
    conteo["pendientes_cargados"] = int((estado == "Pending").sum())
    conteo["sin_estado_aun"] = int(estado.isna().sum())
    df, estado, fecha = df[estado.notna()], estado[estado.notna()], fecha[estado.notna()]
    tel = pd.to_numeric(df["Telefono"].str.replace(r"\D", "", regex=True), errors="coerce")
    salida = pd.DataFrame({c: pd.Series(pd.NA, index=df.index, dtype="object") for c in COLUMNAS})
    salida["Traffic_Source"] = "API RATOR"
    salida["Communication_Name"] = df["Campaña"].str.strip()
    salida["Communication_Start_Date"] = fecha.dt.strftime("%d/%m/%Y %H:%M:%S")
    salida["From"] = 89892
    salida["To"] = tel
    salida["Status"] = estado
    salida["Done_At"] = fecha.dt.date
    salida["Messages_Count"] = pd.to_numeric(df["Sms"], errors="coerce")
    salida["User_Name"] = "Brayan Rodriguez"
    malas = salida["Done_At"].isna() | salida["To"].isna() | salida["Communication_Name"].isna()
    conteo["sin_fecha_o_telefono"] = int(malas.sum())
    salida = salida[~malas].drop_duplicates(LLAVE)
    for c in ["From", "To", "Messages_Count"]:
        salida[c] = salida[c].astype("Int64")
    conteo["sms_unicos"] = len(salida)
    return salida.reset_index(drop=True), conteo


# ---------------------------------------------------------------- BigQuery

def ya_registrados(client, dias: list) -> set:
    """Llaves de los SMS de Raptor ya cargados en esos días (lee 3 columnas de esas particiones)."""
    from google.cloud import bigquery
    q = f"""SELECT `To`, Communication_Start_Date, Communication_Name FROM `{TABLA}`
            WHERE Done_At IN UNNEST(@dias) AND Traffic_Source = 'API RATOR'"""
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ArrayQueryParameter("dias", "DATE", dias)])
    return {(int(r[0]), r[1], r[2]) for r in client.query(q, job_config=cfg).result() if r[0] is not None}


def ids_por_campana(client, nombres: list, hoy: date) -> dict:
    """{nombre: (Id_campana, Id_Mensaje_)} de las campañas con ese nombre ya en Omnic_SMS."""
    from google.cloud import bigquery
    q = f"""SELECT Communication_Name, Id_campana, Id_Mensaje_
            FROM `{TABLA}`
            WHERE Done_At >= @desde AND Communication_Name IN UNNEST(@nombres) AND Id_Mensaje_ IS NOT NULL
            GROUP BY 1, 2, 3
            QUALIFY ROW_NUMBER() OVER (PARTITION BY Communication_Name
                    ORDER BY LOGICAL_OR(Traffic_Source = 'API RATOR') DESC, COUNT(*) DESC) = 1"""
    cfg = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("desde", "DATE", hoy - timedelta(days=DIAS_IDS)),
        bigquery.ArrayQueryParameter("nombres", "STRING", nombres)])
    return {r[0]: (r[1], r[2]) for r in client.query(q, job_config=cfg).result()}


def clientes_por_telefono(client, telefonos: list) -> dict:
    """{teléfono de 10 dígitos: Contacto__c} con la intradía de hoy (regla de cargue_sms_raptor)."""
    from google.cloud import bigquery
    from ciclo import _tel
    paso = f"{P}.Temporal.Omnic_SMS_raptor_tel_{uuid4().hex[:12]}"
    try:
        client.load_table_from_dataframe(
            pd.DataFrame({"tel": sorted(set(telefonos))}), paso,
            job_config=bigquery.LoadJobConfig(schema=[bigquery.SchemaField("tel", "STRING")],
                                              write_disposition="WRITE_TRUNCATE")).result()
        campos = ", ".join(f"STRUCT({k} AS o, {_tel('i.' + c)} AS tel)" for k, c in enumerate(TELEFONOS, 1))
        q = f"""
        WITH u AS (
          SELECT a.o, a.tel, i.Contacto__c
          FROM `{INTRADIA}` i, UNNEST([{campos}]) a
          WHERE i.Contacto__c IS NOT NULL AND a.tel IN (SELECT tel FROM `{paso}`)
        ),
        primero AS (SELECT tel, MIN(o) AS o FROM u GROUP BY tel)
        SELECT tel, IF(COUNT(DISTINCT Contacto__c) = 1, ANY_VALUE(Contacto__c), NULL) AS cli
        FROM u JOIN primero USING (tel, o)
        GROUP BY tel"""
        return {r.tel: r.cli for r in client.query(q).result()}
    finally:
        client.delete_table(paso, not_found_ok=True)


def cargar(client, filas: pd.DataFrame):
    """Agrega las filas a Omnic_SMS con una carga (no consulta, no borra)."""
    from google.cloud import bigquery
    esquema = client.get_table(TABLA).schema
    client.load_table_from_dataframe(
        filas[COLUMNAS], TABLA,
        job_config=bigquery.LoadJobConfig(schema=esquema, write_disposition="WRITE_APPEND")).result()


def correr(client, hoy: date, seco: bool = False, desde: date = None, hasta: date = None, archivo: str = None):
    """Todo el flujo. Devuelve los conteos y avisos."""
    import modo_prueba
    t0 = time.time()
    desde = desde or hoy - timedelta(days=DIAS_ATRAS)
    hasta = hasta or hoy
    with _candado:
        crudo = (pd.read_csv(archivo, dtype=str, encoding="utf-8-sig") if archivo
                 else descargar(desde, hasta))
        filas, r = transformar(crudo, hoy)
        r["avisos"] = []
        if filas.empty:
            r.update(nuevos=0, ya_estaban=0, segundos=round(time.time() - t0, 1))
            return r
        dias = sorted(filas["Done_At"].unique())
        existentes = ya_registrados(client, dias)
        llave = list(zip(filas["To"].astype(int), filas["Communication_Start_Date"], filas["Communication_Name"]))
        nuevo = pd.Series([k not in existentes for k in llave], index=filas.index)
        filas = filas[nuevo].copy()
        r["ya_estaban"] = int((~nuevo).sum())
        r["nuevos"] = len(filas)
        r["nuevos_por_dia"] = {str(k): int(v) for k, v in filas.groupby("Done_At").size().items()}
        if filas.empty:
            r["segundos"] = round(time.time() - t0, 1)
            return r

        nombres = sorted(filas["Communication_Name"].unique())
        ids = ids_por_campana(client, nombres, hoy)
        filas["Id_campana"] = filas["Communication_Name"].map(lambda n: ids.get(n, (pd.NA, pd.NA))[0])
        filas["Id_Mensaje_"] = filas["Communication_Name"].map(lambda n: ids.get(n, (pd.NA, pd.NA))[1])
        sin_id = [n for n in nombres if n not in ids]
        if sin_id:
            r["avisos"].append(f"Campañas sin Id_campana / Id_Mensaje_ (nombre nuevo): {sin_id}")

        if seco and modo_prueba.es_copia_prueba():
            r["avisos"].append("Copia de prueba: no se buscó el cliente (necesita una tabla de paso).")
        else:
            tel10 = filas["To"].astype(str).str[-10:]
            mapa = clientes_por_telefono(client, tel10.tolist())
            filas["Contacto__c"] = tel10.map(mapa)
        r["nuevos_con_cliente"] = int(filas["Contacto__c"].notna().sum())
        r["nuevos_con_id"] = int(filas["Id_Mensaje_"].notna().sum())

        if not seco:
            if modo_prueba.es_copia_prueba():
                raise modo_prueba.AccionBloqueadaEnCopia("La copia de prueba no escribe en BigQuery.")
            cargar(client, filas)
        r["segundos"] = round(time.time() - t0, 1)
        return r


if __name__ == "__main__":
    import sys
    import pytz
    from conexion_bigquery import get_bigquery_client
    argv = sys.argv[1:]
    def valor(nombre):
        return argv[argv.index(nombre) + 1] if nombre in argv else None
    d, h = valor("--desde"), valor("--hasta")
    res = correr(get_bigquery_client(), datetime.now(pytz.timezone("America/Bogota")).date(),
                 seco="--seco" in argv, archivo=valor("--archivo"),
                 desde=date.fromisoformat(d) if d else None, hasta=date.fromisoformat(h) if h else None)
    for aviso in res.pop("avisos", []):
        print("AVISO:", aviso)
    print(res)
    print("Modo --seco: no se cargó nada." if "--seco" in argv else "Listo.")
