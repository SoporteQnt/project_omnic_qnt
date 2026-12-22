WITH it AS (
  SELECT * EXCEPT(rn) FROM (
    SELECT Contacto__c, Operado_Por__c, Saldo_Capital_cliente, Saldo_Total_cliente, Saldo_Pagado_cliente, Entidad_principal,
      Productos_cliente, Edad__c, Genero__c, Mareigua, Ciudad, localizado_historico, Estado_Acuerdo_Pago_1,
      Fecha_Acuerdo_de_Pago__c_1, Fecha_Ultimo_Pago, Valor_ultimo_pago, Judicializado__c, Nivel_p, segmentacion_analitica,
      Fecha_Ultimo_contacto, Canal_Ult_Contacto, Mejor_Oferta, Mejor_Descuento, TiempoCastigo__c, nivel_intencion_pago, Etapa_Black,
      Recaudo_Mes_Actual, Recaudo_Mes_Pasado_1, Recaudo_Mes_Pasado_2, Recaudo_Mes_Pasado_3,
      ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Fecha DESC) rn
    FROM `capable-arbor-209819.Campanas.Campanas_intradia`
    WHERE Operado_Por__c != 'PAZ_SALVO' AND IFNULL(Altura_mora,0) != -99 AND IFNULL(Saldo_Capital_cliente,0) > 0)
  WHERE rn = 1),
mp AS (
  SELECT m.Id, m.Contacto__c, m.Id_Cliente__c, m.Numero_Producto__c, m.Valor_Capital__c, m.Entidad__c, m.Tipo_Producto__c,
    SAFE_CAST(SUBSTR(CAST(m.Fecha_Castigo__c AS STRING),1,10) AS DATE) fc,
    COALESCE(SAFE_CAST(SUBSTR(CAST(m.Fecha_Compra__c AS STRING),1,10) AS DATE),
             SAFE_CAST(SUBSTR(CAST(m.Fecha_Inicio_Producto AS STRING),1,10) AS DATE)) fllega
  FROM `capable-arbor-209819.Tablas_Reporteria.maestra_producto` m JOIN it USING (Contacto__c)
  WHERE m.Estado_Base__c = 'Habilitado'),
rd AS (
  SELECT Id_Producto,
    ANY_VALUE(SAFE.PARSE_DATE('%Y%m%d', FECHA_DE_APERTURA)) ap,
    ANY_VALUE(SAFE.PARSE_DATE('%Y-%m-%d', Fecha_Vencimiento)) fv,
    ANY_VALUE(SAFE_CAST(VALOR_INICIAL AS INT64)) vi
  FROM `capable-arbor-209819.reporte_centrales_riesgo.report_data_20261031` GROUP BY 1),
og AS (
  SELECT IDENTIFICACION, NUMERO_PRODUCTO, MIN(DATE(FECHA_APERTURA)) ap, MIN(DATE(FECHA_ENTRADA_MORA)) em
  FROM `capable-arbor-209819.Temporal.modelo_datos_QNT_maestra_producto_origen` GROUP BY 1,2),
prod AS (
  SELECT mp.*,
    COALESCE(IF(rd.ap BETWEEN '1970-01-01' AND CURRENT_DATE(), rd.ap, NULL), IF(og.ap BETWEEN '1970-01-01' AND CURRENT_DATE(), og.ap, NULL)) ap,
    COALESCE(IF(og.em BETWEEN '1970-01-01' AND CURRENT_DATE(), og.em, NULL), IF(rd.fv BETWEEN '1970-01-01' AND CURRENT_DATE(), rd.fv, NULL)) mora,
    IF(og.em BETWEEN '1970-01-01' AND CURRENT_DATE(), 'origen', IF(rd.fv BETWEEN '1970-01-01' AND CURRENT_DATE(), 'centrales', NULL)) fuente_mora,
    rd.vi * 1000 valor_inicial
  FROM mp LEFT JOIN rd ON rd.Id_Producto = mp.Id
  LEFT JOIN og ON og.IDENTIFICACION = mp.Id_Cliente__c AND og.NUMERO_PRODUCTO = mp.Numero_Producto__c),
cli AS (
  SELECT Contacto__c, COUNT(*) n_prod, COUNT(DISTINCT Entidad__c) n_entidades,
    MIN(ap) fecha_apertura, MIN(IF(mora >= ap OR ap IS NULL, mora, NULL)) fecha_mora, MIN(mora) fecha_mora_cruda,
    MIN(IF(fc >= '1980-01-01', fc, NULL)) fecha_castigo, MIN(fllega) fecha_llega_qnt,
    SUM(Valor_Capital__c) capital_compra, SUM(valor_inicial) valor_inicial,
    ARRAY_AGG(STRUCT(Entidad__c, Tipo_Producto__c, fuente_mora) ORDER BY Valor_Capital__c DESC LIMIT 1)[OFFSET(0)] principal,
    STRING_AGG(DISTINCT Tipo_Producto__c, '|') tipos
  FROM prod GROUP BY 1)
SELECT it.*, cli.* EXCEPT(Contacto__c, principal), cli.principal.Entidad__c entidad_prod, cli.principal.Tipo_Producto__c tipo_prod,
  cli.principal.fuente_mora
FROM it LEFT JOIN cli USING (Contacto__c)
