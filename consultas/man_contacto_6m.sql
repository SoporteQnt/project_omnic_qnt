-- MANTENIMIENTO · «Contacto 6M» (la base de la campaña #183276 del 16/12/2026, deducida de sus 1.507 registros)
-- Quiénes: MANTENIMIENTO-ESP-QNT y MANTENIMIENTO-QNT-MORAS-ALTAS, LOCALIZADO (contacto efectivo en los últimos 6 meses)
-- pero SIN contacto este mes, sin asesor de confirmación y mora distinta de -99.
-- La #183276 tomó 1.507 de ~2.240 que cumplían; no siguió un orden claro. Aquí van primero los de contacto más reciente.
-- Teléfono: Telefono_1 del intradía (así salió el 72 % de la campaña). Omnic quita tutelas, lista negra y repetidos.
WITH i AS (
  SELECT * FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
m AS (
  SELECT Contacto__c, ANY_VALUE(AsesorConfirmacion) AS asesor
  FROM `capable-arbor-209819.QNT_Comercial.Intradia_Mantenimiento` GROUP BY 1
)
SELECT i.Contacto__c, i.Telefono_1, i.Operado_Por__c, DATE(i.Fecha_Ultimo_contacto) AS Ultimo_contacto
FROM i
JOIN m USING (Contacto__c)
WHERE i.Operado_Por__c IN ('MANTENIMIENTO-ESP-QNT', 'MANTENIMIENTO-QNT-MORAS-ALTAS')
  AND i.localizado_historico = 'LOCALIZADO'
  AND DATE(i.Fecha_Ultimo_contacto) < DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH)
  AND IFNULL(m.asesor, '') = ''
  AND IFNULL(i.Altura_mora, 0) != -99
ORDER BY i.Fecha_Ultimo_contacto DESC
