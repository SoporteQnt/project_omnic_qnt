import json
import os
import requests
import pandas as pd
import re
from io import BytesIO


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


CAMPAIGN_ID = 12


BASE_URL = "https://api.esmsv.com/v1/report/campaign"


URL_SENTS = f"{BASE_URL}/sents"
URL_BOUNCES = f"{BASE_URL}/bounces"


# Si la API requiere API Key, agrégala aquí.
# Si no requiere autenticación adicional, déjalo vacío.
HEADERS = {
    "Accept": "application/json",
    "Authorization": leer_api_key(),
}


# Cantidad máxima permitida por página según documentación
LIMIT = 100




# ============================================================
# 1. DESCARGAR ENVIADOS
# ============================================================


def descargar_enviados(campaign_id):
    """
    Descarga los enviados desde el endpoint /sents.


    La respuesta normalmente viene como archivo TXT:


    2026-09-01 14:18:51 correo@gmail.com
    """


    body = {
        "id": campaign_id
    }


    print("Descargando enviados...")


    response = requests.post(
        URL_SENTS,
        headers=HEADERS,
        json=body,
        timeout=120
    )


    response.raise_for_status()


    contenido = response.content


    # Intentar decodificar el archivo recibido
    texto = contenido.decode("utf-8-sig", errors="replace")


    registros = []


    for linea in texto.splitlines():
        linea = linea.strip()


        if not linea:
            continue


        # Formato esperado:
        # 2026-09-01 14:18:51 correo@gmail.com


        coincidencia = re.match(
            r"^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\s+(\S+)$",
            linea
        )


        if coincidencia:
            fecha_hora = coincidencia.group(1)
            correo = coincidencia.group(2).strip().lower()


            registros.append({
                "fecha_hora": fecha_hora,
                "correo": correo
            })
        else:
            print(f"Línea no reconocida: {linea}")


    print(f"Enviados descargados: {len(registros)}")


    return registros




# ============================================================
# 2. DESCARGAR REBOTES
# ============================================================


def descargar_rebotes(campaign_id):
    """
    Descarga todos los rebotes usando paginación.


    La API devuelve:
    - date
    - type
    - email
    """


    registros = []
    page = 1


    print("Descargando rebotes...")


    while True:


        body = {
            "id": campaign_id,
            "limit": LIMIT,
            "page": page,
            "order": "asc"
        }


        response = requests.post(
            URL_BOUNCES,
            headers=HEADERS,
            json=body,
            timeout=120
        )


        response.raise_for_status()


        resultado = response.json()


        if resultado.get("status") != "ok":
            raise Exception(f"Error de la API: {resultado}")


        data = resultado.get("data", {})


        filas = data.get("data", [])


        if not filas:
            break


        for fila in filas:
            registros.append({
                "fecha_rebote": fila.get("date"),
                "tipo_rebote": fila.get("type"),
                "correo": str(fila.get("email", "")).strip().lower()
            })


        ultima_pagina = data.get("last_page", page)


        print(
            f"Página de rebotes {page}/{ultima_pagina} - "
            f"registros acumulados: {len(registros)}"
        )


        if page >= ultima_pagina:
            break


        page += 1


    print(f"Rebotes descargados: {len(registros)}")


    return registros




# ============================================================
# 3. CONSTRUIR REPORTE FINAL
# ============================================================


def construir_reporte(campaign_id):
    enviados = descargar_enviados(campaign_id)
    rebotes = descargar_rebotes(campaign_id)


    df_enviados = pd.DataFrame(enviados)
    df_rebotes = pd.DataFrame(rebotes)


    # Si no hubo enviados
    if df_enviados.empty:
        print("No se encontraron enviados.")
        return pd.DataFrame(
            columns=[
                "fecha_hora",
                "correo",
                "estado"
            ]
        )


    # Normalizar correos de enviados
    df_enviados["correo"] = (
        df_enviados["correo"]
        .astype(str)
        .str.strip()
        .str.lower()
    )


    # Estado inicial para todos los enviados
    df_enviados["estado"] = "Enviado"


    # Si no hubo rebotes, devolver solo las tres columnas
    if df_rebotes.empty:
        return df_enviados[
            [
                "fecha_hora",
                "correo",
                "estado"
            ]
        ]


    # Normalizar correos de rebotes
    df_rebotes["correo"] = (
        df_rebotes["correo"]
        .astype(str)
        .str.strip()
        .str.lower()
    )


    # Normalizar el tipo de rebote
    df_rebotes["tipo_rebote"] = (
        df_rebotes["tipo_rebote"]
        .astype(str)
        .str.strip()
        .str.lower()
    )


    # Convertir el tipo recibido por la API al texto deseado
    df_rebotes["estado"] = df_rebotes["tipo_rebote"].map({
        "hard": "Rebote duro",
        "soft": "Rebote blando"
    })


    # Si llega otro tipo de rebote, conservarlo como enviado
    # para no generar estados incorrectos.
    df_rebotes["estado"] = (
        df_rebotes["estado"]
        .fillna("Enviado")
    )


    # Si un correo tiene varios rebotes, conservar el último
    df_rebotes_unicos = (
        df_rebotes
        .sort_values("fecha_rebote")
        .drop_duplicates(
            subset=["correo"],
            keep="last"
        )
    )


    # Cruzar enviados con rebotes por correo
    df_final = df_enviados.merge(
        df_rebotes_unicos[
            [
                "correo",
                "estado"
            ]
        ],
        on="correo",
        how="left",
        suffixes=("_enviado", "_rebote")
    )


    # Si existe estado de rebote, usarlo.
    # Si no existe, conservar Enviado.
    df_final["estado"] = (
        df_final["estado_rebote"]
        .fillna(df_final["estado_enviado"])
    )


    # Dejar únicamente las tres columnas solicitadas
    df_final = df_final[
        [
            "fecha_hora",
            "correo",
            "estado"
        ]
    ]


    return df_final
# ============================================================
# 4. EXPORTAR A EXCEL
# ============================================================


def exportar_excel(df, campaign_id):
    nombre_archivo = f"reporte_enviados_campana_{campaign_id}.xlsx"


    with pd.ExcelWriter(
        nombre_archivo,
        engine="openpyxl"
    ) as writer:


        df.to_excel(
            writer,
            sheet_name="Enviados",
            index=False
        )


    print(f"Excel generado correctamente: {nombre_archivo}")




# ============================================================
# EJECUCIÓN
# ============================================================


if __name__ == "__main__":


    try:
        reporte = construir_reporte(CAMPAIGN_ID)


        if not reporte.empty:
            exportar_excel(
                reporte,
                CAMPAIGN_ID
            )


            print("\nResumen:")
            print(reporte["estado"].value_counts())


        else:
            print("No se generó información para exportar.")


    except requests.exceptions.HTTPError as error:
        print("Error HTTP:", error)


    except requests.exceptions.RequestException as error:
        print("Error de conexión:", error)


    except Exception as error:
        print("Error general:", error)