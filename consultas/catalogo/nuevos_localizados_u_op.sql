-- NUEVOS LOCALIZADOS U OTRAS PRIORIDADES — (jcdelgadillo 02/12/2026, comando /bases; primer pedido: CyC).
-- Parametros: @desde (DATE) = inicio de la ventana (p. ej. hoy - 90 dias); @hasta no se usa (hasta hoy).
-- Quienes (cualquiera de las dos):
--   * Nuevo localizado: Fecha_Primer_contacto del intradia de hoy >= @desde (hora Colombia: DATE(col)).
--   * Otras prioridades: su MEJOR gestion del mes fue «Otras prioridades» en algun cierre mensual
--     (Tablas_Mensuales.Campanas_intradia_AAAA_MM) desde el mes de @desde hasta el mes pasado, o en el mes en curso (intradia).
-- Salen los que desde @desde firmaron acuerdo no anulado o pagaron (Registro_Pago__c); acuerdos mas viejos se quedan.
-- Una fila por cliente. Exclusiones estandar (incluye contactados hoy), operacion, telefono y formato los pone bases.py.
WITH i AS (
  SELECT * FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
op_cierres AS (
  SELECT Contacto__c, MAX(_TABLE_SUFFIX) AS mes
  FROM `capable-arbor-209819.Tablas_Mensuales.Campanas_intradia_*`
  WHERE LENGTH(_TABLE_SUFFIX) = 7
    AND _TABLE_SUFFIX BETWEEN FORMAT_DATE('%Y_%m', @desde)
                          AND FORMAT_DATE('%Y_%m', DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 1 MONTH))
    AND UPPER(IFNULL(Explicacion__c_mejor_gestion_mes, '')) LIKE 'OTRAS PRIORIDADES%'
  GROUP BY Contacto__c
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
),
b AS (
  SELECT i.Contacto__c,
    DATE(i.Fecha_Primer_contacto) >= @desde AS es_nuevo_localizado,
    (oc.Contacto__c IS NOT NULL OR UPPER(IFNULL(i.Explicacion__c_mejor_gestion_mes, '')) LIKE 'OTRAS PRIORIDADES%') AS es_otras_prioridades,
    IF(UPPER(IFNULL(i.Explicacion__c_mejor_gestion_mes, '')) LIKE 'OTRAS PRIORIDADES%', FORMAT_DATE('%Y_%m', CURRENT_DATE('America/Bogota')), oc.mes) AS Mes_ultima_OP,
    DATE(i.Fecha_Primer_contacto) AS Fecha_primer_contacto, DATE(i.Fecha_Ultimo_contacto) AS Fecha_ultimo_contacto,
    i.Canal_Ult_Contacto AS Canal_ultimo_contacto, i.localizado_historico AS Estado_contacto_hoy,
    i.Explicacion__c_mejor_gestion_mes AS Explicacion_mejor_gestion_mes
  FROM i
  LEFT JOIN op_cierres oc USING (Contacto__c)
  LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c)
  WHERE acu.Contacto__c IS NULL AND pag.Contacto__c IS NULL
    AND IFNULL(SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) < @desde, TRUE)
)
SELECT Contacto__c,
  CASE WHEN es_nuevo_localizado AND es_otras_prioridades THEN 'AMBOS'
       WHEN es_nuevo_localizado THEN 'NUEVO LOCALIZADO' ELSE 'OTRAS PRIORIDADES' END AS Motivo,
  Fecha_primer_contacto, Mes_ultima_OP, Fecha_ultimo_contacto, Canal_ultimo_contacto, Estado_contacto_hoy,
  Explicacion_mejor_gestion_mes
FROM b
WHERE IFNULL(es_nuevo_localizado, FALSE) OR es_otras_prioridades
