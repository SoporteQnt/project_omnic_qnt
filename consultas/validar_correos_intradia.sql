/*******************************************************************************************************************************
* Validacion: correos de MySql.qnt_Ubicaciones que deberian estar en el intradia y no estan                                    *
********************************************************************************************************************************
* Compara contra Campanas.Campanas_intradia (email_1, email_2, email_3), no contra maestra_localizacion.                        *
* Trae cada correo valido (mismos filtros de Arreglo_Emails_NUEVO y sin Email_Tutela) de un cliente del intradia que:           *
*   - no esta en email_1/2/3, y                                                                                                *
*   - el cliente tiene algun espacio libre (email_3 vacio): si ya tiene 3 correos, el cuarto no cabe y no es error.            *
* Con Arreglo_Emails_NUEVO leyendo qnt_Ubicaciones esta consulta debe dar 0 filas (salvo correos registrados despues de la      *
* ultima corrida del arreglo, 15:30, que entran al dia siguiente).                                                             *
*******************************************************************************************************************************/
WITH ubicaciones AS (
  SELECT DISTINCT ID_ContactoSalesforce AS Contacto__c,
         REPLACE(REPLACE(REPLACE(REPLACE(
           REGEXP_REPLACE(REGEXP_REPLACE(UPPER(TRIM(Ubi_NombreUbicacion)), r'^900838599', ''), r'^0+', ''),
           '\n', ''), ';', ''), ',', ''), ' ', '') AS correo
  FROM `capable-arbor-209819.MySql.qnt_Ubicaciones`
  WHERE Ubi_TipoUbicacion = 'Email' AND ID_ContactoSalesforce IS NOT NULL
),
validos AS (
  SELECT * FROM ubicaciones
  WHERE correo NOT LIKE '%NOINFOR%' AND correo NOT LIKE '%NOTIEN%' AND correo NOT LIKE '%NUNCAHATENIDO%'
    AND correo NOT LIKE '%ORLANDOOLAYA%' AND correo NOT LIKE '%NOUSA%' AND correo NOT LIKE '%SINCORREO%'
    AND correo NOT LIKE '%NOCORREO%' AND correo NOT LIKE '%XXXX%' AND correo NOT LIKE '%NOLOSABE%'
    AND correo NOT LIKE '%NOBRINDA%' AND correo NOT LIKE '%LUISROJAS@GMAIL.COM%'
    AND REGEXP_CONTAINS(correo, r'@GMAIL|@YAHOO|@HOTMAIL|@UNE|@OUTLOOK|@MISENA|@LIVE|.EDU|.GOV|.ORG|@MSN|@ICLOUD')
    AND REGEXP_CONTAINS(correo, r'.@.')
    AND correo NOT IN (SELECT UPPER(TRIM(Email)) FROM `capable-arbor-209819.Tablas_Reporteria.Email_Tutela` WHERE Email IS NOT NULL)
),
intradia AS (
  SELECT DISTINCT Contacto__c, UPPER(email_1) AS email_1, UPPER(email_2) AS email_2, UPPER(email_3) AS email_3
  FROM `capable-arbor-209819.Campanas.Campanas_intradia`
)
SELECT v.Contacto__c, v.correo, i.email_1, i.email_2, i.email_3
FROM validos v
JOIN intradia i USING (Contacto__c)
WHERE v.correo NOT IN (IFNULL(i.email_1, ''), IFNULL(i.email_2, ''), IFNULL(i.email_3, ''))
  -- el 7 pegado por la carga BANCO del 19/11/2019 (tambien copiado en qnt_Ubicaciones): el arreglo ya lo quita
  AND REGEXP_REPLACE(v.correo, r'^7', '') NOT IN (IFNULL(i.email_1, ''), IFNULL(i.email_2, ''), IFNULL(i.email_3, ''))
  AND i.email_3 IS NULL
ORDER BY v.Contacto__c;
