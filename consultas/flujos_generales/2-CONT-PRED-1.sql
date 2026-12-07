-- FLUJOS GENERALES · 7:00 · CONT — Localizados sin acuerdo ni pago en 30 días, el contacto más reciente primero. Máx. 3.000 por operador.
-- Campaña: {OP}-CONT-PRED-1. Marcador › Enviar › «Una campaña por operación» (solo Predictivo): el {OP} lo cambia Omnic por DIG, RBK, JUD, REC, MAN o el operador en Satélites.
--   Predictivo 3 líneas, 08:00. Sin probar en BigQuery: validar con el prompt antes de cargar.
-- Todas las consultas de las 7:00 comparten el bloque «base» (reparto por prioridad); solo cambia el WHERE final.
-- Omnic pone además: filtro de cartera, tutelas, lista negra y duplicados.
WITH i AS (
  SELECT * FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
-- Renuentes: no se llaman (rodri 06/12/2026). Mejor gestión RENUENTE este mes (intradía) o el mes pasado (cierre).
ren AS (
  SELECT Contacto__c FROM i WHERE UPPER(IFNULL(Resultado_Detalle__c_mejor_gestion_mes, '')) LIKE '%RENUENTE%'
  UNION DISTINCT
  SELECT Contacto__c FROM `capable-arbor-209819.Tablas_Mensuales.Campanas_intradia_*`
  WHERE _TABLE_SUFFIX = FORMAT_DATE('%Y_%m', DATE_SUB(DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH), INTERVAL 1 MONTH))
    AND UPPER(IFNULL(Resultado_Detalle__c_mejor_gestion_mes, '')) LIKE '%RENUENTE%'
),
-- Acuerdo (no anulado) o pago en los últimos 30 días: no entran a contacto/perdidos/no localizados.
acu AS (
  SELECT DISTINCT Contacto__c FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO')
    AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC'
    AND Fecha_Acuerdo_de_Pago >= DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 30 DAY)
),
pag AS (
  SELECT DISTINCT Contacto__c FROM (
    SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND SAFE_CAST(Valor_Pago__c AS FLOAT64) > 0
    AND SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) >= DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 30 DAY)
),
-- Caídos NUEVOS de los últimos 7 días (lógica oficial de consultas/catalogo/caidos.sql, sin días de gracia).
ult AS (
  SELECT Id, Contacto__c, UPPER(IFNULL(Estado__c, '')) AS est
  FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC'
    AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO PROPUESTA')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Fecha_Acuerdo_de_Pago DESC, CreatedDate DESC) = 1
),
a AS (
  SELECT s.Id, s.Contacto__c,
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
  SELECT a.Id, SUM(p.v) AS pagado FROM a JOIN pagos p ON p.Contacto__c = a.Contacto__c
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
cai AS (
  SELECT a.Contacto__c, MIN(cum.f_k) AS f_caida
  FROM cum JOIN a USING (Id) LEFT JOIN pt USING (Id)
  WHERE cum.f_k <= DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 1 DAY) AND IFNULL(pt.pagado, 0) < cum.esperado - 1000
  GROUP BY 1
  HAVING MIN(cum.f_k) >= DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 7 DAY)
),
-- Un cliente, un flujo: caídos → contacto → perdidos → no localizados.
base AS (
  SELECT i.Contacto__c, i.Operado_Por__c, IFNULL(i.Saldo_Capital_cliente, 0) AS saldo,
    i.localizado_historico AS estado, DATE(i.Fecha_Ultimo_contacto) AS f_ult_contacto, cai.f_caida,
    CASE
      WHEN cai.Contacto__c IS NOT NULL THEN 'CAID'
      WHEN acu.Contacto__c IS NOT NULL OR pag.Contacto__c IS NOT NULL THEN NULL
      WHEN i.localizado_historico = 'LOCALIZADO' THEN 'CONT'
      WHEN i.localizado_historico = 'PERDIDO'
           AND DATE_DIFF(CURRENT_DATE('America/Bogota'), DATE(i.Fecha_Ultimo_contacto), MONTH) <= 12 THEN 'PERD-REC'
      WHEN i.localizado_historico = 'PERDIDO' THEN 'PERD-ANT'
      WHEN i.localizado_historico = 'NO_LOCALIZADO' THEN 'NOLOC'
    END AS flujo
  FROM i
  LEFT JOIN cai USING (Contacto__c) LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c)
  LEFT JOIN ren USING (Contacto__c)
  WHERE ren.Contacto__c IS NULL
    AND IFNULL(i.Saldo_Capital_cliente, 0) > 0
    AND IFNULL(i.Altura_mora, 0) != -99
    AND UPPER(IFNULL(i.Operado_Por__c, '')) NOT IN ('PAZ_SALVO', 'GRADUADOS', 'QNT_FALLECIDOS',
        'QNT_OPERADOR_ESPECIAL', 'VENTAS_TERCEROSJUD', '')
    AND NOT STARTS_WITH(UPPER(i.Operado_Por__c), 'MORACERO')
    AND IFNULL(DATE(i.Fecha_Ultimo_contacto), DATE '1900-01-01') < CURRENT_DATE('America/Bogota')   -- contactados hoy fuera
)
SELECT b.Contacto__c,
       t.h1 AS tel1,
       t.h2 AS tel2,
       b.Operado_Por__c,
       b.saldo,
       b.estado,
       b.f_ult_contacto,
       'CONT' AS flujo
FROM base b
JOIN `capable-arbor-209819.Temporal.Omnic_Telefonos_Cliente` t ON t.cli = b.Contacto__c
WHERE b.flujo = 'CONT'
  AND t.h1 IS NOT NULL
  AND MOD(ABS(FARM_FINGERPRINT(CONCAT(b.Contacto__c, 'CONT'))), 100) >= 10   -- 10 % de control fuera (huella fija)
QUALIFY ROW_NUMBER() OVER (PARTITION BY b.Operado_Por__c ORDER BY b.f_ult_contacto DESC, b.saldo DESC) <= 3000
ORDER BY b.f_ult_contacto DESC, b.saldo DESC
