-- CONTACTO ASEGURADO — los que mas contestan (jcdelgadillo 10/12/2026, comando /bases; primer pedido: 30 de RBK).
-- Parametros: @desde (DATE) = inicio de la ventana de contactos (por defecto hoy - 10 dias); @hasta (DATE) = ayer.
-- Quienes: clientes con contacto efectivo (CLIENTE CONTACTADO en qnt_GestionOportunidad, sin pagina web/Facebook/Instagram)
--   entre @desde y @hasta. Orden: mas dias distintos contactado en la ventana, luego el contacto mas reciente.
-- Salen: ultimo contacto de la ventana RENUENTE o NO INTERESADO; ultima gestion con contacto (cliente o tercero) = tercero;
--   un NO PERTENECE despues de su ultimo contacto; acuerdo firmado no anulado o pago desde el 1.o del mes en curso
--   (Omnic_Acuerdos_Ultima, Registro_Pago__c y ultimo acuerdo del intradia).
-- Una fila por cliente. Exclusiones estandar (incluye contactados hoy), operacion, telefono y formato los pone bases.py.
WITH g AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f, UPPER(TRIM(IFNULL(ges_resultadoPrincipal, ''))) AS res,
         UPPER(TRIM(IFNULL(ges_estadoContacto, ''))) AS est, UPPER(IFNULL(ges_canal, '')) AS canal
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE ges_fechaGestion >= DATETIME(@desde) AND ges_fechaGestion < DATETIME(DATE_ADD(@hasta, INTERVAL 1 DAY))
    AND IFNULL(ID_ContactoSalesforce, '') != ''
),
c AS (
  SELECT cli, COUNT(DISTINCT DATE(f)) AS dias, COUNT(*) AS contactos,
         ARRAY_AGG(STRUCT(f, res, canal) ORDER BY f DESC LIMIT 1)[OFFSET(0)] AS u
  FROM g
  WHERE est IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO') AND canal NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM')
  GROUP BY cli
),
ter AS (
  SELECT cli FROM g WHERE est IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO', 'CONTACTO CON TERCERO')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY cli ORDER BY f DESC) = 1 AND est = 'CONTACTO CON TERCERO'
),
np AS (
  SELECT DISTINCT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE ges_fechaGestion >= DATETIME(@desde) AND UPPER(IFNULL(ges_resultadoPrincipal, '')) LIKE '%NO PERTENECE%'
),
i AS (
  SELECT Contacto__c, Fecha_Acuerdo_de_Pago__c_1 FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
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
SELECT c.cli AS Contacto__c, c.dias AS Dias_contactado, c.contactos AS Contactos_efectivos,
  DATE(c.u.f) AS Fecha_ultimo_contacto, FORMAT_DATETIME('%H:%M', c.u.f) AS Hora_ultimo_contacto,
  c.u.canal AS Canal_ultimo_contacto, c.u.res AS Resultado_ultimo_contacto
FROM c
LEFT JOIN ter ON ter.cli = c.cli
LEFT JOIN i ON i.Contacto__c = c.cli
LEFT JOIN acu ON acu.Contacto__c = c.cli
LEFT JOIN pag ON pag.Contacto__c = c.cli
WHERE ter.cli IS NULL AND acu.Contacto__c IS NULL AND pag.Contacto__c IS NULL
  AND c.u.res NOT LIKE '%RENUENTE%' AND c.u.res NOT LIKE '%NO INTERESADO%'
  AND NOT EXISTS (SELECT 1 FROM np WHERE np.cli = c.cli AND np.f > c.u.f)
  AND IFNULL(SAFE_CAST(SUBSTR(CAST(i.Fecha_Acuerdo_de_Pago__c_1 AS STRING), 1, 10) AS DATE)
             < DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH), TRUE)
