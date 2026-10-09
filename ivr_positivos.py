"""
ivr_positivos.py — Positivos y no positivos de un cargue IVR (EstaQ).

Los resultados del IVR no se leen de EstaQ sino de BigQuery:
  - SalesForce.Campanas_Marcador trae cada llamada (CodCampanna = ID de la
    campaña en EstaQ, Info1 = Contacto__c que se mandó en el cargue).
  - Positivo = resultado "Efectiva Audio 1" o "Contestada sin Procesar" (IVR) o
    "Predictivo - Contesto Agente" (Predictivo: la llamada la tomó un asesor de la skill).
  - Se cruza con Campanas.Campanas_intradia para traer operación y nombre.
  - Una llamada tarda unos 30 minutos en aparecer en Campanas_Marcador.

Sin Flask ni base local: el cliente de BigQuery llega como parámetro.
"""

from google.cloud import bigquery

PROJECT_ID = "capable-arbor-209819"
TABLA_MARCADOR = f"{PROJECT_ID}.SalesForce.Campanas_Marcador"
TABLA_INTRADIA = f"{PROJECT_ID}.Campanas.Campanas_intradia"

# Se filtra por campaña, así que cada tipo solo trae los suyos.
RESULTADOS_POSITIVOS = ["Efectiva Audio 1", "Contestada sin Procesar", "Predictivo - Contesto Agente"]

# Antes de este tiempo desde el cargue los resultados pueden estar incompletos.
MINUTOS_RETRASO_MARCADOR = 30


def consultar_positivos_ivr(client, campana_id, fecha_desde):
    """
    Positivos de una campaña EstaQ desde fecha_desde (date): una fila por
    Contacto__c con telefono_1, Operado_Por__c, Nombre y resultado.
    """
    query = f"""
        SELECT
            cm.Info1 AS Contacto__c,
            ANY_VALUE(cm.Telefono1) AS telefono_1,
            ANY_VALUE(ci.Operado_Por__c) AS Operado_Por__c,
            ANY_VALUE(LOWER(ci.Name)) AS Nombre,
            CASE
              WHEN LOGICAL_OR(cm.resultado = "Efectiva Audio 1") THEN "Efectiva Audio 1"
              WHEN LOGICAL_OR(cm.resultado = "Predictivo - Contesto Agente") THEN "Predictivo - Contesto Agente"
              ELSE "Contestada sin Procesar"
            END AS resultado
        FROM `{TABLA_MARCADOR}` cm
        INNER JOIN `{TABLA_INTRADIA}` ci ON ci.Contacto__c = cm.Info1
        WHERE cm.Fecha >= @fecha_desde
          AND cm.CodCampanna = @campana_id
          AND cm.resultado IN UNNEST(@resultados)
        GROUP BY cm.Info1
    """
    config = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("fecha_desde", "DATE", fecha_desde),
        bigquery.ScalarQueryParameter("campana_id", "STRING", str(campana_id)),
        bigquery.ArrayQueryParameter("resultados", "STRING", RESULTADOS_POSITIVOS),
    ])
    return [dict(row.items()) for row in client.query(query, job_config=config).result()]


def separar_resultados(registros_cargue, positivos):
    """
    registros_cargue: dicts con contacto_id, telefono, nombre, consecutivo (historial).
    positivos: filas de consultar_positivos_ivr.
    Devuelve (positivos, no_positivos) cruzando por Contacto__c; cada positivo
    lleva los datos del cargue más los de la llamada.
    """
    por_contacto = {str(p.get("Contacto__c") or "").strip(): p for p in positivos}
    con_positivo, sin_positivo = [], []
    for reg in registros_cargue:
        contacto = str(reg.get("contacto_id") or "").strip()
        llamada = por_contacto.get(contacto) if contacto else None
        if llamada:
            con_positivo.append({**reg, **{k: v for k, v in llamada.items() if k != "Contacto__c"}})
        else:
            sin_positivo.append(dict(reg))
    return con_positivo, sin_positivo
