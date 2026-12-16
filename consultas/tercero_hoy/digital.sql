-- DIGITAL · contacto con tercero HOY, sin contacto efectivo desde antes del 1/12 (jtortiz 16/12/2026)
-- La misma consulta de siempre, solo con los operadores de DIGITAL: DIGITAL_1, DIGITAL_2, DIGITAL_ESPECIAL, DIGITAL_MONTOS_BAJOS.
SELECT ci.Contacto__c,
       SAFE_CAST(cm.Tiempo_Hablado AS INT64) AS segundos_hablados,
       SUBSTR(CAST(cm.audio AS STRING), 70, 10) AS Telefono_1,
       ci.Operado_Por__c,
       gp.ges_fechaGestion
FROM `capable-arbor-209819.Campanas.Campanas_intradia` ci
INNER JOIN `capable-arbor-209819.SalesForce.Campanas_Marcador` cm
  ON cm.Info1 = ci.Contacto__c
INNER JOIN `capable-arbor-209819.MySql.qnt_GestionOportunidad` gp
  ON gp.ID_ContactoSalesforce = ci.Contacto__c
WHERE ci.Operado_Por__c IN ("DIGITAL_1", "DIGITAL_2", "DIGITAL_ESPECIAL", "DIGITAL_MONTOS_BAJOS")
  AND (ci.Altura_mora != -99 OR ci.Altura_mora IS NULL)
  AND (
     ci.Fecha_Acuerdo_de_Pago__c_1 < "2026-12-01"
     OR ci.Fecha_Acuerdo_de_Pago__c_1 IS NULL
  )
  AND ci.Recaudo_Mes_Actual IS NULL
  AND cm.Fecha >= "2026-12-01"
  AND cm.audio IS NOT NULL
  AND gp.ges_estadoContacto IN ("CONTACTO CON TERCERO")
  AND gp.ges_fechaGestion >= DATETIME(CURRENT_DATE('America/Bogota'))
  AND ci.Fecha_Ultimo_contacto < "2026-12-01"
QUALIFY ROW_NUMBER() OVER (PARTITION BY ci.Contacto__c ORDER BY cm.Fecha DESC, cm.audio DESC) = 1
