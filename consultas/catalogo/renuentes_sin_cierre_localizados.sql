-- RENUENTES SIN CIERRE (LOCALIZADOS) — (jcdelgadillo 16/12/2026, comando /bases; primer pedido: 2.000 localizados de RBK
--   + 6.000 perdidos con renuentes_sin_cierre_perdidos.sql, «se habla pero no se cierra», para darles un trato más fuerte).
-- Parametros: @desde, @hasta (DATE) = ventana de conversaciones (por defecto toda la historia: hoy − 3650 días hasta ayer).
-- Quienes: estado de contacto de HOY en el intradia = LOCALIZADO (localizado_historico) que hablaron con nosotros y NUNCA
--   cerraron:
--   * al menos una conversacion entre @desde y @hasta = CLIENTE CONTACTADO, sin pagina web / Facebook / Instagram, sin
--     «TITULAR CUELGA LLAMADA» ni ENCUESTA, en MySql.qnt_GestionOportunidad + el respaldo de Salesforce
--     BK_SF.Gestion_Oportunidad__BK_20251219 (2019–2025: la migracion a MySql no paso toda la historia);
--   * ningun acuerdo no anulado (ni CANCELACION TDC) en toda la historia (Omnic_Acuerdos_Ultima + acuerdo del intradia);
--   * ningun pago (Registro_Pago__c no anulado, valor > 0) en toda la historia.
-- Orden (bases.py): primero los que alguna vez quedaron RENUENTE (detalle) o NO INTERESADO (resultado principal), luego mas
--   dias distintos con conversacion (un dia cuenta una vez aunque tenga varias gestiones), luego mayor saldo capital;
--   con --limite N quedan los N primeros.
-- Una fila por cliente. Las exclusiones estandar, la operacion, el telefono y el formato los pone bases.py.
WITH i AS (
  SELECT Contacto__c, localizado_historico, Fecha_Acuerdo_de_Pago__c_1, Estado_Acuerdo_Pago_1
  FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  WHERE localizado_historico = 'LOCALIZADO'
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
g0 AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f, ges_canal AS canal,
    UPPER(TRIM(IFNULL(ges_resultadoPrincipal, ''))) AS res, UPPER(TRIM(IFNULL(ges_resultadoDetalle, ''))) AS det
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE UPPER(ges_estadoContacto) IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO')
    AND ID_ContactoSalesforce IN (SELECT Contacto__c FROM i)
  UNION ALL
  SELECT Contacto__c, DATETIME(Fecha_Gestion__c, 'America/Bogota'), Canal__c,
    UPPER(TRIM(IFNULL(Resultado_Principal__c, ''))), UPPER(TRIM(IFNULL(Resultado_Detalle__c, '')))
  FROM `capable-arbor-209819.BK_SF.Gestion_Oportunidad__BK_20251219`
  WHERE UPPER(Estado_Contacto__c) IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO') AND NOT IFNULL(IsDeleted, FALSE)
    AND Contacto__c IN (SELECT Contacto__c FROM i)
),
g AS (
  SELECT cli, f, res, det,
    REGEXP_REPLACE(NORMALIZE(UPPER(TRIM(IFNULL(canal, ''))), NFD), r'\pM', '') AS canal,
    (res LIKE '%RENUENTE%' OR det LIKE '%RENUENTE%' OR res LIKE '%NO INTERESADO%' OR det LIKE '%NO INTERESADO%') AS ren
  FROM g0
  WHERE f >= DATETIME(@desde) AND f < DATETIME(DATE_ADD(@hasta, INTERVAL 1 DAY))
    AND res NOT IN ('TITULAR CUELGA LLAMADA', 'ENCUESTA')
),
c AS (
  SELECT cli,
    COUNT(DISTINCT DATE(f)) AS dias,
    COUNT(DISTINCT CONCAT(FORMAT_DATETIME('%F %R', f), '|', canal)) AS conv,
    COUNT(DISTINCT IF(ren, DATE(f), NULL)) AS dias_ren,
    MIN(f) AS primera, MAX(IF(ren, f, NULL)) AS ultima_ren,
    ARRAY_AGG(STRUCT(f, canal, res, det) ORDER BY f DESC LIMIT 1)[OFFSET(0)] AS u
  FROM g
  WHERE canal NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM')
  GROUP BY cli
),
acu AS (
  SELECT DISTINCT Contacto__c FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO')
    AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC' AND IFNULL(Contacto__c, '') != ''
),
pag AS (
  SELECT DISTINCT Contacto__c FROM (
    SELECT Contacto__c, Estado__c, Valor_Pago__c, IsDeleted FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND SAFE_CAST(Valor_Pago__c AS FLOAT64) > 0
)
SELECT c.cli AS Contacto__c, i.localizado_historico AS Estado_contacto,
  IF(c.dias_ren > 0, 1, 0) AS Renuente_o_no_interesado,
  c.dias AS Dias_con_conversacion, c.conv AS Conversaciones, c.dias_ren AS Dias_renuente_o_no_interesado,
  DATE(c.ultima_ren) AS Fecha_ultimo_renuente_o_no_interesado,
  DATE(c.primera) AS Primera_conversacion, DATE(c.u.f) AS Ultima_conversacion,
  c.u.canal AS Canal_ultima_conversacion, c.u.res AS Resultado_ultima_conversacion, c.u.det AS Detalle_ultima_conversacion
FROM c
JOIN i ON i.Contacto__c = c.cli
LEFT JOIN acu ON acu.Contacto__c = c.cli
LEFT JOIN pag ON pag.Contacto__c = c.cli
WHERE acu.Contacto__c IS NULL AND pag.Contacto__c IS NULL
  AND NOT (i.Fecha_Acuerdo_de_Pago__c_1 IS NOT NULL
           AND NOT STARTS_WITH(UPPER(IFNULL(i.Estado_Acuerdo_Pago_1, '')), 'ANULADO')
           AND UPPER(IFNULL(i.Estado_Acuerdo_Pago_1, '')) != 'CANCELACION TDC')
