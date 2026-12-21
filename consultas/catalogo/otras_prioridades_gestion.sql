-- OTRAS PRIORIDADES EN LAS GESTIONES (jcdelgadillo 10/12/2026).
-- Parametros: @desde, @hasta = ventana de gestiones (por defecto ultimas 2 semanas: hoy - 14 dias .. hoy).
-- Quienes: al menos una gestion (MySql.qnt_GestionOportunidad) entre @desde y @hasta cuya explicacion empieza por
--   «Otras prioridades», sin acuerdo (no anulado) ni pago desde el 1.o del mes en curso.
-- Diferencia con `otras_prioridades`: esa mira la MEJOR gestion del mes en el intradia (solo el mes en curso);
--   esta mira cualquier gestion de la ventana, aunque cruce de mes.
-- Una fila por cliente. Las exclusiones estandar, la operacion, el telefono y el formato los pone bases.py.
WITH op AS (
  SELECT ID_ContactoSalesforce AS Contacto__c, COUNT(*) AS Gestiones_OP, DATE(MAX(ges_fechaGestion)) AS Fecha_ultima_OP,
         ARRAY_AGG(ges_explicacion ORDER BY ges_fechaGestion DESC LIMIT 1)[OFFSET(0)] AS Explicacion_ultima_OP
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE ges_fechaGestion >= DATETIME(@desde) AND ges_fechaGestion < DATETIME(DATE_ADD(@hasta, INTERVAL 1 DAY))
    AND UPPER(TRIM(IFNULL(ges_explicacion, ''))) LIKE 'OTRAS PRIORIDADES%'
    AND ID_ContactoSalesforce IS NOT NULL
  GROUP BY 1
),
mes AS (SELECT DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH) AS ini),
acu AS (
  SELECT DISTINCT Contacto__c FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`, mes
  WHERE NOT IFNULL(IsDeleted, FALSE) AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO')
    AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC' AND Fecha_Acuerdo_de_Pago >= mes.ini
),
pag AS (
  SELECT DISTINCT Contacto__c FROM (
    SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1), mes
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND SAFE_CAST(Valor_Pago__c AS FLOAT64) > 0
    AND SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) >= mes.ini
),
i AS (
  SELECT Contacto__c, Fecha_Acuerdo_de_Pago__c_1, Fecha_Ultimo_contacto FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
)
SELECT op.Contacto__c, op.Gestiones_OP, op.Fecha_ultima_OP, op.Explicacion_ultima_OP,
  DATE(i.Fecha_Ultimo_contacto) AS Fecha_ultimo_contacto
FROM op
CROSS JOIN mes
LEFT JOIN i USING (Contacto__c) LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c)
WHERE acu.Contacto__c IS NULL AND pag.Contacto__c IS NULL
  AND IFNULL(SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) < mes.ini, TRUE)
