/*******************************************************************************************************************************
*                                           Arreglo_Emails_NUEVO                                                               *
********************************************************************************************************************************
* Consulta programada "Arreglo_Emails_Nuevo" (BigQuery, todos los días 20:30 UTC = 15:30 Colombia).                            *
* La leen Campanas_intradia (email_1/2/3 = los 3 primeros por Prioridad__c, Name) y Base_Localizacion.                         *
* Respaldo de la versión anterior: consultas/respaldo_arreglo_emails_nuevo_20261125.sql                                         *
*                                                                                                                              *
* Cambios 25/11/2026 (jcdelgadillo):                                                                                           *
*  1. Números al inicio (corregido 25/11/2026 tarde): ya no se quitan todos (12PEREZ@GMAIL.COM es un correo real); solo los   *
*     que son errores de carga de maestra_localizacion: ceros a la izquierda (bases UBICA 2021-2024, hasta 40 ceros), el 7  *
*     de la carga BANCO del 19/11/2019 (sus 14.188 correos empiezan con 7) y el NIT 900838599 pegado (BANCO 2020).          *
*  2. Ya no se exige más de 15 caracteres (ANA@GMAIL.COM se perdía).                                                           *
*  3. Se suma el correo de Salesforce (SalesForce.Contact.Email, última versión de cada contacto), origen 'SALESFORCE',        *
*     Prioridad 1: es el correo que hoy tiene registrado el cliente y antes nunca llegaba al intradía.                         *
*  4. Un correo por cliente: el mismo correo de varias fuentes/fechas ocupaba email_1 y email_3 (35 % de los clientes).        *
*     Queda la fila de mejor prioridad (sin Webinar en empate) con la fecha más reciente del correo.                           *
*     Las filas sin Contacto__c se dejan como antes (no las usa nadie, pero no se tocan).                                      *
*  5. (v3, 25/11/2026) CLIENTE y LANDING con Prioridad 1, como Salesforce: los dio el propio cliente. Llegan a la maestra     *
*     desde MySql.qnt_Ubicaciones con la consulta programada "Depuracion de duplicados de localizacion" (paso 1).           *
*  Se mantienen: lista de dominios, palabras basura (NOTIENE, SINCORREO...), Email_Tutela se sigue aplicando en el intradía.  *
*******************************************************************************************************************************/
CREATE OR REPLACE TABLE Tablas_Reporteria.Arreglo_Emails_NUEVO AS
WITH crudos AS (
  -- Fuente 1: maestra de localización (id_localizacion 4 = correo)
  -- Errores de carga en el inicio del correo: NIT 900838599, el 7 de la carga BANCO 19/11/2019 y ceros a la izquierda
  SELECT B.Contacto__c,
         REGEXP_REPLACE(
           CASE WHEN id_origen_dato = 'BANCO' AND DATE(fecha_localizacion) = '2019-11-19'
                THEN REGEXP_REPLACE(REGEXP_REPLACE(UPPER(TRIM(valor_localizacion)), r'^900838599', ''), r'^7', '')
                ELSE REGEXP_REPLACE(UPPER(TRIM(valor_localizacion)), r'^900838599', '')
           END, r'^0+', '') AS correo,
         id_origen_dato, fecha_localizacion
  FROM `modelo_datos_QNT.maestra_localizacion` A
  LEFT JOIN `capable-arbor-209819.Tablas_Reporteria.maestra_clientes` B
         ON A.identificacion = B.ID_Cliente__c
  WHERE A.id_localizacion = 4

  UNION ALL
  -- Fuente 2: correo actual de Salesforce (la tabla guarda varias versiones de cada contacto)
  SELECT Id AS Contacto__c, UPPER(Email) AS correo, 'SALESFORCE' AS id_origen_dato,
         SAFE.PARSE_TIMESTAMP('%Y-%m-%d %H:%M:%E*S%z', REPLACE(LastModifiedDate, 'T', ' ')) AS fecha_localizacion
  FROM `SalesForce.Contact`
  WHERE TRUE
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Id
                             ORDER BY SAFE.PARSE_TIMESTAMP('%Y-%m-%d %H:%M:%E*S%z', REPLACE(LastModifiedDate, 'T', ' ')) DESC) = 1
      AND Email IS NOT NULL AND TRIM(Email) <> ''
),
limpios AS (
  SELECT Contacto__c,
         REPLACE(REPLACE(REPLACE(REPLACE(TRIM(correo), '\n', ''), ';', ''), ',', ''), ' ', '') AS Name,
         id_origen_dato,
         CASE WHEN id_origen_dato IN ('RECONOCER', 'SALESFORCE', 'CLIENTE', 'LANDING') THEN 1
              WHEN id_origen_dato IN ('UBICA') THEN 2
              WHEN id_origen_dato IN ('BANCO') THEN 3
              WHEN id_origen_dato IN ('CLARO') THEN 4
              WHEN id_origen_dato IN ('GESTION') THEN 5
              ELSE 6
         END AS Prioridad__c,
         fecha_localizacion
  FROM crudos
  WHERE correo NOT LIKE '%NOINFOR%'
    AND correo NOT LIKE '%NOTIEN%'
    AND correo NOT LIKE '%NUNCAHATENIDO%'
    AND correo NOT LIKE '%ORLANDOOLAYA%'
    AND correo NOT LIKE '%NOUSA%'
    AND correo NOT LIKE '%SINCORREO%'
    AND correo NOT LIKE '%NOCORREO%'
    AND correo NOT LIKE '%XXXX%'
    AND correo NOT LIKE '%NOLOSABE%'
    AND correo NOT LIKE '%NOBRINDA%'
    AND correo NOT LIKE '%LUISROJAS@GMAIL.COM%'
    AND REGEXP_CONTAINS(correo, r'@GMAIL|@YAHOO|@HOTMAIL|@UNE|@OUTLOOK|@MISENA|@LIVE|.EDU|.GOV|.ORG|@MSN|@ICLOUD')
    AND REGEXP_CONTAINS(correo, r'.@.')

  UNION ALL
  -- Fuente 3: correos nuevos (Digital), uno por cliente como antes
  SELECT * EXCEPT(rw)
  FROM (SELECT Contacto__c, UPPER(Name) AS Name, id_origen_dato, Prioridad__c, fecha_localizacion,
               ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY fecha_localizacion) AS rw
        FROM `Digital.Correos_nuevos`)
  WHERE rw = 1
)
SELECT Contacto__c, Name, id_origen_dato, Prioridad__c, fecha_max AS fecha_localizacion
FROM (SELECT *, MAX(fecha_localizacion) OVER (PARTITION BY Contacto__c, Name) AS fecha_max
      FROM limpios
      WHERE Contacto__c IS NOT NULL)
WHERE TRUE
QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c, Name
                           ORDER BY Prioridad__c, IF(id_origen_dato = 'Webinar', 1, 0), fecha_localizacion DESC) = 1

UNION ALL
SELECT DISTINCT Contacto__c, Name, id_origen_dato, Prioridad__c, fecha_localizacion
FROM limpios
WHERE Contacto__c IS NULL;
