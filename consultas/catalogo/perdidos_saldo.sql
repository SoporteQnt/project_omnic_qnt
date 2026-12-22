-- PERDIDOS POR SALDO — (bcrodriguez 21/12/2026, comando /bases; primer pedido: RBK, 800 de mayor saldo capital).
-- Parametros: @desde (DATE) = 1.o del mes en curso; @hasta no se usa.
-- Quienes: estado de contacto de HOY en el intradia = PERDIDO (localizado_historico). Orden: Saldo_capital de mayor a menor
--   (lo agrega bases.py); con --limite N quedan los N de mayor saldo. Piso: saldo capital >= 10 M.
-- Salen los que desde @desde firmaron acuerdo no anulado o pagaron (Registro_Pago__c); acuerdos mas viejos se quedan.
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
)
SELECT i.Contacto__c,
  DATE(i.Fecha_Primer_contacto) AS Fecha_primer_contacto, DATE(i.Fecha_Ultimo_contacto) AS Fecha_ultimo_contacto,
  i.localizado_historico AS Estado_contacto_hoy, i.Altura_mora AS Altura_mora
FROM i
LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c)
WHERE acu.Contacto__c IS NULL AND pag.Contacto__c IS NULL
  AND UPPER(IFNULL(i.localizado_historico, '')) = 'PERDIDO'
  AND IFNULL(i.Saldo_Capital_cliente, 0) >= 10000000  -- piso para que la descarga no sea de todos los perdidos (~cientos de miles)
  AND IFNULL(SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) < @desde, TRUE)
