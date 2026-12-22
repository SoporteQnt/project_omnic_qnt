-- Proceso mensual: Excel de titulares a paz y salvo (reconstruido 05/11/2026 desde el de septiembre: 979/979).
-- Correrlo los primeros días del mes siguiente, en la consola de BigQuery, y bajar el resultado a Excel
-- ("paz y salvo <mes>.xlsx"). Septiembre 2026 = 979, octubre 2026 = 800.
-- El operador sale según el día en que se corre: el paso a PAZ_SALVO lo hace Asignacion.ReglaPazSalvo_AAAAMM
-- del mes siguiente (puede tardar), y MORACERO no pasa a PAZ_SALVO.

-- Titulares que quedaron a paz y salvo en un mes.
-- Solo hay que cambiar la fecha de la línea DECLARE (primer día del mes que se quiere sacar).
-- La tabla intradía: si se corre durante el mes siguiente, usar `Campanas.Campanas_intradia` (la de hoy).
-- Si se corre más tarde, cambiarla por la foto del mes siguiente: `Tablas_Mensuales.Campanas_intradia_AAAA_MM`.

DECLARE mes DATE DEFAULT DATE '2026-10-01';   -- <-- ÚNICA FECHA A CAMBIAR

WITH pys AS (
  SELECT Contacto__c
  FROM `capable-arbor-209819.Campanas.Fecha_Paz_Salvo`
  WHERE Fecha_Paz_Salvo BETWEEN mes AND LAST_DAY(mes)
),
contacto AS (   -- Salesforce guarda muchas versiones por cliente: la última
  SELECT Id, Tipo_ID__c, ID_Cliente__c
  FROM `capable-arbor-209819.SalesForce.Contact`
  WHERE Id IN (SELECT Contacto__c FROM pys)
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY SystemModstamp DESC) = 1
)
SELECT ct.Tipo_ID__c, ct.ID_Cliente__c, p.Contacto__c, i.Name, i.NombreCompleto, i.Operado_Por__c,
       i.Entidad_principal, i.Vr_Total_Acuerdo__c_1, i.Fecha_Acuerdo_de_Pago__c_1
FROM pys p
LEFT JOIN `capable-arbor-209819.Campanas.Campanas_intradia` i ON i.Contacto__c = p.Contacto__c   -- <-- ver nota de arriba
LEFT JOIN contacto ct ON ct.Id = p.Contacto__c;
