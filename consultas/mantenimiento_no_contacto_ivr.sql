SELECT ci.Contacto__c,
       SAFE_CAST(cm.Tiempo_Hablado AS INT64) AS segundos_hablados,
       SUBSTR(CAST(cm.audio AS STRING), 70, 10) AS Telefono_1,
       ci.Operado_Por__c
FROM `capable-arbor-209819.Campanas.Campanas_intradia` ci
INNER JOIN `capable-arbor-209819.SalesForce.Campanas_Marcador` cm
  ON cm.Info1 = ci.Contacto__c
INNER JOIN `capable-arbor-209819.MySql.qnt_GestionOportunidad` gp
  ON gp.ID_ContactoSalesforce = ci.Contacto__c
INNER JOIN `capable-arbor-209819.QNT_Comercial.Intradia_Mantenimiento` cim
  ON cim.Contacto__c = ci.Contacto__c
WHERE ci.Operado_Por__c IN ("MANTENIMIENTO-ESP-QNT", "MANTENIMIENTO-QNT-MORAS-ALTAS")
  AND cim.AsesorConfirmacion IS NULL
  AND (ci.Altura_mora != -99 OR ci.Altura_mora IS NULL)
  AND (
     ci.Fecha_Acuerdo_de_Pago__c_1 < "2026-12-01"
     OR ci.Fecha_Acuerdo_de_Pago__c_1 IS NULL
  )
  AND ci.Recaudo_Mes_Actual IS NULL
  AND cm.Fecha >= "2026-12-01"
  AND cm.audio IS NOT NULL
  AND gp.ges_estadoContacto IN ("NO CONTACTADO")
  AND cm.Tiempo_Hablado > "40"
  AND gp.ges_fechaGestion >= "2026-01-01"
  AND ci.Fecha_Ultimo_contacto < "2026-11-30"
QUALIFY ROW_NUMBER() OVER (PARTITION BY ci.Contacto__c ORDER BY cm.Fecha DESC, cm.audio DESC) = 1
