/* m_mantenimiento_operadores — reconstrucción completa
   Copia del SELECT que usa Dataform (cuenta anbackup@qnt.com.co, MERGE del 07/09/2026),
   con las MISMAS columnas que tiene hoy la tabla (sin fecha_corte, periodo_foto ni Estado__c).
   Se reconstruye entera (no MERGE) para que salgan los clientes que ya no cumplen.
   Ojo: lee Campanas.Campanas_intradia y el intradía la lee a ella (nicho_mes = 'MANTENIMIENTO_OPERADORES').
   Correr justo después de un :45 del intradía; el intradía siguiente toma los datos nuevos. */
CREATE OR REPLACE TABLE `capable-arbor-209819.Operacion_Analitica.m_mantenimiento_operadores`
OPTIONS(description='''acuerdos vigentes/generado/pendiente aprobación  con al menos dos cuotas en los ultimos 3 meses, operadores Externos, JUD, Recaudo. Mora máxima 1. Proceso en dataform''')
AS
SELECT * EXCEPT(fecha_corte, periodo_foto, Estado__c) FROM (
                

WITH acuerdos_0 AS (
  SELECT
    Id,
    Contacto__c,
    CreatedDate,
    LastModifiedDate,
    Dia_Pago_Cuota_Mensual__c,
    UPPER(TRIM(Estado__c)) AS Estado__c,
    Fecha_Acuerdo_de_Pago__c,
    Plazo_aceptado__c,
    Saldo__c,
    Vr_Cuota_1__c,
    Vr_Cuota_Mensual__c,
    Vr_Total_Acuerdo__c,
    CuotaInicialPagada__c,
    FechaPagoCuotaInicial__c,
    Fecha_Siguiente_Pago__c,
    Cantidad_cuotas_pagadas_al_dia__c,
    Total_recaudo__c,
    TotalPagadoCalculado__c,
    Valor_en_mora__c,
    Cuotas_en_mora__c
  FROM `capable-arbor-209819.SalesForce.Acuerdo_Pago__c`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC) = 1
),

acuerdo_1 AS (
  SELECT
    Id,
    Contacto__c,
    CreatedDate,
    LastModifiedDate,
    Dia_Pago_Cuota_Mensual__c,
    Estado__c,
    Fecha_Acuerdo_de_Pago__c,
    Plazo_aceptado__c,
    Saldo__c,
    Vr_Cuota_1__c,
    Vr_Cuota_Mensual__c,
    Vr_Total_Acuerdo__c,
    CuotaInicialPagada__c,
    FechaPagoCuotaInicial__c,
    Fecha_Siguiente_Pago__c,
    Cantidad_cuotas_pagadas_al_dia__c,
    Total_recaudo__c,
    TotalPagadoCalculado__c,
    COALESCE(Valor_en_mora__c, 0) AS Valor_en_mora__c,
    Cuotas_en_mora__c
  FROM acuerdos_0
  WHERE DATE(Fecha_Acuerdo_de_Pago__c) >= DATE_SUB(DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH), INTERVAL 3 MONTH)
    AND DATE(Fecha_Acuerdo_de_Pago__c) <= CURRENT_DATE('America/Bogota')
    -- Únicamente acuerdos activos/vigentes. Excluye explícitamente Paz y Salvo / Pagados.
    AND LOWER(Estado__c) IN ('pendiente aprobacion', 'vigente', 'generado', 'pagado pte pys')
    AND COALESCE(Plazo_aceptado__c, 0) >= 2
    AND COALESCE(Vr_Cuota_1__c, 0) > 0
    AND Vr_Cuota_Mensual__c > 0
    AND COALESCE(Cuotas_en_mora__c, 0) <= 1
    AND Vr_Total_Acuerdo__c > 0
    AND LOWER(CAST(CuotaInicialPagada__c AS STRING)) = 'true'
    AND DATE(SUBSTR(CAST(FechaPagoCuotaInicial__c AS STRING), 1, 10)) < CURRENT_DATE('America/Bogota')
)

SELECT
  -- 1. FOTO MENSUAL (HISTÓRICO)
  DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH)            AS fecha_corte,   -- Ej: 2026-09-01
  FORMAT_DATE('%Y_%m', CURRENT_DATE('America/Bogota'))          AS periodo_foto,  -- Ej: '2026_09'

  -- 2. LLAVES Y DIMENSIONES
  TRIM(a.Contacto__c)                                           AS Contacto__c,
  a.Operado_Por__c,
  a.Fecha_Acuerdo_de_Pago__c_1,
  a.Acuerdos_vigentes,
  CAST(a.Saldo_Capital_cliente AS INT64)                        AS Saldo_Capital_cliente,
  a.Entidad_principal,
  CAST(a.Vr_Cuota_Inicial__c_1 AS INT64)                        AS Vr_Cuota_Inicial__c_1,
  CAST(a.Valor_en_mora__c_1 AS INT64)                            AS Valor_en_mora__c_1,
  a.Fecha_Cuota_Inicial__c_1,
  a.Estado_Contacto_Inicio_Mes,
  a.Altura_mora,
  b.Valor_en_mora__c,
  b.Plazo_aceptado__c,
  CAST(b.Saldo__c AS INT64)                                     AS Saldo__c,
  b.Cuotas_en_mora__c,
  b.Estado__c,

  -- 3. AUDITORÍA OBLIGATORIA
  CURRENT_TIMESTAMP()                                           AS fecha_actualizacion,
  SESSION_USER()                                                AS usuario_actualizador

FROM `capable-arbor-209819.Campanas.Campanas_intradia` AS a
INNER JOIN acuerdo_1 AS b
  ON TRIM(a.Contacto__c) = TRIM(b.Contacto__c)
WHERE 1=1
  -- Solo operadores vigentes activos (PAZ_SALVO está excluido en las constantes)
  AND a.Operado_Por__c IN ('DIGITAL_1', 'DIGITAL_2', 'DIGITAL_ESPECIAL', 'QNT_COBRO', 'AVALOGIC', 'QNT_JUD', 'VICBRA', 'MANTENIMIENTO-QNT', 'QNT_PERSONA_JURIDICA', 'GENNIALS_BPO_CD', 'QNT_RBK_1.2', 'QNT_RBK_1.1', 'QNT_RECAUDO', 'HELLO_BPO', 'SATELITE_1', 'MANTENIMIENTO-QNT-MORAS-ALTAS', 'QNT_RBK_2', 'MANTENIMIENTO-ESP-QNT', 'MANTENIMIENTO_DIGITAL')
  -- Excluye estrictamente a cualquier cliente con Altura de mora = -99 (Paz y Salvo / Pagados)
  AND (a.Altura_mora != -99 OR a.Altura_mora IS NULL)
  AND COALESCE(a.Altura_mora, 0) != -99

-- Lógica Incremental: Reemplaza la foto del mes en curso si se re-ejecuta
AND DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH) = DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH)

QUALIFY ROW_NUMBER() OVER (
  PARTITION BY TRIM(a.Contacto__c) ORDER BY DATE(b.Fecha_Acuerdo_de_Pago__c) DESC, b.Id DESC
) = 1
);
