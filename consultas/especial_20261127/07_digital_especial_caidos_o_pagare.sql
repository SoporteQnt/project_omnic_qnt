-- DIGITAL_ESPECIAL que firmaron acuerdos y los dejaron caer O con pagaré en custodia, sin fallecidos ni fraude.
-- Acuerdo caído = q_acuerdos_caidos_totales > 0 en Operacion_Analitica.m_feature_store.
-- Lista de Contacto__c para la base SMS Infobip (traer_hoy.py --ids + armar_sms.py --una, con exclusiones).
-- 27/11/2026: 38.473 clientes -> 36.481 en la base (2.218 quitados con motivo; 3.529 cumplen las dos condiciones).
WITH de AS (
  SELECT i.Contacto__c AS cid, REGEXP_REPLACE(CAST(m.ID_Cliente__c AS STRING), r'[^0-9]', '') AS doc
  FROM `capable-arbor-209819.Campanas.Campanas_intradia` i
  LEFT JOIN (SELECT Contacto__c, ANY_VALUE(ID_Cliente__c) AS ID_Cliente__c
             FROM `capable-arbor-209819.Tablas_Reporteria.maestra_clientes` GROUP BY 1) m USING (Contacto__c)
  WHERE i.Operado_Por__c = 'DIGITAL_ESPECIAL'
),
cai AS (SELECT DISTINCT Contacto__c AS cid FROM `capable-arbor-209819.Operacion_Analitica.m_feature_store` WHERE q_acuerdos_caidos_totales > 0),
pag AS (SELECT DISTINCT Contacto__c AS cid FROM `capable-arbor-209819.Tablas_Reporteria.Clientes_pagare` WHERE Contacto__c IS NOT NULL),
fal AS (SELECT DISTINCT REGEXP_REPLACE(CAST(IDENTIFICACION AS STRING), r'[^0-9]', '') AS doc
        FROM `capable-arbor-209819.modelo_datos_QNT.maestra_clientes` WHERE CAST(FALLECIDO AS STRING) = '1'),
fra AS (SELECT DISTINCT REGEXP_REPLACE(CAST(IDENTIFICACION AS STRING), r'[^0-9]', '') AS doc
        FROM `capable-arbor-209819.ML_conjunto_datos.Valoraciones_acumuladas` WHERE CAST(Fraude AS STRING) = '1')
SELECT de.cid AS Contacto__c,
  IF(de.cid IN (SELECT cid FROM cai), 'SI', 'NO') AS acuerdo_caido,
  IF(de.cid IN (SELECT cid FROM pag), 'SI', 'NO') AS tiene_pagare
FROM de
WHERE (de.cid IN (SELECT cid FROM cai) OR de.cid IN (SELECT cid FROM pag))
  AND NOT IFNULL(de.doc IN (SELECT doc FROM fal WHERE doc IS NOT NULL), FALSE)
  AND NOT IFNULL(de.doc IN (SELECT doc FROM fra WHERE doc IS NOT NULL), FALSE)
ORDER BY 1
