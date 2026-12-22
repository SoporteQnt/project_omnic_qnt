-- OTRAS PRIORIDADES DE LOS ULTIMOS MESES — (bcrodriguez 15/12/2026, comando /bases; primer pedido: COBRO, 6 meses).
-- Parametros: @desde (DATE) = 1.o del primer mes de la ventana (p. ej. 2026-06-01 para 6 meses); @hasta no se usa.
-- Quienes: su MEJOR gestion del mes fue «Otras prioridades» en algun cierre mensual (Tablas_Mensuales.Campanas_intradia_AAAA_MM)
--   desde el mes de @desde hasta el mes pasado, o en el mes en curso (intradia).
-- Salen los que firmaron acuerdo no anulado o pagaron ESTE MES; acuerdos y pagos mas viejos se quedan (regla por defecto de bcrodriguez).
-- Columnas: mes de la ultima OP y en cuantos meses salio OP.
-- Una fila por cliente. Exclusiones estandar (incluye contactados hoy), operacion, telefono y formato los pone bases.py.
WITH i AS (
  SELECT * FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
op AS (
  SELECT Contacto__c, _TABLE_SUFFIX AS mes
  FROM `capable-arbor-209819.Tablas_Mensuales.Campanas_intradia_*`
  WHERE LENGTH(_TABLE_SUFFIX) = 7
    AND _TABLE_SUFFIX BETWEEN FORMAT_DATE('%Y_%m', @desde)
                          AND FORMAT_DATE('%Y_%m', DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 1 MONTH))
    AND UPPER(IFNULL(Explicacion__c_mejor_gestion_mes, '')) LIKE 'OTRAS PRIORIDADES%'
  UNION ALL
  SELECT Contacto__c, FORMAT_DATE('%Y_%m', CURRENT_DATE('America/Bogota')) FROM i
  WHERE UPPER(IFNULL(Explicacion__c_mejor_gestion_mes, '')) LIKE 'OTRAS PRIORIDADES%'
),
opc AS (SELECT Contacto__c, MAX(mes) AS Mes_ultima_OP, COUNT(DISTINCT mes) AS Meses_con_OP FROM op GROUP BY 1),
acu AS (
  SELECT DISTINCT Contacto__c FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO')
    AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC'
    AND Fecha_Acuerdo_de_Pago >= DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH)
),
pag AS (
  SELECT DISTINCT Contacto__c FROM (
    SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND SAFE_CAST(Valor_Pago__c AS FLOAT64) > 0
    AND SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) >= DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH)
)
SELECT i.Contacto__c, opc.Mes_ultima_OP, opc.Meses_con_OP,
  DATE(i.Fecha_Ultimo_contacto) AS Fecha_ultimo_contacto, i.Canal_Ult_Contacto AS Canal_ultimo_contacto,
  i.localizado_historico AS Estado_contacto_hoy, i.Explicacion__c_mejor_gestion_mes AS Explicacion_mejor_gestion_mes
FROM opc JOIN i USING (Contacto__c)
LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c)
WHERE acu.Contacto__c IS NULL AND pag.Contacto__c IS NULL
  AND IFNULL(SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) < DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH), TRUE)
