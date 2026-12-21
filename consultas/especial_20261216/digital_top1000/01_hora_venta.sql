-- DIGITAL: hora de venta (jcdelgadillo 16/12/2026). Acuerdos con regla del comité (vigente, pendiente aprobación,
-- generado, pagado pte pys; sin tarjeta de crédito ni anulados), de clientes de DIGITAL en la foto del mes del acuerdo.
-- CreatedDate viene en UTC: se pasa a hora Colombia. Contactos por hora = gestiones CLIENTE CONTACTADO (hora local, sin web).
WITH op AS (
  SELECT '2026-10' AS mes, Contacto__c, ANY_VALUE(UPPER(Operado_Por__c)) AS Operador FROM `capable-arbor-209819.Tablas_Mensuales.Campanas_intradia_2026_10` GROUP BY 2
  UNION ALL SELECT '2026-11', Contacto__c, ANY_VALUE(UPPER(Operado_Por__c)) FROM `capable-arbor-209819.Tablas_Mensuales.Campanas_intradia_2026_11` GROUP BY 2
  UNION ALL SELECT '2026-12', Contacto__c, ANY_VALUE(UPPER(Operado_Por__c)) FROM `capable-arbor-209819.Campanas.Campanas_intradia` GROUP BY 2
),
acu AS (
  SELECT FORMAT_DATE('%Y-%m', a.Fecha_Acuerdo_de_Pago) AS mes, a.Contacto__c,
    DATETIME(TIMESTAMP(SUBSTR(a.CreatedDate, 1, 19)), 'America/Bogota') AS creado,
    UPPER(IFNULL(a.Canal_Acuerdo__c, '')) AS canal, a.Vr_Cuota_1__c AS cuota1
  FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima` a
  WHERE a.Fecha_Acuerdo_de_Pago BETWEEN '2026-10-01' AND '2026-12-16' AND NOT IFNULL(a.IsDeleted, FALSE)
    AND UPPER(a.Estado__c) IN ('VIGENTE', 'PENDIENTE APROBACION', 'GENERADO', 'PAGADO PTE PYS')
    AND UPPER(IFNULL(a.Canal_Acuerdo__c, '')) NOT LIKE '%TARJETA%'
),
ven AS (
  SELECT acu.mes, op.Operador, acu.canal, EXTRACT(HOUR FROM acu.creado) AS hora, EXTRACT(DAYOFWEEK FROM acu.creado) AS dow,
         COUNT(*) AS acuerdos, SUM(acu.cuota1) AS cuota1
  FROM acu JOIN op ON op.mes = acu.mes AND op.Contacto__c = acu.Contacto__c
  WHERE STARTS_WITH(op.Operador, 'DIGITAL')
  GROUP BY 1, 2, 3, 4, 5
),
con AS (
  SELECT FORMAT_DATE('%Y-%m', DATE(g.ges_fechaGestion)) AS mes, op.Operador, UPPER(IFNULL(g.ges_canal, '')) AS canal,
         EXTRACT(HOUR FROM g.ges_fechaGestion) AS hora, EXTRACT(DAYOFWEEK FROM g.ges_fechaGestion) AS dow,
         COUNT(DISTINCT CONCAT(g.ID_ContactoSalesforce, CAST(DATE(g.ges_fechaGestion) AS STRING))) AS contactos
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad` g
  JOIN op ON op.mes = FORMAT_DATE('%Y-%m', DATE(g.ges_fechaGestion)) AND op.Contacto__c = g.ID_ContactoSalesforce
  WHERE DATE(g.ges_fechaGestion) BETWEEN '2026-10-01' AND '2026-12-16' AND STARTS_WITH(op.Operador, 'DIGITAL')
    AND UPPER(g.ges_estadoContacto) IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO')
    AND UPPER(IFNULL(g.ges_canal, '')) NOT IN ('PAGINA WEB', 'PÁGINA WEB', 'FACEBOOK', 'INSTAGRAM')
  GROUP BY 1, 2, 3, 4, 5
)
SELECT 'venta' AS tipo, mes, Operador, canal, hora, dow, acuerdos AS n, cuota1 FROM ven
UNION ALL SELECT 'contacto', mes, Operador, canal, hora, dow, contactos, NULL FROM con
