-- LOCALIZADOS — (bcrodriguez 01/12/2026, comando /bases).
-- Parametros: @desde (DATE) = 1.o del mes ACTUAL (para «acuerdo o pago del mes»); @hasta no se usa.
-- Quienes: estado de contacto de HOY en el intradia = LOCALIZADO (localizado_historico: contacto efectivo en los
--   ultimos 6 meses; la misma regla de Terminator y el Ciclo), tenga o no contacto este mes, sin acuerdo firmado este
--   mes (no anulado) ni pago este mes. Los acuerdos viejos se quedan.
-- Una fila por cliente. Las exclusiones estandar, la operacion, el telefono (contacto efectivo o el del modelo) y el
-- formato los pone bases.py.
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
  DATE(i.Fecha_Ultimo_contacto) AS Fecha_ultimo_contacto, i.Canal_Ult_Contacto AS Canal_ultimo_contacto,
  i.Resultado_Detalle__c_mejor_gestion_mes AS Resultado_mejor_gestion_mes,
  i.Explicacion__c_mejor_gestion_mes AS Explicacion_mejor_gestion_mes,
  SAFE_CAST(i.TiempoCastigo__c AS FLOAT64) AS Meses_castigo
FROM i
LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c)
WHERE i.localizado_historico = 'LOCALIZADO'
  AND acu.Contacto__c IS NULL AND IFNULL(SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) < @desde, TRUE)
  AND pag.Contacto__c IS NULL AND IFNULL(i.Recaudo_Mes_Actual, 0) <= 0
