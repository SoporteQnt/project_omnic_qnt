-- OTRAS PRIORIDADES — forma oficial (jcdelgadillo 30/11/2026; dio la base de 289 de RBK, DIGITAL, RECAUDO).
-- Parametros: @desde (DATE) = 1.o del mes ACTUAL (la mejor gestion del mes del intradia solo es del mes en curso); @hasta no se usa.
-- Quienes: la mejor gestion del mes en el intradia (Explicacion__c_mejor_gestion_mes) empieza por «Otras prioridades»
--   (en nov casi todas «Otras Prioridades - Negociación»), sin acuerdo ni pago este mes.
-- NO es «dijo otras prioridades alguna vez desde agosto» (esa lectura daba 2.329 en las mismas operaciones, 30/11):
--   si se pide esa, es otra entrada del catalogo.
-- Columnas de la gestion OP (14/12/2026): observacion y agente de la ultima gestion del mes con explicacion
--   «Otras prioridades» (MySql.qnt_GestionOportunidad); solo detalle, no cambia quien entra.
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
),
ges AS (
  SELECT ID_ContactoSalesforce AS Contacto__c,
    ARRAY_AGG(STRUCT(DATETIME(ges_fechaGestion) AS f, ges_observacion AS obs,
      COALESCE(NULLIF(TRIM(ges_userRbkName), ''), NULLIF(TRIM(ges_creadoPor), '')) AS agente, ges_canal AS canal)
      ORDER BY ges_fechaGestion DESC LIMIT 1)[OFFSET(0)] AS g
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE ges_fechaGestion >= DATETIME(@desde) AND UPPER(TRIM(IFNULL(ges_explicacion, ''))) LIKE 'OTRAS PRIORIDADES%'
    AND ID_ContactoSalesforce IS NOT NULL
  GROUP BY 1
)
SELECT i.Contacto__c, i.Explicacion__c_mejor_gestion_mes AS Explicacion_mejor_gestion_mes,
  i.Resultado_Detalle__c_mejor_gestion_mes AS Resultado_mejor_gestion_mes, DATE(i.Fecha_Ultimo_contacto) AS Fecha_ultimo_contacto,
  ges.g.f AS Fecha_gestion_OP, ges.g.agente AS Agente_gestion_OP, ges.g.canal AS Canal_gestion_OP,
  ges.g.obs AS Observacion_gestion_OP
FROM i
LEFT JOIN ges USING (Contacto__c)
LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c)
WHERE UPPER(IFNULL(i.Explicacion__c_mejor_gestion_mes, '')) LIKE 'OTRAS PRIORIDADES%'
  AND acu.Contacto__c IS NULL AND IFNULL(SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) < @desde, TRUE)
  AND pag.Contacto__c IS NULL AND IFNULL(i.Recaudo_Mes_Actual, 0) <= 0
