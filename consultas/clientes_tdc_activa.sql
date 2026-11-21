-- Clientes con tarjeta de crédito QNT activa (TDC en poder del cliente), una fila por contrato.
-- Corregida 10/11/2026 sobre la consulta original del Excel Clientes_TDC_activa_2026-11-10.xlsx:
--   1. Define `hoy` (la original lo usaba sin declararlo).
--   2. Saca los contratos con fecha de baja real en TDC_fecha_cancelacion (43 seguían "en poder del cliente").
--   3. Cruza el cliente también por la cédula de TDC_Stock (152 contratos no cruzaban por número de contrato).
--   4. No excluye Canal Directo/WhatsApp: los deja con la columna Canal_cliente para filtrar en el Excel
--      (la original los quitaba en el WHERE: 782 tarjetas, casi todas Membresía y Rebancarización de 2026).
--   5. Separa los acuerdos por Plan Especial: "Tarjeta de credito" (la tarjeta misma, saldo casi siempre 0),
--      "Membresia*" y deuda QNT (ESTANDAR, CORONA, alivios...). La original sumaba los tres: 1.137 clientes con
--      "acuerdo vigente" y deuda 0 porque su único acuerdo vigente era el de la tarjeta. Deuda, acuerdos vigentes,
--      % a tiempo y mora QNT salen solo de la deuda QNT; se agregan % a tiempo de la tarjeta y de la membresía
--      según el plan de pagos QNT (el % de la tarjeta según el banco sigue saliendo de Base_Estado_TDC).
--   6. Cliente desde = primer acuerdo en cualquier estado (antes solo VIGENTE/PAGADO: 85 tarjetas activadas
--      antes de ser "clientes").
--   7. Cuota de manejo con TDC_Cuota_Manejo (al día) en vez de TDC_Consolidado_Cuota_Manejo (parado en may-2025).
--      La cuota de manejo se cobra dentro del extracto de la tarjeta: su "a tiempo" es el de la tarjeta.
--   8. Teléfono normalizado a 10 dígitos (texto) y cédula como texto.
-- Pendiente de definir con negocio: regla de los 6 meses para la cancelación y qué es línea roja / azul.

DECLARE hoy DATE DEFAULT CURRENT_DATE('America/Bogota');

WITH
bajas AS (  -- contratos con fecha de baja real
  SELECT DISTINCT CAST(CUENTA AS STRING) contrato
  FROM `capable-arbor-209819.Sistemas_de_Informacion.TDC_fecha_cancelacion`
  WHERE SAFE.PARSE_DATE('%Y-%m-%d', FECBAJA) BETWEEN DATE '2000-01-01' AND hoy
),
pob AS (  -- tarjetas en poder del cliente, 1 fila por contrato (plástico más reciente)
  SELECT CAST(Contrato AS STRING) contrato, CAST(NumeroIndentificacion AS STRING) ced_stock,
         SAFE.PARSE_DATE('%Y-%m-%d', SUBSTR(CAST(FechaActivacion AS STRING), 1, 10)) f_activacion,
         TipoProducto, EstadoTarjeta, EstadoContrato
  FROM `capable-arbor-209819.Sistemas_de_Informacion.TDC_Stock`
  WHERE EstadoTDC = 'EN PODER DEL CLIENTE'
    AND CAST(Contrato AS STRING) NOT IN (SELECT contrato FROM bajas)
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contrato ORDER BY FechaActivacion DESC) = 1
),
con_all AS (  -- última versión de cada contacto
  SELECT ID_Contacto, ID_salesforce, con_nombreCompleto, con_numeroDocumento, con_celularPreferente, con_celular,
         con_telefono, con_operadoPor, DATE(con_fechaInicio) f_inicio, DATE(con_fechaRegistro) f_registro
  FROM `capable-arbor-209819.MySql.qnt_Contacto`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_Contacto ORDER BY con_fechaActualiza DESC) = 1
),
map_tar AS (
  SELECT tar_numeroDeContrato contrato, ID_ContactoFK fk
  FROM `capable-arbor-209819.MySql.qnt_TarjetaCredito`
  WHERE tar_numeroDeContrato IS NOT NULL AND ID_ContactoFK IS NOT NULL
  QUALIFY ROW_NUMBER() OVER (PARTITION BY tar_numeroDeContrato ORDER BY tar_estado = 'Entregada' DESC, tar_fechaActualiza DESC) = 1
),
map_ced AS (  -- respaldo: la cédula del banco (TDC_Stock) contra qnt_Contacto
  SELECT con_numeroDocumento ced, ARRAY_AGG(ID_Contacto ORDER BY con_operadoPor LIKE 'Canal%' , f_registro DESC LIMIT 1)[OFFSET(0)] fk
  FROM con_all WHERE con_numeroDocumento IS NOT NULL GROUP BY 1
),
base AS (
  SELECT p.*, COALESCE(t.fk, mc.fk) id_con
  FROM pob p
  LEFT JOIN map_tar t USING (contrato)
  LEFT JOIN map_ced mc ON mc.ced = p.ced_stock
),
con AS (
  SELECT b.contrato, c.* FROM base b JOIN con_all c ON c.ID_Contacto = b.id_con
),
eg AS (
  SELECT CAST(Contrato AS STRING) contrato, ANY_VALUE(CAST(Numero_de_Cedula AS STRING)) ced,
         ANY_VALUE(Nombre_Completo) nom, ANY_VALUE(CAST(Telefono AS STRING)) tel
  FROM `capable-arbor-209819.Sistemas_de_Informacion.TDC_Estado_General` GROUP BY 1
),
acuerdos AS (
  SELECT a.ID_AcuerdoSalesforce id, a.ID_ContactoSalesforce contacto, a.acu_Estado estado,
         DATE(a.acu_FechaAcuerdoDePago) f_acuerdo, CAST(a.acu_Saldo AS FLOAT64) saldo, a.acu_DiasMora dias_mora,
         CASE WHEN LOWER(a.acu_PlanEspecial) = 'tarjeta de credito' THEN 'TDC'
              WHEN LOWER(a.acu_PlanEspecial) LIKE 'membresia%' THEN 'MEM' ELSE 'QNT' END grupo
  FROM `capable-arbor-209819.MySql.qnt_AcuerdoPago` a
  WHERE a.ID_ContactoSalesforce IN (SELECT ID_salesforce FROM con)
),
plan AS (
  SELECT p.ID_AcuerdoPagoSalesforce id, p.pla_estado estado, DATE(p.pla_fechaPagoCuota) f_vence,
         DATE(p.pla_fechaPasoAPagada) f_pagada,
         CAST(p.pla_valorCuota AS FLOAT64) - COALESCE(CAST(p.pla_saldoPagado AS FLOAT64), 0) pendiente
  FROM `capable-arbor-209819.MySql.qnt_PlanPagos` p
  WHERE p.ID_AcuerdoPagoSalesforce IN (SELECT id FROM acuerdos)
),
acu AS (  -- deuda QNT: solo acuerdos que no son de la tarjeta ni de membresía
  SELECT a.contacto,
         MIN(a.f_acuerdo) f_primer_acuerdo,
         COUNTIF(a.estado = 'VIGENTE' AND a.grupo = 'QNT') acuerdos_vigentes,
         MAX(IF(a.estado = 'VIGENTE' AND a.grupo = 'QNT', a.dias_mora, NULL)) dias_mora_qnt_hoy,
         SUM(IF(a.estado = 'VIGENTE' AND a.grupo = 'QNT', GREATEST(COALESCE(a.saldo, 0), 0), 0)) deuda_qnt
  FROM acuerdos a GROUP BY a.contacto
),
cuotas_g AS (  -- cuotas vencidas por cliente y grupo (QNT / TDC / MEM)
  SELECT a.contacto, a.grupo,
    COUNTIF(p.estado = 'PAGADA' AND p.f_pagada IS NOT NULL AND p.f_vence < hoy AND p.f_pagada <= p.f_vence) a_tiempo,
    COUNTIF(p.estado = 'PAGADA' AND p.f_pagada IS NOT NULL AND p.f_vence < hoy)
      + COUNTIF(a.estado = 'VIGENTE' AND p.estado IN ('PENDIENTE PAGO', 'ABONADA') AND p.f_vence < hoy) evaluadas,
    COUNTIF(p.estado = 'PAGADA' AND DATE_DIFF(p.f_pagada, p.f_vence, DAY) > 30)
      + COUNTIF(a.estado = 'VIGENTE' AND p.estado IN ('PENDIENTE PAGO', 'ABONADA') AND DATE_DIFF(hoy, p.f_vence, DAY) > 30) cuotas_mora30
  FROM plan p JOIN acuerdos a ON a.id = p.id
  GROUP BY 1, 2
),
cuotas AS (
  SELECT contacto,
    SUM(IF(grupo = 'QNT', a_tiempo, 0)) a_tiempo, SUM(IF(grupo = 'QNT', evaluadas, 0)) evaluadas,
    SUM(IF(grupo = 'QNT', cuotas_mora30, 0)) cuotas_mora30,
    SUM(IF(grupo = 'TDC', a_tiempo, 0)) tdc_a_tiempo, SUM(IF(grupo = 'TDC', evaluadas, 0)) tdc_evaluadas,
    SUM(IF(grupo = 'MEM', a_tiempo, 0)) mem_a_tiempo, SUM(IF(grupo = 'MEM', evaluadas, 0)) mem_evaluadas
  FROM cuotas_g GROUP BY 1
),
hist AS (  -- estado mensual de la tarjeta (nov-2024 a oct-2026), sin meses cancelada
  SELECT CONTRATOS contrato, COUNT(*) meses, COUNTIF(COALESCE(Dias_Mora, 0) = 0) meses_al_dia, MAX(Dias_Mora) max_mora_hist
  FROM `capable-arbor-209819.Sistemas_de_Informacion.Base_Estado_TDC_20*`
  WHERE _TABLE_SUFFIX IN ('24_11','24_12','25_01','25_02','25_03','25_04','25_05','25_06','25_07','25_08','25_09','25_10','25_11','25_12',
                          '26_01','26_02','26_03','26_04','26_05','26_06','26_07','26_08','26_09','26_10')
    AND Estado != 'CANCELADA'
  GROUP BY 1
),
inttec AS (SELECT CAST(ITNROCTO AS STRING) contrato, MAX(ITDIAMOR) dias_mora_tdc_hoy, MAX(ITVRCUAC) cupo_inttec
           FROM `capable-arbor-209819.Sistemas_de_Informacion.TDC_Inttec` GROUP BY 1),
dia AS (SELECT CAST(Numero_de_contrato AS STRING) contrato, MAX(Cupo_total) cupo_total, MAX(Cupo_disponible) cupo_disp, MAX(Dias_de_mora) dias_mora_dia
        FROM `capable-arbor-209819.Sistemas_de_Informacion.TDC_TarjetasDiaGeneral` GROUP BY 1),
rp AS (SELECT CAST(Contrato AS STRING) contrato, SUM(Saldo_actual) saldo_rp FROM `capable-arbor-209819.Sistemas_de_Informacion.TDC_RP_BPM` GROUP BY 1),
cm AS (  -- cuota de manejo hoy (TDC_Cuota_Manejo, al día)
  SELECT CAST(Contrato AS STRING) contrato,
         ARRAY_AGG(STRUCT(Concepto_Cobro AS concepto, Valor AS valor, Meses_Transcurridos AS meses, Fecha_ultimo_cobro AS ult)
                   ORDER BY Fecha_ultimo_cobro DESC LIMIT 1)[OFFSET(0)] m
  FROM `capable-arbor-209819.Sistemas_de_Informacion.TDC_Cuota_Manejo` GROUP BY 1
),
mem AS (
  SELECT ID_ContactoSalesforce contacto,
         ARRAY_AGG(STRUCT(mem_estado AS est, DATE(mem_fechaVenta) AS fv) ORDER BY mem_fechaVenta DESC LIMIT 1)[OFFSET(0)] m
  FROM `capable-arbor-209819.MySql.qnt_Membresia` WHERE mem_nombreDeMembresia LIKE 'Programa Renv 6%' GROUP BY 1
)
SELECT
  COALESCE(c.con_nombreCompleto, eg.nom) AS Nombre_completo,
  COALESCE(CAST(c.con_numeroDocumento AS STRING), eg.ced, b.ced_stock) AS Cedula,
  (SELECT RIGHT(REGEXP_REPLACE(x, r'\D', ''), 10)
     FROM UNNEST([c.con_celularPreferente, c.con_celular, c.con_telefono, eg.tel]) x WITH OFFSET o
     WHERE REGEXP_CONTAINS(REGEXP_REPLACE(x, r'\D', ''), r'^(57)?3\d{9}$') ORDER BY o LIMIT 1) AS Telefono,
  c.ID_salesforce AS Contacto_c,
  b.contrato AS Contrato_TDC,
  b.TipoProducto AS Tipo_producto,
  b.EstadoTarjeta AS Estado_plastico,
  IF(c.con_operadoPor IN ('Canal_Directo_Personas', 'Canal_DIRECTO_Personas', 'Canal_WhatsApp_Personas', 'VENTA'),
     'Canal Directo', 'QNT') AS Canal_cliente,
  c.con_operadoPor AS Operado_por,
  COALESCE(a.f_primer_acuerdo, c.f_inicio, c.f_registro) AS Cliente_desde,
  DATE_DIFF(hoy, COALESCE(a.f_primer_acuerdo, c.f_inicio, c.f_registro), MONTH) AS Meses_como_cliente,
  b.f_activacion AS Fecha_activacion_TDC,
  DATE_DIFF(hoy, b.f_activacion, MONTH) AS Meses_tarjeta_activa,
  IF(mem.contacto IS NOT NULL, 'SI', 'NO') AS Renovo_Renv6,
  mem.m.est AS Estado_membresia_Renv6,
  mem.m.fv AS Fecha_venta_Renv6,
  ROUND(COALESCE(a.deuda_qnt, 0)) AS Deuda_pendiente_QNT,
  COALESCE(a.acuerdos_vigentes, 0) AS Acuerdos_QNT_vigentes,
  DATE_ADD(b.f_activacion, INTERVAL 6 MONTH) AS Fecha_cancelacion_6m,      -- regla por confirmar
  DATE_DIFF(DATE_ADD(b.f_activacion, INTERVAL 6 MONTH), hoy, DAY) AS Dias_para_cancelacion,
  SAFE_DIVIDE(cu.a_tiempo, cu.evaluadas) AS Pct_cuota_QNT_a_tiempo,
  cu.evaluadas AS Cuotas_QNT_evaluadas,
  SAFE_DIVIDE(cu.tdc_a_tiempo, cu.tdc_evaluadas) AS Pct_cuota_tarjeta_QNT_a_tiempo,  -- acuerdo "Tarjeta de credito" en QNT
  cu.tdc_evaluadas AS Cuotas_tarjeta_QNT_evaluadas,
  SAFE_DIVIDE(h.meses_al_dia, h.meses) AS Pct_meses_tarjeta_al_dia_banco,  -- cierres del banco con 0 días de mora (incluye cuota de manejo)
  h.meses AS Meses_tarjeta_evaluados,
  SAFE_DIVIDE(cu.mem_a_tiempo, cu.mem_evaluadas) AS Pct_cuota_membresia_a_tiempo,
  cu.mem_evaluadas AS Cuotas_membresia_evaluadas,
  cm.m.concepto AS Cuota_manejo_hoy,
  cm.m.valor AS Valor_cuota_manejo,
  cm.m.meses AS Meses_transcurridos_cuota_manejo,
  IF(COALESCE(rp.saldo_rp, 0) > 0, 'SI', 'NO') AS Recursos_propios_pendientes,
  ROUND(COALESCE(rp.saldo_rp, 0)) AS Saldo_recursos_propios,
  IF(COALESCE(h.max_mora_hist, 0) > 0 OR COALESCE(i.dias_mora_tdc_hoy, 0) > 0 OR COALESCE(d.dias_mora_dia, 0) > 0, 'SI', 'NO') AS Alguna_vez_mora_tarjeta,
  GREATEST(COALESCE(h.max_mora_hist, 0), COALESCE(i.dias_mora_tdc_hoy, 0), COALESCE(d.dias_mora_dia, 0)) AS Max_dias_mora_tarjeta,
  IF(COALESCE(cu.cuotas_mora30, 0) > 0 OR COALESCE(a.dias_mora_qnt_hoy, 0) > 30, 'SI', 'NO') AS Alguna_vez_mora_QNT_30d,
  COALESCE(d.cupo_total, i.cupo_inttec) AS Cupo_actual,
  d.cupo_disp AS Cupo_disponible
FROM base b
LEFT JOIN con c ON c.contrato = b.contrato
LEFT JOIN eg ON eg.contrato = b.contrato
LEFT JOIN acu a ON a.contacto = c.ID_salesforce
LEFT JOIN cuotas cu ON cu.contacto = c.ID_salesforce
LEFT JOIN hist h ON h.contrato = b.contrato
LEFT JOIN inttec i ON i.contrato = b.contrato
LEFT JOIN dia d ON d.contrato = b.contrato
LEFT JOIN rp ON rp.contrato = b.contrato
LEFT JOIN cm ON cm.contrato = b.contrato
LEFT JOIN mem ON mem.contacto = c.ID_salesforce
ORDER BY Nombre_completo
