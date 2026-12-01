-- RENUENTES — forma oficial (jcdelgadillo 30/11/2026).
-- Parametros: @desde, @hasta (DATE) = el mes que se mira (p. ej. 2026-08-01 y 2026-08-31).
-- Renuente = la MEJOR gestion de ese mes (cierre del intradia Tablas_Mensuales.Campanas_intradia_AAAA_MM, mes de @desde)
--   tiene Resultado_Detalle__c con RENUENTE. Solo RENUENTE: «No interesado» no cuenta.
-- Salen los que despues del mes (> @hasta) firmaron acuerdo no anulado o pagaron (Registro_Pago__c).
-- La operacion es la de HOY (intradia), la pone bases.py con las exclusiones estandar, el telefono y el formato.
WITH m AS (
  SELECT Contacto__c, Resultado_Detalle__c_mejor_gestion_mes AS Resultado_mejor_gestion_mes,
    Explicacion__c_mejor_gestion_mes AS Explicacion_mejor_gestion_mes,
    DATE(Fecha_mejor_gestion_mes) AS Fecha_mejor_gestion_mes, Operado_Por__c AS Operador_en_el_mes
  FROM `capable-arbor-209819.Tablas_Mensuales.Campanas_intradia_*`
  WHERE _TABLE_SUFFIX = FORMAT_DATE('%Y_%m', @desde)
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Fecha_mejor_gestion_mes DESC) = 1
),
acu AS (
  SELECT DISTINCT Contacto__c FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO')
    AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC' AND Fecha_Acuerdo_de_Pago > @hasta
),
pag AS (
  SELECT DISTINCT Contacto__c FROM (
    SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND SAFE_CAST(Valor_Pago__c AS FLOAT64) > 0
    AND SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) > @hasta
)
SELECT m.* FROM m
LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c)
WHERE UPPER(IFNULL(m.Resultado_mejor_gestion_mes, '')) LIKE '%RENUENTE%'
  AND acu.Contacto__c IS NULL AND pag.Contacto__c IS NULL
