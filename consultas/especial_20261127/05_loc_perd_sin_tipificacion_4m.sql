-- Misión 2 (27/11/2026): clientes GESTIONABLES LOCALIZADO o PERDIDO sin ninguna tipificación en BPM
-- (MySql.qnt_GestionOportunidad, cualquier canal y estado) desde el 2026-07-27 (últimos 4 meses). Una base por operador.
-- Teléfonos: los 3 mejores que se pueden marcar (Omnic_Telefonos_Cliente: sin desconectados, equivocados, lista negra,
-- ajenos ni fuera de la familia) y sin tutela (Tablas_Reporteria.Telefonos_Tutela).
WITH q AS (-- Base intradía + datos básicos BPM + estado del cliente + ingreso (Mareigua, BPM y combinado con prioridad Mareigua)
-- estado_cliente: PAZ_Y_SALVO (Altura_mora -99 o acuerdo PAGADO PTE PYS) > CON_RECAUDO (pago en noviembre, regla del comité)
--                 > CON_ACUERDO (último acuerdo abierto o acuerdo no anulado del mes) > GESTIONABLE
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
it AS (SELECT Contacto__c, ANY_VALUE(Altura_mora) AS mora, ANY_VALUE(UPPER(IFNULL(Estado_Acuerdo_Pago_1, ''))) AS est1,
         ANY_VALUE(SAFE_CAST(SUBSTR(Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE)) AS fa1
       FROM `capable-arbor-209819.Campanas.Campanas_intradia` GROUP BY 1),
au AS (SELECT Contacto__c, UPPER(IFNULL(Estado__c, '')) AS est, Fecha_Acuerdo_de_Pago AS fa, CreatedDate
       FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
       WHERE NOT IFNULL(IsDeleted, FALSE) AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC'),
ult AS (SELECT Contacto__c, est FROM au QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY fa DESC, CreatedDate DESC) = 1),
acu_mes AS (SELECT DISTINCT Contacto__c FROM au WHERE NOT STARTS_WITH(est, 'ANULADO') AND fa >= '2026-11-01'),
rec AS (SELECT DISTINCT Contacto__c FROM (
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
      AND a.ID_PagosSinAcuSalesforce NOT IN (SELECT Id FROM `capable-arbor-209819.Tablas_Mensuales.Borrados_Registro_Pago__c`))) WHERE Fecha_Pago__c BETWEEN '2026-11-01' AND '2026-11-30' AND Valor_Pago_Producto > 0),
bi AS (SELECT ID_salesforce, con_totalIngresos FROM `capable-arbor-209819.MySql.qnt_Contacto`
       WHERE IFNULL(ID_salesforce, '') != ''
       QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_salesforce ORDER BY con_fechaActualiza DESC, ID_Contacto DESC) = 1),
mf AS (SELECT REGEXP_REPLACE(IDENTIFICACION, r'\D', '') AS doc, PROMEDIO_INGRESOS_DEL_COTIZANTE AS ing, FECHA_CONSULTA AS f
       FROM `capable-arbor-209819.modelo_datos_QNT.maestra_financiera_cliente`
       WHERE PROMEDIO_INGRESOS_DEL_COTIZANTE > 0
       QUALIFY ROW_NUMBER() OVER (PARTITION BY REGEXP_REPLACE(IDENTIFICACION, r'\D', '') ORDER BY FECHA_CONSULTA DESC) = 1),
x AS (
  SELECT base.*,
    CASE
      WHEN it.mora = -99 OR it.est1 = 'PAGADO PTE PYS' OR ult.est = 'PAGADO PTE PYS' THEN 'PAZ_Y_SALVO'
      WHEN rec.Contacto__c IS NOT NULL THEN 'CON_RECAUDO'
      WHEN ult.est IN ('VIGENTE', 'PENDIENTE APROBACION', 'GENERADO') OR am.Contacto__c IS NOT NULL OR it.fa1 >= '2026-11-01' THEN 'CON_ACUERDO'
      ELSE 'GESTIONABLE'
    END AS estado_cliente,
    IFNULL(FORMAT_DATE('%Y-%m-%d', DATE(mf.f)), '') AS fecha_ingreso_mareigua,
    IFNULL(CAST(ROUND(mf.ing) AS INT64), 0) AS ingreso_mareigua,
    IF(bi.con_totalIngresos > 0, CAST(bi.con_totalIngresos AS INT64), 0) AS ingreso_bpm
  FROM base
  LEFT JOIN it ON it.Contacto__c = base.contacto_id
  LEFT JOIN ult ON ult.Contacto__c = base.contacto_id
  LEFT JOIN acu_mes am ON am.Contacto__c = base.contacto_id
  LEFT JOIN rec ON rec.Contacto__c = base.contacto_id
  LEFT JOIN bi ON bi.ID_salesforce = base.contacto_id
  LEFT JOIN mf ON mf.doc = base.documento
)
SELECT *, IF(ingreso_mareigua > 0, ingreso_mareigua, ingreso_bpm) AS ingreso_combinado,
  -- ESTIMADO = uno de los 7 montos fijos de BPM (no salen de Mareigua; valor por defecto según perfil)
  CASE WHEN ingreso_mareigua > 0 THEN 'MAREIGUA'
       WHEN ingreso_bpm IN (1419000, 2686000, 2061000, 1589000, 1833000, 1721000, 2318000) THEN 'ESTIMADO'
       WHEN ingreso_bpm > 0 THEN 'BPM'
       ELSE 'SIN_DATO' END AS fuente_ingreso_combinado
FROM x
),
it AS (SELECT Contacto__c, ANY_VALUE(localizado_historico) AS loc, ANY_VALUE(Saldo_Capital_cliente) AS saldo,
         ANY_VALUE(Fecha_Ultimo_contacto) AS fuc, ANY_VALUE(Canal_Ult_Contacto) AS canal_uc
       FROM `capable-arbor-209819.Campanas.Campanas_intradia` GROUP BY 1),
g AS (SELECT ID_ContactoSalesforce AS cli, MAX(ges_fechaGestion) AS ult_ges,
        LOGICAL_OR(ges_fechaGestion >= DATETIME '2026-07-27') AS ges_4m
      FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
      WHERE IFNULL(ID_ContactoSalesforce, '') != '' AND ges_fechaGestion <= CURRENT_DATETIME('America/Bogota')
      GROUP BY 1),
tut AS (SELECT DISTINCT RIGHT(REGEXP_REPLACE(IFNULL(CAST(Telefono AS STRING), ''), r'\D', ''), 10) AS tel
        FROM `capable-arbor-209819.Tablas_Reporteria.Telefonos_Tutela`),
tc AS (SELECT cli, h1, h2, h3 FROM `capable-arbor-209819.Temporal.Omnic_Telefonos_Cliente`),
tels AS (
  SELECT tc.cli, ARRAY_AGG(s.x ORDER BY s.o LIMIT 3) AS t
  FROM tc, UNNEST([STRUCT(tc.h1 AS x, 1 AS o), STRUCT(tc.h2, 2), STRUCT(tc.h3, 3)]) s
  WHERE s.x IS NOT NULL AND s.x NOT IN (SELECT tel FROM tut)
  GROUP BY 1)
SELECT
  q.contacto_id, q.documento, q.operado_por, q.operacion, it.loc AS localizado_historico,
  CAST(ROUND(IFNULL(it.saldo, 0)) AS INT64) AS saldo_capital,
  IFNULL(FORMAT_DATETIME('%Y-%m-%d', DATETIME(it.fuc, 'America/Bogota')), '') AS fecha_ultimo_contacto,
  TRIM(REGEXP_REPLACE(UPPER(IFNULL(it.canal_uc, '')), r'[^A-Z0-9_ ]+', ' ')) AS canal_ultimo_contacto,
  IFNULL(FORMAT_DATETIME('%Y-%m-%d', g.ult_ges), '') AS fecha_ultima_tipificacion_bpm,
  IFNULL(tels.t[SAFE_OFFSET(0)], '') AS telefono_1,
  IFNULL(tels.t[SAFE_OFFSET(1)], '') AS telefono_2,
  IFNULL(tels.t[SAFE_OFFSET(2)], '') AS telefono_3,
  q.estado_cliente
FROM q
JOIN it ON it.Contacto__c = q.contacto_id
LEFT JOIN g ON g.cli = q.contacto_id
LEFT JOIN tels ON tels.cli = q.contacto_id
WHERE q.estado_cliente = 'GESTIONABLE'
  AND it.loc IN ('LOCALIZADO', 'PERDIDO')
  AND NOT IFNULL(g.ges_4m, FALSE)
ORDER BY q.operado_por, localizado_historico, saldo_capital DESC
