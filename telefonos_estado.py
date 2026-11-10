"""
telefonos_estado.py — estado de cada teléfono de cada cliente (jcdelgadillo 28/10/2026).

Una fila por cliente × teléfono de la familia de teléfonos (Motor_Localizacion.Telefonos_Familia_2,
se actualiza cada madrugada; hasta 103 teléfonos por cliente), más los números que se marcaron o
gestionaron y no están en ella (en_familia = FALSE), con lo que pasó cada vez que se marcó, para no gastar marcación en números que no sirven y saber cuál contesta:

  Temporal.Omnic_Telefonos_Estado   (CREATE OR REPLACE cada día; _Prueba en la copia de prueba)
  Temporal.Omnic_Telefonos_Cliente  (una fila por cliente con lo que el Ciclo saca de la anterior:
                                     los 3 mejores, los que no se marcan, el siguiente del barrido y
                                     el que contestó; se rehace justo después, ver sql_por_cliente)

Fuentes (solo lectura):
  - Gestiones de los asesores (MySql.qnt_GestionOportunidad, 24 meses): el teléfono es
    ges_ubicacionContactoName (99 % la trae). CLIENTE CONTACTADO (sin web) = contacto con el
    titular; EQUIVOCADO, NO PERTENECE o TERCERO NO RELACIONADO = equivocado; CONTACTO CON TERCERO
    = tercero relacionado; SERVICIO SUSPENDIDO / DAÑADO / BLOQUEADO = desconectado; BUZON DE VOZ /
    TELÉFONO APAGADO = buzón; NO CONTESTA / NO CONTACTO = no contesta.
  - Marcador (SalesForce.Campanas_Marcador, desde 12/2024), SOLO registros de un teléfono: con dos
    teléfonos en el registro el resultado no dice cuál contestó (validado 28/10/2026: 41.296 audios
    contestados de octubre en registros con dos teléfonos). La tabla repite cada registro todos los
    días que vive la campaña con el resultado acumulado (MAQUINA LOCALIZADORA DIGITAL 3 sale 11
    días), así que cada registro cuenta UNA vez, con su última foto: resultado final y
    conteo_llamadas. Contestó = Efectiva Audio 1, Contestada sin Procesar (aparte, puede ser
    máquina), Predictivo - Contesto Agente, Cola Opcion (Marco 1), Ingreso Cola, Envia WhatsApp;
    Maquina Contestadora = buzón; Marcado no contestado / Ocupado = no contesta; Desconectado.
  - La familia trae la lista negra (FECHA_LISTANEGRA; casi toda "MULTIPLES REPETICIONES EN
    CLIENTES") y su prioridad. Su columna NUMERO_EQUIVOCADOS viene vacía: el equivocado sale de
    las gestiones.

Estado (orden = cuál marcar primero; 7–11 no se marcan):
  1 contacto      tuvo contacto con el titular
  2 tercero       contestó un tercero relacionado
  3 contesta      contestó una persona (IVR o predictivo) y no hay gestión de contacto
  4 buzon         cae a buzón (la línea existe)
  5 sin_probar    nunca se marcó con un solo teléfono en el registro ni lo gestionó un asesor
  5 por_confirmar desconectado 1 o 2 veces seguidas, o un desconectado ya vencido
  6 no_contesta   timbra y nadie contesta (vale más un número nuevo)
  7 desconectado  sus últimos DESCONECTADO_SEGUIDOS (3) resultados fueron desconectado y el último
                  hace menos de VENCE_DESCONECTADO_MESES (6) meses (los números se reasignan)
  8 equivocado    equivocado / no pertenece / tercero no relacionado, sin contacto con el titular después
  9 lista_negra   en la lista negra de la familia
 10 ajeno         es de OTRO cliente (jcdelgadillo 09/11/2026: el 3053842344 de CARLOS, a paz y salvo, salía
                  como teléfono de ARTURO): este cliente nunca tuvo contacto como titular en él y, o no
                  está en su familia y sí en la de otro, o otro cliente sí tuvo contacto como titular en
                  él. Tampoco entran los
                  «clientes» cuyo Contacto__c no es un id de Salesforce (registros del marcador con un
                  teléfono en Info1).
 11 fuera_familia no está en la familia del cliente y nunca tuvo contacto con el titular (jcdelgadillo
                  10/11/2026: «no podemos llamar a teléfonos fuera de la familia»; de nada sirve que
                  contestara si era equivocado). El «Efectiva Audio 1» de un registro de un teléfono no
                  basta: varias campañas (p. ej. 174381 y 174283 de octubre) cargaron al cliente A números
                  de la familia del cliente B. Fuera de la familia solo vale el número donde un asesor
                  registró CLIENTE CONTACTADO (contacto > 0).

Sin Flask: el cliente de BigQuery llega como parámetro. CLI:
  python telefonos_estado.py [--actualizar] [--resumen]
"""

import sys
import time

from google.cloud import bigquery

P = "capable-arbor-209819"
TABLA_FAMILIA = f"{P}.Motor_Localizacion.Telefonos_Familia_2"
TABLA_GESTIONES = f"{P}.MySql.qnt_GestionOportunidad"
TABLA_MARCADOR = f"{P}.SalesForce.Campanas_Marcador"
MESES_GESTIONES = 24
VENCE_DESCONECTADO_MESES = 6
DESCONECTADO_SEGUIDOS = 3
WEB = ("PAGINA WEB", "FACEBOOK", "INSTAGRAM")
CONTESTA = ("Efectiva Audio 1", "Predictivo - Contesto Agente", "Cola Opcion (Marco 1)", "Ingreso Cola", "Envia WhatsApp")
CONTESTA_SIN_PROCESAR = "Contestada sin Procesar"   # colgó antes del audio; puede ser una máquina
ESTADOS = {   # estado → (orden, nombre)
    "contacto": (1, "Contacto con el titular"), "tercero": (2, "Tercero relacionado"),
    "contesta": (3, "Contestó una persona"), "buzon": (4, "Buzón"), "sin_probar": (5, "Sin probar"),
    "por_confirmar": (5, "Desconectado por confirmar"), "no_contesta": (6, "No contesta"),
    "desconectado": (7, "Desconectado"), "equivocado": (8, "Equivocado"), "lista_negra": (9, "Lista negra"),
    "ajeno": (10, "De otro cliente"), "fuera_familia": (11, "Fuera de la familia sin contacto del titular"),
}
NO_MARCAR = ("desconectado", "equivocado", "lista_negra", "ajeno", "fuera_familia")
ID_CLIENTE = r"^003[0-9A-Za-z]{15}$"   # Contacto__c de Salesforce (18 caracteres)


def tabla_lectura() -> str:
    """La tabla real, también desde la copia de prueba (solo se lee)."""
    return f"{P}.Temporal.Omnic_Telefonos_Estado"


def tabla() -> str:
    try:
        from modo_prueba import es_copia_prueba
        sufijo = "_Prueba" if es_copia_prueba() else ""
    except Exception:
        sufijo = ""
    return f"{P}.Temporal.Omnic_Telefonos_Estado{sufijo}"


def tabla_cliente_lectura() -> str:
    return f"{P}.Temporal.Omnic_Telefonos_Cliente"


def tabla_cliente() -> str:
    return tabla().replace("Omnic_Telefonos_Estado", "Omnic_Telefonos_Cliente")


def sql_por_cliente(tabla_estado: str, hoy: str) -> str:
    """SELECT con una fila por cliente: h1–h3 (los 3 mejores teléfonos que se pueden marcar, por su
    historia), malos (los que no se marcan: NO_MARCAR), buenos (los que sí), bar (el siguiente del barrido de Localización:
    sin probar → por confirmar → buzón → no contesta; el que se marcó ayer va después) y lc / f_lc (el
    que contestó más reciente, para el predictivo final). hoy = expresión SQL del día (@hoy o DATE
    '…'): el que se marcó ayer depende de él. La misma consulta sirve para el Ciclo en vivo y para
    Omnic_Telefonos_Cliente, así que las dos dan lo mismo."""
    ayer = f"DATETIME(DATE_SUB({hoy}, INTERVAL 1 DAY))"
    puntaje = _puntaje_modelo("t", hoy)
    # Con el modelo de teléfono (modelo_telefono.py) el puntaje reemplaza al estado y a la rotación
    # (ya pesa hace cuánto se marcó sin contacto); los que no se marcan siguen fuera.
    orden = (f"{puntaje} DESC" if puntaje else f"orden_estado, IF(ult_intento >= {ayer}, 1, 0)")
    return f"""
WITH th AS (
  SELECT Contacto__c AS cli, telefono AS tel, ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY {orden},
    ult_contacto DESC, ult_contesta DESC, IFNULL(prioridad_familia, 0) DESC, telefono) AS rn
  FROM `{tabla_estado}` t WHERE estado NOT IN ({_lista(NO_MARCAR)})
),
hi AS (SELECT cli, MAX(IF(rn = 1, tel, NULL)) AS h1, MAX(IF(rn = 2, tel, NULL)) AS h2, MAX(IF(rn = 3, tel, NULL)) AS h3
       FROM th WHERE rn <= 3 GROUP BY 1),
malos AS (SELECT Contacto__c AS cli, ARRAY_AGG(telefono) AS tels FROM `{tabla_estado}`
          WHERE estado IN ({_lista(NO_MARCAR)}) GROUP BY 1),
-- los que sí se pueden marcar (de su familia o con contacto del titular, y no malos): el Ciclo solo usa
-- de los teléfonos del intradía y de la observación los que están aquí (10/11/2026)
buenos AS (SELECT Contacto__c AS cli, ARRAY_AGG(telefono) AS tels FROM `{tabla_estado}`
           WHERE estado NOT IN ({_lista(NO_MARCAR)}) GROUP BY 1),
bar AS (
  SELECT Contacto__c AS cli, telefono AS tel FROM `{tabla_estado}`
  WHERE estado IN ('sin_probar', 'por_confirmar', 'buzon', 'no_contesta')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY
    CASE estado WHEN 'sin_probar' THEN 0 WHEN 'por_confirmar' THEN 1 WHEN 'buzon' THEN 2 ELSE 3 END,
    IF(ult_intento >= {ayer}, 1, 0), IFNULL(prioridad_familia, 0) DESC, telefono) = 1
),
lcx AS (
  SELECT Contacto__c AS cli, telefono AS tel, COALESCE(ult_contesta, ult_intento) AS f FROM `{tabla_estado}`
  WHERE estado IN ('contesta', 'tercero')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY COALESCE(ult_contesta, ult_intento) DESC, telefono) = 1
),
ids AS (SELECT cli FROM hi UNION DISTINCT SELECT cli FROM malos UNION DISTINCT SELECT cli FROM bar
        UNION DISTINCT SELECT cli FROM lcx)
SELECT ids.cli, hi.h1, hi.h2, hi.h3, malos.tels AS malos, buenos.tels AS buenos, bar.tel AS bar, lcx.tel AS lc, lcx.f AS f_lc
FROM ids
LEFT JOIN hi ON hi.cli = ids.cli
LEFT JOIN malos ON malos.cli = ids.cli
LEFT JOIN buenos ON buenos.cli = ids.cli
LEFT JOIN bar ON bar.cli = ids.cli
LEFT JOIN lcx ON lcx.cli = ids.cli"""


def _modelo():
    """Coeficientes del modelo de teléfono si existe y ganó a la regla (modelos/modelo_telefono.json); si no, None."""
    try:
        import modelo_telefono as mt
        coef = mt.cargar()
    except Exception:
        return None
    return coef if coef and (coef.get("reporte") or {}).get("gana") else None


def _puntaje_modelo(alias: str, hoy: str) -> str:
    """Expresión SQL del puntaje del modelo de teléfono sobre la tabla de estado, o "" (la regla)."""
    coef = _modelo()
    if not coef:
        return ""
    import modelo_telefono as mt
    return mt.sql_puntaje(coef, alias, hoy)


def _marca_cliente(dia, modificada) -> str:
    """Descripción de Omnic_Telefonos_Cliente: el día con que se calculó, de qué versión de
    Omnic_Telefonos_Estado salió (su hora de modificación) y con qué orden (regla o versión del modelo)."""
    coef = _modelo()
    modelo = (coef.get("reporte") or {}).get("generado", "?").replace(" ", "T") if coef else "regla"
    # v: versión de las columnas (v2 = con «buenos», 10/11/2026); una tabla vieja no se lee, se calcula en vivo
    return f"dia={dia.isoformat()} estado={modificada.isoformat()} orden={modelo} v=2"


def actualizar_cliente(client, dia) -> None:
    """Rehace Omnic_Telefonos_Cliente desde la tabla de estado recién hecha (~1 GB, ~10 s)."""
    estado = client.get_table(tabla())
    sql = (f"CREATE OR REPLACE TABLE `{tabla_cliente()}` CLUSTER BY cli "
           f"OPTIONS (description = '{_marca_cliente(dia, estado.modified)}') AS "
           f"{sql_por_cliente(tabla(), f'DATE {chr(39)}{dia.isoformat()}{chr(39)}')}")
    client.query(sql).result()


_listo = {}   # día → (time.time(), bool)


def cliente_listo(client, hoy) -> bool:
    """Si Omnic_Telefonos_Cliente se calculó para hoy desde la tabla de estado vigente: entonces
    leerla da lo mismo que sql_por_cliente en vivo (~0,1 GB en vez de ~1 GB). Solo metadatos
    (gratis), guardado 60 s. Ante cualquier duda, False (se calcula en vivo)."""
    g = _listo.get(hoy)
    if g and time.time() - g[0] < 60:
        return g[1]
    try:
        estado = client.get_table(tabla_lectura())
        resumen_t = client.get_table(tabla_cliente_lectura())
        ok = (resumen_t.description or "") == _marca_cliente(hoy, estado.modified)
    except Exception:
        ok = False
    _listo[hoy] = (time.time(), ok)
    return ok


def sql_cte_cliente(client, hoy) -> str:
    """Cuerpo de la CTE por cliente para el Ciclo: la tabla guardada si está lista para hoy, si no
    el cálculo en vivo con @hoy (mismas columnas: cli, h1, h2, h3, malos, buenos, bar, lc, f_lc)."""
    if client is not None and cliente_listo(client, hoy):
        return f"SELECT * FROM `{tabla_cliente_lectura()}`"
    return sql_por_cliente(tabla_lectura(), "@hoy")


def _lista(valores) -> str:
    return ", ".join("'" + v.replace("'", "\\'") + "'" for v in valores)


def _tel(col: str) -> str:
    return f"RIGHT(REGEXP_REPLACE(IFNULL({col}, ''), r'\\D', ''), 10)"


def sql_estado() -> str:
    """SELECT con una fila por cliente × teléfono de la familia (ver el docstring del módulo)."""
    orden = " ".join(f"WHEN '{e}' THEN {o}" for e, (o, _) in ESTADOS.items())
    return f"""
WITH fam AS (
  SELECT Contacto__c, Telefono_Depurado AS telefono, Prioridad__c AS prioridad_familia, IFNULL(Barridos, 0) AS barridos_familia,
    IFNULL(FECHA_LISTANEGRA, '') != '' AS lista_negra, NULLIF(MOTIVO_LISTANEGRA, '') AS motivo_lista_negra
  FROM `{TABLA_FAMILIA}` WHERE REGEXP_CONTAINS(IFNULL(Contacto__c, ''), r'{ID_CLIENTE}')
),
g AS (   -- gestiones de los asesores
  SELECT ID_ContactoSalesforce AS cli, {_tel('ges_ubicacionContactoName')} AS tel, ges_fechaGestion AS f, 1 AS llamadas,
    CASE
      WHEN UPPER(ges_estadoContacto) = 'CLIENTE CONTACTADO' AND UPPER(IFNULL(ges_canal, '')) NOT IN ({_lista(WEB)}) THEN 'contacto'
      WHEN UPPER(ges_resultadoPrincipal) IN ('EQUIVOCADO', 'NO PERTENECE') OR UPPER(ges_resultadoDetalle) = 'TERCERO NO RELACIONADO' THEN 'equivocado'
      WHEN UPPER(ges_estadoContacto) = 'CONTACTO CON TERCERO' THEN 'tercero'
      WHEN UPPER(ges_resultadoPrincipal) IN ('SERVICIO SUSPENDIDO', 'DAÑADO', 'BLOQUEADO') THEN 'desconectado'
      WHEN UPPER(ges_resultadoPrincipal) IN ('BUZON DE VOZ', 'TELÉFONO APAGADO') THEN 'buzon'
      WHEN UPPER(ges_resultadoPrincipal) IN ('NO CONTESTA', 'NO CONTACTO') THEN 'no_contesta'
    END AS clase, FALSE AS sin_procesar
  FROM `{TABLA_GESTIONES}`
  WHERE ges_fechaGestion >= DATETIME_SUB(CURRENT_DATETIME('America/Bogota'), INTERVAL {MESES_GESTIONES} MONTH)
    AND IFNULL(ID_ContactoSalesforce, '') != ''
),
mar AS (   -- marcador: registros de UN teléfono, cada registro una vez (su última foto)
  SELECT TRIM(Info1) AS cli, {_tel('Telefono1')} AS tel,
    ARRAY_AGG(STRUCT(resultado, SAFE_CAST(conteo_llamadas AS INT64) AS llamadas,
                     COALESCE(SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', Fecha_Llamada), DATETIME(Fecha)) AS f)
              ORDER BY Fecha DESC LIMIT 1)[OFFSET(0)] AS r
  FROM `{TABLA_MARCADOR}`
  WHERE IFNULL(TRIM(Telefono2), '') = '' AND IFNULL(TRIM(Info1), '') != '' AND IFNULL(TRIM(Telefono1), '') != ''
  GROUP BY CAST(CodCampanna AS STRING), 1, 2
),
m AS (
  SELECT cli, tel, r.f AS f, GREATEST(IFNULL(r.llamadas, 1), 1) AS llamadas,
    CASE
      WHEN r.resultado IN ({_lista(CONTESTA)}) OR r.resultado = '{CONTESTA_SIN_PROCESAR}' THEN 'contesta'
      WHEN r.resultado = 'Maquina Contestadora' THEN 'buzon'
      WHEN r.resultado IN ('Marcado, no contestado', 'Ocupado') THEN 'no_contesta'
      WHEN r.resultado = 'Desconectado' THEN 'desconectado'
    END AS clase, r.resultado = '{CONTESTA_SIN_PROCESAR}' AS sin_procesar
  FROM mar
),
ev AS (SELECT * FROM g WHERE clase IS NOT NULL UNION ALL SELECT * FROM m WHERE clase IS NOT NULL),
pt AS (
  SELECT cli, tel, COUNT(*) AS veces, SUM(llamadas) AS llamadas, MAX(f) AS ult_intento,
    ARRAY_AGG(clase ORDER BY f DESC LIMIT 1)[OFFSET(0)] AS ultimo_resultado,
    COUNTIF(clase = 'contacto') AS contacto, MAX(IF(clase = 'contacto', f, NULL)) AS ult_contacto,
    COUNTIF(clase = 'tercero') AS tercero,
    COUNTIF(clase = 'contesta') AS contesta, COUNTIF(clase = 'contesta' AND sin_procesar) AS contesta_sin_procesar,
    MAX(IF(clase = 'contesta', f, NULL)) AS ult_contesta,
    COUNTIF(clase = 'buzon') AS buzon, COUNTIF(clase = 'no_contesta') AS no_contesta,
    COUNTIF(clase = 'equivocado') AS equivocado, MAX(IF(clase = 'equivocado', f, NULL)) AS ult_equivocado,
    COUNTIF(clase = 'desconectado') AS desconectado, MAX(IF(clase = 'desconectado', f, NULL)) AS ult_desconectado,
    ARRAY_AGG(clase ORDER BY f DESC LIMIT 20) AS ultimas
  FROM ev GROUP BY 1, 2
),
-- universo: la familia + los números que se marcaron o gestionaron y no están en ella (7 % en 10/2026)
llaves AS (
  SELECT Contacto__c AS cli, telefono AS tel FROM fam
  UNION DISTINCT
  SELECT cli, tel FROM pt WHERE REGEXP_CONTAINS(tel, r'^(3\\d{{9}}|60\\d{{8}})$') AND REGEXP_CONTAINS(cli, r'{ID_CLIENTE}')
),
-- de quién es cada número: cuántos clientes lo tienen en su familia y cuántos tuvieron contacto como titular
dueno AS (
  SELECT k.tel, COUNTIF(f.telefono IS NOT NULL) AS n_familia, COUNTIF(IFNULL(p.contacto, 0) > 0) AS n_titular
  FROM llaves k LEFT JOIN fam f ON f.Contacto__c = k.cli AND f.telefono = k.tel
  LEFT JOIN pt p ON p.cli = k.cli AND p.tel = k.tel
  GROUP BY 1
),
x AS (
  SELECT k.cli AS Contacto__c, k.tel AS telefono, f.telefono IS NOT NULL AS en_familia,
    f.prioridad_familia, IFNULL(f.barridos_familia, 0) AS barridos_familia, IFNULL(f.lista_negra, FALSE) AS lista_negra,
    f.motivo_lista_negra, IF(STARTS_WITH(k.tel, '3'), 'celular', 'fijo') AS tipo,
    p.* EXCEPT (cli, tel, ultimas),
    -- desconectados seguidos al final de su historia
    IFNULL((SELECT IFNULL(MIN(IF(u != 'desconectado', o, NULL)), ARRAY_LENGTH(p.ultimas)) FROM UNNEST(p.ultimas) u WITH OFFSET o), 0)
      AS desconectado_seguidos,
    -- de otro cliente: este nunca tuvo contacto como titular en él y, o está fuera de su familia y en la de
    -- otro, o otro cliente sí tuvo contacto como titular (sin contacto de este, los conteos son de otros)
    (IFNULL(p.contacto, 0) = 0 AND ((f.telefono IS NULL AND d.n_familia > 0) OR d.n_titular > 0)) AS ajeno
  FROM llaves k LEFT JOIN fam f ON f.Contacto__c = k.cli AND f.telefono = k.tel
  LEFT JOIN pt p ON p.cli = k.cli AND p.tel = k.tel
  LEFT JOIN dueno d ON d.tel = k.tel
)
SELECT * EXCEPT (estado), estado, CASE estado {orden} END AS orden_estado, CURRENT_DATETIME('America/Bogota') AS actualizado
FROM (
  SELECT x.*,
    CASE
      WHEN lista_negra THEN 'lista_negra'
      WHEN ajeno THEN 'ajeno'
      WHEN NOT en_familia AND IFNULL(contacto, 0) = 0 THEN 'fuera_familia'
      WHEN IFNULL(equivocado, 0) > 0 AND (ult_contacto IS NULL OR ult_equivocado > ult_contacto) THEN 'equivocado'
      WHEN desconectado_seguidos >= {DESCONECTADO_SEGUIDOS}
           AND ult_desconectado >= DATETIME_SUB(CURRENT_DATETIME('America/Bogota'), INTERVAL {VENCE_DESCONECTADO_MESES} MONTH) THEN 'desconectado'
      WHEN IFNULL(contacto, 0) > 0 THEN 'contacto'
      WHEN IFNULL(tercero, 0) > 0 THEN 'tercero'
      WHEN IFNULL(contesta, 0) > 0 THEN 'contesta'
      WHEN IFNULL(buzon, 0) > 0 THEN 'buzon'
      WHEN IFNULL(no_contesta, 0) > 0 THEN 'no_contesta'
      WHEN IFNULL(desconectado, 0) > 0 THEN 'por_confirmar'
      ELSE 'sin_probar'
    END AS estado
  FROM x
)"""


def actualizar(client) -> dict:
    """Rehace la tabla (~12 GB, ~1 min). Devuelve {estado: teléfonos} y cuánto tardó."""
    t0 = time.time()
    sql = f"CREATE OR REPLACE TABLE `{tabla()}` CLUSTER BY Contacto__c, estado AS {sql_estado()}"
    job = client.query(sql)
    job.result()
    out = {"segundos": round(time.time() - t0), "gb": round((job.total_bytes_processed or 0) / 1e9, 1)}
    try:
        from datetime import datetime
        import pytz
        actualizar_cliente(client, datetime.now(pytz.timezone("America/Bogota")).date())
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Estado de teléfonos: no se pudo rehacer el resumen por cliente "
                                              "(el Ciclo lo calcula en vivo)")
    out["estados"] = resumen(client)
    return out


def resumen(client) -> dict:
    sql = f"SELECT estado, COUNT(*) AS telefonos, COUNT(DISTINCT Contacto__c) AS clientes FROM `{tabla()}` GROUP BY 1"
    return {r["estado"]: {"telefonos": r["telefonos"], "clientes": r["clientes"]} for r in client.query(sql).result()}


if __name__ == "__main__":
    from conexion_bigquery import get_bigquery_client
    cliente = get_bigquery_client()
    if "--actualizar" in sys.argv:
        print(actualizar(cliente))
    else:
        for e, d in sorted(resumen(cliente).items(), key=lambda x: ESTADOS.get(x[0], (99,))[0]):
            print(f"{ESTADOS.get(e, (0, e))[1]:30} {d['telefonos']:>10,} teléfonos  {d['clientes']:>9,} clientes")
