"""
Filtro de cartera: clientes que Omnic quita SIEMPRE de toda base antes de cargarla o enviarle
algo (Marcador/EstaQ, Robot/Wolkvox, SMS y Email; consulta, Excel y programaciones), bcrodriguez
30/11/2026, reglas pasadas por jcdelgadillo:

0. Toda operación: fuera los clientes fallecidos (Temporal.Omnic_Clientes_Fallecidos, cargada con fallecidos.py
   desde el Excel del área «Fallecidos sin marcar en BPM», bcrodriguez 04/12/2026). Es el primer motivo: gana.
1. Mantenimiento y Jurídico (la operación del cliente por su Operado_Por__c del intradía, con la
   regla de informe_marcador.operacion): fuera los de etapa judicial ETAPAS_FUERA o subetapa
   SUBETAPAS_FUERA. Sin etapa (vacía o NULL) el cliente se queda: con el SQL tal como se pasó
   (`AND NOT Etapa_Judicial__c IN (...)`) un NULL también se iría, y en Mantenimiento son 8.089
   de 9.032 clientes (medido 30/11/2026), así que se compara con IFNULL.
2. Mantenimiento: fuera los que tienen asesor de confirmación (AsesorConfirmacion de
   QNT_Comercial.Intradia_Mantenimiento) y los de Altura_mora = -99, como la base de Mantenimiento
   de jcdelgadillo.
3. Toda operación: fuera los que tienen recaudo en el mes actual (hora Colombia): un pago del mes
   en SalesForce.Registro_Pago__c (última versión de cada pago, no ANULADO, no borrado, valor > 0;
   las mismas reglas de terminator y ciclo) o Recaudo_Mes_Actual > 0 en el intradía.

Se cruza por Contacto__c: una base sin esa columna no se puede filtrar y lo dice (aplicado=False).
Si la lectura falla, la carga se cancela (ErrorFiltroCartera), como con la lista de tutelas.
Una lectura (~0,17 GB, casi todo Registro_Pago__c) sirve 10 minutos a todas las cargas.

Sin Flask ni base de datos: el cliente de BigQuery llega como parámetro (se prueba con objetos falsos).
"""

import threading
import time
from datetime import date, datetime

from wolkvox_filtros import ErrorTutelas

P ="capable-arbor-209819"
TABLA_INTRADIA = f"{P}.Campanas.Campanas_intradia"
TABLA_MANTENIMIENTO = f"{P}.QNT_Comercial.Intradia_Mantenimiento"
TABLA_PAGOS = f"{P}.SalesForce.Registro_Pago__c"
TABLA_FALLECIDOS = f"{P}.Temporal.Omnic_Clientes_Fallecidos"

OPERACIONES_ETAPA = ("MANTENIMIENTO", "JURIDICO")
ETAPAS_FUERA = ("CONCURSAL", "DEMANDA RECHAZADA", "INEFICAZ", "LIQUIDACION PATRIMONIAL", "TERMINADA",
                "VENTA A TERCERO CESION", "VENTA A TERCEROS CESION", "VENTA DEUDU", "TERMINADO")
SUBETAPAS_FUERA = ("CONCURSAL", "DESISTIMIENTO TACITO", "GARANTIA", "FRACASO", "DESISTIMIENTO", "PAGO TOTAL")
MORA_FUERA = -99

# Motivo → texto para pantallas y logs, en el orden en que se revisan (el primero que aplica gana).
MOTIVOS = {
    "fallecido": "fallecidos",
    "etapa_judicial": "etapa judicial cerrada (Mantenimiento/Jurídico)",
    "asesor_confirmacion": "con asesor de confirmación (Mantenimiento)",
    "mora_99": "Altura_mora -99 (Mantenimiento)",
    "recaudo_mes": "con recaudo este mes",
}

COLUMNAS_CONTACTO = ("contacto__c", "contaco__c")
GUARDADO_SEGUNDOS = 600

_guardado = {"clave": None, "hora": 0.0, "excluidos": None}
_candado = threading.Lock()


class ErrorFiltroCartera(ErrorTutelas):
    """No se pudo leer el filtro de cartera: la carga debe cancelarse. Hereda de ErrorTutelas para que
    todo camino que ya cancela la carga cuando no hay lista de tutelas la cancele igual con esto."""


def _texto(valor) -> str:
    return "" if valor is None else str(valor).strip().upper()


def motivo(fila, operacion_de) -> str | None:
    """
    Por qué se quita un cliente (clave de MOTIVOS) o None si se queda.
    fila: dict con operador, etapa, subetapa, mora, asesor (bool), recaudo_mes (bool), fallecido (bool).
    operacion_de: Operado_Por__c → operación (informe_marcador.operacion).
    """
    if fila.get("fallecido"):
        return "fallecido"
    operacion = operacion_de(_texto(fila.get("operador")))
    if operacion in OPERACIONES_ETAPA and (_texto(fila.get("etapa")) in ETAPAS_FUERA
                                           or _texto(fila.get("subetapa")) in SUBETAPAS_FUERA):
        return "etapa_judicial"
    if operacion == "MANTENIMIENTO":
        if fila.get("asesor"):
            return "asesor_confirmacion"
        mora = fila.get("mora")
        try:
            if mora is not None and int(float(mora)) == MORA_FUERA:
                return "mora_99"
        except (TypeError, ValueError):
            pass
    if fila.get("recaudo_mes"):
        return "recaudo_mes"
    return None


def inicio_mes(hoy: date) -> date:
    return hoy.replace(day=1)


# Candidatos: solo los que pueden caer en alguna regla (unos miles); la decisión final es motivo().
SQL_CANDIDATOS = f"""
WITH i AS (
  SELECT TRIM(Contacto__c) AS cli, UPPER(TRIM(IFNULL(Operado_Por__c, ''))) AS operador,
         UPPER(TRIM(IFNULL(Etapa_Judicial__c, ''))) AS etapa,
         UPPER(TRIM(IFNULL(SubEtapa_Judicial__c, ''))) AS subetapa,
         Altura_mora AS mora, IFNULL(Recaudo_Mes_Actual, 0) > 0 AS recaudo_intradia
  FROM `{TABLA_INTRADIA}`
  WHERE IFNULL(TRIM(Contacto__c), '') != ''
  QUALIFY ROW_NUMBER() OVER (PARTITION BY TRIM(Contacto__c) ORDER BY Contacto__c) = 1
),
asesor AS (
  SELECT DISTINCT TRIM(Contacto__c) AS cli FROM `{TABLA_MANTENIMIENTO}`
  WHERE AsesorConfirmacion IS NOT NULL AND IFNULL(TRIM(Contacto__c), '') != ''
),
pagos AS (
  SELECT DISTINCT TRIM(Contacto__c) AS cli FROM (
    SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted FROM `{TABLA_PAGOS}`
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND Valor_Pago__c > 0
    AND SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) >= @ini
    AND IFNULL(TRIM(Contacto__c), '') != ''
),
fallecidos AS (
  SELECT DISTINCT TRIM(Contacto__c) AS cli FROM `{TABLA_FALLECIDOS}` WHERE IFNULL(TRIM(Contacto__c), '') != ''
)
SELECT COALESCE(i.cli, p.cli, f.cli) AS cli, i.operador, i.etapa, i.subetapa, i.mora,
       a.cli IS NOT NULL AS asesor,
       (IFNULL(i.recaudo_intradia, FALSE) OR p.cli IS NOT NULL) AS recaudo_mes,
       f.cli IS NOT NULL AS fallecido
FROM i
LEFT JOIN asesor a ON a.cli = i.cli
FULL OUTER JOIN pagos p ON p.cli = i.cli
FULL OUTER JOIN fallecidos f ON f.cli = COALESCE(i.cli, p.cli)
WHERE p.cli IS NOT NULL OR f.cli IS NOT NULL OR i.recaudo_intradia OR a.cli IS NOT NULL OR i.mora = {MORA_FUERA}
   OR i.etapa IN UNNEST(@etapas) OR i.subetapa IN UNNEST(@subetapas)
"""


def sql_no_fallecido(col: str) -> str:
    """Condición SQL «el cliente de col no es fallecido», para las consultas que arman bases (bases.py, terminator,
    ciclo). Si la tabla no se puede leer la consulta falla: mejor sin base que con fallecidos."""
    return (f"IFNULL(TRIM({col}), '') NOT IN (SELECT TRIM(Contacto__c) FROM `{TABLA_FALLECIDOS}` "
            f"WHERE Contacto__c IS NOT NULL)")


def leer_excluidos(client, hoy: date, operacion_de) -> dict:
    """{Contacto__c: motivo} leído de BigQuery ahora (sin guardado). Lanza ErrorFiltroCartera."""
    from google.cloud import bigquery
    config = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("ini", "DATE", inicio_mes(hoy)),
        bigquery.ArrayQueryParameter("etapas", "STRING", list(ETAPAS_FUERA)),
        bigquery.ArrayQueryParameter("subetapas", "STRING", list(SUBETAPAS_FUERA)),
    ])
    try:
        filas = [dict(f) for f in client.query(SQL_CANDIDATOS, job_config=config).result()]
    except Exception as exc:   # sin el HTML que a veces trae el error de Google
        detalle = " ".join(str(exc).split("<!DOCTYPE")[0].split())[:300]
        raise ErrorFiltroCartera(f"No se pudo leer el filtro de cartera (fallecidos, etapas judiciales y recaudo del mes): {detalle}")
    excluidos = {}
    for fila in filas:
        m = motivo(fila, operacion_de)
        if m and fila.get("cli"):
            excluidos[str(fila["cli"]).strip()] = m
    return excluidos


def cargar_excluidos(client, hoy: date = None, operacion_de=None, ahora: float = None) -> dict:
    """
    {Contacto__c: motivo}, guardado GUARDADO_SEGUNDOS por día (cargas seguidas leen una vez; si
    dos piden a la vez, la segunda espera la lectura de la primera). Lanza ErrorFiltroCartera.
    """
    if operacion_de is None:
        from informe_marcador import operacion as operacion_de
    if hoy is None:
        import pytz
        hoy = datetime.now(pytz.timezone("America/Bogota")).date()
    ahora = time.time() if ahora is None else ahora
    with _candado:
        if (_guardado["clave"] == hoy and _guardado["excluidos"] is not None
                and ahora - _guardado["hora"] < GUARDADO_SEGUNDOS):
            return _guardado["excluidos"]
        excluidos = leer_excluidos(client, hoy, operacion_de)
        _guardado.update(clave=hoy, hora=ahora, excluidos=excluidos)
        return excluidos


def olvidar_guardado() -> None:
    _guardado.update(clave=None, hora=0.0, excluidos=None)


# ─── Opcional: «Excluir con acuerdo este mes» (jtortiz 07/12/2026) ────────────────────────────
# No es parte del filtro de cartera de siempre: solo cuando quien carga prende el interruptor en
# Marcador › Enviar o en la programación. Misma regla que sus consultas:
# `Fecha_Acuerdo_de_Pago__c_1 < "<1.º del mes>" OR IS NULL` se queda; desde el 1.º del mes, fuera.
# Fecha_Acuerdo_de_Pago__c_1 es texto AAAA-MM-DD (todo el intradía, revisado 04/12/2026).
SQL_ACUERDOS_MES = f"""
SELECT DISTINCT TRIM(Contacto__c) AS cli
FROM `{TABLA_INTRADIA}`
WHERE TRIM(Contacto__c) IN UNNEST(@clientes)
  AND SUBSTR(IFNULL(Fecha_Acuerdo_de_Pago__c_1, ''), 1, 10) >= @ini
"""


def acuerdos_mes(client, clientes, hoy: date = None) -> set:
    """
    Contacto__c de `clientes` cuyo último acuerdo del intradía (Fecha_Acuerdo_de_Pago__c_1) es de
    este mes (hora Colombia). Sin clientes no lee BigQuery. Lanza ErrorFiltroCartera si falla:
    con el interruptor prendido no se carga sin poder revisarlo.
    """
    from google.cloud import bigquery
    clientes = sorted({str(c).strip() for c in clientes or [] if str(c or "").strip()})
    if not clientes:
        return set()
    if hoy is None:
        import pytz
        hoy = datetime.now(pytz.timezone("America/Bogota")).date()
    config = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ArrayQueryParameter("clientes", "STRING", clientes),
        bigquery.ScalarQueryParameter("ini", "STRING", inicio_mes(hoy).isoformat()),
    ])
    try:
        return {str(f["cli"]).strip() for f in client.query(SQL_ACUERDOS_MES, job_config=config).result() if f["cli"]}
    except Exception as exc:
        detalle = " ".join(str(exc).split("<!DOCTYPE")[0].split())[:300]
        raise ErrorFiltroCartera(f"No se pudo revisar quién tiene acuerdo este mes: {detalle}")


def columna_contacto(columnas):
    """La columna Contacto__c de la base, sin importar mayúsculas; None si no viene."""
    por_nombre = {str(c).strip().lower(): c for c in columnas}
    return next((por_nombre[n] for n in COLUMNAS_CONTACTO if n in por_nombre), None)


def aplicar(filas, excluidos: dict) -> dict:
    """
    Quita de filas (dicts) los clientes de excluidos. Devuelve
    {"filas": las que quedan, "quitados": n, "por_motivo": {motivo: n}, "aplicado": bool}.
    aplicado=False: la base no trae Contacto__c y no se pudo filtrar (las filas quedan igual).
    """
    filas = list(filas or [])
    vacio = {"filas": filas, "quitados": 0, "por_motivo": {}, "aplicado": True}
    if not filas:
        return vacio
    col = columna_contacto(filas[0].keys())
    if not col:
        return dict(vacio, aplicado=False)
    quedan, por_motivo = [], {}
    for fila in filas:
        m = excluidos.get(str(fila.get(col) or "").strip())
        if m:
            por_motivo[m] = por_motivo.get(m, 0) + 1
        else:
            quedan.append(fila)
    return {"filas": quedan, "quitados": len(filas) - len(quedan), "por_motivo": por_motivo, "aplicado": True}


def filtrar(client, filas, hoy: date = None, operacion_de=None) -> dict:
    """
    cargar_excluidos + aplicar. Una base vacía o sin Contacto__c no lee BigQuery.
    Lanza ErrorFiltroCartera si no se pudo leer (la carga se cancela).
    """
    filas = list(filas or [])
    if not filas or not columna_contacto(filas[0].keys()):
        return aplicar(filas, {})
    return aplicar(filas, cargar_excluidos(client, hoy, operacion_de))


def texto(resultado: dict) -> str:
    """'12 clientes (8 con recaudo este mes, 4 etapa judicial cerrada…)' para pantallas y logs."""
    if not resultado.get("aplicado", True):
        return "no se aplicó: la base no trae Contacto__c"
    n = resultado.get("quitados", 0)
    if not n:
        return "0 clientes"
    partes = [f"{resultado['por_motivo'][m]} {MOTIVOS[m]}" for m in MOTIVOS if resultado["por_motivo"].get(m)]
    return f"{n} cliente{'s' if n != 1 else ''} ({', '.join(partes)})"
