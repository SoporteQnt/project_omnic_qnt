-- FLUJOS GENERALES · 11:00 · CAÍDOS que no contestaron el predictivo → IVR mudo al mismo número
-- Campaña: CAID-MUDO-2 (una sola campaña IVR mudo; programación «Una vez» 11:00). IVR mudo 15 líneas. Quien contesta, el puente lo lleva al predictivo de su operación ya.
-- APAGAR «Excluir ya cargados hoy» en esta carga: los clientes ya estuvieron en la campaña de la mañana.
-- Lee SalesForce.Campanas_Marcador de HOY (llega ~30 min tarde). Sin probar en BigQuery.
WITH m AS (
  SELECT TRIM(Info1) AS cli, resultado, UPPER(Nombre) AS campana,
         RIGHT(REGEXP_REPLACE(IFNULL(Telefono1, ''), r'\D', ''), 10) AS tel
  FROM (SELECT DISTINCT * FROM `capable-arbor-209819.SalesForce.Campanas_Marcador` WHERE Fecha = CURRENT_DATE('America/Bogota'))
  WHERE (UPPER(Nombre) LIKE '%CAID-PRED-1%')
    AND IFNULL(TRIM(Info1), '') NOT IN ('', 'SENUELO')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY TRIM(Info1)
                             ORDER BY SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) DESC) = 1
),
-- Quien hoy ya habló con un asesor en CUALQUIER campaña no se vuelve a marcar (Ley 2300).
hablo AS (
  SELECT DISTINCT TRIM(Info1) AS cli FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
  WHERE Fecha = CURRENT_DATE('America/Bogota') AND resultado = 'Predictivo - Contesto Agente'
),
i AS (
  SELECT Contacto__c, Operado_Por__c, DATE(Fecha_Ultimo_contacto) AS f_ult FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
)
SELECT m.cli AS Contacto__c,
       m.tel AS tel1,
       i.Operado_Por__c,
       m.resultado AS resultado_manana
FROM m
JOIN i ON i.Contacto__c = m.cli
LEFT JOIN `capable-arbor-209819.Temporal.Omnic_Telefonos_Cliente` t ON t.cli = m.cli
LEFT JOIN hablo h ON h.cli = m.cli
WHERE h.cli IS NULL
  AND IFNULL(i.f_ult, DATE '1900-01-01') < CURRENT_DATE('America/Bogota')     -- contactados hoy (intradía) fuera
  AND (m.resultado IN ('Marcado, no contestado', 'Ocupado', 'Contestada sin Procesar', 'Remarcar'))
  AND LENGTH(m.tel) = 10
