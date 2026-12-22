-- Operacion_Analitica.m_contactos_black: segmento Black de cada cliente (foto mensual).
-- Copia de definitions/06_insumos_datos/definir_segmento_black.sqlx del Dataform de anbackup@
-- (última corrida 08/10/2026) con tres cambios (jcdelgadillo 10/11/2026):
--   1) los cierres de meses anteriores ya no van escritos a mano: {mes_1}, {mes_2} y {mes_3} los pone
--      segmento_black.py (mes anterior, hace 2 y hace 3 meses del mes de la foto);
--   2) old3 apuntaba a 2026_08 igual que old2: ahora es el mes de hace 3 meses;
--   3) entran CyC y QNT_COBRO_2 (y AyS desde 04/12/2026).
-- {interacciones} = Tablas_Mensuales.Interacciones_AAAA de los años que toca la ventana de 6 meses.
-- Lo lee QNT_Comercial.Intradia_Satelites (it@, cada hora a los :30) para segmento_clasificacion.

CREATE OR REPLACE TABLE `capable-arbor-209819.Operacion_Analitica.m_contactos_black`
CLUSTER BY segmento_clasificacion
OPTIONS(description='''foto mensual de la marca black. Antes en dataform operaciones analiticas definitions/06_insumos_datos/definir_segmento_black.sqlx; desde 10/11/2026 la rehace Omnic (segmento_black.py + consultas/m_contactos_black.sql) al inicio de cada mes''')
AS (

WITH tab_interacciones AS (
    SELECT
        Contacto__c,
        -- 1. WHATSAPP
        IF(COUNTIF(g.Fecha_interaccion BETWEEN DATE_SUB(DATE_TRUNC(DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 2 DAY), MONTH), INTERVAL 1 MONTH) AND DATE_SUB(DATE_TRUNC(DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 2 DAY), MONTH), INTERVAL 1 DAY) AND Canal_de_interaccion = 'I WHATSAPP') > 0, 1, 0) AS flag_wsp_ant,
        IF(COUNTIF(g.Fecha_interaccion BETWEEN DATE_SUB(DATE_TRUNC(DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 2 DAY), MONTH), INTERVAL 3 MONTH) AND DATE_SUB(DATE_TRUNC(DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 2 DAY), MONTH), INTERVAL 1 DAY) AND Canal_de_interaccion = 'I WHATSAPP') > 0, 1, 0) AS flag_wsp_3m_ant,
        IF(COUNTIF(g.Fecha_interaccion BETWEEN DATE_SUB(DATE_TRUNC(DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 2 DAY), MONTH), INTERVAL 6 MONTH) AND DATE_SUB(DATE_SUB(DATE_TRUNC(DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 2 DAY), MONTH), INTERVAL 3 MONTH), INTERVAL 1 DAY) AND Canal_de_interaccion = 'I WHATSAPP') > 0, 1, 0) AS flag_wsp_6m_3m,
        -- 2. LLAMADAS INBOUND
        IF(COUNTIF(g.Fecha_interaccion BETWEEN DATE_SUB(DATE_TRUNC(DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 2 DAY), MONTH), INTERVAL 1 MONTH) AND DATE_SUB(DATE_TRUNC(DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 2 DAY), MONTH), INTERVAL 1 DAY) AND Canal_de_interaccion = 'LLAMADAS_INBOUND') > 0, 1, 0) AS flag_inbound_ant,
        IF(COUNTIF(g.Fecha_interaccion BETWEEN DATE_SUB(DATE_TRUNC(DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 2 DAY), MONTH), INTERVAL 3 MONTH) AND DATE_SUB(DATE_TRUNC(DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 2 DAY), MONTH), INTERVAL 1 DAY) AND Canal_de_interaccion = 'LLAMADAS_INBOUND') > 0, 1, 0) AS flag_inbound_3m_ant,
        IF(COUNTIF(g.Fecha_interaccion BETWEEN DATE_SUB(DATE_TRUNC(DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 2 DAY), MONTH), INTERVAL 6 MONTH) AND DATE_SUB(DATE_SUB(DATE_TRUNC(DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 2 DAY), MONTH), INTERVAL 3 MONTH), INTERVAL 1 DAY) AND Canal_de_interaccion = 'LLAMADAS_INBOUND') > 0, 1, 0) AS flag_inbound_6m_3m
        -- (Dataform calculaba además NUEVOS_LOCALIZADOS, IVR, MAIL y SMS, pero el segmento no los usa)
    FROM ({interacciones}) AS g
    WHERE g.Fecha_interaccion BETWEEN DATE_SUB(DATE_TRUNC(DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 2 DAY), MONTH), INTERVAL 6 MONTH) AND CURRENT_DATE('America/Bogota')
      AND Canal_de_interaccion IN ('I WHATSAPP', 'LLAMADAS_INBOUND')
    GROUP BY 1
)

SELECT act.Contacto__C, act.Estado_Contacto_Inicio_Mes,
    CASE
        WHEN act.Estado_Contacto_Inicio_Mes = 'NO_LOCALIZADO'
            THEN '5. No localizado black'
        WHEN act.Estado_Contacto_Inicio_Mes = 'PERDIDO'
            THEN '4. Perdido black'
        WHEN UPPER(TRIM(act.Etapa_black)) = 'RENUENTES BLACK' AND act.Estado_Contacto_Inicio_Mes NOT IN ('PERDIDO', 'NO_LOCALIZADO')
            THEN '3. Renuentes Black'
        WHEN (old1.mejor_gestion_mes IN ('7.Acuerdo incumplido', '6.No_comfirma pago')
              OR old2.mejor_gestion_mes IN ('7.Acuerdo incumplido', '6.No_comfirma pago')
              OR old3.mejor_gestion_mes IN ('7.Acuerdo incumplido', '6.No_comfirma pago')
              OR cai.q_acuerdos_caidos_totales > 0)
            THEN '3. Renuentes Black'
        WHEN COALESCE(cai.flag_caido_ant, 0) + COALESCE(cai.flag_caido_3m_6m, 0) + COALESCE(op.flag_acuerdo_caido_3m_ant, 0)
             + COALESCE(cai.flag_caido_6m_12m, 0) + COALESCE(cai.flag_caido_12m_24m, 0) + COALESCE(cai.q_acuerdos_caidos_totales, 0) > 0
            THEN '3. Renuentes Black'
        -- Voluntad: banderas de voluntad / otras prioridades en gestiones, o inbound / WhatsApp en 6 meses
        WHEN (COALESCE(op.flag_volunta_3m_ant, 0) + COALESCE(op.flag_volunta_mes_anterior, 0)
              + COALESCE(op.flag_otras_prio_6m_3m, 0) + COALESCE(op.flag_otras_prio_mes_ant, 0) + COALESCE(op.flag_otras_prio_3m_ant, 0)
              + COALESCE(inter.flag_inbound_3m_ant, 0) + COALESCE(inter.flag_inbound_6m_3m, 0) + COALESCE(inter.flag_inbound_ant, 0)
              + COALESCE(inter.flag_wsp_3m_ant, 0) + COALESCE(inter.flag_wsp_ant, 0) + COALESCE(inter.flag_wsp_6m_3m, 0)) > 0
            THEN '1. Volundad'
        WHEN old1.mejor_gestion_mes IN ('5.En negociacion', '8.Acuerdo nuevo', '9.Confirma pago', '10.Acuerdo cumplido')
            THEN '1. Volundad'
        ELSE '2. Indeciso'
    END AS segmento_clasificacion,
    CURRENT_TIMESTAMP() AS fechahora_procesamiento,
    SESSION_USER() AS usuario
FROM `capable-arbor-209819.Campanas.Campanas_intradia` AS act
LEFT JOIN `capable-arbor-209819.Operacion_Analitica.m_gestion_oportunidad` AS op
  ON act.Contacto__c = op.Contacto__c
LEFT JOIN tab_interacciones AS inter
  ON act.Contacto__c = inter.Contacto__c
LEFT JOIN `capable-arbor-209819.Operacion_Analitica.t_acuerdos_caidos_historico` AS cai
  ON act.Contacto__c = cai.Contacto__c
LEFT JOIN `capable-arbor-209819.Tablas_Mensuales.Campanas_intradia_{mes_1}` AS old1
  ON act.Contacto__c = old1.Contacto__c
LEFT JOIN `capable-arbor-209819.Tablas_Mensuales.Campanas_intradia_{mes_2}` AS old2
  ON act.Contacto__c = old2.Contacto__c
LEFT JOIN `capable-arbor-209819.Tablas_Mensuales.Campanas_intradia_{mes_3}` AS old3
  ON act.Contacto__c = old3.Contacto__c
WHERE act.Operado_por__c IN ('QNT_COBRO', 'AVALOGIC', 'VICBRA', 'HELLO_BPO', 'SATELITE_1', 'ALVIA_TECH',
                             'CyC', 'QNT_COBRO_2', 'AyS')
QUALIFY ROW_NUMBER() OVER (PARTITION BY act.Contacto__C ORDER BY 1 DESC) = 1
);
