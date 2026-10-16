import asyncio
import json
import os
import aiohttp
import pandas as pd
import time
from urllib.parse import urlparse




# ============================================================
# CONFIGURACIÓN
# ============================================================


def leer_api_key():
    """
    Token de la cuenta de campañas desde config.json (email.api_Campañas; si está
    vacío, email.api_key, la de Enviar Email). Nunca en el código.
    """
    ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
    try:
        with open(ruta, encoding="utf-8") as archivo:
            email = json.load(archivo).get("email", {})
        return (email.get("api_Campañas") or email.get("api_key") or "").strip()
    except (OSError, ValueError):
        return ""


API_KEY = leer_api_key()


CAMPAIGN_ID = 12


BASE_URL = "https://api.esmsv.com/v1"


URL_READS = f"{BASE_URL}/report/campaign/reads"
URL_CONTACTS = f"{BASE_URL}/contacts"


ARCHIVO_SALIDA = (
    f"reporte_aperturas_campana_{CAMPAIGN_ID}.xlsx"
)


# Cantidad máxima de solicitudes simultáneas
CONCURRENCIA_MAXIMA = 10


# Reintentos por contacto
MAX_REINTENTOS = 3


# Tiempo máximo de espera por solicitud
TIMEOUT_SEGUNDOS = 60




HEADERS = {
    "Authorization": API_KEY,
    "Accept": "application/json",
    "Content-Type": "application/x-www-form-urlencoded",
}




HEADERS_GET = {
    "Authorization": API_KEY,
    "Accept": "application/json",
}




# ============================================================
# NORMALIZAR CORREO
# ============================================================


def normalizar_correo(valor):
    if pd.isna(valor):
        return ""


    return str(valor).strip().lower()




# ============================================================
# DOMINIO
# ============================================================


def obtener_dominio(correo):
    correo = normalizar_correo(correo)


    if "@" not in correo:
        return ""


    return correo.split("@", 1)[1].strip().lower()




# ============================================================
# PETICIÓN ASÍNCRONA CON REINTENTOS
# ============================================================


async def request_json(
    session,
    method,
    url,
    *,
    data=None,
    params=None,
    headers=None,
):
    """
    Ejecuta una petición asíncrona con reintentos.
    """


    for intento in range(1, MAX_REINTENTOS + 1):


        try:


            async with session.request(
                method,
                url,
                data=data,
                params=params,
                headers=headers,
            ) as response:


                texto = await response.text()


                if response.status == 429:
                    espera = 2 ** intento


                    print(
                        f"API limitada. Esperando "
                        f"{espera} segundos..."
                    )


                    await asyncio.sleep(espera)
                    continue


                if response.status >= 500:
                    espera = 2 ** intento


                    print(
                        f"Error del servidor "
                        f"{response.status}. "
                        f"Reintento {intento}/"
                        f"{MAX_REINTENTOS}"
                    )


                    await asyncio.sleep(espera)
                    continue


                if response.status >= 400:
                    print(
                        f"Error HTTP {response.status} "
                        f"en {url}"
                    )
                    print(texto[:500])
                    return None


                try:
                    return await response.json(
                        content_type=None
                    )


                except Exception:
                    print(
                        "La API devolvió una respuesta "
                        "que no es JSON:"
                    )
                    print(texto[:500])
                    return None


        except asyncio.TimeoutError:


            print(
                f"Timeout en {url}. "
                f"Reintento {intento}/"
                f"{MAX_REINTENTOS}"
            )


            await asyncio.sleep(2 ** intento)


        except aiohttp.ClientError as error:


            print(
                f"Error de conexión: {error}. "
                f"Reintento {intento}/"
                f"{MAX_REINTENTOS}"
            )


            await asyncio.sleep(2 ** intento)


        except Exception as error:


            print(f"Error inesperado: {error}")
            return None


    return None




# ============================================================
# DESCARGAR TODAS LAS APERTURAS
# ============================================================


async def descargar_aperturas(session, campaign_id):
    """
    Descarga todas las páginas del endpoint reads.
    """


    aperturas = []
    page = 1
    limit = 100


    while True:


        print(f"Descargando aperturas - página {page}")


        body = {
            "id": campaign_id,
            "limit": limit,
            "page": page,
            "order": "asc",
        }


        resultado = await request_json(
            session,
            "POST",
            URL_READS,
            data=body,
            headers=HEADERS,
        )


        if not resultado:
            print("No hubo respuesta de la API.")
            break


        if resultado.get("status") != "ok":
            print("La API devolvió un error:")
            print(resultado)
            break


        data = resultado.get("data", {})


        registros = data.get("data", [])


        if not registros:
            print("No hay más aperturas.")
            break


        aperturas.extend(registros)


        pagina_actual = data.get(
            "current_page",
            page,
        )


        ultima_pagina = data.get(
            "last_page",
            page,
        )


        print(
            f"Página {pagina_actual}/{ultima_pagina} "
            f"- Registros acumulados: "
            f"{len(aperturas)}"
        )


        if page >= ultima_pagina:
            break


        page += 1


    print(
        f"Total de aperturas descargadas: "
        f"{len(aperturas)}"
    )


    return aperturas




# ============================================================
# CONSULTAR DETALLE DEL CONTACTO
# ============================================================


async def consultar_contacto_por_id(
    session,
    contact_id,
    semaphore,
):
    """
    Consulta:


    GET /contacts/{contact_id}
    """


    if not contact_id:
        return None


    url = f"{URL_CONTACTS}/{contact_id}"


    async with semaphore:


        resultado = await request_json(
            session,
            "GET",
            url,
            headers=HEADERS_GET,
        )


    if not resultado:
        return None


    if resultado.get("status") != "ok":
        return None


    return resultado.get("data")




# ============================================================
# BUSCAR CONTACTO POR CORREO
# ============================================================


async def buscar_contacto_por_correo(
    session,
    correo,
    semaphore,
):
    """
    Busca un contacto por correo y luego consulta
    el detalle completo del contacto.
    """


    correo = normalizar_correo(correo)


    if not correo:
        return None


    posibles_urls = [
        f"{URL_CONTACTS}/getall",
        URL_CONTACTS,
    ]


    posibles_bodies = [
        {
            "email": correo,
            "limit": 100,
            "page": 1,
        },
        {
            "search": correo,
            "limit": 100,
            "page": 1,
        },
        {
            "query": correo,
            "limit": 100,
            "page": 1,
        },
    ]


    async with semaphore:


        for url in posibles_urls:


            for body in posibles_bodies:


                resultado = await request_json(
                    session,
                    "POST",
                    url,
                    data=body,
                    headers=HEADERS,
                )


                if not resultado:
                    continue


                if resultado.get("status") != "ok":
                    continue


                data = resultado.get("data", [])


                if isinstance(data, list):
                    contactos = data


                elif isinstance(data, dict):


                    if data.get("email"):
                        contactos = [data]
                    else:
                        contactos = data.get(
                            "data",
                            []
                        )


                else:
                    contactos = []


                for contacto in contactos:


                    email_contacto = normalizar_correo(
                        contacto.get("email")
                    )


                    if email_contacto != correo:
                        continue


                    contact_id = (
                        contacto.get("id")
                        or contacto.get("contact_id")
                    )


                    if not contact_id:
                        return contacto


                    # Se libera el semaphore antes de
                    # consultar el detalle completo
                    break


                else:
                    continue


                detalle = await consultar_contacto_por_id(
                    session,
                    contact_id,
                    semaphore,
                )


                return detalle or contacto


    return None




# ============================================================
# EXTRAER CUSTOM FIELDS
# ============================================================


def extraer_custom_fields(contacto):


    campos = {}


    if not contacto:
        return campos


    custom_fields = contacto.get(
        "customFields",
        [],
    )


    if not isinstance(custom_fields, list):
        return campos


    for campo in custom_fields:


        nombre = campo.get("name")


        if not nombre:
            continue


        valor = campo.get(
            "value",
            "",
        )


        campos[str(nombre).strip()] = valor


    return campos




# ============================================================
# CONSULTAR TODOS LOS CONTACTOS EN PARALELO
# ============================================================


async def consultar_contactos_async(correos):


    semaphore = asyncio.Semaphore(
        CONCURRENCIA_MAXIMA
    )


    timeout = aiohttp.ClientTimeout(
        total=TIMEOUT_SEGUNDOS
    )


    connector = aiohttp.TCPConnector(
        limit=CONCURRENCIA_MAXIMA,
        limit_per_host=CONCURRENCIA_MAXIMA,
    )


    datos_contactos = {}


    async with aiohttp.ClientSession(
        timeout=timeout,
        connector=connector,
    ) as session:


        async def consultar_uno(posicion, correo):


            contacto = await buscar_contacto_por_correo(
                session,
                correo,
                semaphore,
            )


            if contacto:
                datos_contactos[correo] = contacto


                print(
                    f"[{posicion}/{len(correos)}] "
                    f"Encontrado: {correo}"
                )


            else:
                print(
                    f"[{posicion}/{len(correos)}] "
                    f"No encontrado: {correo}"
                )


        tareas = [
            asyncio.create_task(
                consultar_uno(posicion, correo)
            )
            for posicion, correo in enumerate(
                correos,
                start=1,
            )
        ]


        await asyncio.gather(
            *tareas,
            return_exceptions=True,
        )


    return datos_contactos




# ============================================================
# CONSTRUIR REPORTE
# ============================================================


async def construir_reporte_aperturas(campaign_id):


    timeout = aiohttp.ClientTimeout(
        total=TIMEOUT_SEGUNDOS
    )


    async with aiohttp.ClientSession(
        timeout=timeout
    ) as session:


        aperturas = await descargar_aperturas(
            session,
            campaign_id,
        )


    if not aperturas:
        print("No se encontraron aperturas.")
        return pd.DataFrame()


    df_reads = pd.DataFrame(aperturas)


    df_reads = df_reads.rename(
        columns={
            "email": "Correo electrónico",
            "statisticId": "ID",
            "date": "Fecha",
            "countryCode": "País",
            "city": "Ciudad",
            "latitude": "Latitud",
            "longitude": "Longitud",
            "app": "Acceso",
            "platform": "Dispositivo",
        }
    )


    columnas_reads = [
        "Correo electrónico",
        "ID",
        "Fecha",
        "País",
        "Ciudad",
        "Latitud",
        "Longitud",
        "Acceso",
        "Dispositivo",
    ]


    for columna in columnas_reads:


        if columna not in df_reads.columns:
            df_reads[columna] = ""


    df_reads["Correo electrónico"] = (
        df_reads["Correo electrónico"]
        .apply(normalizar_correo)
    )


    correos = (
        df_reads["Correo electrónico"]
        .drop_duplicates()
        .loc[lambda serie: serie != ""]
        .tolist()
    )


    print(
        f"Correos únicos para consultar: "
        f"{len(correos)}"
    )


    inicio = time.perf_counter()


    datos_contactos = await consultar_contactos_async(
        correos
    )


    fin = time.perf_counter()


    print(
        f"Consultas terminadas en "
        f"{fin - inicio:.2f} segundos"
    )


    filas_finales = []


    for _, fila in df_reads.iterrows():


        correo = fila["Correo electrónico"]


        registro = {
            "Correo electrónico": correo,
            "ID": fila.get("ID", ""),
            "Fecha": fila.get("Fecha", ""),
            "País": fila.get("País", ""),
            "Ciudad": fila.get("Ciudad", ""),
            "Latitud": fila.get("Latitud", ""),
            "Longitud": fila.get("Longitud", ""),
            "Acceso": fila.get("Acceso", ""),
            "Dispositivo": fila.get("Dispositivo", ""),
        }


        contacto = datos_contactos.get(correo)


        if contacto:
            registro.update(
                extraer_custom_fields(contacto)
            )


        filas_finales.append(registro)


    df_final = pd.DataFrame(filas_finales)


    df_final["Dominio"] = (
        df_final["Correo electrónico"]
        .apply(obtener_dominio)
    )


    columnas_finales = [
        "Correo electrónico",
        "ID",
        "Fecha",
        "País",
        "Ciudad",
        "Latitud",
        "Longitud",
        "Acceso",
        "Dispositivo",
        "Nombre",
        "Valor a pagar 2",
        "Id Cliente",
        "Valor Oferta Esp 2",
        "Cuotas",
        "Porcentaje 2",
        "Segmento",
        "Link",
        "Link 2",
        "Id Campaña",
        "Id Mensaje",
        "Descripción Campaña",
        "Objetivo",
        "Nombre Banco",
        "Nombre Campaña",
        "Canal Ley",
        "Ley Contacto",
        "Id Asunto",
        "Asunto",
        "Fecha de Pago 2",
        "Celular",
        "Valor a pagar",
        "Porcentaje",
        "Fecha de pago",
        "Dominio",
    ]


    for columna in columnas_finales:


        if columna not in df_final.columns:
            df_final[columna] = ""


    df_final = df_final[columnas_finales]


    return df_final




# ============================================================
# EJECUCIÓN
# ============================================================


async def main():


    print("=" * 60)
    print("REPORTE ASÍNCRONO DE APERTURAS")
    print("=" * 60)


    df_reporte = await construir_reporte_aperturas(
        CAMPAIGN_ID
    )


    if df_reporte.empty:


        print("No se generó el reporte.")


    else:


        df_reporte.to_excel(
            ARCHIVO_SALIDA,
            index=False,
            engine="openpyxl",
        )


        print()
        print("=" * 60)
        print("REPORTE GENERADO CORRECTAMENTE")
        print("=" * 60)
        print(f"Archivo: {ARCHIVO_SALIDA}")
        print(f"Filas: {len(df_reporte)}")
        print(f"Columnas: {len(df_reporte.columns)}")




if __name__ == "__main__":


    asyncio.run(main())