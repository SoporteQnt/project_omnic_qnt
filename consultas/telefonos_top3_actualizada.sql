-- top3_actualizada: Telefonos_top3 con Telefono_1 = telefono del ultimo contacto efectivo, QNT Analitica 15/12/2026.
-- Solo cambia Telefono_1 (celular primero); Telefono_2/3 siguen el orden de Telefonos_orden_2 sin repetir el Telefono_1.
CREATE OR REPLACE TABLE Motor_Localizacion.Telefonos_top3 AS

WITH
-- clientes: la base madre de telefonos (la misma de la que sale Telefonos_orden_2)
i AS (SELECT DISTINCT Contacto__c FROM `capable-arbor-209819.Motor_Localizacion.Telefonos_Familia_2` WHERE IFNULL(Contacto__c, '') != ''),
ln AS (SELECT DISTINCT Telefono_Depurado AS tel FROM `capable-arbor-209819.Motor_Localizacion.Telefonos_Familia_2`
       WHERE IFNULL(FECHA_LISTANEGRA, '') != ''),
tut AS (SELECT DISTINCT RIGHT(REGEXP_REPLACE(IFNULL(Telefono, ''), r'\D', ''), 10) AS tel
        FROM `capable-arbor-209819.Tablas_Reporteria.Telefonos_Tutela`),
ub AS (
  SELECT ID_UbicacionSalesforce AS Id, ANY_VALUE(Ubi_NombreUbicacion) AS nombre FROM `capable-arbor-209819.MySql.qnt_Ubicaciones`
  WHERE ID_UbicacionSalesforce IS NOT NULL GROUP BY 1
  UNION ALL
  SELECT Id, ANY_VALUE(Name) FROM `capable-arbor-209819.BK_SF.ContactLocation__BK_20251218`
  WHERE Id NOT IN (SELECT ID_UbicacionSalesforce FROM `capable-arbor-209819.MySql.qnt_Ubicaciones` WHERE ID_UbicacionSalesforce IS NOT NULL) GROUP BY 1
),
sf AS (
  SELECT Contacto__c, Fecha_Gestion__c, Canal__c, Ubicacion_Contacto__c, Estado_Contacto__c, IsDeleted
  FROM `capable-arbor-209819.SalesForce.Gestion_Oportunidad__c`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY SystemModstamp DESC, LastModifiedDate DESC) = 1
),
-- contactos efectivos de toda la historia (MySql + Salesforce); el numero sale de la gestion o de su ubicacion
g0 AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f, UPPER(IFNULL(ges_canal, '')) AS canal,
    ges_ubicacionContactoName AS nombre, ges_ubicacionContacto AS ubic
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE UPPER(ges_estadoContacto) IN ('CLIENTE CONTACTADO','CLIENTE_CONTACTADO') AND IFNULL(ID_ContactoSalesforce, '') != ''
  UNION ALL
  SELECT Contacto__c, DATETIME(Fecha_Gestion__c, 'America/Bogota'), UPPER(IFNULL(Canal__c, '')), NULL, Ubicacion_Contacto__c
  FROM sf WHERE UPPER(Estado_Contacto__c) IN ('CLIENTE CONTACTADO','CLIENTE_CONTACTADO') AND NOT IFNULL(IsDeleted, FALSE)
    AND IFNULL(Contacto__c, '') != ''
),
ct AS (
  SELECT g0.cli, COALESCE((SELECT CASE WHEN REGEXP_CONTAINS(t, r'^(57)?(3\d{9}|60\d{8})$') THEN RIGHT(t, 10) WHEN REGEXP_CONTAINS(t, r'^(57)?[1-8]\d{7}$') THEN CONCAT('60', RIGHT(t, 8)) END FROM UNNEST([REGEXP_REPLACE(IFNULL(CAST(g0.nombre AS STRING), ''), r'\D', '')]) t), (SELECT CASE WHEN REGEXP_CONTAINS(t, r'^(57)?(3\d{9}|60\d{8})$') THEN RIGHT(t, 10) WHEN REGEXP_CONTAINS(t, r'^(57)?[1-8]\d{7}$') THEN CONCAT('60', RIGHT(t, 8)) END FROM UNNEST([REGEXP_REPLACE(IFNULL(CAST(ub.nombre AS STRING), ''), r'\D', '')]) t)) AS tel, IF(g0.canal IN ('MARCADOR AUTOMATICO','LLAMADA','LLAMADA INBOUND','LLAMADA OUTBOUND'), 'voz', 'digital') AS tipo,
    MAX(g0.f) AS f_ult
  FROM g0 LEFT JOIN ub ON ub.Id = g0.ubic
  WHERE g0.canal NOT IN ('PAGINA WEB','FACEBOOK','INSTAGRAM') AND g0.cli IN (SELECT Contacto__c FROM i)
  GROUP BY 1, 2, 3 HAVING tel IS NOT NULL
),
ctel AS (SELECT DISTINCT cli, tel FROM ct),
-- ultimos resultados de cada numero con contacto (asesor + marcador), para los desconectados seguidos
ev AS (
  SELECT ID_ContactoSalesforce AS cli, (SELECT CASE WHEN REGEXP_CONTAINS(t, r'^(57)?(3\d{9}|60\d{8})$') THEN RIGHT(t, 10) WHEN REGEXP_CONTAINS(t, r'^(57)?[1-8]\d{7}$') THEN CONCAT('60', RIGHT(t, 8)) END FROM UNNEST([REGEXP_REPLACE(IFNULL(CAST(ges_ubicacionContactoName AS STRING), ''), r'\D', '')]) t) AS tel, ges_fechaGestion AS f,
    CASE
      WHEN UPPER(ges_estadoContacto) IN ('CLIENTE CONTACTADO','CLIENTE_CONTACTADO') AND UPPER(IFNULL(ges_canal, '')) NOT IN ('PAGINA WEB','FACEBOOK','INSTAGRAM') THEN 'contacto'
      WHEN UPPER(ges_resultadoPrincipal) IN ('EQUIVOCADO', 'NO PERTENECE') OR UPPER(ges_resultadoDetalle) = 'TERCERO NO RELACIONADO' THEN 'equivocado'
      WHEN UPPER(ges_estadoContacto) = 'CONTACTO CON TERCERO' THEN 'tercero'
      WHEN UPPER(ges_resultadoPrincipal) IN ('SERVICIO SUSPENDIDO', 'DA\u00d1ADO', 'BLOQUEADO') THEN 'desconectado'
      WHEN UPPER(ges_resultadoPrincipal) IN ('BUZON DE VOZ', 'TEL\u00c9FONO APAGADO') THEN 'buzon'
      WHEN UPPER(ges_resultadoPrincipal) IN ('NO CONTESTA', 'NO CONTACTO') THEN 'no_contesta'
    END AS clase
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE ID_ContactoSalesforce IN (SELECT cli FROM ctel)
  UNION ALL
  SELECT cli, tel, r.f,
    CASE
      WHEN r.resultado IN ('Efectiva Audio 1','Predictivo - Contesto Agente','Cola Opcion (Marco 1)','Ingreso Cola','Envia WhatsApp','Contestada sin Procesar') THEN 'contesta'
      WHEN r.resultado = 'Maquina Contestadora' THEN 'buzon'
      WHEN r.resultado IN ('Marcado, no contestado', 'Ocupado') THEN 'no_contesta'
      WHEN r.resultado = 'Desconectado' THEN 'desconectado'
    END
  FROM (
    SELECT TRIM(Info1) AS cli, (SELECT CASE WHEN REGEXP_CONTAINS(t, r'^(57)?(3\d{9}|60\d{8})$') THEN RIGHT(t, 10) WHEN REGEXP_CONTAINS(t, r'^(57)?[1-8]\d{7}$') THEN CONCAT('60', RIGHT(t, 8)) END FROM UNNEST([REGEXP_REPLACE(IFNULL(CAST(Telefono1 AS STRING), ''), r'\D', '')]) t) AS tel,
      ARRAY_AGG(STRUCT(resultado, COALESCE(SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', Fecha_Llamada), DATETIME(Fecha)) AS f)
                ORDER BY Fecha DESC LIMIT 1)[OFFSET(0)] AS r
    FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
    WHERE IFNULL(TRIM(Telefono2), '') = '' AND TRIM(Info1) IN (SELECT cli FROM ctel) AND IFNULL(TRIM(Telefono1), '') != ''
    GROUP BY CAST(CodCampanna AS STRING), 1, 2
  )
),
desc_seg AS (
  SELECT cli, tel,
    (SELECT IFNULL(MIN(IF(x != 'desconectado', o, NULL)), ARRAY_LENGTH(u)) FROM UNNEST(u) x WITH OFFSET o) AS seguidos
  FROM (SELECT ev.cli, ev.tel, ARRAY_AGG(ev.clase ORDER BY ev.f DESC LIMIT 20) AS u
        FROM ev JOIN ctel USING (cli, tel) WHERE ev.clase IS NOT NULL GROUP BY 1, 2)
),
-- telefono del contacto: celular antes que fijo (16/12/2026: el fijo solo si nunca contesto en un celular),
-- luego voz antes que digital y el mas reciente, que no este bloqueado
tc AS (
  SELECT ct.cli, ct.tel, ct.tipo FROM ct
  LEFT JOIN tut ON tut.tel = ct.tel
  LEFT JOIN ln ON ln.tel = ct.tel
  LEFT JOIN desc_seg d ON d.cli = ct.cli AND d.tel = ct.tel
  WHERE tut.tel IS NULL AND ln.tel IS NULL AND IFNULL(d.seguidos, 0) < 2
  QUALIFY ROW_NUMBER() OVER (PARTITION BY ct.cli ORDER BY IF(STARTS_WITH(ct.tel, '3'), 0, 1), IF(ct.tipo = 'voz', 0, 1), ct.f_ult DESC, ct.tel) = 1
),
-- orden de hoy (Telefonos_orden_2) sin el telefono del contacto
hoy AS (
  SELECT o.Contacto__c AS cli, ARRAY_AGG(o.Telefono_Depurado ORDER BY o.ORDEN_FINAL, o.Telefono_Depurado) AS r
  FROM `capable-arbor-209819.Motor_Localizacion.Telefonos_orden_2` o
  LEFT JOIN tc ON tc.cli = o.Contacto__c AND tc.tel = o.Telefono_Depurado
  WHERE tc.tel IS NULL AND IFNULL(o.Telefono_Depurado, '') != ''
  GROUP BY 1
),
-- Telefono_1: el telefono del contacto; sin contacto, el primer celular del orden de hoy (16/12/2026),
-- y el primero del orden (fijo) solo si no hay ningun celular
uno AS (
  SELECT cli, tc.tel AS tc, tc.tipo AS tc_tipo, IFNULL(hoy.r, ARRAY<STRING>[]) AS r,
    COALESCE(tc.tel,
             (SELECT x FROM UNNEST(hoy.r) x WITH OFFSET k WHERE STARTS_WITH(x, '3') ORDER BY k LIMIT 1),
             hoy.r[SAFE_OFFSET(0)]) AS t1
  FROM hoy FULL OUTER JOIN tc USING (cli)
),
-- Telefono_2 y Telefono_3: el orden de hoy sin repetir el Telefono_1
lista AS (
  SELECT cli, tc, tc_tipo,
    ARRAY_CONCAT(IF(t1 IS NULL, ARRAY<STRING>[], [t1]),
                 ARRAY(SELECT x FROM UNNEST(r) x WITH OFFSET k WHERE x != t1 ORDER BY k LIMIT 2)) AS t
  FROM uno
)

SELECT cli AS Contacto__c, t[SAFE_OFFSET(0)] AS Telefono_1, '' AS Tipo_Ubicacion__c_1, CAST(NULL AS INT64) AS Prioridad__c_1,
  '' AS Franja_1, NULL AS Analisis_IVR_1, t[SAFE_OFFSET(1)] AS Telefono_2, '' AS Tipo_Ubicacion__c_2, CAST(NULL AS INT64) AS Prioridad__c_2,
  '' AS Franja_2, NULL AS Analisis_IVR_2,
  t[SAFE_OFFSET(2)] AS Telefono_3, '' AS Tipo_Ubicacion__c_3, CAST(NULL AS INT64) AS Prioridad__c_3,
  '' AS Franja_3, NULL AS Analisis_IVR_3
FROM lista
