import json
import os
import requests
import pandas as pd
import time


from urllib.parse import urlparse
from requests.exceptions import RequestException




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


URL_CLICKS = (
    f"{BASE_URL}/report/campaign/clicks"
)


URL_CONTACTOS = (
    f"{BASE_URL}/contacts/getall"
)


URL_CONTACTO_DETALLE = (
    f"{BASE_URL}/contacts/{{contact_id}}"
)


URL_CAMPANAS = (
    f"{BASE_URL}/campaign/getAll"
)


ARCHIVO_SALIDA = (
    f"reporte_completo_campana_{CAMPAIGN_ID}.xlsx"
)




# ============================================================
# HEADERS
# ============================================================


HEADERS_FORM = {
    "Authorization": API_KEY,
    "Accept": "application/json",
    "Content-Type": "application/x-www-form-urlencoded"
}


HEADERS_GET = {
    "Authorization": API_KEY,
    "Accept": "application/json"
}




# ============================================================
# VALIDAR RESPUESTA
# ============================================================


def validar_respuesta(response):
    """
    Valida la respuesta de la API y devuelve el JSON.
    """


    response.raise_for_status()


    try:
        resultado = response.json()


    except ValueError:
        raise Exception(
            "La API no devolvió JSON:\n"
            + response.text[:1000]
        )


    if resultado.get("status") != "ok":


        raise Exception(
            f"Error de la API:\n{resultado}"
        )


    return resultado




# ============================================================
# DESCARGAR TODOS LOS CLICKS
# ============================================================


def descargar_clicks(campaign_id):
    """
    Descarga todos los clicks de la campaña.


    Campos esperados:
        date
        url
        email
    """


    registros = []


    page = 1
    limit = 100


    while True:


        body = {
            "id": campaign_id,
            "limit": limit,
            "page": page,
            "order": "asc"
        }


        print(
            f"Descargando clicks - página {page}"
        )


        response = requests.post(
            URL_CLICKS,
            headers=HEADERS_FORM,
            data=body,
            timeout=120
        )


        resultado = validar_respuesta(response)


        data = resultado.get("data", {})


        filas = data.get("data", [])


        if not filas:
            break


        registros.extend(filas)


        ultima_pagina = int(
            data.get("last_page", page)
        )


        print(
            f"Página {page}/{ultima_pagina} | "
            f"Registros acumulados: {len(registros)}"
        )


        if page >= ultima_pagina:
            break


        page += 1


        time.sleep(0.3)


    print(
        f"Total de clicks descargados: "
        f"{len(registros)}"
    )


    return registros




# ============================================================
# BUSCAR CONTACTO POR CORREO
# ============================================================


def buscar_contacto_por_correo(correo):
    """
    Busca un contacto por correo.


    Importante:
    Se utiliza data=body, no json=body.
    """


    correo_buscado = (
        str(correo)
        .strip()
        .lower()
    )


    body = {
        "email": correo_buscado,
        "limit": 100,
        "page": 1,
        "orderBy": "id",
        "order": "asc"
    }


    response = requests.post(
        URL_CONTACTOS,
        headers=HEADERS_FORM,
        data=body,
        timeout=120
    )


    resultado = validar_respuesta(response)


    data = resultado.get("data", {})


    # Algunas respuestas pueden venir como lista directa
    if isinstance(data, list):
        contactos = data


    else:
        contactos = data.get("data", [])


    if not isinstance(contactos, list):
        contactos = []


    for contacto in contactos:


        email_api = (
            str(
                contacto.get(
                    "email",
                    contacto.get("Email", "")
                )
            )
            .strip()
            .lower()
        )


        if email_api == correo_buscado:
            return contacto


    return None




# ============================================================
# OBTENER DETALLE COMPLETO DEL CONTACTO
# ============================================================


def obtener_detalle_contacto(contact_id):
    """
    Obtiene los customFields del contacto.
    """


    url = URL_CONTACTO_DETALLE.format(
        contact_id=contact_id
    )


    response = requests.get(
        url,
        headers=HEADERS_GET,
        timeout=120
    )


    resultado = validar_respuesta(response)


    data = resultado.get("data", {})


    return data




# ============================================================
# CONVERTIR CUSTOMFIELDS EN COLUMNAS
# ============================================================


def convertir_customfields(custom_fields):
    """
    Convierte:


    [
        {
            "id": 1,
            "name": "Nombre",
            "value": "Juan"
        }
    ]


    en:


    {
        "Nombre": "Juan"
    }
    """


    datos = {}


    if not isinstance(custom_fields, list):
        return datos


    for campo in custom_fields:


        nombre = campo.get("name")


        if not nombre:
            continue


        valor = campo.get(
            "value",
            ""
        )


        datos[nombre] = valor


    return datos




# ============================================================
# OBTENER NOMBRE DE LA CAMPAÑA
# ============================================================


def obtener_nombre_campana(campaign_id):
    """
    Busca el nombre de la campaña en campaign/getAll.
    """


    page = 1
    limit = 100


    while True:


        body = {
            "limit": limit,
            "page": page,
            "orderBy": "id",
            "order": "asc"
        }


        response = requests.post(
            URL_CAMPANAS,
            headers=HEADERS_FORM,
            data=body,
            timeout=120
        )


        resultado = validar_respuesta(response)


        data = resultado.get("data", {})


        if isinstance(data, list):
            campanas = data
            ultima_pagina = page


        else:
            campanas = data.get("data", [])
            ultima_pagina = int(
                data.get("last_page", page)
            )


        for campana in campanas:


            if str(campana.get("id")) == str(campaign_id):


                return campana.get(
                    "name",
                    ""
                )


        if page >= ultima_pagina:
            break


        page += 1


    return ""




# ============================================================
# OBTENER DOMINIO DEL LINK
# ============================================================


def obtener_dominio(url):
    """
    Extrae el dominio de la URL.


    Ejemplo:
    https://qnt.com.co/llamar.html
    devuelve:
    qnt.com.co
    """


    if not url:
        return ""


    try:


        dominio = urlparse(
            str(url)
        ).netloc


        if dominio.startswith("www."):
            dominio = dominio[4:]


        return dominio


    except Exception:
        return ""




# ============================================================
# CREAR NOMBRE DEL LINK
# ============================================================


def obtener_nombre_link(url):
    """
    Asigna un nombre descriptivo al enlace.


    Puedes modificar estos nombres según tus enlaces.
    """


    if not url:
        return ""


    url_lower = str(url).lower()


    if "llamar.html" in url_lower:
        return "Llamar QNT"


    if "whatsapp" in url_lower:
        return "WhatsApp"


    if "facebook" in url_lower:
        return "Facebook"


    if "instagram" in url_lower:
        return "Instagram"


    return "Link"




# ============================================================
# CONSTRUIR REPORTE COMPLETO
# ============================================================


def construir_reporte(campaign_id):


    # --------------------------------------------------------
    # 1. Descargar clicks
    # --------------------------------------------------------


    clicks = descargar_clicks(
        campaign_id
    )


    if not clicks:


        print(
            "No se encontraron clicks."
        )


        return pd.DataFrame()


    df_clicks = pd.DataFrame(
        clicks
    )


    print(
        "Columnas recibidas desde clicks:"
    )


    print(
        df_clicks.columns.tolist()
    )


    # --------------------------------------------------------
    # 2. Validar columnas de clicks
    # --------------------------------------------------------


    columnas_requeridas = {
        "date",
        "url",
        "email"
    }


    faltantes = (
        columnas_requeridas
        - set(df_clicks.columns)
    )


    if faltantes:


        raise Exception(
            "Faltan columnas en clicks: "
            + str(faltantes)
        )


    # --------------------------------------------------------
    # 3. Renombrar columnas
    # --------------------------------------------------------


    df_clicks = df_clicks.rename(
        columns={
            "email": "Email",
            "date": "Fecha",
            "url": "Link"
        }
    )


    # --------------------------------------------------------
    # 4. Normalizar correo
    # --------------------------------------------------------


    df_clicks["Email"] = (
        df_clicks["Email"]
        .astype(str)
        .str.strip()
        .str.lower()
    )


    # --------------------------------------------------------
    # 5. Crear columnas del link
    # --------------------------------------------------------


    df_clicks["Nombre link"] = (
        df_clicks["Link"]
        .apply(obtener_nombre_link)
    )


    df_clicks["Dominio"] = (
        df_clicks["Link"]
        .apply(obtener_dominio)
    )


    # --------------------------------------------------------
    # 6. Correos únicos
    # --------------------------------------------------------


    correos = (
        df_clicks["Email"]
        .dropna()
        .drop_duplicates()
        .tolist()
    )


    print(
        f"Correos únicos a consultar: "
        f"{len(correos)}"
    )


    # --------------------------------------------------------
    # 7. Consultar contactos
    # --------------------------------------------------------


    datos_clientes = []


    for posicion, correo in enumerate(
        correos,
        start=1
    ):


        print(
            f"[{posicion}/{len(correos)}] "
            f"Consultando: {correo}"
        )


        try:


            contacto = (
                buscar_contacto_por_correo(
                    correo
                )
            )


            if not contacto:


                print(
                    "No se encontró contacto: "
                    + correo
                )


                continue


            # La API puede devolver id o MemberID
            contact_id = contacto.get(
                "id",
                contacto.get("MemberID")
            )


            if not contact_id:


                print(
                    "El contacto no tiene ID: "
                    + correo
                )


                continue


            detalle = (
                obtener_detalle_contacto(
                    contact_id
                )
            )


            datos_contacto = {
                "Email": correo,
                "contact_id": contact_id
            }


            custom_fields = (
                detalle.get(
                    "customFields",
                    []
                )
            )


            datos_personalizados = (
                convertir_customfields(
                    custom_fields
                )
            )


            datos_contacto.update(
                datos_personalizados
            )


            datos_clientes.append(
                datos_contacto
            )


        except RequestException as error:


            print(
                f"Error HTTP con {correo}: "
                f"{error}"
            )


        except Exception as error:


            print(
                f"Error con {correo}: "
                f"{error}"
            )


        time.sleep(0.3)


    # --------------------------------------------------------
    # 8. Crear DataFrame de clientes
    # --------------------------------------------------------


    df_clientes = pd.DataFrame(
        datos_clientes
    )


    if df_clientes.empty:


        print(
            "No se encontraron datos de contactos."
        )


        df_final = df_clicks.copy()


    else:


        df_clientes["Email"] = (
            df_clientes["Email"]
            .astype(str)
            .str.strip()
            .str.lower()
        )


        df_clientes = (
            df_clientes
            .drop_duplicates(
                subset=["Email"],
                keep="last"
            )
        )


        # ----------------------------------------------------
        # 9. Cruzar clicks con contactos
        # ----------------------------------------------------


        df_final = df_clicks.merge(
            df_clientes,
            on="Email",
            how="left",
            suffixes=(
                "",
                "_cliente"
            )
        )


    # --------------------------------------------------------
    # 10. Información de campaña
    # --------------------------------------------------------


    print(
        "Consultando nombre de campaña..."
    )


    nombre_campana = (
        obtener_nombre_campana(
            campaign_id
        )
    )


    df_final["ID de la campaña"] = (
        campaign_id
    )


    df_final["Nombre de la campaña"] = (
        nombre_campana
    )


    # --------------------------------------------------------
    # 11. Ordenar columnas
    # --------------------------------------------------------


    columnas_iniciales = [
        "Email",
        "Fecha",
        "Nombre link",
        "Link"
    ]


    columnas_finales = [
        "Dominio",
        "ID de la campaña",
        "Nombre de la campaña"
    ]


    columnas_ordenadas = []


    # Primero las columnas principales
    for columna in columnas_iniciales:


        if columna in df_final.columns:


            columnas_ordenadas.append(
                columna
            )


    # Después todos los customFields
    for columna in df_final.columns:


        if columna in columnas_ordenadas:
            continue


        if columna in columnas_finales:
            continue


        if columna == "contact_id":
            continue


        columnas_ordenadas.append(
            columna
        )


    # Finalmente datos de campaña
    for columna in columnas_finales:


        if columna in df_final.columns:


            columnas_ordenadas.append(
                columna
            )


    df_final = df_final[
        columnas_ordenadas
    ]


    return df_final




# ============================================================
# EJECUCIÓN
# ============================================================


if __name__ == "__main__":


    try:


        if not API_KEY:


            raise Exception(
                "La API_KEY está vacía."
            )


        if API_KEY != API_KEY.strip():


            raise Exception(
                "La API_KEY tiene espacios "
                "al inicio o al final."
            )


        print(
            "Iniciando reporte de campaña..."
        )


        df_reporte = construir_reporte(
            CAMPAIGN_ID
        )


        if df_reporte.empty:


            print(
                "El reporte quedó vacío."
            )


        else:


            df_reporte.to_excel(
                ARCHIVO_SALIDA,
                index=False,
                engine="openpyxl"
            )


            print()
            print(
                "=========================================="
            )
            print(
                "REPORTE GENERADO CORRECTAMENTE"
            )
            print(
                "=========================================="
            )
            print(
                f"Archivo: {ARCHIVO_SALIDA}"
            )
            print(
                f"Filas: {len(df_reporte)}"
            )
            print(
                f"Columnas: {len(df_reporte.columns)}"
            )
            print()
            print(
                "Columnas finales:"
            )
            print(
                df_reporte.columns.tolist()
            )
            print()
            print(
                df_reporte.head()
            )


    except Exception as error:


        print()
        print(
            "=========================================="
        )
        print(
            "ERROR GENERAL"
        )
        print(
            "=========================================="
        )
        print(error)