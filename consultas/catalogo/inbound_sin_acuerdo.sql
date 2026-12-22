-- INBOUND SIN ACUERDO — (bcrodriguez 16/12/2026, comando /bases; primer pedido: RBK del 15/12).
-- Parametros: @desde, @hasta (DATE) = dias de la llamada.
-- Quienes: cliente con llamada entrante (QNT_Comercial.inbound_qnt, cualquier opcion/cola) entre @desde y @hasta
--   que no firmo acuerdo no anulado ni pago (Registro_Pago__c) desde @desde. Una fila por cliente (su ultima llamada).
WITH l AS (
  SELECT contacto_c AS Contacto__c, SAFE.PARSE_DATE('%Y-%m-%d', fecha_llamada) AS Fecha_llamada, hora_llamada AS Hora_llamada,
    agente AS Agente, id_llamada
  FROM `capable-arbor-209819.QNT_Comercial.inbound_qnt`
  WHERE fecha_llamada BETWEEN CAST(@desde AS STRING) AND CAST(@hasta AS STRING) AND contacto_c IS NOT NULL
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
SELECT l.Contacto__c, l.Fecha_llamada, l.Hora_llamada, l.Agente,
  COUNT(*) OVER (PARTITION BY l.Contacto__c) AS Llamadas
FROM l LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c)
WHERE acu.Contacto__c IS NULL AND pag.Contacto__c IS NULL
QUALIFY ROW_NUMBER() OVER (PARTITION BY l.Contacto__c ORDER BY l.Fecha_llamada DESC, l.Hora_llamada DESC) = 1
