-- Clientes con productos de BANCO DE BOGOTA9 deshabilitados (Estado_Base__c = 'Borrado') que siguen en el intradia, por operacion.
-- Pedido jcdelgadillo 04/12/2026. Se marca si ademas tienen BdB9 habilitado y cuantos productos habilitados de otras entidades tienen.
WITH p AS (
  SELECT Contacto__c,
    COUNTIF(Entidad__c = 'BANCO DE BOGOTA9' AND Estado_Base__c = 'Borrado') AS BdB9_Borrados,
    CAST(ROUND(SUM(IF(Entidad__c = 'BANCO DE BOGOTA9' AND Estado_Base__c = 'Borrado', IFNULL(Valor_Capital__c, 0), 0))) AS INT64) AS Capital_BdB9_Borrado,
    MAX(IF(Entidad__c = 'BANCO DE BOGOTA9' AND Estado_Base__c = 'Borrado', Fecha_Venta__c, NULL)) AS Fecha_Venta_BdB9,
    COUNTIF(Entidad__c = 'BANCO DE BOGOTA9' AND Estado_Base__c = 'Habilitado') AS BdB9_Habilitados,
    COUNTIF(IFNULL(Entidad__c, '') != 'BANCO DE BOGOTA9' AND Estado_Base__c = 'Habilitado') AS Otras_Habilitados,
    STRING_AGG(DISTINCT IF(IFNULL(Entidad__c, '') != 'BANCO DE BOGOTA9' AND Estado_Base__c = 'Habilitado', Entidad__c, NULL), ', ') AS Otras_Entidades
  FROM `capable-arbor-209819.Tablas_Reporteria.maestra_producto`
  GROUP BY Contacto__c
  HAVING BdB9_Borrados > 0),
it AS (
  SELECT Contacto__c, Operado_Por__c, Entidad_principal, UPPER(TRIM(IFNULL(Operado_Por__c, ''))) AS op
  FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1)
SELECT p.Contacto__c, it.Operado_Por__c AS Operador,
  CASE
    WHEN STARTS_WITH(op, 'DIGITAL') THEN 'DIGITAL'
    WHEN op IN ('QNT_COBRO', 'QNT_COBRO_2', 'CYC', 'AVALOGIC', 'HELLO BPO', 'HELLO_BPO', 'VICBRA', 'GENNIALS_BPO', 'GENNIALS_BPO_2',
                'ALVIA_TECH', 'SATELITE_1', 'MAPNOVA', 'ESTA_BIEN_GROUP') THEN 'EXTERNOS'
    WHEN STRPOS(op, 'MANT') > 0 THEN 'MANTENIMIENTO'
    WHEN STARTS_WITH(op, 'QNT_RBK') THEN 'RBK'
    WHEN op IN ('QNT_JUD', 'QNT_PERSONA_JURIDICA') THEN 'JURIDICO'
    WHEN op = 'QNT_RECAUDO' THEN 'RECAUDO'
    ELSE 'OTROS' END AS Operacion,
  it.Entidad_principal, p.BdB9_Borrados, p.Capital_BdB9_Borrado, p.Fecha_Venta_BdB9, p.BdB9_Habilitados, p.Otras_Habilitados, p.Otras_Entidades,
  CASE WHEN p.BdB9_Habilitados > 0 THEN 'Tambien tiene BdB9 habilitado'
       WHEN p.Otras_Habilitados > 0 THEN 'Sigue por otras entidades'
       ELSE 'Sin ningun producto habilitado' END AS Situacion
FROM p JOIN it USING (Contacto__c)
ORDER BY Operacion, Situacion, Capital_BdB9_Borrado DESC
