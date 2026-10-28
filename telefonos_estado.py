"""
telefonos_estado.py — estado de cada teléfono de cada cliente (jcdelgadillo 28/10/2026).

Una fila por cliente × teléfono de la familia de teléfonos (Motor_Localizacion.Telefonos_Familia_2,
se actualiza cada madrugada; hasta 103 teléfonos por cliente), más los números que se marcaron o
gestionaron y no están en ella (en_familia = FALSE), con lo que pasó cada vez que se marcó, para no gastar marcación en números que no sirven y saber cuál contesta:

  Temporal.Omnic_Telefonos_Estado   (CREATE OR REPLACE cada día; _Prueba en la copia de prueba)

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

Estado (orden = cuál marcar primero; 7–9 no se marcan):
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
}
NO_MARCAR = ("desconectado", "equivocado", "lista_negra")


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
  FROM `{TABLA_FAMILIA}`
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
  SELECT cli, tel FROM pt WHERE REGEXP_CONTAINS(tel, r'^(3\\d{{9}}|60\\d{{8}})$')
),
x AS (
  SELECT k.cli AS Contacto__c, k.tel AS telefono, f.telefono IS NOT NULL AS en_familia,
    f.prioridad_familia, IFNULL(f.barridos_familia, 0) AS barridos_familia, IFNULL(f.lista_negra, FALSE) AS lista_negra,
    f.motivo_lista_negra, IF(STARTS_WITH(k.tel, '3'), 'celular', 'fijo') AS tipo,
    p.* EXCEPT (cli, tel, ultimas),
    -- desconectados seguidos al final de su historia
    IFNULL((SELECT IFNULL(MIN(IF(u != 'desconectado', o, NULL)), ARRAY_LENGTH(p.ultimas)) FROM UNNEST(p.ultimas) u WITH OFFSET o), 0)
      AS desconectado_seguidos
  FROM llaves k LEFT JOIN fam f ON f.Contacto__c = k.cli AND f.telefono = k.tel
  LEFT JOIN pt p ON p.cli = k.cli AND p.tel = k.tel
)
SELECT * EXCEPT (estado), estado, CASE estado {orden} END AS orden_estado, CURRENT_DATETIME('America/Bogota') AS actualizado
FROM (
  SELECT x.*,
    CASE
      WHEN lista_negra THEN 'lista_negra'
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
