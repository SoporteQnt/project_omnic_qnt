"""
email_tabla_bigquery.py — Tabla temporal de Email en BigQuery (Mensajeria.Email_Envios_Temporal): merge de
los datos de los dos aplicativos de la plataforma de email (api.esmsv.com) con el Excel consolidado de
respuestas de deudores (carpeta downloads/), para uno o varios meses (columna Mes).

Una fila por mes × aplicativo × campaña × correo enviado en el mes, con estado del envío (Enviado / Rebote
duro / Rebote blando), aperturas y clics; sirve para los reportes por campaña (personas, entregas
efectivas, aperturas, clics). Por correo se le pegan:
  Columnas del Excel  (Nombre_Remitente, Operador, Campana_Origen_Respuesta, Total_Respuestas_Email,
                      Meses_Activo como fecha, fechas de respuesta, estados y subcategorías) si el correo
                      está en el Excel con el mes en Meses_Activo; si no, vacías. Si a un deudor le llegaron
                      varias campañas, sus datos del Excel se repiten en cada una.
                      Los deudores del Excel sin envío a su correo en su mes se pegan, una sola vez, a un
                      envío del mismo contacto (mismo correo en otro mes u otro correo del contacto,
                      email_1..3 en cualquier foto de Campanas_intradia): el último antes de su primera
                      respuesta o, si no hay, el primero después.
  En_Consolidado      SI / NO.
  Vinculo_Consolidado "Mismo correo y mes" / "Mismo correo, otro mes" / "Otro correo del contacto".
  Correo_Respuesta    correo del Excel (desde el que respondió el deudor).
  Contacto__c         el del Excel; si el Excel no lo tiene o el correo no está, el de
                      Tablas_Mensuales.Campanas_intradia del mes (Campanas.Campanas_intradia si el mes no
                      ha cerrado; si el correo está en varios contactos, el que lo tiene como email_1); si
                      tampoco, "NO ENCONTRADO EN BASE CAMPAÑAS".
  Email_1/2/3_Contacto  correos del Contacto__c en esa misma tabla del mes.
  Fecha_Entrega       Fecha_Envio de los envíos sin rebote.
  Se_Dio_De_Baja, Fecha_Baja, Motivo_Baja  bajas de la lista en esa campaña (report/campaign/unsubscribe).
  Queja_Spam, Fecha_Queja                  quejas de spam en esa campaña (report/campaign/complaints).
  Correo_Valido       SI/NO: correos mal escritos de la base de campañas; se marcan, no se quitan.

Las dos cuentas de la plataforma repiten IDs de campaña: una campaña es
(Aplicativo, Campaign_Id). Tokens en config.json → email.api_Campañas (actual) y
email.api_anterior (anterior; si no está, email.api_key).

Respuestas (desde el 03/11/2026): por defecto salen del buzón de Gmail (email_respuestas.py, una fila
por deudor con las mismas columnas del Excel; del Excel manual solo quedan los correos que el buzón no
tiene). Con --fuente excel se lee el Excel de downloads/ como antes. La tarea de las 7:30 de app.py
(email_respuestas.diario) llama a actualizar() con todos los meses desde email_respuestas.desde_mes:
cada carga reemplaza la tabla entera.

Uso:
  python email_tabla_bigquery.py --solo-local           # mes pasado; arma sin subir (parquet en cache/email_bq)
  python email_tabla_bigquery.py                        # además reemplaza Mensajeria.Email_Envios_Temporal en BigQuery
  python email_tabla_bigquery.py --mes 2026-09
  python email_tabla_bigquery.py --mes 2026-08 2026-09 2026-10   # varios meses en la misma tabla
  python email_tabla_bigquery.py --mes 2026-09 --fuente excel    # respuestas del Excel manual

Las descargas de campañas terminadas quedan en cache/email_bq: si se corta, al
volver a correr sigue donde iba. En la copia de prueba (WOLKVOX_COPIA_PRUEBA=1)
no se escribe en BigQuery.
"""

import argparse
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from urllib.parse import urlparse

import pandas as pd
import requests

RAIZ = os.path.dirname(os.path.abspath(__file__))
BASE_URL = "https://api.esmsv.com/v1"
PROJECT_ID = "capable-arbor-209819"
TABLA_ENVIOS = f"{PROJECT_ID}.Mensajeria.Email_Envios_Temporal"
CUENTAS = {"actual": "api_Campañas", "anterior": "api_anterior"}
RESPALDO = {"anterior": "api_key"}  # sin api_anterior, el anterior es la cuenta de Enviar Email (como antes)
EXCEL_CONSOLIDADO = os.path.join(RAIZ, "downloads", "Consolidado_Deudores_Unicos_Agosto_Octubre_2026.xlsx")
CACHE = os.path.join(RAIZ, "cache", "email_bq")
HILOS = 4
LINEA_ENVIO = re.compile(r"^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\s+(\S+)$")
TEXTO_NO_ENCONTRADO = "NO ENCONTRADO EN BASE CAMPAÑAS"
CORREO_VALIDO = r"[a-z0-9][a-z0-9._%+\-]*@[a-z0-9\-]+(\.[a-z0-9\-]+)*\.[a-z]{2,}"
COLUMNAS_EXCEL = ["Nombre_Remitente", "Operador", "Campana_Origen_Respuesta", "Total_Respuestas_Email", "Meses_Activo",
                  "Primer_Fecha_Respuesta", "Ultima_Fecha_Respuesta", "Primer_Estado", "Ultimo_Estado",
                  "Primer_Subcategoria", "Ultima_Subcategoria", "Evoluciono_Estatus"]
COLUMNAS_CONTACTO = ["Email_1_Contacto", "Email_2_Contacto", "Email_3_Contacto"]

# ============================================================
# API
# ============================================================

def leer_tokens():
    """Tokens por aplicativo. Tolera espacios en el nombre del campo (p. ej. "api_Campañas ")."""
    with open(os.path.join(RAIZ, "config.json"), encoding="utf-8") as archivo:
        email = {k.strip(): (v or "").strip() for k, v in json.load(archivo).get("email", {}).items()}
    tokens = {cuenta: email.get(campo) or email.get(RESPALDO.get(cuenta, ""), "") for cuenta, campo in CUENTAS.items()}
    faltan = [CUENTAS[c] for c, t in tokens.items() if not t]
    if faltan:
        raise SystemExit(f"Falta en config.json → email: {', '.join(faltan)}")
    return tokens


def post(token, ruta, data, intentos=6):
    """POST con reintentos: api.esmsv.com corta la conexión a ratos."""
    for intento in range(1, intentos + 1):
        try:
            return requests.post(f"{BASE_URL}{ruta}", headers={"Authorization": token, "Accept": "application/json"},
                                 data=data, timeout=(10, 180))
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
            if intento == intentos:
                raise
            time.sleep(3 * intento)


def listar_campanas(tokens):
    filas = []
    for cuenta, token in tokens.items():
        pagina, ultima = 1, 1
        while pagina <= ultima:
            data = post(token, "/campaign/getAll", {"limit": 100, "page": pagina}).json()["data"]
            filas += [dict(c, cuenta=cuenta) for c in data["data"]]
            ultima, pagina = int(data["last_page"]), pagina + 1
    return pd.DataFrame(filas)


def bajar_envios(token, campaign_id):
    """Lista de envíos (archivo de texto "fecha hora correo"). None si la plataforma ya no la tiene."""
    resp = post(token, "/report/campaign/sents", {"id": campaign_id})
    if resp.status_code == 400 and "errorMsg_campaignSentsNotFound" in resp.text:
        return None
    resp.raise_for_status()
    filas = []
    for linea in resp.content.decode("utf-8-sig", errors="replace").splitlines():
        coincidencia = LINEA_ENVIO.match(linea.strip())
        if coincidencia:
            filas.append((coincidencia.group(1), coincidencia.group(2).strip().lower()))
    return pd.DataFrame(filas, columns=["fecha", "correo"])


def bajar_paginado(token, endpoint, campaign_id):
    """bounces / reads / clicks / unsubscribe / complaints: 100 por página (la API no acepta más)."""
    filas, pagina, ultima = [], 1, 1
    while pagina <= ultima:
        resultado = post(token, f"/report/campaign/{endpoint}",
                         {"id": campaign_id, "limit": 100, "page": pagina, "order": "asc"}).json()
        if resultado.get("status") != "ok":
            if "NotFound" in str(resultado.get("code", "")):
                break
            raise RuntimeError(f"{endpoint} campaña {campaign_id}: {resultado}")
        data = resultado.get("data", {})
        filas += data.get("data", [])
        ultima, pagina = int(data.get("last_page") or 1), pagina + 1
    return pd.DataFrame(filas)


def descargar(tokens, campanas):
    """Envíos, rebotes, aperturas y clics de cada campaña, con caché por archivo."""
    os.makedirs(CACHE, exist_ok=True)
    tareas = [(c.cuenta, int(c.id), ep, c.status == "Completed")
              for c in campanas.itertuples() for ep in ("sents", "bounces", "reads", "clicks", "unsubscribe", "complaints")]

    def una(tarea):
        cuenta, campaign_id, endpoint, terminada = tarea
        ruta = os.path.join(CACHE, f"{cuenta}_{campaign_id}_{endpoint}.parquet")
        if terminada and os.path.exists(ruta):
            return tarea, pd.read_parquet(ruta)
        if endpoint == "sents":
            df = bajar_envios(tokens[cuenta], campaign_id)
            if df is None:
                df = pd.DataFrame({"sin_lista": [True]})
        else:
            df = bajar_paginado(tokens[cuenta], endpoint, campaign_id)
        df = df.astype("string") if not df.empty else df  # "string" conserva los vacíos (no "nan")
        if terminada:
            df.to_parquet(ruta, index=False)
        return tarea, df

    resultado, inicio = {}, time.time()
    with ThreadPoolExecutor(max_workers=HILOS) as pool:
        for n, (tarea, df) in enumerate(pool.map(una, tareas), 1):
            resultado[tarea[:3]] = df
            if n % 100 == 0 or n == len(tareas):
                print(f"  {n}/{len(tareas)} descargas ({time.time() - inicio:.0f} s)", flush=True)
    return resultado


# ============================================================
# TABLA DE ENVÍOS
# ============================================================

def nombre_link(url):
    """Mismo criterio que Click.obtener_nombre_link."""
    url = str(url or "").lower()
    for clave, nombre in (("llamar.html", "Llamar QNT"), ("whatsapp", "WhatsApp"), ("wa.me", "WhatsApp"),
                          ("facebook", "Facebook"), ("instagram", "Instagram")):
        if clave in url:
            return nombre
    return urlparse(url).netloc.removeprefix("www.") or "Link"


def _juntar(descargas, endpoint, columnas):
    partes = []
    for (cuenta, campaign_id, ep), df in descargas.items():
        if ep == endpoint and not df.empty and "email" in df.columns:
            partes.append(df.reindex(columns=columnas).assign(Aplicativo=cuenta, Campaign_Id=campaign_id))
    df = pd.concat(partes, ignore_index=True) if partes else pd.DataFrame(columns=columnas + ["Aplicativo", "Campaign_Id"])
    df["Correo"] = df["email"].astype(str).str.strip().str.lower()
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    return df


def armar_envios(campanas, descargas):
    clave = ["Aplicativo", "Campaign_Id", "Correo"]

    envios = []
    sin_lista = set()
    for (cuenta, campaign_id, ep), df in descargas.items():
        if ep != "sents":
            continue
        if "sin_lista" in df.columns:
            sin_lista.add((cuenta, campaign_id))
        elif not df.empty:
            envios.append(pd.DataFrame({"Aplicativo": cuenta, "Campaign_Id": campaign_id, "Correo": df["correo"],
                                        "Fecha_Envio": pd.to_datetime(df["fecha"], errors="coerce")}))
    envios = pd.concat(envios, ignore_index=True)
    envios = envios.sort_values("Fecha_Envio").drop_duplicates(clave, keep="first")

    # Rebotes: si un correo rebotó varias veces en la campaña, cuenta el último (igual que Enviados.py).
    reb = _juntar(descargas, "bounces", ["date", "type", "email"]).sort_values("date")
    reb = reb.drop_duplicates(clave, keep="last")
    reb["Estado_Envio"] = reb["type"].str.strip().str.lower().map({"hard": "Rebote duro", "soft": "Rebote blando"})
    reb = reb.rename(columns={"date": "Fecha_Rebote", "type": "Tipo_Rebote_API"})[
        clave + ["Estado_Envio", "Fecha_Rebote", "Tipo_Rebote_API"]]

    lec = _juntar(descargas, "reads", ["date", "email", "countryCode", "city", "platform", "app"]).sort_values("date")
    primera = lec.drop_duplicates(clave, keep="first").rename(columns={
        "date": "Primera_Apertura", "countryCode": "Pais_Apertura", "city": "Ciudad_Apertura",
        "platform": "Dispositivo_Apertura", "app": "Acceso_Apertura"})
    aperturas = primera[clave + ["Primera_Apertura", "Pais_Apertura", "Ciudad_Apertura", "Dispositivo_Apertura",
                                 "Acceso_Apertura"]].merge(
        lec.groupby(clave).size().rename("Num_Aperturas").reset_index(), on=clave)

    cli = _juntar(descargas, "clicks", ["date", "email", "url"])
    cli["Link"] = cli["url"].map(nombre_link)
    clics = cli.groupby(clave).agg(Primer_Clic=("date", "min"), Num_Clics=("date", "size"),
                                   Links_Clic=("Link", lambda s: ", ".join(sorted(set(s))))).reset_index()

    # Bajas (darse de baja de la lista) y quejas de spam: una por correo y campaña (la primera).
    baj = _juntar(descargas, "unsubscribe", ["date", "email", "reason"]).sort_values("date")
    bajas = baj.drop_duplicates(clave, keep="first").rename(columns={"date": "Fecha_Baja", "reason": "Motivo_Baja"})[
        clave + ["Fecha_Baja", "Motivo_Baja"]]
    que = _juntar(descargas, "complaints", ["date", "email"]).sort_values("date")
    quejas = que.drop_duplicates(clave, keep="first").rename(columns={"date": "Fecha_Queja"})[clave + ["Fecha_Queja"]]

    df = envios.merge(reb, on=clave, how="outer").merge(aperturas, on=clave, how="outer").merge(clics, on=clave, how="outer")
    df = df.merge(bajas, on=clave, how="left").merge(quejas, on=clave, how="left")
    df["Fuente_Envio"] = df["Fecha_Envio"].notna().map(
        {True: "Lista de envíos", False: "Solo rebotes/aperturas/clics"})
    df["Estado_Envio"] = df["Estado_Envio"].fillna("Enviado")
    df["Num_Aperturas"] = df["Num_Aperturas"].fillna(0).astype("int64")
    df["Num_Clics"] = df["Num_Clics"].fillna(0).astype("int64")
    df["Abrio"] = df["Num_Aperturas"] > 0
    df["Hizo_Clic"] = df["Num_Clics"] > 0
    df["Se_Dio_De_Baja"] = df["Fecha_Baja"].notna()
    df["Queja_Spam"] = df["Fecha_Queja"].notna()

    info = campanas.rename(columns={"cuenta": "Aplicativo", "id": "Campaign_Id", "name": "Campana_Nombre",
                                    "status": "Campana_Estado"})
    info["Campaign_Id"] = info["Campaign_Id"].astype(int)
    info["Fecha_Campana"] = pd.to_datetime(info["start_date"].fillna(info["created"]), errors="coerce")
    info["Campana_Sin_Lista_Envios"] = [(a, i) in sin_lista for a, i in zip(info.Aplicativo, info.Campaign_Id)]
    df["Campaign_Id"] = df["Campaign_Id"].astype(int)
    df = df.merge(info[["Aplicativo", "Campaign_Id", "Campana_Nombre", "Fecha_Campana", "Campana_Estado",
                        "Campana_Sin_Lista_Envios"]], on=["Aplicativo", "Campaign_Id"], how="left")
    df["Fecha_Carga"] = datetime.now().replace(microsecond=0)
    columnas = ["Aplicativo", "Campaign_Id", "Campana_Nombre", "Fecha_Campana", "Campana_Estado", "Campana_Sin_Lista_Envios",
                "Correo", "Fecha_Envio", "Fuente_Envio", "Estado_Envio", "Fecha_Rebote", "Tipo_Rebote_API",
                "Abrio", "Primera_Apertura", "Num_Aperturas", "Pais_Apertura", "Ciudad_Apertura", "Dispositivo_Apertura",
                "Acceso_Apertura", "Hizo_Clic", "Primer_Clic", "Num_Clics", "Links_Clic",
                "Se_Dio_De_Baja", "Fecha_Baja", "Motivo_Baja", "Queja_Spam", "Fecha_Queja", "Fecha_Carga"]
    return df[columnas].sort_values(["Fecha_Campana", "Aplicativo", "Campaign_Id", "Correo"]).reset_index(drop=True)


# ============================================================
# MES, EXCEL CONSOLIDADO Y CONTACTOS
# ============================================================

def mes_pasado():
    hoy = date.today().replace(day=1)
    return f"{hoy.year - (hoy.month == 1)}-{(hoy.month - 2) % 12 + 1:02d}"


def campanas_del_mes(campanas, mes):
    """Campañas que empiezan en el mes o en los 7 días anteriores (pueden seguir enviando al empezar el mes)."""
    inicio = pd.Timestamp(f"{mes}-01")
    fecha = pd.to_datetime(campanas["start_date"].fillna(campanas["created"]), errors="coerce")
    return campanas[(fecha >= inicio - pd.Timedelta(days=7)) & (fecha < inicio + pd.offsets.MonthBegin(1))]


def leer_excel_consolidado():
    """Excel consolidado manual, con los nombres de columna de la tabla."""
    a = pd.read_excel(EXCEL_CONSOLIDADO, header=2, dtype=str)
    a.columns = [c.strip() for c in a.columns]
    df = a.rename(columns={"Correo Cliente": "Correo", "Campaña_Origen": "Campana_Origen_Respuesta",
                           "Total_Interacciones_Email": "Total_Respuestas_Email", "Contacto__c": "Contacto_Excel"})
    # "APOYO LIC 25-09-2026 MAIL 19.csv" → nombre de la campaña como en el aplicativo
    df["Campana_Origen_Respuesta"] = df["Campana_Origen_Respuesta"].str.replace(
        r"\s*(\(\d+\))?\.(csv|xlsx)$", "", regex=True, flags=re.I)
    return df


def leer_consolidado(fuente):
    """Una fila por deudor que respondió: del buzón de Gmail (email_respuestas) o del Excel manual."""
    if fuente == "excel":
        return leer_excel_consolidado()
    import email_respuestas
    from conexion_bigquery import get_bigquery_client
    return email_respuestas.consolidado(get_bigquery_client())


def filas_consolidado(mes, base):
    """Deudores del consolidado con el mes en Meses_Activo ("2026-09" o "2026-09, 2026-10"), uno por correo."""
    df = base[base["Meses_Activo"].fillna("").astype(str).str.split(",").map(
        lambda meses: mes in [m.strip() for m in meses])].copy()
    df["Correo"] = df["Correo"].astype("string").str.strip().str.lower()
    df["Total_Respuestas_Email"] = pd.to_numeric(df["Total_Respuestas_Email"]).astype("Int64")
    for columna in ("Primer_Fecha_Respuesta", "Ultima_Fecha_Respuesta"):
        df[columna] = pd.to_datetime(df[columna], errors="coerce")
    # Meses_Activo del Excel es texto ("2026-09, 2026-10"); queda como fecha: la primera respuesta si es
    # del mes, si no la última, y si ninguna cae en el mes (respondió antes y después) el día 1 del mes.
    en_mes = {c: df[c].dt.strftime("%Y-%m") == mes for c in ("Primer_Fecha_Respuesta", "Ultima_Fecha_Respuesta")}
    df["Meses_Activo"] = (df["Primer_Fecha_Respuesta"].where(en_mes["Primer_Fecha_Respuesta"])
                          .fillna(df["Ultima_Fecha_Respuesta"].where(en_mes["Ultima_Fecha_Respuesta"]))
                          .fillna(pd.Timestamp(f"{mes}-01")).dt.date)
    df["Contacto_Excel"] = df["Contacto_Excel"].replace(TEXTO_NO_ENCONTRADO, pd.NA)
    return df.drop_duplicates("Correo")[["Correo", "Contacto_Excel"] + COLUMNAS_EXCEL]


def armar_tabla(envios, mes, base):
    """Envíos del mes (campaña × correo) + datos del consolidado y Contacto__c por correo."""
    df = envios[envios["Fecha_Envio"].dt.strftime("%Y-%m") == mes].reset_index(drop=True)
    consolidado = filas_consolidado(mes, base)
    tabla_contactos = tabla_contactos_mes(mes)
    df = df.merge(consolidado, on="Correo", how="left").merge(mapa_contactos(tabla_contactos), on="Correo", how="left")
    df["En_Consolidado"] = df["Correo"].isin(consolidado["Correo"]).map({True: "SI", False: "NO"})
    df["Vinculo_Consolidado"] = df["En_Consolidado"].map({"SI": "Mismo correo y mes", "NO": pd.NA})
    df["Correo_Respuesta"] = df["Correo"].where(df["En_Consolidado"] == "SI")
    df["Contacto__c"] = df.pop("Contacto_Excel").fillna(df["Contacto__c"]).fillna(TEXTO_NO_ENCONTRADO)
    df = df.merge(correos_de_contactos(tabla_contactos), on="Contacto__c", how="left")
    for columna in COLUMNAS_EXCEL + COLUMNAS_CONTACTO + ["Contacto__c", "Vinculo_Consolidado", "Correo_Respuesta"]:
        if columna not in ("Total_Respuestas_Email", "Meses_Activo", "Primer_Fecha_Respuesta", "Ultima_Fecha_Respuesta"):
            df[columna] = df[columna].astype("string")
    # Correos que la base de campañas trae mal escritos (celular pegado, guiones al inicio) se marcan, no se quitan.
    df["Correo_Valido"] = df["Correo"].str.fullmatch(CORREO_VALIDO).map({True: "SI", False: "NO"})
    df["Fecha_Entrega"] = df["Fecha_Envio"].where(df["Estado_Envio"] == "Enviado")
    columnas = list(envios.columns)
    i = columnas.index("Correo") + 1
    j = columnas.index("Fecha_Envio") + 1
    df["Mes"] = mes
    columnas = (["Mes"] + columnas[:i] + ["Contacto__c"] + COLUMNAS_CONTACTO + ["Correo_Valido"] + columnas[i:j]
                + ["Fecha_Entrega"] + columnas[j:-1] + ["En_Consolidado", "Vinculo_Consolidado", "Correo_Respuesta"]
                + COLUMNAS_EXCEL + ["Fecha_Carga"])
    print(f"  {mes}: {len(df):,} filas | Consolidado: {len(consolidado)} deudores del mes, "
          f"{consolidado.Correo.isin(df.Correo).sum()} con envío en el mes")
    return df[columnas]


def tabla_contactos_mes(mes):
    """Foto del mes en Tablas_Mensuales, o Campanas.Campanas_intradia si el mes aún no cerró."""
    from google.api_core.exceptions import NotFound
    from conexion_bigquery import get_bigquery_client
    tabla = f"{PROJECT_ID}.Tablas_Mensuales.Campanas_intradia_{mes.replace('-', '_')}"
    try:
        get_bigquery_client().get_table(tabla)
    except NotFound:
        tabla = f"{PROJECT_ID}.Campanas.Campanas_intradia"
    print(f"  Contactos {mes}: {tabla}")
    return tabla


def mapa_contactos(tabla):
    """correo → Contacto__c (si el correo está en varios contactos, el que lo tiene como email_1)."""
    from conexion_bigquery import get_bigquery_client
    sql = f"""
        SELECT LOWER(TRIM(e.correo)) AS Correo, Contacto__c
        FROM `{tabla}`,
             UNNEST([STRUCT(email_1 AS correo, 1 AS orden), STRUCT(email_2, 2), STRUCT(email_3, 3)]) AS e
        WHERE TRIM(IFNULL(e.correo, '')) != ''
        QUALIFY ROW_NUMBER() OVER (PARTITION BY LOWER(TRIM(e.correo)) ORDER BY e.orden, Contacto__c) = 1
    """
    return get_bigquery_client().query(sql).to_dataframe()


def correos_de_contactos(tabla):
    """Contacto__c → sus correos email_1..3."""
    from conexion_bigquery import get_bigquery_client
    sql = f"""
        SELECT Contacto__c,
               NULLIF(LOWER(TRIM(email_1)), '') AS Email_1_Contacto,
               NULLIF(LOWER(TRIM(email_2)), '') AS Email_2_Contacto,
               NULLIF(LOWER(TRIM(email_3)), '') AS Email_3_Contacto
        FROM `{tabla}`
        WHERE Contacto__c IS NOT NULL
        QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c) = 1
    """
    return get_bigquery_client().query(sql).to_dataframe()


def contactos_de_correos(correos):
    """Todos los Contacto__c que tienen alguno de los correos (email_1..3) en cualquier foto mensual o en vivo."""
    from google.cloud import bigquery
    from conexion_bigquery import get_bigquery_client
    sql = f"""
        WITH base AS (
          SELECT Contacto__c, email_1, email_2, email_3 FROM `{PROJECT_ID}.Tablas_Mensuales.Campanas_intradia_*`
          UNION ALL
          SELECT Contacto__c, email_1, email_2, email_3 FROM `{PROJECT_ID}.Campanas.Campanas_intradia`
        )
        SELECT DISTINCT LOWER(TRIM(c)) AS Correo, Contacto__c
        FROM base, UNNEST([email_1, email_2, email_3]) AS c
        WHERE LOWER(TRIM(c)) IN UNNEST(@correos) AND Contacto__c IS NOT NULL
    """
    config = bigquery.QueryJobConfig(query_parameters=[bigquery.ArrayQueryParameter("correos", "STRING", correos)])
    return get_bigquery_client().query(sql, job_config=config).to_dataframe()


def vincular_fuera(tabla, meses, base):
    """Deudores del Excel sin envío a su correo en su mes: se pegan a la fila de un envío del mismo contacto
    (mismo correo en otro mes, u otro correo del contacto), el último envío antes de su primera respuesta o, si
    no hay, el primero después. Si el correo ya quedó vinculado en otro mes no se repite."""
    consolidado = pd.concat([filas_consolidado(mes, base).assign(Mes_Excel=mes) for mes in meses], ignore_index=True)
    ya = set(tabla.loc[tabla.En_Consolidado == "SI", "Correo"])
    fuera = consolidado[~consolidado.Correo.isin(ya)].drop_duplicates("Correo")
    if fuera.empty:
        return tabla
    por_correo = contactos_de_correos(sorted(fuera.Correo))
    contactos_tabla = tabla.Contacto__c.where(tabla.Contacto__c != TEXTO_NO_ENCONTRADO)
    vinculados = {"Mismo correo, otro mes": 0, "Otro correo del contacto": 0}
    for f in fuera.itertuples():
        contactos = set(por_correo.loc[por_correo.Correo == f.Correo, "Contacto__c"])
        if pd.notna(f.Contacto_Excel):
            contactos.add(f.Contacto_Excel)
        candidatas = tabla[((tabla.Correo == f.Correo) | contactos_tabla.isin(contactos))
                           & (tabla.En_Consolidado == "NO")].sort_values("Fecha_Envio")
        if candidatas.empty:
            continue
        antes = candidatas[candidatas.Fecha_Envio <= f.Primer_Fecha_Respuesta]
        idx = antes.index[-1] if not antes.empty else candidatas.index[0]
        vinculo = "Mismo correo, otro mes" if tabla.at[idx, "Correo"] == f.Correo else "Otro correo del contacto"
        for columna in COLUMNAS_EXCEL:
            tabla.at[idx, columna] = getattr(f, columna)
        tabla.loc[idx, ["En_Consolidado", "Vinculo_Consolidado", "Correo_Respuesta"]] = ["SI", vinculo, f.Correo]
        vinculados[vinculo] += 1
    print(f"  Fuera del cruce por correo y mes: {len(fuera)} deudores; vinculados por contacto: {vinculados}, "
          f"sin envío en {', '.join(meses)}: {len(fuera) - sum(vinculados.values())}")
    return tabla


# ============================================================
# BIGQUERY
# ============================================================

def _tipo_bq(serie):
    if pd.api.types.is_bool_dtype(serie):
        return "BOOL"
    if pd.api.types.is_integer_dtype(serie):
        return "INT64"
    if pd.api.types.is_datetime64_any_dtype(serie):
        return "DATETIME"
    if serie.name == "Meses_Activo":
        return "DATE"
    return "STRING"


def subir(df, tabla, descripcion=None):
    from google.cloud import bigquery
    from conexion_bigquery import get_bigquery_client
    client = get_bigquery_client()
    config = bigquery.LoadJobConfig(write_disposition="WRITE_TRUNCATE", schema=[
        bigquery.SchemaField(c, _tipo_bq(df[c])) for c in df.columns])
    client.load_table_from_dataframe(df, tabla, job_config=config).result()
    destino = client.get_table(tabla)
    if descripcion is not None:
        destino.description = descripcion
        client.update_table(destino, ["description"])
    print(f"  {tabla}: {destino.num_rows:,} filas")
    return destino.num_rows


def actualizar(meses, fuente="gmail", subir_bq=True):
    """Arma la tabla de esos meses y (con subir_bq) reemplaza Mensajeria.Email_Envios_Temporal.
    → {filas, campanas, subida}."""
    meses = sorted(set(meses))
    tokens = leer_tokens()
    print("Campañas de los dos aplicativos...")
    campanas = listar_campanas(tokens)
    enviadas = pd.concat([campanas_del_mes(campanas[campanas.status != "Draft"], mes) for mes in meses])
    enviadas = enviadas.drop_duplicates(["cuenta", "id"])
    print(f"  {len(enviadas)} campañas enviadas en {', '.join(meses)} ({enviadas.cuenta.value_counts().to_dict()})")

    print("Descargando envíos, rebotes, aperturas y clics...")
    descargas = descargar(tokens, enviadas)

    print(f"Armando tabla de {', '.join(meses)} (respuestas: {'Excel manual' if fuente == 'excel' else 'buzón de Gmail'})...")
    base = leer_consolidado(fuente)
    envios = armar_envios(campanas, descargas)
    envios_mes = pd.concat([armar_tabla(envios, mes, base) for mes in meses], ignore_index=True)
    envios_mes = vincular_fuera(envios_mes, meses, base)
    nombre = meses[0] if len(meses) == 1 else f"{meses[0]}_a_{meses[-1]}"
    envios_mes.to_parquet(os.path.join(CACHE, f"Email_Envios_{nombre}.parquet"), index=False)
    print(f"  Email_Envios_Temporal: {len(envios_mes):,} filas, {envios_mes[['Aplicativo', 'Campaign_Id']].drop_duplicates().shape[0]} campañas, "
          f"{envios_mes.Contacto__c.ne(TEXTO_NO_ENCONTRADO).sum():,} con Contacto__c, "
          f"{envios_mes.En_Consolidado.eq('SI').sum():,} filas con datos de respuestas")
    resultado = {"filas": len(envios_mes),
                 "campanas": int(envios_mes[["Aplicativo", "Campaign_Id"]].drop_duplicates().shape[0]), "subida": False}

    if not subir_bq:
        print("--solo-local: no se sube a BigQuery.")
        return resultado
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        print("Copia de prueba: no se escribe en BigQuery.")
        return resultado
    print("Subiendo a BigQuery...")
    if fuente == "excel":
        descripcion = f"Meses {', '.join(meses)}. Respuestas: Excel manual (email_tabla_bigquery.py --fuente excel)."
    else:
        import email_respuestas
        descripcion = (f"Meses {', '.join(meses)}. {email_respuestas.MARCA_GMAIL} + Excel manual para los "
                       "correos que el buzón no tiene.")
    subir(envios_mes, TABLA_ENVIOS, descripcion)
    resultado["subida"] = True
    return resultado


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mes", nargs="+", default=[mes_pasado()],
                        help="AAAA-MM, uno o varios (por defecto el mes pasado)")
    parser.add_argument("--solo-local", action="store_true", help="No sube a BigQuery; deja el parquet en cache/email_bq")
    parser.add_argument("--fuente", choices=["gmail", "excel"], default="gmail",
                        help="De dónde salen las respuestas (por defecto el buzón de Gmail)")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    actualizar(args.mes, fuente=args.fuente, subir_bq=not args.solo_local)


if __name__ == "__main__":
    main()
