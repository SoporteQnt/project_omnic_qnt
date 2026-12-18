-- VOLUNTAD DE PAGO DEL AÑO, SIN CONTACTO ESTE MES — (jcdelgadillo 11/12/2026, comando /bases; primer pedido: 5.000 de RBK).
-- Parametros: @desde, @hasta (DATE) = meses que se miran (11/12: 2026-01-01 a 2026-11-30, el año sin diciembre).
-- Quienes: en algun mes entre @desde y @hasta, el ULTIMO contacto efectivo del mes (qnt_GestionOportunidad, CLIENTE
--   CONTACTADO, sin web/FB/IG) quedo con resultado «En negociacion con voluntad de pago» (regla de voluntad del 08/12).
-- Salen: contacto efectivo desde el 1.o del mes en curso (gestiones o intradia), «Otras prioridades» este mes (mejor
--   gestion del mes del intradia o alguna gestion con esa explicacion), acuerdo no anulado o pago desde el 1.o del mes,
--   y quien tiene HOY su ultimo acuerdo abierto (VIGENTE, PENDIENTE APROBACION, GENERADO): esos son de Recaudo/Caidos.
-- Orden: el ultimo contacto efectivo mas antiguo primero.
-- Una fila por cliente. Exclusiones estandar (incluye contactados hoy), operacion, telefono y formato los pone bases.py.
WITH g AS (
  SELECT ID_ContactoSalesforce AS Contacto__c, DATE(ges_fechaGestion) AS f, ges_resultadoDetalle AS res
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE DATE(ges_fechaGestion) BETWEEN @desde AND @hasta
    AND UPPER(ges_estadoContacto) IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO')
    AND UPPER(IFNULL(ges_canal, '')) NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM') AND IFNULL(ID_ContactoSalesforce, '') != ''
  QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_ContactoSalesforce, DATE_TRUNC(DATE(ges_fechaGestion), MONTH)
                             ORDER BY ges_fechaGestion DESC) = 1
),
v AS (
  SELECT Contacto__c, COUNT(*) AS Meses_con_voluntad, MAX(f) AS Fecha_ultima_voluntad
  FROM g WHERE UPPER(IFNULL(res, '')) LIKE '%VOLUNTAD DE PAGO%' GROUP BY 1
),
mes AS (
  SELECT ID_ContactoSalesforce AS Contacto__c,
    LOGICAL_OR(UPPER(ges_estadoContacto) IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO')
               AND UPPER(IFNULL(ges_canal, '')) NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM')) AS contacto,
    LOGICAL_OR(UPPER(IFNULL(ges_explicacion, '')) LIKE 'OTRAS PRIORIDADES%') AS op
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE DATE(ges_fechaGestion) >= DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH) GROUP BY 1
),
i AS (
  SELECT * FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
au AS (
  SELECT Contacto__c, Estado__c, Fecha_Acuerdo_de_Pago FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND IFNULL(Contacto__c, '') != ''
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Fecha_Acuerdo_de_Pago DESC) = 1
),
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
SELECT v.Contacto__c, v.Meses_con_voluntad, v.Fecha_ultima_voluntad,
  DATE(i.Fecha_Ultimo_contacto) AS Fecha_ultimo_contacto, i.Canal_Ult_Contacto AS Canal_ultimo_contacto,
  i.localizado_historico AS Estado_contacto_hoy
FROM v
JOIN i USING (Contacto__c)
LEFT JOIN mes USING (Contacto__c) LEFT JOIN au USING (Contacto__c)
LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c)
WHERE NOT IFNULL(mes.contacto, FALSE)
  AND IFNULL(DATE(i.Fecha_Ultimo_contacto) < DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH), TRUE)
  AND NOT IFNULL(mes.op, FALSE) AND UPPER(IFNULL(i.Explicacion__c_mejor_gestion_mes, '')) NOT LIKE 'OTRAS PRIORIDADES%'
  AND acu.Contacto__c IS NULL AND pag.Contacto__c IS NULL
  AND IFNULL(SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE)
             < DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH), TRUE)
  AND UPPER(IFNULL(au.Estado__c, '')) NOT IN ('VIGENTE', 'PENDIENTE APROBACION', 'GENERADO')
