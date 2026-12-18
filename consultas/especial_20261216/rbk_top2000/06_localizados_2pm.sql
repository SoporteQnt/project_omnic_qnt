-- RBK: TODOS los LOCALIZADO elegibles de hoy (mismo filtro que la base DIGITAL), para armar el top 2000 (16/12/2026).
-- DIGITAL top 1000 de hoy (jcdelgadillo 16/12/2026). Se arma en corre.py: WITH base AS (<02_base_venta.sql>) + esto.
-- Pueden entrar: clientes de RBK en el intradía de hoy SIN acuerdo activo (último acuerdo vigente, pendiente
-- aprobación, generado o pagado pte pys), sin paz y salvo / PYS, sin acuerdo no anulado ni pago desde el 01/12,
-- sin recaudo del mes en el intradía; además mora -99, saldo 0 y contactados hoy salen (estándar de bases).
-- Orden: % de venta histórico (oct+nov) de su celda Estado × meses sin contacto × saldo; desempatan nuevo
-- localizado, voluntad de pago, más acuerdos previos, menor edad y menor saldo.
, tasas AS (
  SELECT IFNULL(Estado, 'NULL') AS Estado,
    CASE WHEN meses_sin_contacto IS NULL THEN 'nunca' WHEN meses_sin_contacto <= 1 THEN '0-1' WHEN meses_sin_contacto <= 3 THEN '2-3'
         WHEN meses_sin_contacto <= 6 THEN '4-6' WHEN meses_sin_contacto <= 12 THEN '7-12' ELSE '13+' END AS rec,
    CASE WHEN saldo < 3e6 THEN '<3M' WHEN saldo < 10e6 THEN '3-10M' ELSE '10M+' END AS sal,
    COUNT(*) AS clientes_hist, COUNTIF(venta) AS ventas_hist, SAFE_DIVIDE(COUNTIF(venta), COUNT(*)) AS tasa
  FROM base GROUP BY 1, 2, 3
),
i AS (
  SELECT * FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  WHERE STARTS_WITH(UPPER(Operado_Por__c), 'QNT_RBK')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
ult AS (  -- último acuerdo de cada cliente (cualquier fecha)
  SELECT Contacto__c, UPPER(Estado__c) AS est, Fecha_Acuerdo_de_Pago AS f FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND IFNULL(Contacto__c, '') != ''
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Fecha_Acuerdo_de_Pago DESC, CreatedDate DESC) = 1
),
pys AS (SELECT DISTINCT Contacto__c FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima` WHERE UPPER(IFNULL(Estado__c, '')) LIKE '%PYS%'),
acu_mes AS (
  SELECT DISTINCT Contacto__c FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO')
    AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC' AND Fecha_Acuerdo_de_Pago >= '2026-12-01'
),
pag AS (
  SELECT DISTINCT Contacto__c FROM (
    SELECT Contacto__c, Estado__c, Valor_Pago__c, IsDeleted FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
    WHERE SUBSTR(Fecha_Pago__c, 1, 10) >= '2026-12-01'
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND SAFE_CAST(Valor_Pago__c AS FLOAT64) > 0
),
hoy AS (
  SELECT DISTINCT ID_ContactoSalesforce AS Contacto__c FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE DATE(ges_fechaGestion) = CURRENT_DATE('America/Bogota') AND UPPER(ges_estadoContacto) IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO')
    AND UPPER(IFNULL(ges_canal, '')) NOT IN ('PAGINA WEB', 'PÁGINA WEB', 'FACEBOOK', 'INSTAGRAM')
),
c AS (
  SELECT i.Contacto__c, UPPER(i.Operado_Por__c) AS Operador, i.localizado_historico AS Estado,
    DATE(i.Fecha_Primer_contacto) AS Fecha_primer_contacto, DATE(i.Fecha_Ultimo_contacto) AS Fecha_ultimo_contacto,
    DATE_DIFF(DATE '2026-12-01', DATE(i.Fecha_Ultimo_contacto), MONTH) AS m_sin, DATE_DIFF(DATE '2026-12-01', DATE(i.Fecha_Primer_contacto), MONTH) AS m_pri,
    SAFE_CAST(i.Saldo_Capital_cliente AS FLOAT64) AS Saldo_capital, i.Entidad_principal AS Banco,
    SAFE_CAST(i.Edad__c AS FLOAT64) AS Edad, IFNULL(SAFE_CAST(i.numero_acuerdos AS FLOAT64), 0) AS Acuerdos_previos,
    ult.est AS Ultimo_acuerdo, ult.f AS Fecha_ultimo_acuerdo,
    i.Resultado_Detalle__c_mejor_gestion_mes AS Mejor_gestion_mes, i.Canal_Ult_Contacto AS Canal_ultimo_contacto,
    SAFE_CAST(i.pct_mejor_oferta AS FLOAT64) AS Pct_mejor_oferta, i.Hora_Recomendado,
    SAFE_CAST(i.TiempoCastigo__c AS FLOAT64) AS Meses_castigo, SAFE_CAST(i.Num_Barridos_mes AS FLOAT64) AS Barridos_mes, i.nivel_intencion_pago AS Intencion
  FROM i
  LEFT JOIN ult USING (Contacto__c) LEFT JOIN pys USING (Contacto__c) LEFT JOIN acu_mes USING (Contacto__c)
  LEFT JOIN pag USING (Contacto__c) LEFT JOIN hoy USING (Contacto__c)
  WHERE pys.Contacto__c IS NULL AND acu_mes.Contacto__c IS NULL AND pag.Contacto__c IS NULL AND hoy.Contacto__c IS NULL
    AND IFNULL(ult.est, '') NOT IN ('VIGENTE', 'PENDIENTE APROBACION', 'GENERADO', 'PAGADO PTE PYS')
    AND UPPER(IFNULL(i.Estado_Acuerdo_Pago_1, '')) NOT IN ('VIGENTE', 'PENDIENTE APROBACION', 'GENERADO', 'PAGADO PTE PYS')
    AND UPPER(IFNULL(i.Estado_Acuerdo_Pago_1, '')) NOT LIKE '%PYS%' AND UPPER(i.Operado_Por__c) != 'PAZ_SALVO'
    AND IFNULL(i.Recaudo_Mes_Actual, 0) <= 0 AND IFNULL(i.Altura_mora, 0) != -99 AND IFNULL(i.Saldo_Capital_cliente, 0) > 0
),
p AS (
  SELECT c.*,
    CASE WHEN m_sin IS NULL THEN 'nunca' WHEN m_sin <= 1 THEN '0-1' WHEN m_sin <= 3 THEN '2-3' WHEN m_sin <= 6 THEN '4-6'
         WHEN m_sin <= 12 THEN '7-12' ELSE '13+' END AS rec,
    CASE WHEN Saldo_capital < 3e6 THEN '<3M' WHEN Saldo_capital < 10e6 THEN '3-10M' ELSE '10M+' END AS sal
  FROM c
)
SELECT p.*, CONCAT(IFNULL(p.Estado, 'NULL'), ' | ', p.rec, ' | ', p.sal) AS Celda, t.clientes_hist, t.ventas_hist,
  ROUND(100 * IFNULL(t.tasa, 0), 2) AS Pct_venta_celda,
  (p.Estado = 'LOCALIZADO' AND p.m_pri <= 3) AS Nuevo_localizado,
  (UPPER(IFNULL(p.Mejor_gestion_mes, '')) LIKE '%VOLUNTAD DE PAGO%') AS Voluntad_pago,
  COUNT(*) OVER () AS Elegibles_total, COUNT(*) OVER (PARTITION BY p.Estado) AS Elegibles_estado
FROM p LEFT JOIN tasas t ON t.Estado = IFNULL(p.Estado, 'NULL') AND t.rec = p.rec AND t.sal = p.sal
WHERE p.Estado = 'LOCALIZADO'
ORDER BY IFNULL(t.tasa, 0) DESC, Nuevo_localizado DESC, Voluntad_pago DESC, p.Acuerdos_previos DESC, IFNULL(p.Edad, 99), p.Saldo_capital

