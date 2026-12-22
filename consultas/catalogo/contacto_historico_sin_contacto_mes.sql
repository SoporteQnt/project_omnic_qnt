-- CONTACTO ASEGURADO POR HISTORIA, SIN CONTACTO ESTE MES — (jcdelgadillo 11/12/2026, comando /bases; primer pedido: 100 de JURIDICO).
-- Parametros: @desde, @hasta (DATE) = ventana de historia (11/12: ultimos 6 meses cerrados, 2026-06-01 a 2026-11-30).
-- Quienes: clientes con contacto efectivo (qnt_GestionOportunidad, CLIENTE CONTACTADO, sin web/FB/IG) entre @desde y @hasta
--   y SIN contacto efectivo desde el 1.o del mes en curso (gestiones ni intradia).
-- Orden: mas MESES distintos con contacto en la ventana (constancia), luego mas dias, luego el contacto mas reciente.
-- Salen: ultimo contacto de la ventana RENUENTE o NO INTERESADO; ultima gestion con contacto (cliente o tercero) = tercero;
--   un NO PERTENECE despues de su ultimo contacto; acuerdo no anulado o pago desde el 1.o del mes; ultimo acuerdo abierto hoy
--   (VIGENTE, PENDIENTE APROBACION, GENERADO: son de Recaudo/Caidos).
-- Telefono: solo celular (lo filtra bases.py con "solo_celular"). Exclusiones estandar, operacion y formato los pone bases.py.
WITH g AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f, UPPER(TRIM(IFNULL(ges_resultadoPrincipal, ''))) AS res,
         UPPER(TRIM(IFNULL(ges_estadoContacto, ''))) AS est, UPPER(IFNULL(ges_canal, '')) AS canal
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE ges_fechaGestion >= DATETIME(@desde) AND IFNULL(ID_ContactoSalesforce, '') != ''
),
efe AS (
  SELECT * FROM g
  WHERE est IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO') AND canal NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM')
),
c AS (
  SELECT cli, COUNT(DISTINCT DATE_TRUNC(DATE(f), MONTH)) AS meses, COUNT(DISTINCT DATE(f)) AS dias, COUNT(*) AS contactos,
         ARRAY_AGG(STRUCT(f, res, canal) ORDER BY f DESC LIMIT 1)[OFFSET(0)] AS u
  FROM efe WHERE f < DATETIME(DATE_ADD(@hasta, INTERVAL 1 DAY))
  GROUP BY cli
),
mes AS (
  SELECT DISTINCT cli FROM efe WHERE f >= DATETIME(DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH))
),
ter AS (
  SELECT cli FROM g WHERE est IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO', 'CONTACTO CON TERCERO')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY cli ORDER BY f DESC) = 1 AND est = 'CONTACTO CON TERCERO'
),
np AS (
  SELECT cli, MAX(f) AS f FROM g WHERE res LIKE '%NO PERTENECE%' GROUP BY cli
),
i AS (
  SELECT Contacto__c, Fecha_Acuerdo_de_Pago__c_1, Fecha_Ultimo_contacto FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
au AS (
  SELECT Contacto__c, Estado__c FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND IFNULL(Contacto__c, '') != ''
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Fecha_Acuerdo_de_Pago DESC) = 1
),
acu AS (
  SELECT DISTINCT Contacto__c FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO')
    AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC'
    AND Fecha_Acuerdo_de_Pago >= DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH)
),
pag AS (
  SELECT DISTINCT Contacto__c FROM (
    SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND SAFE_CAST(Valor_Pago__c AS FLOAT64) > 0
    AND SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) >= DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH)
)
SELECT c.cli AS Contacto__c, c.meses AS Meses_contactado, c.dias AS Dias_contactado, c.contactos AS Contactos_efectivos,
  DATE(c.u.f) AS Fecha_ultimo_contacto, FORMAT_DATETIME('%H:%M', c.u.f) AS Hora_ultimo_contacto,
  c.u.canal AS Canal_ultimo_contacto, c.u.res AS Resultado_ultimo_contacto
FROM c
LEFT JOIN mes ON mes.cli = c.cli
LEFT JOIN ter ON ter.cli = c.cli
LEFT JOIN np ON np.cli = c.cli
LEFT JOIN i ON i.Contacto__c = c.cli
LEFT JOIN au ON au.Contacto__c = c.cli
LEFT JOIN acu ON acu.Contacto__c = c.cli
LEFT JOIN pag ON pag.Contacto__c = c.cli
WHERE mes.cli IS NULL AND ter.cli IS NULL AND acu.Contacto__c IS NULL AND pag.Contacto__c IS NULL
  AND IFNULL(DATE(i.Fecha_Ultimo_contacto) < DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH), TRUE)
  AND c.u.res NOT LIKE '%RENUENTE%' AND c.u.res NOT LIKE '%NO INTERESADO%'
  AND IFNULL(np.f <= c.u.f, TRUE)
  AND IFNULL(SAFE_CAST(SUBSTR(CAST(i.Fecha_Acuerdo_de_Pago__c_1 AS STRING), 1, 10) AS DATE)
             < DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH), TRUE)
  AND UPPER(IFNULL(au.Estado__c, '')) NOT IN ('VIGENTE', 'PENDIENTE APROBACION', 'GENERADO')
