-- DIGITAL_ESPECIAL reportados en centrales (reporte 31/10/2026) O con pagaré en custodia, sin fallecidos ni fraude.
-- Lista de Contacto__c para armar la base SMS Infobip (traer_hoy.py --ids + armar_sms.py --una, con exclusiones).
-- 27/11/2026: 46.633 clientes -> 44.216 en la base (3.392 quitados con motivo; fallecidos y fraude incluidos).
WITH de AS (
  SELECT i.Contacto__c AS cid, REGEXP_REPLACE(CAST(m.ID_Cliente__c AS STRING), r'[^0-9]', '') AS doc
  FROM `capable-arbor-209819.Campanas.Campanas_intradia` i
  LEFT JOIN (SELECT Contacto__c, ANY_VALUE(ID_Cliente__c) AS ID_Cliente__c
             FROM `capable-arbor-209819.Tablas_Reporteria.maestra_clientes` GROUP BY 1) m USING (Contacto__c)
  WHERE i.Operado_Por__c = 'DIGITAL_ESPECIAL'
),
cen AS (SELECT DISTINCT REGEXP_REPLACE(CAST(ID_Cliente__c AS STRING), r'[^0-9]', '') AS doc
        FROM `capable-arbor-209819.reporte_centrales_riesgo.report_data_20261031` WHERE Reportar IS NOT NULL),
pag AS (SELECT DISTINCT Contacto__c AS cid FROM `capable-arbor-209819.Tablas_Reporteria.Clientes_pagare`),
fal AS (SELECT DISTINCT REGEXP_REPLACE(CAST(IDENTIFICACION AS STRING), r'[^0-9]', '') AS doc
        FROM `capable-arbor-209819.modelo_datos_QNT.maestra_clientes` WHERE CAST(FALLECIDO AS STRING) = '1'),
fra AS (SELECT DISTINCT REGEXP_REPLACE(CAST(IDENTIFICACION AS STRING), r'[^0-9]', '') AS doc
        FROM `capable-arbor-209819.ML_conjunto_datos.Valoraciones_acumuladas` WHERE CAST(Fraude AS STRING) = '1')
SELECT de.cid AS Contacto__c
FROM de
WHERE (de.doc IN (SELECT doc FROM cen) OR de.cid IN (SELECT cid FROM pag WHERE cid IS NOT NULL))
  AND de.doc NOT IN (SELECT doc FROM fal WHERE doc IS NOT NULL)
  AND de.doc NOT IN (SELECT doc FROM fra WHERE doc IS NOT NULL)
ORDER BY 1
