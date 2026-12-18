-- CONTACTADOS LOS DOS MESES ANTERIORES SIN CONTACTO ESTE MES — (bcrodriguez 11/12/2026, comando /bases).
-- Parametros: @desde (DATE) = 1.o del mes ACTUAL; @hasta no se usa.
-- Quienes: contacto efectivo (Temporal.Contacto_Foto_Diaria, un dia por fila) en el mes anterior Y en el de antes
--   (p. ej. noviembre y octubre), y ningun contacto efectivo desde @desde (foto + intradia de hoy).
--   Minimo 2 dias con contacto en el mes anterior (los «seguros»; con 1 dia el contacto historico cae a ~31 %).
--   Sin acuerdo firmado (no anulado) ni pago desde @desde; los acuerdos mas viejos se quedan.
-- Nivel (probabilidad historica de contacto si se marca, analogo nov-2026: contacto sep y oct, nada 1-10/11, marcado 11-30/11):
--   1 = 3 o mas dias con contacto el mes anterior (~54 %) · 2 = 2 dias (~41 %).
-- Una fila por cliente. Exclusiones estandar, operacion, telefono y formato los pone bases.py.
WITH f AS (
  SELECT DISTINCT Contacto__c, Fecha_Gestion AS dia, Hora_Recomendado, Dia_Recomendado
  FROM `capable-arbor-209819.Temporal.Contacto_Foto_Diaria`
  WHERE Fecha_Gestion >= DATE_SUB(@desde, INTERVAL 2 MONTH)
),
dias AS (
  SELECT Contacto__c,
    COUNT(DISTINCT IF(dia >= DATE_SUB(@desde, INTERVAL 1 MONTH) AND dia < @desde, dia, NULL)) AS d1,
    COUNT(DISTINCT IF(dia < DATE_SUB(@desde, INTERVAL 1 MONTH), dia, NULL)) AS d2,
    COUNTIF(dia >= @desde) AS d0,
    ARRAY_AGG(STRUCT(Hora_Recomendado AS h, Dia_Recomendado AS dr) ORDER BY dia DESC LIMIT 1)[OFFSET(0)] AS rec
  FROM f GROUP BY 1
),
i AS (
  SELECT * FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
marc AS (
  SELECT TRIM(Info1) AS Contacto__c, COUNT(*) AS intentos
  FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
  WHERE Fecha >= @desde AND IFNULL(resultado, '') != 'No Marcado' AND NOT STARTS_WITH(IFNULL(resultado, ''), 'Pendiente Marcar')
  GROUP BY 1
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
)
SELECT d.Contacto__c,
  IF(d.d1 >= 3, 1, 2) AS Nivel,
  IF(d.d1 >= 3, '~54 %', '~41 %') AS Contacto_historico_si_se_marca,
  d.d1 AS Dias_contacto_mes_anterior, d.d2 AS Dias_contacto_mes_antes,
  DATE(i.Fecha_Ultimo_contacto) AS Fecha_ultimo_contacto, i.Canal_Ult_Contacto AS Canal_ultimo_contacto,
  IFNULL(m.intentos, 0) AS Intentos_marcador_este_mes,
  d.rec.h AS Hora_recomendada, d.rec.dr AS Dia_recomendado,
  i.Explicacion__c_mejor_gestion_mes AS Explicacion_mejor_gestion_mes
FROM dias d
JOIN i USING (Contacto__c)
LEFT JOIN marc m USING (Contacto__c)
LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c)
WHERE d.d1 >= 2 AND d.d2 >= 1 AND d.d0 = 0
  AND IFNULL(DATE(i.Fecha_Ultimo_contacto) < @desde, TRUE)
  AND acu.Contacto__c IS NULL AND pag.Contacto__c IS NULL
  AND IFNULL(SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) < @desde, TRUE)
