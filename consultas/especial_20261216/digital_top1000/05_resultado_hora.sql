-- Qué le pasó a cada cliente de la tarea DIGITAL top 1000 en la campaña 183290 (16/12/2026, desde las 12:00):
-- mejor resultado del marcador y mejor gestión (contacto titular > tercero > no contesta), con su explicación.
WITH k AS (SELECT Contacto__c FROM `capable-arbor-209819.Temporal.Omnic_Ciclo_Clientes` WHERE tarea_id = 'cdd0d9672d60433789e0cf1ee9f8c015'),
m AS (
  SELECT TRIM(Info1) AS Contacto__c, COUNT(*) AS intentos,
    ARRAY_AGG(resultado ORDER BY CASE resultado WHEN 'Predictivo - Contesto Agente' THEN 1 WHEN 'Ingreso Cola' THEN 2
      WHEN 'Maquina Contestadora' THEN 3 ELSE 4 END LIMIT 1)[OFFSET(0)] AS res_marcador
  FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
  WHERE Fecha = CURRENT_DATE('America/Bogota') AND CodCampanna = '183290' GROUP BY 1
),
g AS (
  SELECT ID_ContactoSalesforce AS Contacto__c,
    ARRAY_AGG(STRUCT(ges_resultadoPrincipal AS res, ges_resultadoDetalle AS det, ges_explicacion AS expl)
      ORDER BY CASE WHEN ges_resultadoPrincipal = 'LOCALIZADO SIN ACUERDO' THEN 1 WHEN ges_resultadoPrincipal LIKE '%ACUERDO%' THEN 0
        WHEN ges_resultadoPrincipal LIKE '%TERCERO%' THEN 2 ELSE 3 END, ges_fechaGestion DESC LIMIT 1)[OFFSET(0)] AS gs
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE ges_fechaGestion >= DATETIME(CURRENT_DATE('America/Bogota'), TIME(12, 0, 0)) AND ID_ContactoSalesforce IN (SELECT Contacto__c FROM k)
  GROUP BY 1
)
SELECT k.Contacto__c, m.intentos, m.res_marcador, g.gs.res AS gestion, g.gs.det AS detalle, g.gs.expl AS explicacion
FROM k LEFT JOIN m USING (Contacto__c) LEFT JOIN g USING (Contacto__c)
