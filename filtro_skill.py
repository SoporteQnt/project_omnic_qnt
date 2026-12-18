"""
Filtro por skill del marcador (jtortiz 01/12/2026): algunas skills de EstaQ solo atienden a ciertos
operadores. Al cargar a una de ellas (ColaDestino del Predictivo, o la cola de doble/triple vía) se
quitan de la base los clientes de cualquier otro operador.

Caso que lo originó: la campaña #180590 «CONTACTO RECIENTE - 01 DIC» (skill 9028, Mantenimiento) se
armó cruzando QNT_Comercial.Intradia_Mantenimiento, que trae TODOS los operadores de mantenimiento:
de 1.024 clientes, 44 eran MANTENIMIENTO_DIGITAL y 29 MANTENIMIENTO-QNT. La 9028 es solo para el
mantenimiento de siempre (MANTENIMIENTO-ESP-QNT y MANTENIMIENTO-QNT-MORAS-ALTAS).

El operador de cada cliente es el Operado_Por__c de HOY (Campanas.Campanas_intradia), no el que
traiga la consulta (puede venir de una tabla mensual vieja). Un cliente que no está en el intradía
usa el Operado_Por__c de la base si lo trae; si no, queda «SIN OPERADOR» y se quita.
Una base sin Contacto__c ni Operado_Por__c no se puede revisar: la carga se cancela (ErrorFiltroSkill).

Sin Flask ni base de datos: el cliente de BigQuery llega como parámetro (se prueba con objetos falsos).
"""

from filtro_cartera import TABLA_INTRADIA, columna_contacto

# skill (valor de ColaDestino en EstaQ) → operadores que puede recibir.
# Apagado por ahora (jtortiz 18/12/2026: «quita ese filtro por el momento»; la 9028 quitaba 750 de QNT_RBK_2 de
# una base de Mantenimiento del Ciclo). Para volver a prenderlo:
#     "9028": ("MANTENIMIENTO-ESP-QNT", "MANTENIMIENTO-QNT-MORAS-ALTAS"),
OPERADORES_POR_SKILL = {}

SIN_OPERADOR = "SIN OPERADOR"
COLUMNA_OPERADOR = "operado_por__c"

SQL_OPERADORES = f"""
SELECT TRIM(Contacto__c) AS cli, UPPER(TRIM(IFNULL(Operado_Por__c, ''))) AS operador
FROM `{TABLA_INTRADIA}`
WHERE TRIM(Contacto__c) IN UNNEST(@clientes)
QUALIFY ROW_NUMBER() OVER (PARTITION BY TRIM(Contacto__c) ORDER BY Contacto__c) = 1
"""


class ErrorFiltroSkill(ValueError):
    """La base no se puede revisar contra los operadores de la skill: la carga se cancela."""


def _texto(valor) -> str:
    return "" if valor is None else str(valor).strip().upper()


def operadores_permitidos(skill):
    """Operadores que acepta la skill, o None si la skill no tiene regla (no se filtra)."""
    return OPERADORES_POR_SKILL.get(str(skill or "").strip())


def _columna_operador(columnas):
    return next((c for c in columnas if str(c).strip().lower() == COLUMNA_OPERADOR), None)


def leer_operadores(client, clientes) -> dict:
    """{Contacto__c: Operado_Por__c de hoy} de los clientes dados. Lanza ErrorFiltroSkill si falla."""
    from google.cloud import bigquery
    clientes = sorted({str(c).strip() for c in clientes if str(c or "").strip()})
    if not clientes:
        return {}
    config = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ArrayQueryParameter("clientes", "STRING", clientes)])
    try:
        filas = client.query(SQL_OPERADORES, job_config=config).result()
    except Exception as exc:
        detalle = " ".join(str(exc).split("<!DOCTYPE")[0].split())[:300]
        raise ErrorFiltroSkill(f"No se pudo leer el operador de los clientes para revisar la skill: {detalle}")
    return {str(f["cli"]).strip(): _texto(f["operador"]) for f in filas if f["cli"]}


def aplicar(filas, skill, operador_de: dict) -> dict:
    """
    Deja solo los clientes cuyo operador acepta la skill.
    operador_de: {Contacto__c: operador} (leer_operadores).
    Devuelve {"filas", "quitados", "por_operador": {operador: n}, "aplica": bool, "permitidos": tuple}.
    aplica=False: la skill no tiene regla y las filas quedan igual.
    Lanza ErrorFiltroSkill si la base no trae Contacto__c ni Operado_Por__c.
    """
    filas = list(filas or [])
    permitidos = operadores_permitidos(skill)
    if not permitidos:
        return {"filas": filas, "quitados": 0, "por_operador": {}, "aplica": False, "permitidos": ()}
    if not filas:
        return {"filas": [], "quitados": 0, "por_operador": {}, "aplica": True, "permitidos": permitidos}
    col_cli = columna_contacto(filas[0].keys())
    col_op = _columna_operador(filas[0].keys())
    if not col_cli and not col_op:
        raise ErrorFiltroSkill(
            f"La skill {skill} solo recibe {' y '.join(permitidos)}: la base debe traer Contacto__c "
            f"(u Operado_Por__c) para revisar el operador de cada cliente.")
    quedan, por_operador = [], {}
    for fila in filas:
        cli = str(fila.get(col_cli) or "").strip() if col_cli else ""
        operador = operador_de.get(cli) if cli else None
        if not operador and col_op:
            operador = _texto(fila.get(col_op))
        operador = operador or SIN_OPERADOR
        if operador in permitidos:
            quedan.append(fila)
        else:
            por_operador[operador] = por_operador.get(operador, 0) + 1
    return {"filas": quedan, "quitados": len(filas) - len(quedan), "por_operador": por_operador,
            "aplica": True, "permitidos": permitidos}


def filtrar(client, filas, skill) -> dict:
    """aplicar() leyendo de BigQuery el operador de hoy de los clientes de la base (solo si la skill tiene regla)."""
    filas = list(filas or [])
    if not operadores_permitidos(skill) or not filas:
        return aplicar(filas, skill, {})
    col_cli = columna_contacto(filas[0].keys())
    operador_de = leer_operadores(client, (f.get(col_cli) for f in filas)) if col_cli else {}
    return aplicar(filas, skill, operador_de)


def texto(resultado: dict, skill=None) -> str:
    """'73 de otros operadores (MANTENIMIENTO_DIGITAL 44, MANTENIMIENTO-QNT 29)' para pantallas y logs."""
    if not resultado or not resultado.get("aplica"):
        return ""
    def num(v):
        return f"{v:,}".replace(",", ".")
    n = resultado.get("quitados", 0)
    cabeza = f"skill {skill}: " if skill else ""
    solo = " y ".join(resultado.get("permitidos") or ())
    if not n:
        return f"{cabeza}todos son {solo}"
    detalle = ", ".join(f"{op} {num(c)}" for op, c in
                        sorted(resultado["por_operador"].items(), key=lambda x: -x[1]))
    return f"{cabeza}{num(n)} quitados por no ser {solo} ({detalle})"
