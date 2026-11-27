-- Base intradía + datos básicos BPM + ingreso (BPM y Mareigua) + recaudo de noviembre 2026
-- Recaudo = regla del comité (contacto.sql_registro_pago_producto): valor aplicado sin GACS/IVA, por fecha de pago
WITH base AS (WITH i AS (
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
),
bi AS (SELECT ID_salesforce, con_totalIngresos FROM `capable-arbor-209819.MySql.qnt_Contacto`
       WHERE IFNULL(ID_salesforce, '') != ''
       QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_salesforce ORDER BY con_fechaActualiza DESC, ID_Contacto DESC) = 1),
mf AS (SELECT REGEXP_REPLACE(IDENTIFICACION, r'\D', '') AS doc, PROMEDIO_INGRESOS_DEL_COTIZANTE AS ing, FECHA_CONSULTA AS f
       FROM `capable-arbor-209819.modelo_datos_QNT.maestra_financiera_cliente`
       WHERE PROMEDIO_INGRESOS_DEL_COTIZANTE > 0
       QUALIFY ROW_NUMBER() OVER (PARTITION BY REGEXP_REPLACE(IDENTIFICACION, r'\D', '') ORDER BY FECHA_CONSULTA DESC) = 1),
rec AS (SELECT Contacto__c, SUM(Valor_Pago_Producto) AS v FROM (
  SELECT Contacto__c, Oportunidad_Producto__c, Fecha_Pago__c, Canal__c, Valor_Pago_Producto
  FROM `capable-arbor-209819.Tablas_Reporteria.RegistroPagoProducto` WHERE Fecha_Pago__c >= '2026-11-01'
  UNION ALL
  SELECT * FROM (
    SELECT r.ID_ContactoSalesforce Contacto__c, ap.ID_oportunidadProductoSalesforce Oportunidad_Producto__c,
           SUBSTR(CAST(r.reg_fechaRecaudo AS STRING), 1, 10) Fecha_Pago__c, r.reg_canal Canal__c,
           ap.acp_participacionProductoOportunidad / 100 * (IFNULL(r.reg_valorAplicado, r.reg_valorPago)
             - IF(r.reg_valorGacs IS NOT NULL, r.reg_valorGacs + IFNULL(r.reg_valorGacsIva, 0), 0)) Valor_Pago_Producto
    FROM (SELECT * FROM `capable-arbor-209819.MySql.qnt_RegistroPago` WHERE SUBSTR(CAST(reg_fechaRecaudo AS STRING), 1, 10) >= '2026-11-01'
          QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_RegistroPago ORDER BY reg_fechaActualiza DESC) = 1) r
    JOIN (SELECT * FROM `capable-arbor-209819.MySql.qnt_AcuerdoProductos`
          QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_AcuerdoProductos ORDER BY acp_FechaActualiza DESC) = 1) ap
      ON ap.ID_AcuerdoPagoSalesforce = r.ID_AcuerdoPagoSalesforce
    WHERE r.reg_fechaRegistro > (SELECT DATETIME(SAFE.PARSE_TIMESTAMP('%Y-%m-%d %H:%M:%E*S%z', MAX(LastModifiedDate)), 'America/Bogota')
                 FROM `capable-arbor-209819.Tablas_Reporteria.RegistroPagoProducto`)
      AND LOWER(IFNULL(r.reg_nombreDeRegistroDePago, '')) NOT LIKE '%programa de rebancarizacion%'
      AND UPPER(IFNULL(r.reg_nombreDeRegistroDePago, '')) NOT LIKE '%AMR%'
      AND LOWER(IFNULL(r.reg_identificadorUnico, '')) NOT LIKE '%programa de rebancarizacion%'
      AND r.ID_AcuerdoPagoSalesforce NOT IN (SELECT ID_AcuerdoSalesforce FROM `capable-arbor-209819.MySql.qnt_AcuerdoPago` WHERE LOWER(acu_Estado) = 'anulado')
      AND r.ID_RegistroPagoSalesforce NOT IN (SELECT Id FROM `capable-arbor-209819.Tablas_Mensuales.Borrados_Registro_Pago__c`)
    UNION ALL
    SELECT a.ID_ContactoSalesforce, b.Oportunidad_Producto__c, SUBSTR(CAST(a.pag_fechaPago AS STRING), 1, 10), a.pag_canalPago,
           CAST(a.pag_valorPagado AS FLOAT64)
    FROM (SELECT * FROM `capable-arbor-209819.MySql.qnt_PagosSinAcuerdo` WHERE SUBSTR(CAST(pag_fechaPago AS STRING), 1, 10) >= '2026-11-01'
          QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_PagosSinAcuerdo ORDER BY pag_fechaActualiza DESC) = 1) a
    JOIN (SELECT DISTINCT Id, Oportunidad_Producto__c FROM `capable-arbor-209819.Tablas_Reporteria.maestra_producto`) b ON b.Id = a.ID_ProductoContactoSalesforce
    WHERE a.pag_fechaRegistro > (SELECT DATETIME(SAFE.PARSE_TIMESTAMP('%Y-%m-%d %H:%M:%E*S%z', MAX(LastModifiedDate)), 'America/Bogota')
                 FROM `capable-arbor-209819.Tablas_Reporteria.RegistroPagoProducto`)
      AND a.pag_nombreDePagosSinAcuerdo NOT LIKE '%GACS%' AND a.pag_nombreDePagosSinAcuerdo NOT LIKE '%IVA%'
      AND UPPER(IFNULL(a.pag_Estado, '')) NOT LIKE '%ANULADO%'
      AND a.ID_PagosSinAcuSalesforce NOT IN (SELECT Id FROM `capable-arbor-209819.Tablas_Mensuales.Borrados_Registro_Pago__c`)))
        WHERE Fecha_Pago__c BETWEEN '2026-11-01' AND '2026-11-30' GROUP BY 1)
SELECT base.*,
  IF(bi.con_totalIngresos > 0, CAST(bi.con_totalIngresos AS INT64), 0) AS ingreso_bpm,
  IFNULL(CAST(ROUND(mf.ing) AS INT64), 0) AS ingreso_mareigua,
  IFNULL(FORMAT_DATE('%Y-%m-%d', DATE(mf.f)), '') AS fecha_ingreso_mareigua,
  IFNULL(CAST(ROUND(rec.v) AS INT64), 0) AS recaudo_nov_2026
FROM base
LEFT JOIN bi ON bi.ID_salesforce = base.contacto_id
LEFT JOIN mf ON mf.doc = base.documento
LEFT JOIN rec ON rec.Contacto__c = base.contacto_id
ORDER BY operacion, operado_por, contacto_id
