-- CAIDOS — forma oficial (jcdelgadillo 30/11/2026; dio la base de 152 de RBK, DIGITAL, RECAUDO del 01 al 28/11).
-- Parametros: @desde, @hasta (DATE). Por defecto: 1.o del mes y ayer.
-- Caido = el ultimo acuerdo abierto (VIGENTE / PENDIENTE APROBACION / GENERADO) tenia una fecha de pago y no se pago completa.
--   Sin dias de gracia: fecha de pago ayer sin pagar = hoy ya es caido.
-- Por VALOR: lo pagado desde la firma (desde 7 dias antes, Registro_Pago__c) contra lo acordado acumulado hasta cada cuota.
-- Fecha_caida = primera cuota que lo pagado HASTA HOY no cubre; tiene que caer entre @desde y @hasta (caidos NUEVOS:
--   quien ya venia atrasado de antes no entra; en nov eran 345 mas, casi todos acuerdos VIGENTE caidos hace meses).
-- Calendario: cuota inicial en Fecha_Cuota_1__c; mensuales el Dia_Pago_Cuota_Mensual__c desde el mes siguiente
--   (asi lo hace Salesforce, 1.922 de 1.969 comprobados); numero de mensuales = CEIL((total - inicial) / mensual).
--   Contado con Vr_Cuota_1__c y Vr_Cuota_Mensual__c en 0: la cuota es Vr_Total_Acuerdo__c.
-- Nunca Recaudo_Mes_Actual (vacio 99,97 %) ni Fecha_Siguiente_Pago__c (desactualizado).
-- Una fila por cliente. Las exclusiones estandar, la operacion, el telefono y el formato los pone bases.py.
WITH ult AS (
  SELECT Id, Contacto__c, UPPER(IFNULL(Estado__c, '')) AS est
  FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC'
    AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO PROPUESTA')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Fecha_Acuerdo_de_Pago DESC, CreatedDate DESC) = 1
),
a AS (
  SELECT s.Id, s.Name AS acuerdo, s.Contacto__c, UPPER(s.Estado__c) AS estado,
    SAFE_CAST(SUBSTR(s.Fecha_Acuerdo_de_Pago__c, 1, 10) AS DATE) AS f_firma,
    SAFE_CAST(SUBSTR(s.Fecha_Cuota_1__c, 1, 10) AS DATE) AS f_c1,
    SAFE_CAST(SAFE_CAST(s.Dia_Pago_Cuota_Mensual__c AS FLOAT64) AS INT64) AS dia,
    IFNULL(SAFE_CAST(s.Vr_Cuota_1__c AS FLOAT64), 0) AS v_c1,
    IFNULL(SAFE_CAST(s.Vr_Cuota_Mensual__c AS FLOAT64), 0) AS v_mes,
    IFNULL(SAFE_CAST(s.Vr_Total_Acuerdo__c AS FLOAT64), 0) AS v_total
  FROM `capable-arbor-209819.SalesForce.Acuerdo_Pago__c` s
  JOIN ult ON ult.Id = s.Id AND ult.est IN ('VIGENTE', 'PENDIENTE APROBACION', 'GENERADO')
  WHERE s.Fecha_Acuerdo_de_Pago >= '2015-01-01'
  QUALIFY ROW_NUMBER() OVER (PARTITION BY s.Id ORDER BY s.SystemModstamp DESC, s.LastModifiedDate DESC) = 1
),
pagos AS (
  SELECT Contacto__c, SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) AS f, SAFE_CAST(Valor_Pago__c AS FLOAT64) AS v
  FROM (SELECT * FROM `capable-arbor-209819.SalesForce.Registro_Pago__c` WHERE Contacto__c IN (SELECT Contacto__c FROM a)
        QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND SAFE_CAST(Valor_Pago__c AS FLOAT64) > 0
),
pt AS (
  SELECT a.Id, SUM(p.v) AS pagado, MAX(p.f) AS f_ult_pago
  FROM a JOIN pagos p ON p.Contacto__c = a.Contacto__c
  WHERE p.f >= DATE_SUB(a.f_firma, INTERVAL 7 DAY) GROUP BY 1
),
cuotas AS (
  SELECT a.Id, k,
    IF(k = 0, a.f_c1, IF(a.dia IS NULL, DATE_ADD(a.f_c1, INTERVAL k MONTH),
       DATE_ADD(DATE_TRUNC(DATE_ADD(a.f_c1, INTERVAL k MONTH), MONTH),
                INTERVAL LEAST(a.dia, EXTRACT(DAY FROM LAST_DAY(DATE_ADD(a.f_c1, INTERVAL k MONTH)))) - 1 DAY))) AS f_k,
    IF(k = 0, CASE WHEN a.v_c1 > 0 THEN a.v_c1 WHEN a.v_mes > 0 THEN a.v_mes ELSE a.v_total END, a.v_mes) AS v_k
  FROM a, UNNEST(GENERATE_ARRAY(0, IF(a.v_mes > 0,
      LEAST(120, CAST(CEIL(GREATEST(a.v_total - IF(a.v_c1 > 0, a.v_c1, a.v_mes), 0) / a.v_mes) AS INT64)), 0))) AS k
  WHERE a.f_c1 IS NOT NULL
),
cum AS (SELECT Id, k, f_k, SUM(v_k) OVER (PARTITION BY Id ORDER BY k) AS esperado FROM cuotas),
caida AS (
  SELECT cum.Id, MIN(cum.f_k) AS f_caida, MIN(cum.k) AS k_caida, MAX(cum.esperado) AS esperado
  FROM cum LEFT JOIN pt USING (Id)
  WHERE cum.f_k <= @hasta AND IFNULL(pt.pagado, 0) < cum.esperado - 1000
  GROUP BY 1
)
SELECT a.Contacto__c, a.acuerdo AS Acuerdo, a.estado AS Estado_acuerdo, a.f_firma AS Fecha_firma, a.v_total AS Valor_acuerdo,
  ca.f_caida AS Fecha_caida, IF(ca.k_caida = 0, 'Cuota inicial', 'Cuota mensual') AS Cuota_incumplida,
  ca.esperado AS Debia_llevar_pagado, IFNULL(pt.pagado, 0) AS Pagado_desde_firma,
  ca.esperado - IFNULL(pt.pagado, 0) AS Falta_por_pagar, pt.f_ult_pago AS Fecha_ultimo_pago
FROM a JOIN caida ca ON ca.Id = a.Id LEFT JOIN pt ON pt.Id = a.Id
WHERE ca.f_caida BETWEEN @desde AND @hasta
