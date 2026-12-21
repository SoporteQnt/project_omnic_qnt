"""Informe de control del repositorio de terceros (fase 2, 09/12/2026).

Lee el dataset `Terceros` (solo lectura) y deja un Excel en Descargas con:
  Resumen       una fila por pedido: enviadas, recibidas, positivas, negativas, pendientes, repetidas.
  Repetidos     cédulas consultadas más de una vez para el mismo grupo de dato (con cada pedido).
  Cruces        cuántas cédulas comparten cada par de grupos de dato.
  Pendientes    cédulas enviadas que el proveedor aún no ha devuelto.
  Calidad       cédulas sin Contacto__c, folios PDF sin cédula o marcados «repetido».

Grupos de dato (para hablar de «repetido»): LABORAL; DEMOGRAFICO = DEMOGRAFICO + LOCALIZACION (los dos
traen EPS/ADRES y datos de contacto); INMUEBLES; FOLIOS.
También crea las vistas Terceros_V_Solicitudes (última versión de cada pedido) y Terceros_V_Cedulas
(una fila por cédula y grupo) para que Omnic las lea sin repetir la lógica.
"""

from datetime import datetime
from pathlib import Path

import pandas as pd
from google.cloud import bigquery

import terceros_bq as tb

GRUPO_SQL = """CASE tipo_dato WHEN 'LOCALIZACION' THEN 'DEMOGRAFICO' ELSE tipo_dato END"""


def _vistas(client):
    vistas = {
        "V_Solicitudes": f"""
            SELECT * FROM `{tb.tabla('Solicitudes')}`
            QUALIFY ROW_NUMBER() OVER (PARTITION BY solicitud_id ORDER BY cargado DESC) = 1""",
        "V_Cedulas": f"""
            SELECT cedula, ANY_VALUE(Contacto__c HAVING MAX cargado) AS Contacto__c,
                   {GRUPO_SQL} AS grupo,
                   COUNT(DISTINCT solicitud_id) AS pedidos,
                   COUNTIF(resultado != 'PENDIENTE') AS respuestas,
                   COUNTIF(resultado = 'POSITIVO') AS positivas,
                   MIN(fecha_dato) AS primera_respuesta, MAX(fecha_dato) AS ultima_respuesta,
                   STRING_AGG(DISTINCT solicitud_id ORDER BY solicitud_id) AS solicitudes
            FROM `{tb.tabla('Consultas')}`
            GROUP BY cedula, grupo""",
    }
    for nombre, sql in vistas.items():
        v = bigquery.Table(f"{tb.PROYECTO}.{tb.DATASET}.Terceros_{nombre}{tb._sufijo()}")
        v.view_query = sql
        v.description = "Vista del repositorio de terceros (terceros_informe.py)."
        actual = client.create_table(v, exists_ok=True)
        if actual.view_query.strip() != sql.strip():
            actual.view_query = sql
            client.update_table(actual, ["view_query"])


def _q(client, sql) -> pd.DataFrame:
    return client.query(sql).to_dataframe()


def generar(client, destino: Path | None = None) -> str:
    _vistas(client)
    C, S, A = tb.tabla("Consultas"), tb.tabla("Solicitudes"), tb.tabla("Archivos")
    V = f"{tb.PROYECTO}.{tb.DATASET}.Terceros_V_Cedulas{tb._sufijo()}"
    resumen = _q(client, f"""
        WITH s AS (SELECT * FROM `{S}` QUALIFY ROW_NUMBER() OVER (PARTITION BY solicitud_id ORDER BY cargado DESC) = 1),
        c AS (SELECT *, {GRUPO_SQL} grupo FROM `{C}`),
        otras AS (SELECT cedula, grupo, COUNT(DISTINCT solicitud_id) n FROM c WHERE resultado != 'PENDIENTE'
                  GROUP BY 1, 2)
        SELECT s.solicitud_id AS Pedido, s.proveedor AS Proveedor, s.tipo_dato AS Tipo,
               s.solicitado_por AS `Pedido por`, s.fecha_solicitud AS `Fecha pedido`, s.fecha_entrega AS `Última entrega`,
               s.cedulas_enviadas AS Enviadas,
               COUNT(DISTINCT IF(c.resultado != 'PENDIENTE', c.cedula, NULL)) AS Recibidas,
               COUNT(DISTINCT IF(c.resultado = 'POSITIVO', c.cedula, NULL)) AS Positivas,
               COUNT(DISTINCT IF(c.resultado = 'NEGATIVO', c.cedula, NULL)) AS Negativas,
               COUNT(DISTINCT IF(c.resultado = 'PENDIENTE', c.cedula, NULL)) AS Pendientes,
               COUNTIF(c.resultado != 'PENDIENTE') - COUNT(DISTINCT IF(c.resultado != 'PENDIENTE', c.cedula, NULL))
                 AS `Repetidas dentro del pedido`,
               COUNT(DISTINCT IF(o.n > 1 AND c.resultado != 'PENDIENTE', c.cedula, NULL)) AS `Ya consultadas en otro pedido`,
               COUNT(DISTINCT IF(c.Contacto__c IS NULL, c.cedula, NULL)) AS `Sin Contacto__c`,
               s.estado AS Estado, s.observacion AS `Observación`
        FROM s LEFT JOIN c USING (solicitud_id)
        LEFT JOIN otras o ON o.cedula = c.cedula AND o.grupo = c.grupo
        GROUP BY Pedido, Proveedor, Tipo, `Pedido por`, `Fecha pedido`, `Última entrega`, Enviadas, Estado, `Observación`
        ORDER BY `Fecha pedido`, Pedido""")
    repetidos = _q(client, f"""
        SELECT v.grupo AS Grupo, v.cedula AS `Cédula`, v.Contacto__c, v.pedidos AS Pedidos, v.positivas AS
               `Veces positiva`, v.primera_respuesta AS Primera, v.ultima_respuesta AS `Última`, v.solicitudes AS
               `En los pedidos`
        FROM `{V}` v WHERE v.respuestas > 1
        ORDER BY Grupo, Pedidos DESC, `Cédula`""")
    cruces = _q(client, f"""
        WITH g AS (SELECT DISTINCT cedula, grupo FROM `{V}` WHERE respuestas > 0)
        SELECT a.grupo AS Grupo, b.grupo AS `Con grupo`, COUNT(*) AS `Cédulas en ambos`
        FROM g a JOIN g b USING (cedula) GROUP BY 1, 2 ORDER BY 1, 2""")
    cruces = cruces.pivot(index="Grupo", columns="Con grupo", values="Cédulas en ambos").fillna(0).astype(int)
    pendientes = _q(client, f"""
        SELECT solicitud_id AS Pedido, cedula AS `Cédula`, Contacto__c, nombre AS Nombre
        FROM `{C}` WHERE resultado = 'PENDIENTE' ORDER BY Pedido, `Cédula`""")
    calidad = _q(client, f"""
        SELECT 'Folios PDF sin cédula en el nombre' AS `Revisión`, COUNT(*) AS Cantidad FROM `{A}` WHERE tipo = 'PDF' AND cedula IS NULL
        UNION ALL SELECT 'Folios PDF marcados «repetido_» por el proveedor', COUNT(*) FROM `{A}` WHERE STARTS_WITH(nombre, 'repetido_')
        UNION ALL SELECT 'Folios PDF con la misma cédula y matrícula en dos archivos', COUNT(*) FROM (
            SELECT cedula, REGEXP_EXTRACT(matricula, r'(\\d+)$') m FROM `{A}` WHERE tipo = 'PDF' AND cedula IS NOT NULL
            AND matricula IS NOT NULL GROUP BY 1, 2 HAVING COUNT(DISTINCT archivo_id) > 1)
        UNION ALL SELECT 'Cédulas sin Contacto__c en Salesforce', COUNT(DISTINCT cedula) FROM `{C}` WHERE Contacto__c IS NULL
        UNION ALL SELECT 'Cédulas distintas en el repositorio', COUNT(DISTINCT cedula) FROM `{C}`""")
    destino = destino or Path.home() / "Downloads" / f"Control_terceros_{datetime.now():%Y-%m-%d_%H%M}.xlsx"
    with pd.ExcelWriter(destino, engine="openpyxl") as xw:
        for nombre, df, idx in (("Resumen", resumen, False), ("Repetidos", repetidos, False), ("Cruces", cruces, True),
                                ("Pendientes", pendientes, False), ("Calidad", calidad, False)):
            df.to_excel(xw, sheet_name=nombre, index=idx)
            hoja = xw.sheets[nombre]
            hoja.freeze_panes = "B2"
            for col in hoja.columns:
                ancho = max(len(str(c.value or "")) for c in col[:200])
                hoja.column_dimensions[col[0].column_letter].width = min(max(10, ancho + 2), 60)
    return str(destino)
