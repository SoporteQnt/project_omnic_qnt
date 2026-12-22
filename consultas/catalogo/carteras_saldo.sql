-- CARTERAS POR SALDO — (bcrodriguez 21/12/2026, comando /bases; primer pedido: QNT_COBRO).
-- Parametros: @desde (DATE) = 1.o del mes en curso; @hasta no se usa.
-- Quienes: Entidad_principal del intradia en ITAU2, BBVA, BANCO DE BOGOTA5/6/7, BANCOLOMBIA3P1, BANCOLOMBIA3P2, BANCOLOMBIA;
--   saldo capital > 10 M; Grupo = CONTACTO (contacto efectivo desde @desde), LOCALIZADO o PERDIDO (localizado_historico de hoy).
--   Los nunca localizados (no contacto) no entran. Para otras carteras, cambiar la lista de entidades.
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
SELECT i.Contacto__c, i.Entidad_principal AS Cartera,
  CASE WHEN DATE(i.Fecha_Ultimo_contacto) >= @desde THEN 'CONTACTO'
       ELSE UPPER(i.localizado_historico) END AS Grupo,
  CASE WHEN DATE(i.Fecha_Ultimo_contacto) >= @desde THEN 1
       WHEN UPPER(i.localizado_historico) = 'LOCALIZADO' THEN 2 ELSE 3 END AS Orden_grupo,
  i.Num_Barridos_mes AS Barridos_mes,
  DATE(i.Fecha_Primer_contacto) AS Fecha_primer_contacto, DATE(i.Fecha_Ultimo_contacto) AS Fecha_ultimo_contacto,
  i.localizado_historico AS Estado_contacto_hoy
FROM i
LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c)
WHERE acu.Contacto__c IS NULL AND pag.Contacto__c IS NULL
  AND i.Entidad_principal IN ('ITAU2', 'BBVA', 'BANCO DE BOGOTA5', 'BANCO DE BOGOTA6', 'BANCO DE BOGOTA7',
                              'BANCOLOMBIA3P1', 'BANCOLOMBIA3P2', 'BANCOLOMBIA')
  AND IFNULL(i.Saldo_Capital_cliente, 0) > 10000000
  AND (DATE(i.Fecha_Ultimo_contacto) >= @desde OR UPPER(IFNULL(i.localizado_historico, '')) IN ('LOCALIZADO', 'PERDIDO'))
  AND IFNULL(SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) < @desde, TRUE)
