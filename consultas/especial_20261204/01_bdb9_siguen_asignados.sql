-- Clientes que siguen con productos HABILITADOS en BANCO DE BOGOTA9 (despues de la venta: quedaron por tener productos divididos), por operacion.
-- Pedido jcdelgadillo 04/12/2026. Fuente: maestra_producto (Estado_Base__c = 'Habilitado') + operador del intradia.
WITH p AS (
  SELECT Contacto__c,
    COUNTIF(Entidad__c = 'BANCO DE BOGOTA9') AS Productos_BdB9,
    SUM(IF(Entidad__c = 'BANCO DE BOGOTA9', IFNULL(Saldo_Capital, 0), 0)) AS Capital_BdB9,
    COUNTIF(IFNULL(Entidad__c, '') != 'BANCO DE BOGOTA9') AS Productos_Otras,
    STRING_AGG(DISTINCT IF(IFNULL(Entidad__c, '') != 'BANCO DE BOGOTA9', Entidad__c, NULL), ', ') AS Otras_Entidades
  FROM `capable-arbor-209819.Tablas_Reporteria.maestra_producto`
  WHERE Estado_Base__c = 'Habilitado'
  GROUP BY Contacto__c
  HAVING Productos_BdB9 > 0),
it AS (
  SELECT Contacto__c, Operado_Por__c, UPPER(TRIM(IFNULL(Operado_Por__c, ''))) AS op
  FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1)
SELECT p.Contacto__c, it.Operado_Por__c AS Operador,
  CASE
    WHEN it.Contacto__c IS NULL THEN 'SIN INTRADIA'
    WHEN STARTS_WITH(op, 'DIGITAL') THEN 'DIGITAL'
    WHEN op IN ('QNT_COBRO', 'QNT_COBRO_2', 'CYC', 'AVALOGIC', 'HELLO BPO', 'HELLO_BPO', 'VICBRA', 'GENNIALS_BPO', 'GENNIALS_BPO_2',
                'ALVIA_TECH', 'SATELITE_1', 'MAPNOVA', 'ESTA_BIEN_GROUP') THEN 'EXTERNOS'
    WHEN STRPOS(op, 'MANT') > 0 THEN 'MANTENIMIENTO'
    WHEN STARTS_WITH(op, 'QNT_RBK') THEN 'RBK'
    WHEN op IN ('QNT_JUD', 'QNT_PERSONA_JURIDICA') THEN 'JURIDICO'
    WHEN op = 'QNT_RECAUDO' THEN 'RECAUDO'
    ELSE 'OTROS' END AS Operacion,
  p.Productos_BdB9, CAST(ROUND(p.Capital_BdB9) AS INT64) AS Capital_BdB9, p.Productos_Otras, p.Otras_Entidades
FROM p LEFT JOIN it USING (Contacto__c)
ORDER BY Operacion, Capital_BdB9 DESC
