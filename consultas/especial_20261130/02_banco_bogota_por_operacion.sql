-- Clientes de Banco de Bogota (Entidad_principal BANCO DE BOGOTA, BANCO DE BOGOTA2 ... 8; sin BANCO DE BOGOTA9, pedido 01/12) del intradia, por operacion.
-- Operacion = las 6 operaciones (MANTENIMIENTO, RECAUDO, DIGITAL, RBK, JURIDICO, EXTERNOS), regla de ciclo._sql_grupo.
-- Grupo = la separacion pedida 30/11: MASIVOS DIGITAL, RBK, BLACK (EXTERNOS + RECAUDO), JURIDICO, MANTENIMIENTO.
-- Fuera: PAZ_SALVO y los operadores OTROS (Moracero, GRADUADOS, FALLECIDOS, etc.). Una fila por cliente.
-- Meses_Castigo = TiempoCastigo__c del intradia (meses desde el castigo mas antiguo del cliente, a hoy). Rango_Castigo en tramos de 24 meses hasta 120, luego 121-180 y mas de 180.
WITH it AS (
  SELECT Contacto__c, Operado_Por__c AS Operador, Entidad_principal AS Entidad,
    CAST(ROUND(IFNULL(Saldo_Capital_cliente, 0)) AS INT64) AS Saldo_Capital,
    UPPER(TRIM(IFNULL(Operado_Por__c, ''))) AS op,
    IFNULL(localizado_historico, 'SIN DATO') AS Localizado_Historico, TiempoCastigo__c AS Meses_Castigo
  FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  WHERE STARTS_WITH(UPPER(TRIM(Entidad_principal)), 'BANCO DE BOGOTA') AND UPPER(TRIM(Entidad_principal)) != 'BANCO DE BOGOTA9'
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1),
g AS (
  SELECT *,
    CASE
      WHEN STARTS_WITH(op, 'DIGITAL') THEN 'DIGITAL'
      WHEN op IN ('QNT_COBRO', 'QNT_COBRO_2', 'CYC', 'AVALOGIC', 'HELLO BPO', 'HELLO_BPO', 'VICBRA', 'GENNIALS_BPO', 'GENNIALS_BPO_2',
                  'ALVIA_TECH', 'SATELITE_1', 'MAPNOVA', 'ESTA_BIEN_GROUP') THEN 'EXTERNOS'
      WHEN STRPOS(op, 'MANT') > 0 THEN 'MANTENIMIENTO'
      WHEN STARTS_WITH(op, 'QNT_RBK') THEN 'RBK'
      WHEN op IN ('QNT_JUD', 'QNT_PERSONA_JURIDICA') THEN 'JURIDICO'
      WHEN op = 'QNT_RECAUDO' THEN 'RECAUDO'
      ELSE 'OTROS' END AS Operacion
  FROM it)
SELECT Contacto__c, Saldo_Capital, Operador, Operacion, Localizado_Historico, Meses_Castigo,
  CASE WHEN Meses_Castigo IS NULL THEN 'SIN DATO' WHEN Meses_Castigo <= 24 THEN '01. 0-24 meses' WHEN Meses_Castigo <= 48 THEN '02. 25-48 meses'
    WHEN Meses_Castigo <= 72 THEN '03. 49-72 meses' WHEN Meses_Castigo <= 96 THEN '04. 73-96 meses' WHEN Meses_Castigo <= 120 THEN '05. 97-120 meses'
    WHEN Meses_Castigo <= 180 THEN '06. 121-180 meses' ELSE '07. Mas de 180 meses' END AS Rango_Castigo,
  CASE Operacion WHEN 'DIGITAL' THEN 'MASIVOS DIGITAL' WHEN 'EXTERNOS' THEN 'BLACK' WHEN 'RECAUDO' THEN 'BLACK' ELSE Operacion END AS Grupo,
  Entidad
FROM g
WHERE Operacion != 'OTROS'
ORDER BY Operacion, Saldo_Capital DESC
