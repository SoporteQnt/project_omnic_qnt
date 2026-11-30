-- OTRAS PRIORIDADES — forma oficial (jcdelgadillo 30/11/2026; dio la base de 289 de RBK, DIGITAL, RECAUDO).
-- Parametros: @desde (DATE) = 1.o del mes ACTUAL (la mejor gestion del mes del intradia solo es del mes en curso); @hasta no se usa.
-- Quienes: la mejor gestion del mes en el intradia (Explicacion__c_mejor_gestion_mes) empieza por «Otras prioridades»
--   (en nov casi todas «Otras Prioridades - Negociación»), sin acuerdo ni pago este mes.
-- NO es «dijo otras prioridades alguna vez desde agosto» (esa lectura daba 2.329 en las mismas operaciones, 30/11):
--   si se pide esa, es otra entrada del catalogo.
-- Una fila por cliente. Las exclusiones estandar, la operacion, el telefono y el formato los pone bases.py.
WITH i AS (
  SELECT * FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
acu AS (
  SELECT DISTINCT Contacto__c FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO')
    AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC' AND Fecha_Acuerdo_de_Pago >= @desde
),
pag AS (
  SELECT DISTINCT Contacto__c FROM (
    SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND SAFE_CAST(Valor_Pago__c AS FLOAT64) > 0
    AND SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) >= @desde
)
SELECT i.Contacto__c, i.Explicacion__c_mejor_gestion_mes AS Explicacion_mejor_gestion_mes,
  i.Resultado_Detalle__c_mejor_gestion_mes AS Resultado_mejor_gestion_mes, DATE(i.Fecha_Ultimo_contacto) AS Fecha_ultimo_contacto
FROM i
LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c)
WHERE UPPER(IFNULL(i.Explicacion__c_mejor_gestion_mes, '')) LIKE 'OTRAS PRIORIDADES%'
  AND acu.Contacto__c IS NULL AND IFNULL(SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) < @desde, TRUE)
  AND pag.Contacto__c IS NULL AND IFNULL(i.Recaudo_Mes_Actual, 0) <= 0
