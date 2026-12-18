-- DIGITAL: % de venta por tipo de base, octubre y noviembre 2026 (jcdelgadillo 16/12/2026).
-- Base del mes M = clientes de DIGITAL en la foto de cierre del mes anterior (cómo estaban al arrancar M), que siguen
-- en DIGITAL en la foto de M; salen mora -99, saldo 0, PYS y los que arrancaron con acuerdo abierto (vigente,
-- pendiente, generado, pagado pte pys). Venta = acuerdo regla del comité con Fecha_Acuerdo_de_Pago en M.
-- Una fila por cliente y mes. Mes 2026-12 = la foto de hoy (para puntuar la base actual; sin resultado aún).
WITH ini AS (
  SELECT DATE '2026-10-01' AS mes, * FROM `capable-arbor-209819.Tablas_Mensuales.Campanas_intradia_2026_09`
  UNION ALL SELECT DATE '2026-11-01', * FROM `capable-arbor-209819.Tablas_Mensuales.Campanas_intradia_2026_10`
),
fin AS (
  SELECT DATE '2026-10-01' AS mes, Contacto__c, Operado_Por__c, Num_Barridos_mes, num_contacto_titular_mes, Fecha_Ultimo_contacto
    FROM `capable-arbor-209819.Tablas_Mensuales.Campanas_intradia_2026_10`
  UNION ALL SELECT DATE '2026-11-01', Contacto__c, Operado_Por__c, Num_Barridos_mes, num_contacto_titular_mes, Fecha_Ultimo_contacto
    FROM `capable-arbor-209819.Tablas_Mensuales.Campanas_intradia_2026_11`
),
b AS (
  SELECT i.mes, i.Contacto__c,
    UPPER(i.Operado_Por__c) AS Operador, i.localizado_historico AS Estado,
    DATE_DIFF(i.mes, DATE(i.Fecha_Ultimo_contacto), MONTH) AS meses_sin_contacto,
    DATE_DIFF(i.mes, DATE(i.Fecha_Primer_contacto), MONTH) AS meses_desde_primer_contacto,
    SAFE_CAST(i.Saldo_Capital_cliente AS FLOAT64) AS saldo, i.Entidad_principal AS Banco,
    SAFE_CAST(i.TiempoCastigo__c AS FLOAT64) AS castigo, SAFE_CAST(i.Edad__c AS FLOAT64) AS edad,
    SAFE_CAST(i.numero_acuerdos AS FLOAT64) AS acuerdos_previos, UPPER(IFNULL(i.Estado_Acuerdo_Pago_1, 'SIN ACUERDO')) AS ult_acuerdo,
    SAFE_CAST(i.pct_mejor_oferta AS FLOAT64) AS pct_oferta, SAFE_CAST(i.Mejor_Descuento AS FLOAT64) AS descuento,
    i.segmento_comercial, i.segmentacion_analitica, i.nivel_intencion_pago, i.Etapa_Black, i.Prioritario,
    i.Resultado_Detalle__c_mejor_gestion_mes AS mejor_gestion_mes_ant, i.Resultado_Principal__c_mejor_gestion_mes AS mejor_res_mes_ant,
    i.Canal_Ult_Contacto, SAFE_CAST(i.Total_Barridos AS FLOAT64) AS total_barridos,
    (COALESCE(i.email_1, i.email_2, i.email_3) IS NOT NULL) AS tiene_correo, i.Hora_Recomendado,
    SAFE_CAST(i.Recaudo_Mes_Pasado_1 AS FLOAT64) AS rec_m1, i.Fecha_Ultimo_Pago
  FROM ini i
  WHERE STARTS_WITH(UPPER(i.Operado_Por__c), 'DIGITAL')
    AND IFNULL(i.Altura_mora, 0) != -99 AND IFNULL(i.Saldo_Capital_cliente, 0) > 0
    AND UPPER(IFNULL(i.Estado_Acuerdo_Pago_1, '')) NOT IN ('VIGENTE', 'PENDIENTE APROBACION', 'GENERADO', 'PAGADO PTE PYS')
    AND UPPER(IFNULL(i.Estado_Acuerdo_Pago_1, '')) NOT LIKE '%PYS%'
  QUALIFY ROW_NUMBER() OVER (PARTITION BY i.mes, i.Contacto__c ORDER BY i.Fecha DESC) = 1
),
acu AS (
  SELECT DATE_TRUNC(Fecha_Acuerdo_de_Pago, MONTH) AS mes, Contacto__c, COUNT(*) AS n, SUM(Vr_Cuota_1__c) AS cuota1,
    MIN(DATETIME(TIMESTAMP(SUBSTR(CreatedDate, 1, 19)), 'America/Bogota')) AS creado, ANY_VALUE(UPPER(Canal_Acuerdo__c)) AS canal_acuerdo
  FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE Fecha_Acuerdo_de_Pago BETWEEN '2026-10-01' AND '2026-11-30' AND NOT IFNULL(IsDeleted, FALSE)
    AND UPPER(Estado__c) IN ('VIGENTE', 'PENDIENTE APROBACION', 'GENERADO', 'PAGADO PTE PYS')
    AND UPPER(IFNULL(Canal_Acuerdo__c, '')) NOT LIKE '%TARJETA%'
  GROUP BY 1, 2
),
f AS (SELECT * FROM fin QUALIFY ROW_NUMBER() OVER (PARTITION BY mes, Contacto__c ORDER BY Contacto__c) = 1)
SELECT b.*, UPPER(f.Operado_Por__c) AS Operador_fin, f.Num_Barridos_mes AS barridos_mes,
  (DATE_TRUNC(DATE(f.Fecha_Ultimo_contacto), MONTH) = b.mes) AS contactado_mes,
  (acu.Contacto__c IS NOT NULL) AS venta, acu.cuota1, acu.creado, acu.canal_acuerdo
FROM b JOIN f USING (mes, Contacto__c)
LEFT JOIN acu USING (mes, Contacto__c)
WHERE STARTS_WITH(UPPER(f.Operado_Por__c), 'DIGITAL')
