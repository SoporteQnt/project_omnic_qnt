"""
analitica_marcador.py — Marcador › Analítica: ¿están sirviendo las campañas de Analítica?
(jtortiz 14/12/2026: «una sección con las campañas solas de Analítica, con el flujo completo de
cada campaña, si realmente están siendo útiles, con su embudo, cantidad, fechas, horas»).

La página (templates/ivr/analitica.html) usa las MISMAS cifras del Tablero y de En vivo:
  - /api/ivr/dashboard  (dashboard_marcador): base, marcados, contestados, máquina, positivos,
    al asesor, tiempo hablado… por campaña;
  - /api/ivr/resultados (resultados_marcador): contactos, recontactos, nuevos, acuerdos y
    recaudo que generó cada campaña;
y aquí solo se agrega lo que el Tablero no da por campaña:
  - operaciones_campanas: la operación de cada campaña = el grupo de la mayoría de sus clientes
    marcados (Campanas_Marcador × intradía, con JURÍDICO y RECAUDO separados como En vivo);
  - es_analitica / etapa_por_nombre: las mismas reglas que la página (para pruebas y otros usos).

Analítica = la SUBIÓ el equipo (jtortiz 14/12/2026: «que las subí yo Juliana o Brayan, que no sean
localización, nada de IVR mudos de localización, de que digan JEFF ni IVR mudo teléfonos nuevos»):
  - creador en EstaQ en EQUIPO, o la base se cargó desde Omnic en este PC (ivr_cargues; en noviembre
    de 2026 esas campañas salían creadas por Juliana.Tique y algunas por Alison.Gomez). El creador sale
    de la caché de la Bitácora (bitacora.creadores, logs/bitacora/creadores_estaq.json);
  - sin EXCLUIR en el nombre (localización, JEFF, teléfonos nuevos): esas quedan aparte, ni de
    Analítica ni de gerentes;
  - sin creador conocido, decide el nombre (PATRON_ANALITICA).
Las demás son de los gerentes de cada operación.

Sin Flask: el cliente de BigQuery llega como parámetro.
"""
import re
import time
import unicodedata
from datetime import date

from google.cloud import bigquery

import dashboard_marcador as dm

PATRON_ANALITICA = re.compile(r"(^|[^A-Z0-9])(ANAL|ANA(?![A-Z0-9])|AN(?![A-Z0-9]))")
EQUIPO = ("Juliana.Tique", "Brayan.rodriguez")
# Del equipo pero no se evalúan: localización (también los IVR mudos de localización), JEFF y
# teléfonos nuevos (IVR mudo teléfonos nuevos). Sobre el nombre sin tildes, con _ y - como espacio.
# «LOCALIZADO» (p. ej. LICUADORA LOCALIZADO) sí se evalúa: son clientes ya localizados.
EXCLUIR = re.compile(r"LOCALIZACI|NO LOCALIZ|\bLOC\b|JEFF|TELEFONOS? NUEVOS|TEL NUEVOS|NUEVOS TEL")
# Campañas de localización (jtortiz 14/12/2026: «todo lo que sea localización no es de Analítica, es de
# Comercial»): LOCALIZACIÓN, NO LOCALIZADOS, ILOCALIZADOS, LOC, ILOC e IVR MUDO. «LOCALIZADO(S)» no: es
# contacto a clientes ya localizados.
LOCALIZACION = re.compile(r"LOCALIZACI|NO LOCALIZ|ILOCALIZ|\bLOC\b|\bILOC\b|\bMUDOS?\b")

# Etapa por el nombre (las campañas de los gerentes no tienen tarea del Ciclo). El orden importa:
# «SIN CONTACTO» antes que «CONTACT».
ETAPAS_NOMBRE = (
    ("Perdidos", r"PERDID|PERIDO|PERD\b|PERDI\b"),
    ("Localización", r"LOCALIZ|\bLOC\b|NO LOCALIZ"),
    ("Sin contacto", r"SIN CONT|\bSINC\b|NO CONT|NO CONAT|SIN_CONT"),
    ("Acuerdo caído", r"CAID|RECUPERA"),
    ("Positivos", r"POSITIV|\bPOS\b"),
    ("Contactados", r"CONTACT|\bCONT\b"),
)

GRUPOS = ("DIGITAL", "SATELITES", "MANTENIMIENTO", "RBK", "JURIDICO", "RECAUDO", "OTROS", "SIN DATOS")

_GRUPO_SQL = """
  CASE
    WHEN o IS NULL THEN 'SIN DATOS'
    WHEN o IN ('DIGITAL_2', 'DIGITAL_MONTOS_BAJOS', 'DIGITAL_1', 'DIGITAL_ESPECIAL') THEN 'DIGITAL'
    WHEN o IN ('QNT_RBK_2', 'QNT_RBK_1.2', 'QNT_RBK_1.1') THEN 'RBK'
    WHEN o IN ('QNT_JUD', 'QNT_PERSONA_JURIDICA') THEN 'JURIDICO'
    WHEN o = 'QNT_RECAUDO' THEN 'RECAUDO'
    WHEN UPPER(TRIM(o)) IN (""" + ", ".join(f"'{s}'" for s in dm.SATELITES_TABLERO) + """) THEN 'SATELITES'
    WHEN STRPOS(UPPER(o), 'MANT') > 0 THEN 'MANTENIMIENTO'
    ELSE 'OTROS'
  END"""

# Operación de cada campaña: la de la mayoría de sus clientes (Info1 = Contacto__c) en el periodo.
# El operador es el ACTUAL del cliente (foto del intradía), como el filtro de operación del Tablero.
SQL_OPERACIONES = f"""
WITH m AS (
  SELECT DISTINCT CodCampanna AS c, TRIM(Info1) AS cli FROM `{dm.TABLA_MARCADOR}`
  WHERE Fecha BETWEEN @desde AND @hasta AND IFNULL(TRIM(Info1), '') != '' AND IFNULL(Tipo, '') != 'Agente'),
i AS (SELECT Contacto__c, MAX(Operado_Por__c) AS o FROM `{dm.TABLA_INTRADIA}` WHERE Contacto__c IS NOT NULL GROUP BY 1),
x AS (SELECT m.c, {_GRUPO_SQL} AS g, COUNT(*) AS n FROM m LEFT JOIN i ON i.Contacto__c = m.cli GROUP BY 1, 2)
SELECT c AS campana_id, ARRAY_AGG(g ORDER BY n DESC LIMIT 1)[OFFSET(0)] AS operacion,
  MAX(n) AS de_la_operacion, SUM(n) AS clientes
FROM x GROUP BY 1"""

CACHE_HOY = 1800       # el periodo que incluye hoy: 30 min
CACHE_CERRADO = 6 * 3600
_cache = {}


def sin_tildes(texto) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(texto or "")) if unicodedata.category(c) != "Mn").upper()


def es_analitica(nombre) -> bool:
    return bool(PATRON_ANALITICA.search(sin_tildes(nombre)))


def es_localizacion(nombre) -> bool:
    return bool(LOCALIZACION.search(sin_tildes(nombre).replace("_", " ").replace("-", " ")))


def clasificar(nombre, creador, omnic: bool = False) -> str:
    """'analitica', 'excluida' (del equipo, pero localización / JEFF / teléfonos nuevos) o 'gerentes'.
    omnic: la base se cargó desde Omnic en este PC (ivr_cargues): la subió el equipo aunque EstaQ diga
    que la campaña la creó otra persona (14/12/2026: 49 cargas de noviembre en campañas creadas por Alison)."""
    equipo = {u.lower() for u in EQUIPO}
    if omnic:
        del_equipo = True
    elif creador:
        del_equipo = str(creador).strip().lower() in equipo
    else:
        del_equipo = es_analitica(nombre)
    if not del_equipo:
        return "gerentes"
    return "excluida" if EXCLUIR.search(sin_tildes(nombre).replace("_", " ").replace("-", " ")) else "analitica"


def creadores_campanas(desde: date, hasta: date) -> tuple:
    """({campaña: creador}, aviso). Completa la caché de la Bitácora con lo que falte (lee EstaQ, una
    sesión a la vez); si EstaQ falla, usa lo que ya está guardado."""
    import json
    import bitacora
    try:
        return bitacora.creadores(desde, hasta), ""
    except Exception as exc:
        try:
            d = json.loads(bitacora.ARCHIVO_CREADORES.read_text(encoding="utf-8"))
            return d.get("campanas") or {}, f"No se pudo leer EstaQ ({exc}); quién creó las campañas nuevas puede faltar."
        except (OSError, ValueError):
            return {}, f"No se pudo saber quién creó las campañas ({exc}): se clasifican por el nombre."


TIPO_DE_OMNIC = {"audio": "Audio", "doble_via": "ColaOpcion", "triple_via": "ColaOpcion", "predictivo": "Predictivo"}


def cargadas_omnic(filas) -> dict:
    """{campaña: {nombre, tipo}} de los cargues de Omnic (campana_id, campana_nombre, tipo_marcado).
    Sirve para clasificar y para las campañas que llegan a BigQuery sin nombre ni tipo (el 30/11/2026
    llegaron así 80 campañas: 89.805 marcados y $15,4 M de recaudo)."""
    salida = {}
    for cid, nombre, tipo in filas:
        if cid:
            salida[str(cid)] = {"nombre": nombre or "", "tipo": TIPO_DE_OMNIC.get((tipo or "").lower(), "")}
    return salida


def etapa_por_nombre(nombre) -> str:
    n = sin_tildes(nombre).replace("_", " ").replace("-", " ")
    for etapa, patron in ETAPAS_NOMBRE:
        if re.search(patron, n):
            return etapa
    return "Otra"


def operaciones_campanas(client, desde: date, hasta: date, hoy: date) -> dict:
    """{campana_id: {operacion, pct (parte de sus clientes que es de esa operación), clientes}}."""
    clave = (desde.isoformat(), hasta.isoformat())
    ttl = CACHE_HOY if hasta >= hoy else CACHE_CERRADO
    g = _cache.get(clave)
    if g and time.time() - g[0] < ttl:
        return g[1]
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter("desde", "DATE", desde),
                                                    bigquery.ScalarQueryParameter("hasta", "DATE", hasta)])
    salida = {}
    for f in client.query(SQL_OPERACIONES, job_config=cfg).result():
        total = f["clientes"] or 0
        salida[str(f["campana_id"])] = {"operacion": f["operacion"], "clientes": total,
                                        "pct": round(100.0 * (f["de_la_operacion"] or 0) / total, 1) if total else None}
    _cache[clave] = (time.time(), salida)
    return salida
