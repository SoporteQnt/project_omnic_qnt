-- ESCAINET — pedido bcrodriguez 16/12/2026 (comando /bases). Una sola base, intercalada.
-- Parametros: @desde (DATE) = 1.o del mes actual; @hasta no se usa.
-- Quienes:
--   Grupo «Ultima semana»: contacto efectivo (Temporal.Contacto_Foto_Diaria) en los ultimos 8 dias de alguno de los 6 meses
--     anteriores (p. ej. 23-30/11, 24-31/10). Tenga o no contacto este mes.
--   Grupo «Negociacion»: alguna gestion desde @desde con explicacion «Otras Prioridades - Negociacion».
--   Si esta en los dos, va como Negociacion. Salen acuerdo no anulado o pago desde @desde; acuerdos viejos se quedan.
-- Mantenimiento: solo MANTENIMIENTO-ESP-QNT y MANTENIMIENTO-QNT-MORAS-ALTAS (bcrodriguez 16/12: MANTENIMIENTO-QNT y _DIGITAL no se suben).
-- Orden: se intercalan 1 y 1 (Orden_intercalado); dentro de cada grupo, el contacto mas reciente primero.
WITH f AS (
  SELECT Contacto__c, MAX(Fecha_Gestion) AS ult, COUNT(DISTINCT Fecha_Gestion) AS dias
  FROM `capable-arbor-209819.Temporal.Contacto_Foto_Diaria`
  WHERE Fecha_Gestion >= DATE_SUB(@desde, INTERVAL 6 MONTH) AND Fecha_Gestion < @desde
    AND Fecha_Gestion >= DATE_SUB(LAST_DAY(Fecha_Gestion), INTERVAL 7 DAY)
  GROUP BY 1
),
n AS (
  SELECT ID_ContactoSalesforce AS Contacto__c, MAX(DATETIME(ges_fechaGestion)) AS ult
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE DATE(ges_fechaGestion) >= @desde AND REGEXP_CONTAINS(UPPER(IFNULL(ges_explicacion, '')), r'NEGOCI')
  GROUP BY 1
),
u AS (
  SELECT Contacto__c, 'NEGOCIACION' AS Grupo, DATE(ult) AS Fecha_referencia, CAST(NULL AS INT64) AS Dias_ultima_semana FROM n
  UNION ALL
  SELECT f.Contacto__c, 'ULTIMA SEMANA', f.ult, f.dias FROM f LEFT JOIN n USING (Contacto__c) WHERE n.Contacto__c IS NULL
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
i AS (
  SELECT Contacto__c, Operado_Por__c, Fecha_Acuerdo_de_Pago__c_1 FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
)
SELECT u.Contacto__c, u.Grupo, u.Fecha_referencia, u.Dias_ultima_semana,
  ROW_NUMBER() OVER (PARTITION BY u.Grupo ORDER BY u.Fecha_referencia DESC, u.Contacto__c) * 2
    - IF(u.Grupo = 'ULTIMA SEMANA', 1, 0) AS Orden_intercalado
FROM u JOIN i USING (Contacto__c)
LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c)
WHERE acu.Contacto__c IS NULL AND pag.Contacto__c IS NULL
  AND IFNULL(i.Operado_Por__c, "") NOT IN ("MANTENIMIENTO-QNT", "MANTENIMIENTO_DIGITAL")
  AND IFNULL(SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) < @desde, TRUE)
