-- Cohorte: clientes con saldo al cierre de noviembre 2025; resultados dic-2025 .. nov-2026
WITH it AS (
  SELECT Contacto__c, ANY_VALUE(Operado_Por__c) op, ANY_VALUE(Saldo_Capital_cliente) cap, ANY_VALUE(Saldo_Total_cliente) tot,
         ANY_VALUE(localizado_historico) loc, ANY_VALUE(Edad__c) edad, ANY_VALUE(Mareigua) mareigua, ANY_VALUE(Entidad_principal) entidad
  FROM `capable-arbor-209819.Tablas_Mensuales.Campanas_intradia_2025_11`
  WHERE Operado_Por__c != 'PAZ_SALVO' AND IFNULL(Altura_mora,0) != -99 AND IFNULL(Saldo_Capital_cliente,0) > 0
  GROUP BY 1),
mp AS (
  SELECT m.Id, m.Contacto__c, m.Id_Cliente__c, m.Numero_Producto__c,
    SAFE_CAST(SUBSTR(CAST(m.Fecha_Castigo__c AS STRING),1,10) AS DATE) fc
  FROM `capable-arbor-209819.Tablas_Reporteria.maestra_producto` m JOIN it USING (Contacto__c)),
rd AS (
  SELECT Id_Producto, ANY_VALUE(SAFE.PARSE_DATE('%Y%m%d', FECHA_DE_APERTURA)) ap
  FROM `capable-arbor-209819.reporte_centrales_riesgo.report_data_20261031` GROUP BY 1),
og AS (
  SELECT IDENTIFICACION, NUMERO_PRODUCTO, MIN(DATE(FECHA_APERTURA)) ap, MIN(DATE(FECHA_ENTRADA_MORA)) em
  FROM `capable-arbor-209819.Temporal.modelo_datos_QNT_maestra_producto_origen` GROUP BY 1,2),
prod AS (
  SELECT mp.Contacto__c, IF(mp.fc >= '1980-01-01', mp.fc, NULL) fc,
    COALESCE(IF(rd.ap BETWEEN '1970-01-01' AND CURRENT_DATE(), rd.ap, NULL), IF(og.ap BETWEEN '1970-01-01' AND CURRENT_DATE(), og.ap, NULL)) ap,
    IF(og.em BETWEEN '1970-01-01' AND CURRENT_DATE(), og.em, NULL) em
  FROM mp LEFT JOIN rd ON rd.Id_Producto = mp.Id
  LEFT JOIN og ON og.IDENTIFICACION = mp.Id_Cliente__c AND og.NUMERO_PRODUCTO = mp.Numero_Producto__c),
fechas AS (
  SELECT Contacto__c, MIN(ap) fecha_apertura,
    MIN(IF(em <= fc AND em >= DATE_SUB(fc, INTERVAL 36 MONTH), em, DATE_SUB(fc, INTERVAL 6 MONTH))) fecha_mora,
    MIN(fc) fecha_castigo
  FROM prod GROUP BY 1),
acu AS (
  SELECT Contacto__c, COUNT(*) n_acu, MIN(Fecha_Acuerdo_de_Pago) primer_acu
  FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted,FALSE) AND Fecha_Acuerdo_de_Pago BETWEEN '2025-12-01' AND '2026-11-30'
    AND UPPER(IFNULL(Estado__c,'')) NOT IN ('CANCELACION TDC') AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c,'')),'ANULADO PROPUESTA')
  GROUP BY 1),
pag AS (
  SELECT Contacto__c, COUNT(*) n_pag, SUM(Valor_Pago__c) valor_pag, MIN(SAFE_CAST(SUBSTR(Fecha_Pago__c,1,10) AS DATE)) primer_pag
  FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
  WHERE NOT IFNULL(IsDeleted,FALSE) AND UPPER(IFNULL(Estado__c,'')) != 'ANULADO'
    AND SAFE_CAST(SUBSTR(Fecha_Pago__c,1,10) AS DATE) BETWEEN '2025-12-01' AND '2026-11-30'
  GROUP BY 1),
hoy AS (
  SELECT Contacto__c, LOGICAL_OR(Operado_Por__c = 'PAZ_SALVO' OR IFNULL(Altura_mora,0) = -99) pys_hoy
  FROM `capable-arbor-209819.Campanas.Campanas_intradia` GROUP BY 1)
SELECT it.*, f.* EXCEPT(Contacto__c), IFNULL(a.n_acu,0) n_acu, a.primer_acu, IFNULL(p.n_pag,0) n_pag, IFNULL(p.valor_pag,0) valor_pag, p.primer_pag,
  IFNULL(h.pys_hoy, TRUE) pys_o_fuera_hoy, h.Contacto__c IS NULL fuera_hoy
FROM it LEFT JOIN fechas f USING (Contacto__c) LEFT JOIN acu a USING (Contacto__c) LEFT JOIN pag p USING (Contacto__c) LEFT JOIN hoy h USING (Contacto__c)
