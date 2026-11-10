-- =====================================================================
-- Requerimiento fiduciaria (Muric) — solicitado por Coordinación Financiera 09/11/2026
-- Una fila por producto (Contacto × Oportunidad_Producto × Entidad) con identificación,
-- castigo, saldos a la compra, acuerdo y pagos mensuales 2019-09 a 2026-11.
--
-- Supuestos (sin confirmar con quien pidió):
--   * Capital, Intereses y Otros_Conceptos son los saldos A LA COMPRA (foto del banco en
--     maestra_producto), no el saldo de hoy.
--   * Intereses = Valor_Intereses__c + Valor_Interes_Mora__c.
--   * Otros_Conceptos = Valor_Otros__c tal como lo reportó cada banco (casi siempre GACS);
--     NO está validado: en BANCO DE BOGOTA2/7/9 supera al capital. Ver Alerta_Otros.
--   * Fecha_Castigo vacía o ficticia (antes de 1980: 1970-01-01, 1900…) → NULL.
--   * Mismas entidades (catalogo_entidad) de la consulta original; pagos hasta 2026-11.
-- Cambios frente a la consulta original:
--   * Faltaba una coma (Mes202402 Mes202403): febrero 2024 salía rotulado como marzo.
--   * Capital estaba en el GROUP BY: productos con capital distinto entre meses salían
--     en varias filas con los pagos repartidos. Ahora una fila por producto.
--   * maestra_producto tiene Oportunidad_Producto__c repetidos: se toma uno.
--   * LEFT JOIN a la maestra: los productos que no están ahí salen con identificación vacía.
-- =====================================================================
WITH
UNIVERSO AS (
  SELECT *
  FROM `capable-arbor-209819.Tablas_Reporteria.reporte_historico`
  WHERE catalogo_entidad IN (1,3,5,11,14,15,16,18,24,25,28,29,31,32,33,34,37,38,40,41,42,43,45,46,47,50,51,52,53,54,55,56,57,58,59,60)
    AND Estado_Base__c != 'Borrado'
    AND Contacto__c IN (SELECT Contacto__c FROM `capable-arbor-209819.Tablas_Reporteria.reporteMes`
                        WHERE Estado_Base__c != 'Borrado')
),
PAGOS AS (
  SELECT
    Contacto__c, Oportunidad_Producto__c, Entidad__c,
    -- capital del último mes, solo para productos que no estén en la maestra
    ARRAY_AGG(valor_capital__c IGNORE NULLS ORDER BY mes DESC LIMIT 1)[SAFE_OFFSET(0)] AS Capital_RH,
    SUM(IF(mes <= '2026-09' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Pagos,
    SUM(IF(mes = '2019-09' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes201909,
    SUM(IF(mes = '2019-10' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes201910,
    SUM(IF(mes = '2019-11' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes201911,
    SUM(IF(mes = '2019-12' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes201912,
    SUM(IF(mes = '2020-01' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202001,
    SUM(IF(mes = '2020-02' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202002,
    SUM(IF(mes = '2020-03' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202003,
    SUM(IF(mes = '2020-04' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202004,
    SUM(IF(mes = '2020-05' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202005,
    SUM(IF(mes = '2020-06' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202006,
    SUM(IF(mes = '2020-07' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202007,
    SUM(IF(mes = '2020-08' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202008,
    SUM(IF(mes = '2020-09' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202009,
    SUM(IF(mes = '2020-10' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202010,
    SUM(IF(mes = '2020-11' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202011,
    SUM(IF(mes = '2020-12' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202012,
    SUM(IF(mes = '2021-01' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202101,
    SUM(IF(mes = '2021-02' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202102,
    SUM(IF(mes = '2021-03' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202103,
    SUM(IF(mes = '2021-04' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202104,
    SUM(IF(mes = '2021-05' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202105,
    SUM(IF(mes = '2021-06' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202106,
    SUM(IF(mes = '2021-07' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202107,
    SUM(IF(mes = '2021-08' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202108,
    SUM(IF(mes = '2021-09' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202109,
    SUM(IF(mes = '2021-10' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202110,
    SUM(IF(mes = '2021-11' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202111,
    SUM(IF(mes = '2021-12' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202112,
    SUM(IF(mes = '2022-01' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202201,
    SUM(IF(mes = '2022-02' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202202,
    SUM(IF(mes = '2022-03' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202203,
    SUM(IF(mes = '2022-04' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202204,
    SUM(IF(mes = '2022-05' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202205,
    SUM(IF(mes = '2022-06' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202206,
    SUM(IF(mes = '2022-07' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202207,
    SUM(IF(mes = '2022-08' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202208,
    SUM(IF(mes = '2022-09' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202209,
    SUM(IF(mes = '2022-10' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202210,
    SUM(IF(mes = '2022-11' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202211,
    SUM(IF(mes = '2022-12' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202212,
    SUM(IF(mes = '2023-01' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202301,
    SUM(IF(mes = '2023-02' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202302,
    SUM(IF(mes = '2023-03' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202303,
    SUM(IF(mes = '2023-04' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202304,
    SUM(IF(mes = '2023-05' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202305,
    SUM(IF(mes = '2023-06' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202306,
    SUM(IF(mes = '2023-07' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202307,
    SUM(IF(mes = '2023-08' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202308,
    SUM(IF(mes = '2023-09' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202309,
    SUM(IF(mes = '2023-10' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202310,
    SUM(IF(mes = '2023-11' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202311,
    SUM(IF(mes = '2023-12' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202312,
    SUM(IF(mes = '2024-01' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202401,
    SUM(IF(mes = '2024-02' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202402,
    SUM(IF(mes = '2024-03' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202403,
    SUM(IF(mes = '2024-04' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202404,
    SUM(IF(mes = '2024-05' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202405,
    SUM(IF(mes = '2024-06' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202406,
    SUM(IF(mes = '2024-07' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202407,
    SUM(IF(mes = '2024-08' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202408,
    SUM(IF(mes = '2024-09' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202409,
    SUM(IF(mes = '2024-10' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202410,
    SUM(IF(mes = '2024-11' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202411,
    SUM(IF(mes = '2024-12' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202412,
    SUM(IF(mes = '2025-01' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202501,
    SUM(IF(mes = '2025-02' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202502,
    SUM(IF(mes = '2025-03' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202503,
    SUM(IF(mes = '2025-04' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202504,
    SUM(IF(mes = '2025-05' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202505,
    SUM(IF(mes = '2025-06' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202506,
    SUM(IF(mes = '2025-07' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202507,
    SUM(IF(mes = '2025-08' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202508,
    SUM(IF(mes = '2025-09' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202509,
    SUM(IF(mes = '2025-10' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202510,
    SUM(IF(mes = '2025-11' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202511,
    SUM(IF(mes = '2025-12' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202512,
    SUM(IF(mes = '2026-01' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202601,
    SUM(IF(mes = '2026-02' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202602,
    SUM(IF(mes = '2026-03' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202603,
    SUM(IF(mes = '2026-04' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202604,
    SUM(IF(mes = '2026-05' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202605,
    SUM(IF(mes = '2026-06' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202606,
    SUM(IF(mes = '2026-07' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202607,
    SUM(IF(mes = '2026-08' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202608,
    SUM(IF(mes = '2026-09' AND valor_pago_producto > 0, valor_pago_producto, 0)) AS Mes202609
  FROM UNIVERSO
  GROUP BY Contacto__c, Oportunidad_Producto__c, Entidad__c
),
ACUERDO AS (   -- misma lógica de la consulta original: último mes con acuerdo por cliente × entidad
  SELECT A.Contacto__c, A.Oportunidad_Producto__c, A.Entidad__c, A.MesAcuerdo,
         B.Plazo_aceptado__c, B.Vr_Total_Acuerdo__c
  FROM (
    SELECT Contacto__c, Oportunidad_Producto__c, Entidad__c, mes AS MesAcuerdo,
           ROW_NUMBER() OVER (PARTITION BY Contacto__c, Entidad__c ORDER BY mes DESC) AS rn
    FROM `capable-arbor-209819.Tablas_Reporteria.reporte_historico`
    WHERE id_acuerdo_pago != 'NA' AND id_acuerdo_pago IS NOT NULL
      AND catalogo_entidad IN (1,3,5,11,14,15,16,18,24,25,28,29,31,32,33,34,37,38,40,41,42,43,45,46,47,50,51,52,53,54,55,56,57,58,59,60)
  ) A
  LEFT JOIN (
    SELECT Contacto__c, Oportunidad_Producto__c, Entidad__c,
           AVG(Vr_credito_original) AS Vr_Total_Acuerdo__c, AVG(Plazo_aceptado__c) AS Plazo_aceptado__c
    FROM `capable-arbor-209819.Tablas_Reporteria.reporteMes`
    WHERE Estado_Base__c != 'Borrado'
    GROUP BY Contacto__c, Oportunidad_Producto__c, Entidad__c
  ) B USING (Contacto__c, Oportunidad_Producto__c, Entidad__c)
  WHERE A.rn = 1
),
MAESTRA AS (   -- un registro por producto
  SELECT * EXCEPT(rn) FROM (
    SELECT Oportunidad_Producto__c, Tipo_ID_Cliente__c, Id_Cliente__c, Numero_Producto__c,
           Tipo_Producto__c, Fecha_Castigo__c, Valor_Capital__c, Valor_Intereses__c,
           Valor_Interes_Mora__c, Valor_Otros__c,
           ROW_NUMBER() OVER (PARTITION BY Oportunidad_Producto__c
                              ORDER BY IF(Estado_Base__c = 'Habilitado', 0, 1), Id) AS rn
    FROM `capable-arbor-209819.Tablas_Reporteria.maestra_producto`)
  WHERE rn = 1
)
SELECT
  M.Tipo_ID_Cliente__c AS Tipo_Documento,   -- código de Salesforce (3 = NIT / persona jurídica)
  M.Id_Cliente__c AS Cedula,
  P.Entidad__c AS Entidad,
  P.Contacto__c,
  P.Oportunidad_Producto__c,
  M.Numero_Producto__c AS Numero_Producto,
  M.Tipo_Producto__c AS Tipo_Producto,
  IF(SAFE_CAST(SUBSTR(M.Fecha_Castigo__c, 1, 10) AS DATE) >= DATE '1980-01-01',
     SAFE_CAST(SUBSTR(M.Fecha_Castigo__c, 1, 10) AS DATE), NULL) AS Fecha_Castigo,
  COALESCE(M.Valor_Capital__c, P.Capital_RH) AS Capital,
  IF(M.Valor_Intereses__c IS NULL AND M.Valor_Interes_Mora__c IS NULL, NULL,
     IFNULL(M.Valor_Intereses__c, 0) + IFNULL(M.Valor_Interes_Mora__c, 0)) AS Intereses,
  M.Valor_Otros__c AS Otros_Conceptos,
  CASE WHEN M.Valor_Otros__c >= 1e9 THEN 'Valor atípico (>= 1.000 MM), revisar'
       WHEN M.Valor_Otros__c > M.Valor_Capital__c AND M.Valor_Capital__c > 0 THEN 'Otros mayor que capital'
  END AS Alerta_Otros,
  IF(M.Oportunidad_Producto__c IS NULL, 'No está en maestra_producto', NULL) AS Alerta_Maestra,
  A.MesAcuerdo,
  A.Plazo_aceptado__c AS Plazo_Acordado,
  A.Vr_Total_Acuerdo__c,
  P.Pagos AS Pagos_Totales,
  A.Vr_Total_Acuerdo__c - P.Pagos AS Diferencia,
  P.* EXCEPT (Contacto__c, Oportunidad_Producto__c, Entidad__c, Capital_RH, Pagos)
FROM PAGOS P
LEFT JOIN MAESTRA M USING (Oportunidad_Producto__c)
LEFT JOIN ACUERDO A USING (Contacto__c, Oportunidad_Producto__c, Entidad__c)
