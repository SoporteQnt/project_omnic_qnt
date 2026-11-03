import io
import time
import requests
import pandas as pd
 
BASE_URL    = "https://clientes.raptorcx.com/api/smsserverless/campaigns"
URL_GENERAR = f"{BASE_URL}/date-range-report"
URL_STATUS  = f"{BASE_URL}/date-range-report/status"
 
# Centros de costo a incluir: {id: "nombre"}, tal como los envía la página.
# Para agregar otros, selecciónalos en la página y copia lo que aparece en el Payload.
CENTROS_COSTO = {38: "signostech_q"}
 
# --- Autenticación -----------------------------------------------------------
# NO escribas la cookie ni el token aquí. En Colab: ícono de la llave (Secrets),
# crea los que apliquen según lo que veas en Network -> date-range-report -> Headers:
#   RAPTOR_COOKIE -> valor completo del header "Cookie"
#   RAPTOR_XSRF   -> valor del header "X-XSRF-TOKEN" (si aparece)
#   RAPTOR_CSRF   -> valor del header "X-CSRF-TOKEN" (si aparece)
#   RAPTOR_TOKEN  -> lo que va después de "Bearer " en "Authorization" (si aparece)
#
# En Visual Studio Code: crea un archivo llamado .env en la misma carpeta de
# este script, con líneas así (sin comillas):
#   RAPTOR_COOKIE=valor_de_la_cookie
#   RAPTOR_XSRF=valor_del_xsrf
# y agrega ".env" a tu .gitignore para que nunca se suba a GitHub.
import os
try:
    from dotenv import load_dotenv          # pip install python-dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
except ImportError:
    print("Aviso: falta python-dotenv, no se leyó el archivo .env (pip install python-dotenv).")

def _secreto(nombre):
    # 1) Variables del archivo .env o del sistema (Visual Studio Code)
    valor = os.environ.get(nombre)
    if valor:
        return valor.strip()
    # 2) Secrets de Google Colab
    try:
        from google.colab import userdata
        return userdata.get(nombre)
    except Exception:
        return None
 
sesion = requests.Session()
sesion.headers.update({
    "Accept": "application/json",
    "Content-Type": "application/json",
    "Origin": "https://clientes.raptorcx.com",
    "Referer": "https://clientes.raptorcx.com/",
    "User-Agent": "Mozilla/5.0",
    "X-Requested-With": "XMLHttpRequest",
})
if _secreto("RAPTOR_COOKIE"):
    sesion.headers["Cookie"] = _secreto("RAPTOR_COOKIE")
if _secreto("RAPTOR_XSRF"):
    sesion.headers["X-XSRF-TOKEN"] = _secreto("RAPTOR_XSRF")
if _secreto("RAPTOR_CSRF"):
    sesion.headers["X-CSRF-TOKEN"] = _secreto("RAPTOR_CSRF")
if _secreto("RAPTOR_TOKEN"):
    sesion.headers["Authorization"] = "Bearer " + _secreto("RAPTOR_TOKEN")
 
 
def _revisar(r, paso):
    """Muestra un mensaje claro si la petición falla."""
    if r.status_code in (401, 403, 419):
        raise PermissionError(
            f"{paso}: la sesión venció o no tiene permiso ({r.status_code}). "
            "Actualiza RAPTOR_COOKIE / RAPTOR_XSRF / RAPTOR_TOKEN en el .env o en los Secrets de Colab."
        )
    r.raise_for_status()
    try:
        return r.json()
    except ValueError:
        # Una sesión vencida suele redirigir al login: responde 200 con HTML en vez de JSON.
        raise PermissionError(
            f"{paso}: la respuesta no es JSON (tipo: {r.headers.get('Content-Type', 'sin dato')}). "
            "Lo más probable es que la sesión venció: actualiza las credenciales."
        ) from None
 
 
# %% PASO 2 - Pedir que se genere el reporte
def _mismas_fechas(info, fecha_inicio, fecha_fin):
    # Solo se comparan los 10 caracteres de la fecha, por si la API también devuelve la hora.
    return (str(info.get("date_init"))[:10] == fecha_inicio
            and str(info.get("date_end"))[:10] == fecha_fin)


def generar_reporte(fecha_inicio, fecha_fin, centros=CENTROS_COSTO):
    """Pide el reporte y devuelve el report_id que NO se debe tomar como resultado."""
    previo = (_revisar(sesion.get(URL_STATUS, timeout=60), "Status").get("info") or {})
    payload = {
        "date_init": fecha_inicio,        # formato AAAA-MM-DD
        "date_end": fecha_fin,
        "cost_center_names": centros,
    }
    r = sesion.post(URL_GENERAR, json=payload, timeout=60)
    if r.status_code == 409:
        # RaptorCX no acepta dos reportes a la vez: si el que corre es de estas fechas, se espera ese.
        actual = (_revisar(sesion.get(URL_STATUS, timeout=60), "Status").get("info") or {})
        if _mismas_fechas(actual, fecha_inicio, fecha_fin):
            print("Generar -> ya hay un reporte de estas fechas en curso; se espera ese.")
            return None
        raise RuntimeError(
            f"Hay otro reporte en curso ({actual.get('date_init')} a {actual.get('date_end')}). "
            "Espera a que termine y vuelve a ejecutar."
        )
    datos = _revisar(r, "Generar")
    print("Generar ->", datos.get("message", datos))
    return previo.get("report_id")
 
 
# %% PASO 3 - Esperar a que el reporte esté listo
def esperar_reporte(fecha_inicio, fecha_fin, cada_seg=5, max_intentos=120, ignorar_id=None):
    for intento in range(1, max_intentos + 1):
        datos = _revisar(sesion.get(URL_STATUS, timeout=60), "Status")
        info = datos.get("info") or {}
        estado = str(info.get("status", "")).upper()
 
        # El status devuelve el ÚLTIMO reporte pedido: se valida que sea el nuevo y de estas fechas.
        es_este = (_mismas_fechas(info, fecha_inicio, fecha_fin)
                   and (ignorar_id is None or info.get("report_id") != ignorar_id))

        if estado == "COMPLETED" and es_este:
            link = buscar_link_csv(info)
            if not link:
                raise ValueError(f"Reporte COMPLETED pero sin link de descarga. Respuesta: {info}")
            print(f"Reporte listo (intento {intento}).")
            return link
        if estado in ("FAILED", "ERROR", "CANCELED", "CANCELLED") and es_este:
            raise RuntimeError(f"RaptorCX reportó un error: {info}")
 
        print(f"Intento {intento}: estado = {estado or 'sin dato'}. Esperando {cada_seg} s...")
        time.sleep(cada_seg)
    raise TimeoutError("El reporte no estuvo listo a tiempo (10 minutos).")
 
 
def buscar_link_csv(obj):
    """Recorre el JSON y devuelve el primer link que apunte a un .csv."""
    if isinstance(obj, str):
        return obj if obj.startswith("http") and ".csv" in obj else None
    if isinstance(obj, dict):
        obj = list(obj.values())
    if isinstance(obj, list):
        for v in obj:
            link = buscar_link_csv(v)
            if link:
                return link
    return None
 
 
# %% PASO 4 - Descargar el CSV y cargarlo en pandas
def descargar_csv(link):
    # El link de S3 ya trae su propia firma temporal: se descarga SIN la sesión de RaptorCX.
    r = requests.get(link, timeout=900)
    r.raise_for_status()
    df = pd.read_csv(io.BytesIO(r.content), dtype=str, encoding="utf-8-sig")
    print(f"Descargadas {len(df):,} filas y {df.shape[1]} columnas.")
    return df
 
 
# %% PASO 5 - Ejecutar todo
def reporte_rator(fecha_inicio, fecha_fin, centros=CENTROS_COSTO):
    ignorar_id = generar_reporte(fecha_inicio, fecha_fin, centros)
    link = esperar_reporte(fecha_inicio, fecha_fin, ignorar_id=ignorar_id)
    return descargar_csv(link)
 
 
if __name__ == "__main__":
    df = reporte_rator("2026-10-01", "2026-10-29")
    print(df.head())
 
    # Opcional: guardar en Drive
    # df.to_csv("/content/drive/MyDrive/rator_oct.csv", index=False)
 
    # Opcional: subir a BigQuery con las credenciales que ya usas
    # df.to_gbq("SalesForce.Sms_Rator", project_id="capable-arbor-209819",
    #           credentials=credentials, if_exists="append")