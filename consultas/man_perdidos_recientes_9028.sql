-- MANTENIMIENTO · perdidos recientes con el teléfono del contacto en el skill 9028 (jtortiz 16/12/2026)
-- Quiénes: MANTENIMIENTO-ESP-QNT y MANTENIMIENTO-QNT-MORAS-ALTAS del intradía, sin asesor de confirmación,
-- PERDIDO (sin contacto efectivo en 6 meses) con último contacto efectivo hace 9 meses o menos, que tuvieron
-- contacto en una llamada del marcador del skill 9028 (tiempo hablado > 0 y gestión de voz CLIENTE CONTACTADO
-- ese mismo día) en los últimos 9 meses.
-- Teléfono: el de esa llamada (la más reciente; si hubo varias el mismo día, la de más tiempo hablado).
-- Omnic pone además: filtro de cartera, tutelas, lista negra, inválidos y duplicados.
WITH ci AS (
  SELECT * FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  WHERE Operado_Por__c IN ('MANTENIMIENTO-ESP-QNT', 'MANTENIMIENTO-QNT-MORAS-ALTAS')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
)
SELECT ci.Contacto__c,
       RIGHT(REGEXP_REPLACE(CAST(cm.Telefono1 AS STRING), r'\D', ''), 10) AS Telefono_1,
       ci.Operado_Por__c,
       DATE(ci.Fecha_Ultimo_contacto) AS Fecha_Ultimo_contacto,
       cm.Fecha AS Fecha_contacto_9028,
       SAFE_CAST(cm.Tiempo_Hablado AS INT64) AS segundos_hablados,
       gp.ges_resultadoPrincipal AS tipificacion,
       ci.Saldo_Capital_cliente
FROM ci
INNER JOIN `capable-arbor-209819.QNT_Comercial.Intradia_Mantenimiento` cim
  ON cim.Contacto__c = ci.Contacto__c
INNER JOIN `capable-arbor-209819.SalesForce.Campanas_Marcador` cm
  ON cm.Info1 = ci.Contacto__c
INNER JOIN `capable-arbor-209819.MySql.qnt_GestionOportunidad` gp
  ON gp.ID_ContactoSalesforce = ci.Contacto__c AND DATE(gp.ges_fechaGestion) = cm.Fecha
WHERE ci.localizado_historico = 'PERDIDO'
  AND cim.AsesorConfirmacion IS NULL
  AND DATE(ci.Fecha_Ultimo_contacto) >= DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 9 MONTH)
  AND (ci.Altura_mora != -99 OR ci.Altura_mora IS NULL)
  AND (
     ci.Fecha_Acuerdo_de_Pago__c_1 < "2026-12-01"
     OR ci.Fecha_Acuerdo_de_Pago__c_1 IS NULL
  )
  AND ci.Recaudo_Mes_Actual IS NULL
  AND cm.Skill = "9028"
  AND cm.Fecha >= DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 9 MONTH)
  AND SAFE_CAST(cm.Tiempo_Hablado AS INT64) > 0
  AND gp.ges_estadoContacto = "CLIENTE CONTACTADO"
  AND UPPER(IFNULL(gp.ges_canal, '')) IN ('MARCADOR AUTOMATICO', 'LLAMADA', 'LLAMADA INBOUND', 'LLAMADA OUTBOUND')
QUALIFY ROW_NUMBER() OVER (PARTITION BY ci.Contacto__c
                           ORDER BY cm.Fecha DESC, SAFE_CAST(cm.Tiempo_Hablado AS INT64) DESC, gp.ges_fechaGestion DESC) = 1
ORDER BY ci.Saldo_Capital_cliente DESC
