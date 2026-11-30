-- Otras prioridades de RBK, DIGITAL y RECAUDO (jcdelgadillo 30/11/2026), misma estructura que la base de caidos:
--   Consecutivo, Telefono, Contacto__c, Operador, Operacion.
-- Quienes: la mejor gestion del mes en el intradia (Explicacion__c_mejor_gestion_mes) empieza por "Otras prioridades".
-- Fuera: PAZ_SALVO, Altura_mora -99, acuerdo PYS, acuerdo este mes (no anulado), pago este mes y contacto efectivo hoy
--   (gestiones o intradia; sin pagina web, Facebook ni Instagram).
-- Telefono = estrategia de Esteban simplificada: numero del ultimo contacto efectivo, llamada primero y luego digital,
--   el mas reciente, sin tutela ni lista negra. MySql + Salesforce vivo. Si no hay, Telefono_1 del intradia.
--   (La version completa, con desconectados, ajenos y fuera de familia, esta en consultas/telefonos_intradia_simulacion.py.)
DECLARE ini DATE DEFAULT DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH);
DECLARE hoy DATE DEFAULT CURRENT_DATE('America/Bogota');
CREATE TEMP FUNCTION tel(x STRING) AS (
  (SELECT CASE WHEN REGEXP_CONTAINS(t, r'^(57)?(3\d{9}|60\d{8})$') THEN RIGHT(t, 10)
               WHEN REGEXP_CONTAINS(t, r'^(57)?[1-8]\d{7}$') THEN CONCAT('60', RIGHT(t, 8)) END
   FROM UNNEST([REGEXP_REPLACE(IFNULL(x, ''), r'\D', '')]) t));

WITH i AS (
  SELECT * FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
acu AS (
  SELECT DISTINCT Contacto__c FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO')
    AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC' AND Fecha_Acuerdo_de_Pago >= ini
),
pys AS (SELECT DISTINCT Contacto__c FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima` WHERE UPPER(IFNULL(Estado__c, '')) LIKE '%PYS%'),
pag AS (
  SELECT DISTINCT Contacto__c FROM (
    SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND SAFE_CAST(Valor_Pago__c AS FLOAT64) > 0
    AND SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) >= ini
),
base AS (
  SELECT i.Contacto__c, i.Operado_Por__c AS Operador,
    CASE WHEN STARTS_WITH(UPPER(i.Operado_Por__c), 'DIGITAL') THEN 'DIGITAL'
         WHEN STARTS_WITH(UPPER(i.Operado_Por__c), 'QNT_RBK') THEN 'RBK' ELSE 'RECAUDO' END AS Operacion,
    tel(i.Telefono_1) AS t1, DATE(i.Fecha_Ultimo_contacto) AS f_ult
  FROM i
  LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c) LEFT JOIN pys USING (Contacto__c)
  WHERE UPPER(IFNULL(i.Explicacion__c_mejor_gestion_mes, '')) LIKE 'OTRAS PRIORIDADES%'
    AND (STARTS_WITH(UPPER(IFNULL(i.Operado_Por__c, '')), 'DIGITAL') OR STARTS_WITH(UPPER(IFNULL(i.Operado_Por__c, '')), 'QNT_RBK')
         OR UPPER(IFNULL(i.Operado_Por__c, '')) = 'QNT_RECAUDO')
    AND IFNULL(i.Altura_mora, 0) != -99
    AND acu.Contacto__c IS NULL AND IFNULL(SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) < ini, TRUE)
    AND pag.Contacto__c IS NULL AND IFNULL(i.Recaudo_Mes_Actual, 0) <= 0
    AND pys.Contacto__c IS NULL AND UPPER(IFNULL(i.Estado_Acuerdo_Pago_1, '')) NOT LIKE '%PYS%'
    AND NOT (DATE(i.Fecha_Ultimo_contacto) = hoy AND UPPER(IFNULL(i.Canal_Ult_Contacto, '')) NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM'))
),
proh AS (  -- tutela y lista negra
  SELECT RIGHT(REGEXP_REPLACE(IFNULL(Telefono, ''), r'\D', ''), 10) AS t FROM `capable-arbor-209819.Tablas_Reporteria.Telefonos_Tutela`
  UNION DISTINCT SELECT telefono FROM `capable-arbor-209819.Temporal.Omnic_Telefonos_Estado` WHERE lista_negra OR estado = 'lista_negra'
  UNION DISTINCT SELECT Telefono_Depurado FROM `capable-arbor-209819.Motor_Localizacion.Telefonos_Familia_2` WHERE IFNULL(FECHA_LISTANEGRA, '') != ''
),
ub AS (
  SELECT ID_UbicacionSalesforce AS Id, ANY_VALUE(Ubi_NombreUbicacion) AS nombre FROM `capable-arbor-209819.MySql.qnt_Ubicaciones`
  WHERE ID_UbicacionSalesforce IS NOT NULL GROUP BY 1
),
g AS (  -- contactos efectivos: MySql + Salesforce vivo
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f, UPPER(IFNULL(ges_canal, '')) AS canal,
    COALESCE(tel(ges_ubicacionContactoName), tel(ub.nombre)) AS t
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad` LEFT JOIN ub ON ub.Id = ges_ubicacionContacto
  WHERE UPPER(ges_estadoContacto) IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO') AND ID_ContactoSalesforce IN (SELECT Contacto__c FROM base)
  UNION ALL
  SELECT s.Contacto__c, DATETIME(s.Fecha_Gestion__c, 'America/Bogota'), UPPER(IFNULL(s.Canal__c, '')), tel(ub.nombre)
  FROM (SELECT * FROM `capable-arbor-209819.SalesForce.Gestion_Oportunidad__c` WHERE Contacto__c IN (SELECT Contacto__c FROM base)
        QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY SystemModstamp DESC, LastModifiedDate DESC) = 1) s
  LEFT JOIN ub ON ub.Id = s.Ubicacion_Contacto__c
  WHERE UPPER(s.Estado_Contacto__c) IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO') AND NOT IFNULL(s.IsDeleted, FALSE)
),
hoy_g AS (SELECT DISTINCT cli FROM g WHERE DATE(f) = hoy AND canal NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM')),
tc AS (  -- teléfono del contacto: llamada primero, el más reciente, no prohibido
  SELECT cli, t FROM g
  WHERE t IS NOT NULL AND canal NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM') AND t NOT IN (SELECT t FROM proh WHERE t IS NOT NULL)
  QUALIFY ROW_NUMBER() OVER (PARTITION BY cli ORDER BY
    IF(canal IN ('MARCADOR AUTOMATICO', 'LLAMADA', 'LLAMADA INBOUND', 'LLAMADA OUTBOUND'), 0, 1), f DESC) = 1
)
SELECT ROW_NUMBER() OVER (ORDER BY Operacion, Operador, f_ult DESC, Contacto__c) AS Consecutivo,
  COALESCE(tc.t, b.t1) AS Telefono, b.Contacto__c, b.Operador, b.Operacion
FROM base b
LEFT JOIN tc ON tc.cli = b.Contacto__c
WHERE b.Contacto__c NOT IN (SELECT cli FROM hoy_g)
  AND COALESCE(tc.t, b.t1) IS NOT NULL
ORDER BY Consecutivo;
