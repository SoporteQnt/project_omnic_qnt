"""Fase 3, punto 4: simulación de los 5 teléfonos del intradía (no toca producción).
T1 = teléfono del contacto (TC, reglas del 25/11 con Esteban) si no está bloqueado; si no, el 1.º del modelo v1.
T2, T3 = siguientes del modelo v1 (marcables, sin repetir el TC).
P4 = teléfono del PRIMER contacto efectivo; P5 = teléfono con MÁS días con contacto (definición de negocio, 26/11);
los dos con los mismos bloqueos que el TC (si está bloqueado, el siguiente en su criterio) y voz antes que digital.
Pueden repetir T1 (cliente con un solo número con contacto); vacíos si el cliente nunca tuvo contacto.
Marcable: sin tutela ni lista negra, no ajeno ni fuera de familia, menos de 2 desconectados seguidos (salvo que después
contestara), prioridad != 0, y equivocado solo bloquea si el número NUNCA tuvo contacto (decisión 26/11)."""
import sys; sys.path.insert(0, r"C:\Users\jcdelgadillo\descarga\Python_Qnt-")
from google.cloud import bigquery
from conexion_bigquery import get_bigquery_client
import modelo_telefono as mt
import telefonos_estado as te

P = "capable-arbor-209819"
DESTINO = f"{P}.Temporal.Omnic_Telefonos_Intradia_Prueba"
VOZ = "('MARCADOR AUTOMATICO','LLAMADA','LLAMADA INBOUND','LLAMADA OUTBOUND')"
WEB = "('PAGINA WEB','FACEBOOK','INSTAGRAM')"


def norm(col):
    return (f"(SELECT CASE WHEN REGEXP_CONTAINS(t, r'^(57)?(3\\d{{9}}|60\\d{{8}})$') THEN RIGHT(t, 10) "
            f"WHEN REGEXP_CONTAINS(t, r'^(57)?[1-8]\\d{{7}}$') THEN CONCAT('60', RIGHT(t, 8)) END "
            f"FROM UNNEST([REGEXP_REPLACE(IFNULL(CAST({col} AS STRING), ''), r'\\D', '')]) t)")


coef = mt.cargar()
puntaje = mt.sql_puntaje(coef, "e", "CURRENT_DATE('America/Bogota')")

SQL = f"""
CREATE OR REPLACE TABLE `{DESTINO}` CLUSTER BY Contacto__c
OPTIONS (description = 'Fase 3 punto 4: simulacion de los 5 telefonos del intradia (prueba)',
         expiration_timestamp = TIMESTAMP_ADD(CURRENT_TIMESTAMP(), INTERVAL 30 DAY)) AS
WITH i AS (
  SELECT Contacto__c, ANY_VALUE(localizado_historico) AS loc, ANY_VALUE(Operado_Por__c) AS operador,
    ANY_VALUE({norm('Telefono_1')}) AS a1, ANY_VALUE({norm('Telefono_2')}) AS a2, ANY_VALUE({norm('Telefono_3')}) AS a3,
    ANY_VALUE({norm('Tel_Prioridad_4')}) AS a4, ANY_VALUE({norm('Tel_Prioridad_5')}) AS a5
  FROM `{P}.Campanas.Campanas_intradia` GROUP BY 1
),
proh AS (
  SELECT tel, LOGICAL_OR(f = 'tutela') AS tutela, LOGICAL_OR(f = 'lista_negra') AS lista_negra FROM (
    SELECT RIGHT(REGEXP_REPLACE(IFNULL(Telefono,''), r'\\D',''),10) AS tel, 'tutela' AS f FROM `{P}.Tablas_Reporteria.Telefonos_Tutela`
    UNION ALL SELECT telefono, 'lista_negra' FROM `{P}.Temporal.Omnic_Telefonos_Estado` WHERE lista_negra OR estado = 'lista_negra'
    UNION ALL SELECT Telefono_Depurado, 'lista_negra' FROM `{P}.Motor_Localizacion.Telefonos_Familia_2` WHERE IFNULL(FECHA_LISTANEGRA, '') != '')
  WHERE tel != '' GROUP BY tel
),
ub AS (
  SELECT ID_UbicacionSalesforce AS Id, ANY_VALUE(Ubi_NombreUbicacion) AS nombre FROM `{P}.MySql.qnt_Ubicaciones`
  WHERE ID_UbicacionSalesforce IS NOT NULL GROUP BY 1
  UNION ALL
  SELECT Id, ANY_VALUE(Name) FROM `{P}.BK_SF.ContactLocation__BK_20251218`
  WHERE Id NOT IN (SELECT ID_UbicacionSalesforce FROM `{P}.MySql.qnt_Ubicaciones` WHERE ID_UbicacionSalesforce IS NOT NULL) GROUP BY 1
),
sf AS (
  SELECT Contacto__c, Fecha_Gestion__c, Canal__c, Ubicacion_Contacto__c, Estado_Contacto__c, IsDeleted
  FROM `{P}.SalesForce.Gestion_Oportunidad__c`
  WHERE Contacto__c IN (SELECT Contacto__c FROM i)
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY SystemModstamp DESC, LastModifiedDate DESC) = 1
),
g0 AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f, UPPER(IFNULL(ges_canal, '')) AS canal,
    ges_ubicacionContactoName AS nombre, ges_ubicacionContacto AS ubic
  FROM `{P}.MySql.qnt_GestionOportunidad`
  WHERE UPPER(ges_estadoContacto) IN ('CLIENTE CONTACTADO','CLIENTE_CONTACTADO') AND ID_ContactoSalesforce IN (SELECT Contacto__c FROM i)
  UNION ALL
  SELECT Contacto__c, DATETIME(Fecha_Gestion__c, 'America/Bogota'), UPPER(IFNULL(Canal__c, '')), NULL, Ubicacion_Contacto__c
  FROM sf WHERE UPPER(Estado_Contacto__c) IN ('CLIENTE CONTACTADO','CLIENTE_CONTACTADO') AND NOT IFNULL(IsDeleted, FALSE)
),
ct AS (
  SELECT g0.cli, COALESCE({norm('g0.nombre')}, {norm('ub.nombre')}) AS tel, IF(g0.canal IN {VOZ}, 'voz', 'digital') AS tipo,
    MAX(g0.f) AS f_ult, MIN(g0.f) AS f_primero, COUNT(DISTINCT DATE(g0.f)) AS dias, COUNT(*) AS n
  FROM g0 LEFT JOIN ub ON ub.Id = g0.ubic
  WHERE g0.canal NOT IN {WEB}
  GROUP BY 1, 2, 3 HAVING tel IS NOT NULL
),
ctel AS (SELECT DISTINCT cli, tel FROM ct),
fam AS (SELECT Contacto__c, Telefono_Depurado AS tel, MAX(SAFE_CAST(SUBSTR(CAST(CreatedDate AS STRING), 1, 19) AS DATETIME)) AS creado
        FROM `{P}.Motor_Localizacion.Telefonos_Familia_2` GROUP BY 1, 2),
e AS (
  SELECT e.*, {puntaje} AS p, fam.creado, ctel.tel IS NOT NULL AS tuvo_contacto,
    IFNULL(proh.tutela, FALSE) AS tutela, IFNULL(proh.lista_negra, FALSE) OR IFNULL(e.lista_negra, FALSE) AS ln
  FROM `{te.tabla_lectura()}` e
  LEFT JOIN fam ON fam.Contacto__c = e.Contacto__c AND fam.tel = e.telefono
  LEFT JOIN ctel ON ctel.cli = e.Contacto__c AND ctel.tel = e.telefono
  LEFT JOIN proh ON proh.tel = e.telefono
  WHERE e.Contacto__c IN (SELECT Contacto__c FROM i)
),
em AS (
  SELECT *, CASE
      WHEN tutela THEN 'tutela' WHEN ln THEN 'lista_negra' WHEN estado = 'ajeno' THEN 'ajeno'
      WHEN estado = 'fuera_familia' AND NOT tuvo_contacto THEN 'fuera_familia'
      WHEN IFNULL(desconectado_seguidos, 0) >= 2 THEN 'desconectado'
      WHEN prioridad_familia = 0 AND NOT tuvo_contacto THEN 'prioridad_0'
      WHEN IFNULL(equivocado, 0) > 0 AND NOT tuvo_contacto AND IFNULL(contacto, 0) = 0 THEN 'equivocado_sin_contacto'
    END AS bloqueo
  FROM e
),
ctu AS (   -- números con contacto que se pueden usar (mismos bloqueos para TC, P4 y P5)
  SELECT ct.* FROM ct LEFT JOIN em ON em.Contacto__c = ct.cli AND em.telefono = ct.tel
  LEFT JOIN proh ON proh.tel = ct.tel
  WHERE em.bloqueo IS NULL AND NOT IFNULL(proh.tutela, FALSE) AND NOT IFNULL(proh.lista_negra, FALSE)
),
tcx AS (SELECT cli, tel, tipo, f_ult FROM ctu
        QUALIFY ROW_NUMBER() OVER (PARTITION BY cli ORDER BY IF(tipo = 'voz', 0, 1), f_ult DESC) = 1),
p4x AS (SELECT cli, tel FROM ctu   -- primer contacto
        QUALIFY ROW_NUMBER() OVER (PARTITION BY cli ORDER BY IF(tipo = 'voz', 0, 1), f_primero, tel) = 1),
p5x AS (SELECT cli, tel FROM (SELECT cli, tel, LOGICAL_OR(tipo = 'voz') AS voz, SUM(dias) AS dias, SUM(n) AS n, MAX(f_ult) AS f_ult
                              FROM ctu GROUP BY 1, 2)   -- más días con contacto
        QUALIFY ROW_NUMBER() OVER (PARTITION BY cli ORDER BY IF(voz, 0, 1), dias DESC, n DESC, f_ult DESC, tel) = 1),
ord AS (
  SELECT em.Contacto__c AS cli, em.telefono AS tel,
    ROW_NUMBER() OVER (PARTITION BY em.Contacto__c ORDER BY em.p DESC, em.ult_contacto DESC, em.telefono) AS rn
  FROM em LEFT JOIN tcx ON tcx.cli = em.Contacto__c AND tcx.tel = em.telefono
  WHERE em.bloqueo IS NULL AND tcx.tel IS NULL
),
resto AS (SELECT cli, ARRAY_AGG(tel ORDER BY rn LIMIT 5) AS r FROM ord GROUP BY 1),
cinco AS (
  SELECT i.Contacto__c, tcx.tel AS tc, tcx.tipo AS tc_tipo,
    ARRAY_CONCAT(IF(tcx.tel IS NULL, ARRAY<STRING>[], [tcx.tel]), IFNULL(resto.r, ARRAY<STRING>[])) AS lista
  FROM i LEFT JOIN tcx ON tcx.cli = i.Contacto__c LEFT JOIN resto ON resto.cli = i.Contacto__c
),
-- relleno (26/11): quien no tiene ningún marcable lleva en Telefono_1 el mejor número no prohibido, marcado
-- (solo llamada): equivocado sin contacto → desconectado → prioridad 0. Nunca tutela, lista negra ni de otro cliente.
rell AS (
  SELECT Contacto__c, telefono AS tel, bloqueo FROM em
  WHERE bloqueo IN ('equivocado_sin_contacto', 'desconectado', 'prioridad_0')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY
    CASE bloqueo WHEN 'equivocado_sin_contacto' THEN 0 WHEN 'desconectado' THEN 1 ELSE 2 END, p DESC, telefono) = 1
)
SELECT i.Contacto__c, i.loc AS localizado_historico, i.operador,
  COALESCE(c.lista[SAFE_OFFSET(0)], r.tel) AS n1, c.lista[SAFE_OFFSET(1)] AS n2, c.lista[SAFE_OFFSET(2)] AS n3,
  p4.tel AS n4, p5.tel AS n5,
  c.tc IS NOT NULL AS n1_es_tc, c.tc_tipo,
  c.lista[SAFE_OFFSET(0)] IS NULL AND r.tel IS NOT NULL AS n1_relleno, IF(c.lista[SAFE_OFFSET(0)] IS NULL, r.bloqueo, NULL) AS n1_relleno_motivo,
  i.a1, i.a2, i.a3, i.a4, i.a5
FROM i LEFT JOIN cinco c USING (Contacto__c) LEFT JOIN p4x p4 ON p4.cli = i.Contacto__c LEFT JOIN p5x p5 ON p5.cli = i.Contacto__c
  LEFT JOIN rell r USING (Contacto__c)
"""

if __name__ == "__main__":
    c = get_bigquery_client()
    gb = c.query(SQL, job_config=bigquery.QueryJobConfig(dry_run=True)).total_bytes_processed / 1e9
    print(f"Leería {gb:.1f} GB")
    if "--correr" in sys.argv:
        j = c.query(SQL)
        j.result()
        print("listo", round(j.total_bytes_processed / 1e9, 1), "GB", c.get_table(DESTINO).num_rows, "filas")
