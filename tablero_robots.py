"""
tablero_robots.py — Datos de la pestaña "Tablero robots".

Lee Operacion_Analitica.Robot_Saludo_Dia (resumen por día, hora, servidor,
saludo y grupo operador que regenera bigquery_processor.py en cada corrida;
fuente: sql_tablero/robot_saludo_dia.sql) y devuelve lo que pinta la página:

  - dia, saludo, grupo, hora: desde julio 2026 y solo operacion-interna y
    qnt_digital, que son los servidores con costo de Wolkvox.
  - mes: todos los servidores desde abril 2026 (página "Mes a mes").

Cada fila trae los mismos campos cortos: ll llamadas, cr contactos robot,
ch contactos titular, gh gestiones, v ventas, a acuerdos, va valor acuerdos,
re valor recaudado, cre recaudos (clientes que pagaron), mi minutos,
ci/ct/ca/co costo IVR/TTS/ASR/total.

Sin Flask: el cliente de BigQuery llega como parámetro.
"""

from datetime import datetime

TABLA = "`capable-arbor-209819.Operacion_Analitica.Robot_Saludo_Dia`"
SERVIDORES_CON_COSTO = ("operacion-interna", "qnt_digital")
DESDE_COSTO = "2026-07-01"
DESDE_MES = "2026-04-01"

_METRICAS = """SUM(Llamadas) ll, SUM(Contactos_Robot) cr, SUM(Contactos_Humano) ch, SUM(Gestiones_Humano) gh,
       SUM(Ventas) v, SUM(Acuerdos) a, ROUND(SUM(Valor_Acuerdos)) va, ROUND(SUM(Recaudo_Mes_Venta)) re,
       SUM(Clientes_Con_Recaudo) cre, ROUND(SUM(Minutos)) mi,
       ROUND(SUM(Costo_IVR)) ci, ROUND(SUM(Costo_TTS)) ct, ROUND(SUM(Costo_ASR)) ca, ROUND(SUM(Costo_Robot)) co"""


def consultas() -> dict:
    servidores = ", ".join(f"'{s}'" for s in SERVIDORES_CON_COSTO)
    w = f"WHERE Fecha >= '{DESDE_COSTO}' AND Servidor IN ({servidores})"
    return {
        "dia": f"SELECT CAST(Fecha AS STRING) f, Servidor s, {_METRICAS} FROM {TABLA} {w} GROUP BY 1, 2 ORDER BY 1",
        "saludo": f"SELECT CAST(Fecha AS STRING) f, Servidor s, Saludo n, {_METRICAS} FROM {TABLA} {w} GROUP BY 1, 2, 3",
        "grupo": f"SELECT CAST(Fecha AS STRING) f, Servidor s, Grupo_Operador g, {_METRICAS} FROM {TABLA} {w} GROUP BY 1, 2, 3",
        "hora": (f"SELECT CAST(Fecha AS STRING) f, Servidor s, EXTRACT(DAYOFWEEK FROM Fecha) d, Hora h, {_METRICAS} "
                 f"FROM {TABLA} {w} GROUP BY 1, 2, 3, 4"),
        "mes": (f"SELECT FORMAT_DATE('%Y-%m', Fecha) m, Servidor s, COUNT(DISTINCT IF(Llamadas > 0, Fecha, NULL)) dias, "
                f"{_METRICAS}, SUM(Llamadas_Con_Costo) llc FROM {TABLA} WHERE Fecha >= '{DESDE_MES}' GROUP BY 1, 2"),
    }


def _filas(client, sql: str) -> list:
    """Filas como dicts con números de Python (sin Decimal ni NaN)."""
    salida = []
    for fila in client.query(sql).result():
        d = {}
        for k, v in fila.items():
            if v is None or isinstance(v, (str, int)):
                d[k] = v
            else:
                d[k] = float(v)
        salida.append(d)
    return salida


def datos_tablero(client, ahora: datetime) -> dict:
    datos = {nombre: _filas(client, sql) for nombre, sql in consultas().items()}
    datos["actualizado"] = ahora.strftime("%d/%m/%Y %H:%M")
    return datos


def ultima_modificacion(client):
    """Momento en que se regeneró Robot_Saludo_Dia por última vez (metadatos, sin consulta)."""
    return client.get_table(TABLA.strip("`")).modified
