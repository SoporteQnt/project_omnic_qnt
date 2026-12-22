-- Perdidos de JURIDICO con saldo capital de 1 a 10 millones (jcdelgadillo 02/12/2026), para programar a mano el 03/12.
-- Una sola consulta WITH (sin DECLARE ni funciones: la acepta Marcador › Enviar / Programar).
-- Quienes: intradia localizado_historico = PERDIDO, Operado_Por__c QNT_JUD o QNT_PERSONA_JURIDICA, saldo 1.000.000–10.000.000.
-- Fuera:
--   * etapa judicial CONCURSAL, DEMANDA RECHAZADA, INEFICAZ, LIQUIDACION PATRIMONIAL, TERMINADA, VENTA A TERCERO(S) CESION,
--     VENTA DEUDU, TERMINADO; subetapa CONCURSAL, DESISTIMIENTO TACITO, GARANTIA, FRACASO, DESISTIMIENTO, PAGO TOTAL
--     (etapa vacia se queda, como en la tarea del 02/12);
--   * los clientes de HOY 02/12: la tarea del Ciclo b1a879b60e4e4fb583181a5600147047 (970) y la campana EstaQ 180723
--     PERDIDOS JUD ANA AM;
--   * PAZ_SALVO, Altura_mora -99, acuerdo PYS, acuerdo este mes (no anulado), pago este mes, contacto efectivo el mismo dia
--     (sin pagina web, Facebook ni Instagram) y contacto efectivo este mes (ya no es perdido para el mes).
-- Telefono = estrategia de Esteban simplificada: numero del ultimo contacto efectivo, llamada primero y luego digital,
--   el mas reciente, sin tutela ni lista negra (MySql + Salesforce vivo). Si no hay, Telefono_1 del intradia.
--   (La tarea del 02/12 uso la version completa, consultas/telefonos_intradia_simulacion.py: puede variar en pocos clientes.)
WITH i AS (
  SELECT * FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
acu AS (
  SELECT DISTINCT Contacto__c FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO')
    AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC'
    AND Fecha_Acuerdo_de_Pago >= DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH)
),
pys AS (SELECT DISTINCT Contacto__c FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima` WHERE UPPER(IFNULL(Estado__c, '')) LIKE '%PYS%'),
pag AS (
  SELECT DISTINCT Contacto__c FROM (
    SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND SAFE_CAST(Valor_Pago__c AS FLOAT64) > 0
    AND SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) >= DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH)
),
ya_hoy AS (  -- clientes del 02/12: tarea del Ciclo + campana EstaQ 180723
  SELECT Contacto__c AS cli FROM `capable-arbor-209819.Temporal.Omnic_Ciclo_Clientes`
  WHERE tarea_id = 'b1a879b60e4e4fb583181a5600147047'
  UNION DISTINCT
  SELECT TRIM(Info1) FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
  WHERE Fecha >= '2026-12-02' AND CAST(CodCampanna AS STRING) = '180723' AND IFNULL(TRIM(Info1), '') != ''
),
base AS (
  SELECT i.Contacto__c, i.Operado_Por__c AS Operador, 'JURIDICO' AS Operacion,
    IFNULL(i.Saldo_Capital_cliente, 0) AS Saldo, i.Fecha_Ultimo_contacto AS fuc,
    (SELECT CASE WHEN REGEXP_CONTAINS(t, r'^(57)?(3\d{9}|60\d{8})$') THEN RIGHT(t, 10)
                 WHEN REGEXP_CONTAINS(t, r'^(57)?[1-8]\d{7}$') THEN CONCAT('60', RIGHT(t, 8)) END
     FROM UNNEST([REGEXP_REPLACE(IFNULL(i.Telefono_1, ''), r'\D', '')]) t) AS t1
  FROM i
  LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c) LEFT JOIN pys USING (Contacto__c)
  WHERE UPPER(TRIM(IFNULL(i.Operado_Por__c, ''))) IN ('QNT_JUD', 'QNT_PERSONA_JURIDICA')
    AND i.localizado_historico = 'PERDIDO'
    AND IFNULL(i.Saldo_Capital_cliente, 0) BETWEEN 1000000 AND 10000000
    AND UPPER(TRIM(IFNULL(i.Etapa_Judicial__c, ''))) NOT IN ('CONCURSAL', 'DEMANDA RECHAZADA', 'INEFICAZ', 'LIQUIDACION PATRIMONIAL',
        'TERMINADA', 'VENTA A TERCERO CESION', 'VENTA A TERCEROS CESION', 'VENTA DEUDU', 'TERMINADO')
    AND UPPER(TRIM(IFNULL(i.SubEtapa_Judicial__c, ''))) NOT IN ('CONCURSAL', 'DESISTIMIENTO TACITO', 'GARANTIA', 'FRACASO',
        'DESISTIMIENTO', 'PAGO TOTAL')
    AND IFNULL(i.Altura_mora, 0) != -99
    AND acu.Contacto__c IS NULL
    AND IFNULL(SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) < DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH), TRUE)
    AND pag.Contacto__c IS NULL AND IFNULL(i.Recaudo_Mes_Actual, 0) <= 0
    AND pys.Contacto__c IS NULL AND UPPER(IFNULL(i.Estado_Acuerdo_Pago_1, '')) NOT LIKE '%PYS%'
    AND i.Contacto__c NOT IN (SELECT cli FROM ya_hoy WHERE cli IS NOT NULL)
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
g0 AS (  -- contactos efectivos: MySql + Salesforce vivo
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f, UPPER(IFNULL(ges_canal, '')) AS canal,
    COALESCE(ges_ubicacionContactoName, ub.nombre) AS t_crudo
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad` LEFT JOIN ub ON ub.Id = ges_ubicacionContacto
  WHERE UPPER(ges_estadoContacto) IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO') AND ID_ContactoSalesforce IN (SELECT Contacto__c FROM base)
  UNION ALL
  SELECT s.Contacto__c, DATETIME(s.Fecha_Gestion__c, 'America/Bogota'), UPPER(IFNULL(s.Canal__c, '')), ub.nombre
  FROM (SELECT * FROM `capable-arbor-209819.SalesForce.Gestion_Oportunidad__c` WHERE Contacto__c IN (SELECT Contacto__c FROM base)
        QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY SystemModstamp DESC, LastModifiedDate DESC) = 1) s
  LEFT JOIN ub ON ub.Id = s.Ubicacion_Contacto__c
  WHERE UPPER(s.Estado_Contacto__c) IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO') AND NOT IFNULL(s.IsDeleted, FALSE)
),
g AS (
  SELECT cli, f, canal,
    (SELECT CASE WHEN REGEXP_CONTAINS(t, r'^(57)?(3\d{9}|60\d{8})$') THEN RIGHT(t, 10)
                 WHEN REGEXP_CONTAINS(t, r'^(57)?[1-8]\d{7}$') THEN CONCAT('60', RIGHT(t, 8)) END
     FROM UNNEST([REGEXP_REPLACE(IFNULL(t_crudo, ''), r'\D', '')]) t) AS t
  FROM g0
),
mes_g AS (  -- contacto efectivo este mes (incluye hoy): ya no es perdido para el mes
  SELECT DISTINCT cli FROM g
  WHERE DATE(f) >= DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH) AND canal NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM')
),
tc AS (  -- telefono del contacto: llamada primero, el mas reciente, no prohibido
  SELECT cli, t FROM g
  WHERE t IS NOT NULL AND canal NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM') AND t NOT IN (SELECT t FROM proh WHERE t IS NOT NULL)
  QUALIFY ROW_NUMBER() OVER (PARTITION BY cli ORDER BY
    IF(canal IN ('MARCADOR AUTOMATICO', 'LLAMADA', 'LLAMADA INBOUND', 'LLAMADA OUTBOUND'), 0, 1), f DESC) = 1
)
SELECT ROW_NUMBER() OVER (ORDER BY b.fuc DESC, b.Contacto__c) AS Consecutivo,
  COALESCE(tc.t, b.t1) AS Telefono, b.Contacto__c, b.Operador, b.Operacion, b.Saldo
FROM base b
LEFT JOIN tc ON tc.cli = b.Contacto__c
WHERE b.Contacto__c NOT IN (SELECT cli FROM mes_g)
  AND IFNULL(DATE(b.fuc), DATE '1900-01-01') < DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH)
  AND COALESCE(tc.t, b.t1) IS NOT NULL
ORDER BY Consecutivo
