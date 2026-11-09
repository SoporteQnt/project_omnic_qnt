import io
import time
import requests
import pandas as pd
 
SITIO       = "https://clientes.raptorcx.com"
URL_LOGIN   = f"{SITIO}/login"
URL_PAGINA  = f"{SITIO}/rbc-apps-smsserverless/campaigns"
BASE_URL    = f"{SITIO}/api/smsserverless/campaigns"
URL_GENERAR = f"{BASE_URL}/date-range-report"
URL_STATUS  = f"{BASE_URL}/date-range-report/status"
 
# Centros de costo a incluir: {id: "nombre"}, tal como los envía la página.
# Para agregar otros, selecciónalos en la página y copia lo que aparece en el Payload.
CENTROS_COSTO = {38: "signostech_q"}
 
# --- Autenticación -----------------------------------------------------------
# El script inicia sesión solo en cada corrida: no hay que copiar cookies ni tokens.
# NO escribas el usuario ni la contraseña aquí: van en la sección "Raptor" de config.json
# (no está en git), con las claves "usuario" y "clave".
import json
import os
import re
from urllib.parse import unquote


def _credenciales():
    ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
    with open(ruta, encoding="utf-8") as archivo:
        raptor = json.load(archivo).get("Raptor") or {}
    return raptor.get("usuario"), raptor.get("clave")

 
sesion = requests.Session()
sesion.headers.update({
    "Accept": "application/json",
    "Content-Type": "application/json",
    "Origin": SITIO,
    "Referer": f"{SITIO}/",
    "User-Agent": "Mozilla/5.0",
    "X-Requested-With": "XMLHttpRequest",
})


def _poner_tokens(html):
    """Copia a los headers los tokens de la página, como hace el navegador."""
    csrf = re.search(r'name=["\']csrf-token["\'][^>]*content=["\']([^"\']+)', html)
    if csrf:
        sesion.headers["X-CSRF-TOKEN"] = csrf.group(1)
    # La cookie XSRF-TOKEN viene codificada (%3D); el header la lleva decodificada (=).
    sesion.headers["X-XSRF-TOKEN"] = unquote(sesion.cookies.get("XSRF-TOKEN", ""))


def iniciar_sesion():
    usuario, clave = _credenciales()
    if not usuario or not clave:
        raise PermissionError('Faltan "usuario" y "clave" en la sección "Raptor" de config.json.')

    # La sesión es del proceso: con las cookies de un login anterior el portal
    # ya nos ve dentro y responde 302 en vez de 200.
    sesion.cookies.clear()
    _poner_tokens(sesion.get(URL_LOGIN, timeout=60).text)
    r = sesion.post(URL_LOGIN, json={"username": usuario, "password": clave, "remember": False},
                    headers={"Referer": URL_LOGIN}, timeout=60, allow_redirects=False)
    if r.status_code != 200:
        raise PermissionError(f"RaptorCX rechazó el inicio de sesión ({r.status_code}). "
                              'Revisa la sección "Raptor" de config.json.')

    # Esta página entrega la cookie laravel_token y los tokens nuevos que pide la API.
    pagina = sesion.get(URL_PAGINA, timeout=60)
    pagina.raise_for_status()
    _poner_tokens(pagina.text)
    sesion.headers["Referer"] = URL_PAGINA
    print("Sesión iniciada en RaptorCX.")


def _revisar(r, paso):
    """Muestra un mensaje claro si la petición falla."""
    if r.status_code in (401, 403, 419):
        raise PermissionError(
            f"{paso}: RaptorCX no autorizó la petición ({r.status_code}). "
            'Revisa la sección "Raptor" de config.json y que ese usuario tenga permiso para el reporte.'
        )
    r.raise_for_status()
    try:
        return r.json()
    except ValueError:
        # Una sesión vencida suele redirigir al login: responde 200 con HTML en vez de JSON.
        raise PermissionError(
            f"{paso}: la respuesta no es JSON (tipo: {r.headers.get('Content-Type', 'sin dato')}). "
            "Lo más probable es que la sesión venció: vuelve a ejecutar el script."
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
def descargar_csv(link, ruta):
    # El link de S3 ya trae su propia firma temporal: se descarga SIN la sesión de RaptorCX.
    r = requests.get(link, timeout=900)
    r.raise_for_status()
    # Se guarda el archivo tal como llega, para no cambiar ni perder ningún dato.
    with open(ruta, "wb") as archivo:
        archivo.write(r.content)
    print(f"Guardado en {ruta}")
    df = pd.read_csv(io.BytesIO(r.content), dtype=str, encoding="utf-8-sig")
    print(f"Descargadas {len(df):,} filas y {df.shape[1]} columnas.")
    return df
 
 
# %% PASO 5 - Ejecutar todo
def reporte_rator(fecha_inicio, fecha_fin, centros=CENTROS_COSTO):
    iniciar_sesion()
    ignorar_id = generar_reporte(fecha_inicio, fecha_fin, centros)
    link = esperar_reporte(fecha_inicio, fecha_fin, ignorar_id=ignorar_id)
    # En Descargas, fuera del repo: trae teléfonos y textos.
    ruta = os.path.join(os.path.expanduser("~"), "Downloads", f"Raptor_{fecha_inicio}_a_{fecha_fin}.csv")
    return descargar_csv(link, ruta)
 
 
if __name__ == "__main__":
    df = reporte_rator("2026-11-01", "2026-11-04")
    print(f"{len(df):,} filas")     # sin mostrar filas: traen teléfonos y textos
 
    # Opcional: guardar en Drive
    # df.to_csv("/content/drive/MyDrive/rator_oct.csv", index=False)
 
    # Opcional: subir a BigQuery con las credenciales que ya usas
    # df.to_gbq("SalesForce.Sms_Rator", project_id="capable-arbor-209819",
    #           credentials=credentials, if_exists="append")