/* ============================================================
   SALUDO DE CADA CARGA (desde el 30/09)
   WolkvoxLog guarda cada registro cargado; las cargas con saludo
   llevan "· Saludo <nombre>" en el nombre. Se toma la última carga
   del contacto ese día.
   ============================================================ */

WITH SALUDO_LOG AS (

    SELECT
        customer_id                                         AS Contacto__c,
        CAST(DATE(fecha_carga, 'America/Bogota') AS STRING) AS Fecha_dia,
        REGEXP_EXTRACT(campana_nombre, r'· Saludo (.*)$')   AS Saludo_Carga
    FROM `Temporal.WolkvoxLog`
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY customer_id, DATE(fecha_carga, 'America/Bogota')
        ORDER BY fecha_carga DESC
    ) = 1
),

BASE AS (

    SELECT
        pr.*,
        aj.Flujo,
        ci.Vr_Total_Acuerdo__c_1 AS Vr_Total_Acuerdo,

        /* Saludo o flujo que escuchó el cliente:
           1. Saludo de la carga (desde el 30/09)
           2. Flujo de Ajuste flujos1 (campaña + agente)
           3. Antes del 16/06 era un solo flujo, con un ID distinto en
              cada servidor: "Conversacional completo"
           4. Si no, el ID del flujo */
        COALESCE(
            sl.Saludo_Carga,
            /* Antes del 16/06 lo que pasó a un asesor venía del flujo
               conversacional: no se marca como "Pasado a asesor" */
            IF(aj.Flujo = 'Pasado a asesor' AND pr.Fecha_dia < '2026-06-16', NULL, aj.Flujo),
            IF(pr.Fecha_dia < '2026-06-16', 'Conversacional completo', NULL),
            CONCAT('Flujo ', pr.agent_id),
            'Sin identificar'
        ) AS Saludo

    FROM `Operacion_Analitica.Embudos_Robot_Advanced` pr

    LEFT JOIN (
        SELECT DISTINCT
            campaign_id,
            agent_id,
            Flujo
        FROM `capable-arbor-209819.Temporal.Ajuste flujos1`
    ) aj
        ON COALESCE(NULLIF(TRIM(CAST(pr.campaign_id AS STRING)), ''), 'SIN_CAMPAIGN')
           =
           COALESCE(NULLIF(TRIM(CAST(aj.campaign_id AS STRING)), ''), 'SIN_CAMPAIGN')
       AND CAST(pr.agent_id AS STRING) = CAST(aj.agent_id AS STRING)

    LEFT JOIN `Campanas.Campanas_intradia` ci
        ON pr.Contacto__c = ci.Contacto__c

    LEFT JOIN SALUDO_LOG sl
        ON pr.Contacto__c = sl.Contacto__c
       AND pr.Fecha_dia = sl.Fecha_dia
),


/* ============================================================
   RECAUDO POR CLIENTE Y MES (misma lógica original)
   Meses cerrados: Tablas_Mensuales. Mes actual: Campanas_intradia.
   ============================================================ */

RECAUDO_COMPLETO AS (

    SELECT
        Contacto__c,
        SAFE.PARSE_DATE('%Y_%m', _TABLE_SUFFIX) AS Mes_Recaudo,
        Recaudo_Mes_Actual,
        Operado_Por__c
    FROM `capable-arbor-209819.Tablas_Mensuales.Campanas_intradia_*`
    WHERE SAFE.PARSE_DATE('%Y_%m', _TABLE_SUFFIX) IS NOT NULL
      AND SAFE.PARSE_DATE('%Y_%m', _TABLE_SUFFIX)
          < DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH)

    UNION ALL

    SELECT
        Contacto__c,
        DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH) AS Mes_Recaudo,
        Recaudo_Mes_Actual,
        Operado_Por__c
    FROM `Campanas.Campanas_intradia`
),

RECAUDO_CLIENTE_MES AS (

    SELECT
        Contacto__c,
        Mes_Recaudo,
        MAX(COALESCE(Recaudo_Mes_Actual, 0)) AS Recaudo_Cliente
    FROM RECAUDO_COMPLETO
    WHERE UPPER(TRIM(COALESCE(Operado_Por__c, ''))) <> 'PAZ_SALVO'
    GROUP BY Contacto__c, Mes_Recaudo
),


/* ============================================================
   RECAUDO DE LAS VENTAS

   Meses en que el cliente tuvo venta del robot. Cada mes de recaudo
   se asigna a la última venta del cliente en ese mes o antes, para
   que un cliente con ventas en dos meses no cuente el recaudo dos veces.

   - Recaudo_Mes_Venta:   recaudo del mismo mes de la venta
   - Recaudo_Desde_Venta: mes de la venta + meses siguientes hasta hoy
   ============================================================ */

VENTAS_MES AS (

    SELECT DISTINCT
        Contacto__c,
        DATE_TRUNC(DATE(Fecha_dia), MONTH) AS Mes_Venta
    FROM `Operacion_Analitica.Embudos_Robot_Advanced`
    WHERE Venta_Humano_Identificado = 1
),

RECAUDO_ASIGNADO AS (

    SELECT
        r.Contacto__c,
        r.Mes_Recaudo,
        r.Recaudo_Cliente,
        MAX(v.Mes_Venta) AS Mes_Venta
    FROM RECAUDO_CLIENTE_MES r
    INNER JOIN VENTAS_MES v
        ON r.Contacto__c = v.Contacto__c
       AND v.Mes_Venta <= r.Mes_Recaudo
    GROUP BY 1, 2, 3
),

RECAUDO_VENTA AS (

    SELECT
        Contacto__c,
        Mes_Venta,
        SUM(IF(Mes_Recaudo = Mes_Venta, Recaudo_Cliente, 0)) AS Recaudo_Mes_Venta,
        SUM(Recaudo_Cliente)                                AS Recaudo_Desde_Venta
    FROM RECAUDO_ASIGNADO
    GROUP BY 1, 2
),


/* ============================================================
   ACUERDOS DEL DÍA (solo cantidad y fechas)

   El valor ya viene en Embudos_Robot_Advanced.Valor_Acuerdo.
   Se agrupa por contacto y día ANTES de cruzar, para no multiplicar
   los acuerdos por el número de llamadas.
   ============================================================ */

ACUERDOS_DIA AS (

    SELECT
        ID_ContactoSalesforce                         AS Contacto__c,
        CAST(DATE(acu_FechaAcuerdoDePago) AS STRING)  AS Fecha_dia,
        COUNT(*)                                      AS Cantidad_Acuerdos,
        MIN(acu_FechaAcuerdoDePago)                   AS Fecha_Primer_Acuerdo,
        MAX(acu_FechaAcuerdoDePago)                   AS Fecha_Ultimo_Acuerdo
    FROM `MySql.qnt_AcuerdoPago`
    WHERE ID_ContactoSalesforce IS NOT NULL
    GROUP BY 1, 2
),


/* ============================================================
   COSTO WOLKVOX POR DÍA Y SERVIDOR (Gastos_Wolkvox_Diario)
   Solo operacion-interna y qnt_digital, desde julio 2026.
   ============================================================ */

COSTO_DIA AS (

    SELECT
        CAST(fecha AS STRING) AS Fecha_dia,
        servidor,
        costo_ivr, costo_tts, costo_asr, costo_nlp, costo_robot,
        tarifa_ivr, tarifa_tts, tarifa_asr
    FROM `capable-arbor-209819.Operacion_Analitica.Gastos_Wolkvox_Diario`
),


/* ============================================================
   TTS Y ASR POR LLAMADA (Wolkvox_Consumo_Llamada, diagram_8 y
   diagram_7 por conn_id). conn_id = CONN_ID del CDR sin "ivr.".
   ============================================================ */

CONSUMO_LLAMADA AS (

    SELECT
        CAST(fecha AS STRING) AS Fecha_dia,
        servidor,
        conn_id,
        tts_creditos,
        tts_caracteres,
        asr_segundos
    FROM `capable-arbor-209819.Operacion_Analitica.Wolkvox_Consumo_Llamada`
    WHERE conn_id != ''
),


/* ============================================================
   BASE FINAL
   ============================================================ */

BASE_FINAL AS (

    SELECT
        b.*,

        ad.Cantidad_Acuerdos,
        ad.Fecha_Primer_Acuerdo,
        ad.Fecha_Ultimo_Acuerdo,

        rv.Recaudo_Mes_Venta,
        rv.Recaudo_Desde_Venta,

        cd.costo_ivr  AS Costo_IVR_Dia_Servidor,
        cd.costo_tts  AS Costo_TTS_Dia_Servidor,
        cd.costo_asr  AS Costo_ASR_Dia_Servidor,
        cd.costo_nlp  AS Costo_NLP_Dia_Servidor,

        /* Consumo propio de la llamada */
        cl.tts_creditos  AS TTS_Creditos,
        cl.tts_caracteres AS TTS_Caracteres,
        cl.asr_segundos  AS ASR_Segundos,

        /* Costo exacto de la llamada con su propio consumo × tarifa */
        COALESCE(b.Duracion_Seg, 0) / 60 * cd.tarifa_ivr AS Exacto_IVR,
        COALESCE(cl.tts_creditos, 0) * cd.tarifa_tts     AS Exacto_TTS,
        COALESCE(cl.asr_segundos, 0) / 60 * cd.tarifa_asr AS Exacto_ASR,

        /* Parte de la llamada en el costo de su servidor ese día: por
           duración (IVR cuadra exacto con la suma de segundos); si el día
           no tiene duración, partes iguales. */
        SAFE_DIVIDE(
            COALESCE(b.Duracion_Seg, 0),
            SUM(COALESCE(b.Duracion_Seg, 0)) OVER (PARTITION BY b.Fecha_dia, b.servidor)
        ) AS Part_Duracion,
        1 / COUNT(*) OVER (PARTITION BY b.Fecha_dia, b.servidor) AS Part_Llamada,

        /* Valor del acuerdo del contacto ese día (está en una sola fila).
           BIGNUMERIC: mismo tipo que tenía antes en el tablero. */
        CAST(MAX(b.Valor_Acuerdo) OVER (
            PARTITION BY b.Contacto__c, b.Fecha_dia
        ) AS BIGNUMERIC) AS Vr_AcuerdoPago,

        /* Columna que ya existía en la fuente de datos del tablero */
        ROW_NUMBER() OVER (
            PARTITION BY b.Contacto__c, b.Venta_Humano_Identificado
            ORDER BY b.campaign_id, b.agent_id
        ) AS rn,

        /* Una sola fila por contacto y día para contar la venta */
        ROW_NUMBER() OVER (
            PARTITION BY b.Contacto__c, b.Fecha_dia
            ORDER BY
                b.Venta_Humano_Identificado DESC,
                IF(b.Valor_Acuerdo IS NULL, 1, 0),
                CAST(b.campaign_id AS STRING),
                CAST(b.agent_id AS STRING)
        ) AS rn_venta,

        /* Una sola fila por contacto y mes para el recaudo */
        ROW_NUMBER() OVER (
            PARTITION BY b.Contacto__c, DATE_TRUNC(DATE(b.Fecha_dia), MONTH)
            ORDER BY
                b.Venta_Humano_Identificado DESC,
                DATE(b.Fecha_dia),
                IF(b.Valor_Acuerdo IS NULL, 1, 0),
                CAST(b.campaign_id AS STRING),
                CAST(b.agent_id AS STRING)
        ) AS rn_recaudo

    FROM BASE b

    LEFT JOIN ACUERDOS_DIA ad
        ON b.Contacto__c = ad.Contacto__c
       AND b.Fecha_dia = ad.Fecha_dia
       AND b.Venta_Humano_Identificado = 1

    LEFT JOIN RECAUDO_VENTA rv
        ON b.Contacto__c = rv.Contacto__c
       AND DATE_TRUNC(DATE(b.Fecha_dia), MONTH) = rv.Mes_Venta

    LEFT JOIN COSTO_DIA cd
        ON b.Fecha_dia = cd.Fecha_dia
       AND b.servidor = cd.servidor

    LEFT JOIN CONSUMO_LLAMADA cl
        ON b.Fecha_dia = cl.Fecha_dia
       AND b.servidor = cl.servidor
       AND REGEXP_REPLACE(LTRIM(b.CONN_ID, "'"), r'^ivr\.', '') = cl.conn_id
)


/* ============================================================
   RESULTADO FINAL
   Venta = Venta_Humano_Identificado (llamada del robot antes del
   acuerdo, con hora exacta). Ya no se recalcula con qnt_AcuerdoPago.
   ============================================================ */

SELECT

    * EXCEPT (rn_venta, rn_recaudo, Recaudo_Mes_Venta, Recaudo_Desde_Venta,
              Costo_IVR_Dia_Servidor, Costo_TTS_Dia_Servidor, Costo_ASR_Dia_Servidor,
              Costo_NLP_Dia_Servidor, Part_Duracion, Part_Llamada,
              Exacto_IVR, Exacto_TTS, Exacto_ASR),

    /* ---------------- COSTO DE LA LLAMADA (Wolkvox) ----------------
       Costo exacto de la llamada (su duración, sus créditos de TTS y sus
       segundos de ASR × tarifa) + su parte, por duración, de lo que el
       servidor gastó ese día en llamadas que no están en el embudo. Así
       cada saludo carga su consumo real y el total cuadra con Wolkvox.
       Días sin detalle por llamada: todo sale del reparto por duración.
       Si el detalle suma más que el total del día (se bajó más tarde), el
       sobrante queda en 0 y no se reparte nada negativo. */

    Exacto_IVR + GREATEST(Costo_IVR_Dia_Servidor - SUM(Exacto_IVR) OVER (PARTITION BY Fecha_dia, servidor), 0)
                 * COALESCE(Part_Duracion, Part_Llamada) AS Costo_IVR,
    Exacto_TTS + GREATEST(Costo_TTS_Dia_Servidor - SUM(Exacto_TTS) OVER (PARTITION BY Fecha_dia, servidor), 0)
                 * COALESCE(Part_Duracion, Part_Llamada) AS Costo_TTS,
    Exacto_ASR + GREATEST(Costo_ASR_Dia_Servidor - SUM(Exacto_ASR) OVER (PARTITION BY Fecha_dia, servidor), 0)
                 * COALESCE(Part_Duracion, Part_Llamada) AS Costo_ASR,
    Exacto_IVR + Exacto_TTS + Exacto_ASR
        + (GREATEST(Costo_IVR_Dia_Servidor - SUM(Exacto_IVR) OVER (PARTITION BY Fecha_dia, servidor), 0)
           + GREATEST(Costo_TTS_Dia_Servidor - SUM(Exacto_TTS) OVER (PARTITION BY Fecha_dia, servidor), 0)
           + GREATEST(Costo_ASR_Dia_Servidor - SUM(Exacto_ASR) OVER (PARTITION BY Fecha_dia, servidor), 0)
           + Costo_NLP_Dia_Servidor)
          * COALESCE(Part_Duracion, Part_Llamada) AS Costo_Robot,

    /* ---------------- VENTA ---------------- */

    IF(Venta_Humano_Identificado = 1 AND rn_venta = 1, 1, 0)
        AS Acuerdo_Unico,

    IF(Venta_Humano_Identificado = 1 AND rn_venta = 1, 1, 0)
        AS Cliente_Con_Venta_Unico,

    IF(Venta_Humano_Identificado = 1 AND rn_venta = 1, COALESCE(Vr_AcuerdoPago, 0), CAST(0 AS BIGNUMERIC))
        AS Vr_Total_Acuerdo_Unico,

    IF(Venta_Humano_Identificado = 1 AND rn_venta = 1, COALESCE(Cantidad_Acuerdos, 0), 0)
        AS Cantidad_Acuerdos_Unico,

    /* ---------------- RECAUDO ---------------- */

    /* Recaudo del mes de la venta (misma lógica que antes) */
    IF(Venta_Humano_Identificado = 1 AND rn_recaudo = 1, COALESCE(Recaudo_Mes_Venta, 0), 0)
        AS Recaudo_Total_Unico,

    /* Recaudo desde el mes de la venta hasta hoy */
    IF(Venta_Humano_Identificado = 1 AND rn_recaudo = 1, COALESCE(Recaudo_Desde_Venta, 0), 0)
        AS Recaudo_Desde_Venta_Unico,

    IF(Venta_Humano_Identificado = 1 AND rn_recaudo = 1 AND Recaudo_Mes_Venta > 0, 1, 0)
        AS Cliente_Con_Recaudo_Unico,

    IF(Venta_Humano_Identificado = 1 AND rn_recaudo = 1 AND Recaudo_Desde_Venta > 0, 1, 0)
        AS Cliente_Con_Recaudo_Desde_Venta_Unico

FROM BASE_FINAL
