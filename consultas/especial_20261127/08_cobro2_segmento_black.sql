-- Evaluación de QNT_COBRO_2 (y pares Black) por segmento Black, noviembre 2026.
-- Segmento = Operacion_Analitica.m_contactos_black.segmento_clasificacion (foto de noviembre, 10/11/2026).
-- Contacto del mes: Fecha_Ultimo_contacto del intradía (hora Colombia guardada como UTC: DATE(col)).
-- Acuerdos: Temporal.Omnic_Acuerdos_Ultima con fecha desde 2026-11-01. Recaudo: regla del comité (RegistroPagoProducto + MySql).
-- Lista para CSV: enteros, sin decimales.
WITH it AS (
  SELECT Contacto__c, Operado_Por__c AS operador, localizado_historico,
    CAST(IFNULL(Saldo_Capital_cliente, 0) AS INT64) AS saldo,
    DATE(Fecha_Ultimo_contacto) >= DATE '2026-11-01' AS contacto_mes,
    UPPER(TRIM(IFNULL(Etapa_Black, ''))) = 'RENUENTES BLACK' AS etapa_renuente
  FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  WHERE UPPER(Operado_Por__c) IN ('QNT_COBRO_2', 'QNT_COBRO', 'CYC', 'AVALOGIC', 'QNT_RECAUDO')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
seg AS (SELECT Contacto__C AS Contacto__c, ANY_VALUE(segmento_clasificacion) AS segmento
        FROM `capable-arbor-209819.Operacion_Analitica.m_contactos_black` GROUP BY 1),
acu AS (SELECT Contacto__c, COUNT(*) AS acuerdos, CAST(ROUND(SUM(IFNULL(Vr_Total_Acuerdo__c, 0))) AS INT64) AS valor_acuerdos
        FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
        WHERE Fecha_Acuerdo_de_Pago >= '2026-11-01' AND NOT IFNULL(IsDeleted, FALSE) GROUP BY 1),
rec AS (SELECT Contacto__c, CAST(ROUND(SUM(Valor_Pago_Producto)) AS INT64) AS recaudo
        FROM (SELECT Contacto__c, Oportunidad_Producto__c, Fecha_Pago__c, Canal__c, Valor_Pago_Producto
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
      AND a.ID_PagosSinAcuSalesforce NOT IN (SELECT Id FROM `capable-arbor-209819.Tablas_Mensuales.Borrados_Registro_Pago__c`))) GROUP BY 1),
x AS (
  SELECT it.*, IFNULL(seg.segmento, 'SIN_SEGMENTO') AS segmento,
    IFNULL(acu.acuerdos, 0) AS acuerdos, IFNULL(acu.valor_acuerdos, 0) AS valor_acuerdos, IFNULL(rec.recaudo, 0) AS recaudo
  FROM it LEFT JOIN seg USING (Contacto__c) LEFT JOIN acu USING (Contacto__c) LEFT JOIN rec USING (Contacto__c)
)
SELECT operador, segmento,
  COUNT(*) AS clientes,
  CAST(SUM(saldo) / 1000000 AS INT64) AS saldo_capital_millones,
  COUNTIF(localizado_historico = 'LOCALIZADO') AS localizados_hoy,
  COUNTIF(localizado_historico = 'PERDIDO') AS perdidos_hoy,
  COUNTIF(localizado_historico = 'NO_LOCALIZADO') AS no_localizados_hoy,
  COUNTIF(contacto_mes) AS contactados_nov,
  CAST(ROUND(100 * COUNTIF(contacto_mes) / COUNT(*)) AS INT64) AS contacto_pct,
  COUNTIF(acuerdos > 0) AS clientes_con_acuerdo_nov,
  CAST(ROUND(100 * COUNTIF(acuerdos > 0) / NULLIF(COUNTIF(contacto_mes), 0)) AS INT64) AS acuerdo_sobre_contacto_pct,
  SUM(valor_acuerdos) AS valor_acuerdos_nov,
  COUNTIF(recaudo > 0) AS clientes_con_pago_nov,
  SUM(recaudo) AS recaudo_nov,
  COUNTIF(etapa_renuente) AS etapa_black_intradia_renuente
FROM x
GROUP BY 1, 2
ORDER BY 1, 2
