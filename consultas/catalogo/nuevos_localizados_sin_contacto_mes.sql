-- NUEVOS LOCALIZADOS SIN CONTACTO ESTE MES — (jcdelgadillo 09/12/2026, comando /bases; primer pedido: RBK).
-- Parametros: @desde (DATE) = inicio de la ventana (p. ej. hoy - 90 dias); @hasta no se usa.
-- Quienes: nuevo localizado (Fecha_Primer_contacto del intradia de hoy >= @desde, hora Colombia: DATE(col))
--   cuyo ultimo contacto efectivo (Fecha_Ultimo_contacto) es ANTES del 1.o del mes en curso (sin contacto este mes).
-- Salen los que desde @desde firmaron acuerdo no anulado o pagaron (Registro_Pago__c); acuerdos mas viejos se quedan.
-- Una fila por cliente. Exclusiones estandar (incluye contactados hoy), operacion, telefono y formato los pone bases.py.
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
SELECT i.Contacto__c,
  DATE(i.Fecha_Primer_contacto) AS Fecha_primer_contacto, DATE(i.Fecha_Ultimo_contacto) AS Fecha_ultimo_contacto,
  i.Canal_Ult_Contacto AS Canal_ultimo_contacto, i.localizado_historico AS Estado_contacto_hoy,
  i.Explicacion__c_mejor_gestion_mes AS Explicacion_mejor_gestion_mes
FROM i
LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c)
WHERE acu.Contacto__c IS NULL AND pag.Contacto__c IS NULL
  AND IFNULL(SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) < @desde, TRUE)
  AND DATE(i.Fecha_Primer_contacto) >= @desde
  AND IFNULL(DATE(i.Fecha_Ultimo_contacto) < DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH), TRUE)
