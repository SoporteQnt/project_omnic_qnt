-- TIEMPO HABLADO — (bcrodriguez 02/12/2026, comando /bases).
-- Parametros: @skill (STRING, --skill) = skill del marcador; @hasta (DATE) = ultimo dia de llamadas (sin fecha de inicio:
--   toda la historia hasta @hasta); @desde (DATE) = desde cuando un acuerdo firmado (no anulado) o un pago saca al cliente.
-- Quienes: clientes con una llamada del marcador en el skill @skill de mas de 20 s hablados cuya gestion (la que el asesor
--   guardo en ESA llamada, regla de tipificacion_marcador: de las del cliente desde 2 min antes de empezar hasta 3 min
--   despues de colgar, la del asesor de la llamada y de mayor contacto, a igual contacto la ultima; si no hay ahi, la
--   primera hasta la siguiente llamada del cliente ese dia o el fin del dia) es CLIENTE CONTACTADO y no es cuelga, no
--   contesta, apagado, tercero, encuesta, acuerdo vigente, seguimiento acuerdo vigente ni pago realizado.
--   Una fila por cliente: su ultima llamada que cumple. Salen los que firmaron acuerdo (no anulado) o pagaron desde @desde
--   (Omnic_Acuerdos_Ultima, Registro_Pago__c y el ultimo acuerdo del intradia); los acuerdos viejos se quedan.
--   El operador (--operadores) y la operacion los filtra bases.py con el intradia de hoy.
WITH llam0 AS (
  SELECT DISTINCT TRIM(Info1) AS cli, CodCampanna AS camp, Nombre AS nombre, Fecha AS dia,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) AS t,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', Fecha_Llamada) AS colgo,
         SAFE_CAST(Tiempo_Hablado AS INT64) AS seg,
         NULLIF(TRIM(Agente), '') AS agente, NULLIF(TRIM(user_RBK), '') AS usr
  FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
  WHERE TRIM(CAST(Skill AS STRING)) = @skill AND Fecha <= @hasta
    AND SAFE_CAST(Tiempo_Hablado AS INT64) > 20
    AND IFNULL(TRIM(Info1), '') NOT IN ('', 'SENUELO')
    AND SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) IS NOT NULL
),
llam AS (
  SELECT *,
         COALESCE(IF(siguiente > t, siguiente, NULL), DATETIME(DATE_ADD(dia, INTERVAL 1 DAY))) AS fin,
         LEAST(COALESCE(IF(siguiente > t, siguiente, NULL), DATETIME(DATE_ADD(dia, INTERVAL 1 DAY))),
               DATETIME_ADD(COALESCE(IF(colgo >= t, colgo, NULL), DATETIME_ADD(t, INTERVAL seg SECOND)), INTERVAL 3 MINUTE)) AS cerca
  FROM (SELECT *, ROW_NUMBER() OVER () AS id, LEAD(t) OVER (PARTITION BY cli, dia ORDER BY t) AS siguiente FROM llam0)
),
g AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f, ges_resultadoPrincipal AS res,
         ges_estadoContacto AS est, NULLIF(TRIM(ges_userRbk), '') AS usr
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE ges_fechaGestion < DATETIME(DATE_ADD(@hasta, INTERVAL 1 DAY))
    AND ID_ContactoSalesforce IN (SELECT cli FROM llam)
),
tip AS (
  SELECT l.id, ANY_VALUE(l.cli) AS cli, ANY_VALUE(l.dia) AS dia, ANY_VALUE(l.t) AS t, ANY_VALUE(l.seg) AS seg,
         ANY_VALUE(l.camp) AS camp, ANY_VALUE(l.nombre) AS nombre, ANY_VALUE(l.agente) AS agente,
         ARRAY_AGG(STRUCT(g.res AS res, g.est AS est, g.f AS f)
                   ORDER BY (g.f < l.cerca) DESC,
                            IF(g.f < l.cerca, IFNULL(g.usr = l.usr, FALSE), FALSE) DESC,
                            IF(g.f < l.cerca, CASE UPPER(TRIM(g.est)) WHEN 'CLIENTE CONTACTADO' THEN 3
                                                   WHEN 'CONTACTO CON TERCERO' THEN 2 ELSE 1 END, 0) DESC,
                            IF(g.f < l.cerca, DATETIME_DIFF(l.t, g.f, SECOND), DATETIME_DIFF(g.f, l.t, SECOND))
                   LIMIT 1)[OFFSET(0)] AS gestion
  FROM llam l
  JOIN g ON g.cli = l.cli AND g.f >= DATETIME_SUB(l.t, INTERVAL 2 MINUTE) AND g.f < l.fin
  GROUP BY l.id
),
ok AS (
  SELECT *, COUNT(*) OVER (PARTITION BY cli) AS llamadas
  FROM tip
  WHERE UPPER(TRIM(gestion.est)) = 'CLIENTE CONTACTADO'
    AND UPPER(TRIM(gestion.res)) NOT IN ('TITULAR CUELGA LLAMADA', 'NO CONTESTA', 'TELÉFONO APAGADO', 'TELEFONO APAGADO',
                                         'MENSAJE CON TERCERO', 'ENCUESTA', 'ACUERDO VIGENTE',
                                         'SEGUIMIENTO ACUERDO VIGENTE', 'PAGO REALIZADO')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY cli ORDER BY t DESC) = 1
),
i AS (
  SELECT Contacto__c, Fecha_Acuerdo_de_Pago__c_1 FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
acu AS (
  SELECT DISTINCT Contacto__c FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO')
    AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC' AND Fecha_Acuerdo_de_Pago >= @desde
),
pag AS (
  SELECT DISTINCT Contacto__c FROM (
    SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND SAFE_CAST(Valor_Pago__c AS FLOAT64) > 0
    AND SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) >= @desde
)
SELECT ok.cli AS Contacto__c, ok.dia AS Fecha_llamada, FORMAT_DATETIME('%H:%M', ok.t) AS Hora_llamada,
  ok.seg AS Segundos_hablados, ok.gestion.res AS Tipificacion, FORMAT_DATETIME('%H:%M', ok.gestion.f) AS Hora_gestion,
  ok.camp AS Campana_id, ok.nombre AS Campana, ok.agente AS Agente_llamada, ok.llamadas AS Llamadas_que_cumplen
FROM ok
LEFT JOIN i ON i.Contacto__c = ok.cli
LEFT JOIN acu ON acu.Contacto__c = ok.cli
LEFT JOIN pag ON pag.Contacto__c = ok.cli
WHERE acu.Contacto__c IS NULL AND pag.Contacto__c IS NULL
  AND IFNULL(SAFE_CAST(SUBSTR(CAST(i.Fecha_Acuerdo_de_Pago__c_1 AS STRING), 1, 10) AS DATE) < @desde, TRUE)
