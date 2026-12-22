-- MANTENIMIENTO · «Otras prioridades» (la base de la campaña #183275 del 16/12/2026, deducida de sus 751 registros)
-- Quiénes: clientes de Mantenimiento con AL MENOS UNA gestión cuya explicación dice «Otras Prioridades» desde el
-- 01/01/2026 (cualquier mes, no solo la mejor gestión del mes: en diciembre solo 24 de los 751 la tenían).
-- Cambios frente a la #183275 (reglas de Mantenimiento): solo ESP-QNT y MORAS-ALTAS (la campaña traía 41 de
-- MANTENIMIENTO-QNT y MANTENIMIENTO_DIGITAL), sin asesor de confirmación (traía 50) y sin PAGADO PTE PYS (traía 54).
-- Orden: la «otras prioridades» más reciente primero. Teléfono: Telefono_1 del intradía (81 % de la campaña).
WITH i AS (
  SELECT * FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
m AS (
  SELECT Contacto__c, ANY_VALUE(AsesorConfirmacion) AS asesor
  FROM `capable-arbor-209819.QNT_Comercial.Intradia_Mantenimiento` GROUP BY 1
),
op AS (
  SELECT ID_ContactoSalesforce AS Contacto__c, MAX(ges_fechaGestion) AS ult_op, COUNT(*) AS veces_op
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE ges_fechaGestion >= '2026-01-01'
    AND UPPER(IFNULL(ges_explicacion, '')) LIKE '%OTRAS PRIORIDADES%'
  GROUP BY 1
)
SELECT i.Contacto__c, i.Telefono_1, i.Operado_Por__c, DATE(op.ult_op) AS Ultima_otras_prioridades, op.veces_op
FROM i
JOIN op USING (Contacto__c)
JOIN m USING (Contacto__c)
WHERE i.Operado_Por__c IN ('MANTENIMIENTO-ESP-QNT', 'MANTENIMIENTO-QNT-MORAS-ALTAS')
  AND IFNULL(m.asesor, '') = ''
  AND IFNULL(i.Altura_mora, 0) != -99
  AND UPPER(IFNULL(i.Estado_Acuerdo_Pago_1, '')) != 'PAGADO PTE PYS'
ORDER BY op.ult_op DESC
