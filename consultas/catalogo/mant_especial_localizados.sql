-- MANTENIMIENTO ESPECIAL Y MORAS ALTAS — LOCALIZADOS con menos barridos (jcdelgadillo 02/12/2026, comando /bases).
-- Parametros: @desde (DATE) = desde cuando sale quien firmo acuerdo (no anulado) o pago (02/12: 2026-11-01); @hasta no se usa.
-- Quienes: Intradia_Mantenimiento de hoy con Operado_Por__c MANTENIMIENTO-ESP-QNT o MANTENIMIENTO-QNT-MORAS-ALTAS,
--   sin AsesorConfirmacion, mora distinta de -99 y localizado_historico = 'LOCALIZADO'. Orden: menos Num_Barridos_mes,
--   desempata Total_Barridos (bases.py --limite 1500 deja los primeros).
WITH m AS (
  SELECT * FROM `capable-arbor-209819.QNT_Comercial.Intradia_Mantenimiento`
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
)
SELECT m.Contacto__c, m.Operado_Por__c AS Operador_mantenimiento,
  IFNULL(SAFE_CAST(m.Num_Barridos_mes AS INT64), 0) AS Num_Barridos_mes,
  IFNULL(SAFE_CAST(m.Total_Barridos AS INT64), 0) AS Total_Barridos,
  DATE(m.Fecha_Ultimo_contacto) AS Fecha_ultimo_contacto, m.Altura_mora
FROM m
LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c)
WHERE m.Operado_Por__c IN ('MANTENIMIENTO-ESP-QNT', 'MANTENIMIENTO-QNT-MORAS-ALTAS')
  AND m.AsesorConfirmacion IS NULL
  AND (m.Altura_mora <> -99 OR m.Altura_mora IS NULL)
  AND m.localizado_historico = 'LOCALIZADO'
  AND acu.Contacto__c IS NULL AND pag.Contacto__c IS NULL
