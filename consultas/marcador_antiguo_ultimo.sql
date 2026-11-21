/* ─────────────────────────────────────────────────────────────────────────────
   Marcador antiguo: último día con intento por cliente (datos_wolkvox + TeleAmigo)
   ─────────────────────────────────────────────────────────────────────────────
   Apoyo de consultas/intradia_provisional.sql (jcdelgadillo 19/11/2026).
   Estas fuentes ya no reciben datos (datos_wolkvox termina 11/2025, TeleAmigo
   03/2026) y leerlas cuesta ~63 GB, así que se calculan UNA vez aquí y el
   intradía provisional lee esta tabla pequeña.
   Mismas fuentes que Tablas_Reporteria.ultima_gestion de IT; se descartan los
   intentos que no fueron llamada (CONGESTION, FAILED y sus variantes).
   Una fila por cliente: el último día (hora Colombia, como viene) y el mejor
   resultado de ese día.
*/
CREATE OR REPLACE TABLE `capable-arbor-209819.Temporal.Omnic_Marcador_Antiguo_Ultimo` AS
WITH crudo AS (
  SELECT identificacion AS Contacto__c, DATETIME(fecha) AS f, UPPER(TRIM(resultado_maquina)) AS r, 'datos_wolkvox' AS fuente
  FROM `capable-arbor-209819.SalesForce.datos_wolkvox`
  UNION ALL
  SELECT CAST(id_salesforce AS STRING), DATETIME(fecha), UPPER(TRIM(resultado_maquina)), 'TeleAmigo'
  FROM (
    SELECT id_salesforce, fecha, resultado_maquina FROM `capable-arbor-209819.SalesForce.Datos_TeleAmigo`
    UNION ALL SELECT id_salesforce, fecha, resultado_maquina FROM `capable-arbor-209819.SalesForce.Datos_TeleAmigo_Copy_12Sep25`
    UNION ALL SELECT id_salesforce, fecha, resultado_maquina FROM `capable-arbor-209819.SalesForce.Datos_TeleAmigo_Copy_09Abr24`
    UNION ALL SELECT id_salesforce, fecha, resultado_maquina FROM `capable-arbor-209819.SalesForce.Datos_TeleAmigo_copy_19Nov24`
  )
),
clasificado AS (
  SELECT Contacto__c, f, fuente,
    CASE
      WHEN r IN ('ANSWER', 'CONTACTADO', 'CONTACTO') THEN 'Contestó'
      WHEN r LIKE 'ANSWER-MACHINE%' OR r = 'MACHINE_ON' THEN 'Buzón / máquina'
      WHEN r IN ('NO ANSWER', 'NO-ANSWER', 'NO CONTESTA', 'NO CONTESTAN', 'SIN CONTACTO', '112-SIN CONTACTO',
                 'BUSY', 'MACHINE_OFF', 'NO CONTACTADO', 'NO CONTACTO') THEN 'No contestó'
      ELSE 'Sin detalle'
    END AS resultado,
    CASE
      WHEN r IN ('ANSWER', 'CONTACTADO', 'CONTACTO') THEN 4
      WHEN r LIKE 'ANSWER-MACHINE%' OR r = 'MACHINE_ON' THEN 3
      WHEN r IN ('NO ANSWER', 'NO-ANSWER', 'NO CONTESTA', 'NO CONTESTAN', 'SIN CONTACTO', '112-SIN CONTACTO',
                 'BUSY', 'MACHINE_OFF', 'NO CONTACTADO', 'NO CONTACTO') THEN 2
      ELSE 1
    END AS rango
  FROM crudo
  WHERE Contacto__c IS NOT NULL
    AND r NOT IN ('CONGESTION', 'FAILED', 'FAILLURE', 'FALLURE')
)
SELECT Contacto__c, f AS Fecha, CONCAT('Marcador antiguo - ', resultado) AS Resultado, rango AS Rango_marcador, fuente AS Fuente
FROM clasificado
QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY DATE(f) DESC, rango DESC, f DESC) = 1
