-- VIGENTES — forma oficial (jcdelgadillo 30/11/2026; dio 243 en las 6 operaciones con cuota inicial hoy).
-- Parametros: @desde, @hasta (DATE) = rango de la fecha de la cuota inicial (por defecto los dos = hoy); @hoy.
-- bases.py NO quita a los contactados hoy en esta entrada (muchos firmaron hoy mismo).
-- Vigente = el ultimo acuerdo del cliente esta abierto (VIGENTE / PENDIENTE APROBACION / GENERADO) y su cuota inicial
--   (Fecha_Cuota_1__c) todavia no ha pasado: Fecha_Cuota_1__c >= hoy, dentro de @desde..@hasta.
-- Una fila por cliente. Las exclusiones estandar, la operacion, el telefono y el formato los pone bases.py.
WITH ult AS (
  SELECT Id, Contacto__c, UPPER(IFNULL(Estado__c, '')) AS est
  FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC'
    AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO PROPUESTA')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Fecha_Acuerdo_de_Pago DESC, CreatedDate DESC) = 1
),
a AS (
  SELECT s.Contacto__c, s.Name AS Acuerdo, UPPER(s.Estado__c) AS Estado_acuerdo,
    SAFE_CAST(SUBSTR(s.Fecha_Acuerdo_de_Pago__c, 1, 10) AS DATE) AS Fecha_firma,
    SAFE_CAST(SUBSTR(s.Fecha_Cuota_1__c, 1, 10) AS DATE) AS Fecha_cuota_inicial,
    IFNULL(SAFE_CAST(s.Vr_Cuota_1__c AS FLOAT64), 0) AS Valor_cuota_inicial,
    IFNULL(SAFE_CAST(s.Vr_Total_Acuerdo__c AS FLOAT64), 0) AS Valor_total_acuerdo
  FROM `capable-arbor-209819.SalesForce.Acuerdo_Pago__c` s
  JOIN ult ON ult.Id = s.Id AND ult.est IN ('VIGENTE', 'PENDIENTE APROBACION', 'GENERADO')
  WHERE s.Fecha_Acuerdo_de_Pago >= DATE_SUB(@desde, INTERVAL 24 MONTH)
  QUALIFY ROW_NUMBER() OVER (PARTITION BY s.Id ORDER BY s.SystemModstamp DESC, s.LastModifiedDate DESC) = 1
)
SELECT * FROM a
WHERE Fecha_cuota_inicial >= @hoy AND Fecha_cuota_inicial BETWEEN @desde AND @hasta
