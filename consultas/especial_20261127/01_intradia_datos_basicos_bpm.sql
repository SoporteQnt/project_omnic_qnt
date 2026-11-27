-- Base intradía (DIGITAL, RBK, JURIDICO, RECAUDO, EXTERNOS, MANTENIMIENTO) con datos básicos de BPM
-- Fuente BPM: MySql.qnt_Contacto (réplica de la base de BPM), llave ID_salesforce = Contacto__c
-- Lista para CSV: sin tildes, sin comas ni punto y coma en textos, fechas AAAA-MM-DD
WITH i AS (
  SELECT Contacto__c, Operado_Por__c,
    CASE
      WHEN UPPER(Operado_Por__c) LIKE '%RBK%' THEN 'RBK'
      WHEN UPPER(Operado_Por__c) = 'QNT_JUD' OR UPPER(Operado_Por__c) LIKE '%JURID%' THEN 'JURIDICO'
      WHEN UPPER(Operado_Por__c) LIKE '%RECAUDO%' THEN 'RECAUDO'
      WHEN UPPER(Operado_Por__c) LIKE '%MANTENIMIENTO%' THEN 'MANTENIMIENTO'
      WHEN UPPER(Operado_Por__c) LIKE '%DIGITAL%' THEN 'DIGITAL'
      WHEN UPPER(Operado_Por__c) IN ('QNT_COBRO', 'QNT_COBRO_2', 'CYC', 'AVALOGIC', 'HELLO BPO', 'HELLO_BPO', 'VICBRA',
                                     'GENNIALS_BPO', 'GENNIALS_BPO_2', 'ALVIA_TECH', 'SATELITE_1') THEN 'EXTERNOS'
      ELSE 'OTROS'
    END AS grupo
  FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  WHERE IFNULL(Operado_Por__c, '') NOT IN ('GENNIALS_BPO_CD', 'GRADUADOS', 'MORACERO_CD', 'MORACERO_CD2', 'MORACERO_CD3',
        'MORA_CERO_CD3', 'PAZ_SALVO', 'FALLECIDOS', 'QNT_FALLECIDOS', 'QNT_OPERADOR_ESPECIAL', 'VENTAS_TERCEROSJUD',
        'VENTA_TERCEROSJUD', 'QNT_INSOLVENCIA')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
b AS (
  SELECT ID_salesforce, con_numeroDocumento, con_nombreEmpresa, con_tipoCotizacion, con_fechaUltimaConsultaMareigua
  FROM `capable-arbor-209819.MySql.qnt_Contacto`
  WHERE IFNULL(ID_salesforce, '') != ''
  QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_salesforce ORDER BY con_fechaActualiza DESC, ID_Contacto DESC) = 1
)
SELECT
  i.Contacto__c AS contacto_id,
  REGEXP_REPLACE(IFNULL(b.con_numeroDocumento, ''), r'\D', '') AS documento,
  i.Operado_Por__c AS operado_por,
  i.grupo AS operacion,
  TRIM(REGEXP_REPLACE(REGEXP_REPLACE(NORMALIZE(UPPER(IFNULL(b.con_nombreEmpresa, '')), NFD), r'\pM', ''), r'[,;"\'\s]+', ' ')) AS nombre_empresa,
  TRIM(REGEXP_REPLACE(REGEXP_REPLACE(NORMALIZE(UPPER(IFNULL(b.con_tipoCotizacion, '')), NFD), r'\pM', ''), r'[,;"\'\s]+', ' ')) AS tipo_cotizacion,
  IFNULL(FORMAT_DATE('%Y-%m-%d', DATE(b.con_fechaUltimaConsultaMareigua)), '') AS fecha_ultima_consulta_mareigua
FROM i
LEFT JOIN b ON b.ID_salesforce = i.Contacto__c
WHERE i.grupo IN ('DIGITAL', 'RBK', 'JURIDICO', 'RECAUDO', 'EXTERNOS', 'MANTENIMIENTO')
ORDER BY operacion, operado_por, contacto_id
