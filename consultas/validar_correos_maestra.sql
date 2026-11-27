/*******************************************************************************************************************************
* Validacion: correos de MySql.qnt_Ubicaciones que no estan en modelo_datos_QNT.maestra_localizacion                           *
********************************************************************************************************************************
* Es la consulta de Erick con tres ajustes:                                                                                    *
*   1. Solo valores con @ (en qnt_Ubicaciones hay ~236 mil "correos" que son "NO INFORMA", "NAN", "NOTIENE...", telefonos).   *
*   2. Compara sin espacios al inicio ni al final (TRIM): ~31 mil correos estan en la maestra pero con espacios.               *
*   3. Solo contactos con cedula en Tablas_Reporteria.maestra_clientes: la maestra guarda por cedula (ninguno sin cedula      *
*      esta en el intradia).                                                                                                    *
* Con el paso 1 de "Depuracion de duplicados de localizacion" corriendo a diario debe dar 0 filas (salvo correos registrados   *
* despues de su ultima corrida).                                                                                               *
*******************************************************************************************************************************/
SELECT ID_ContactoSalesforce, Ubi_TipoUbicacion, Ubi_NombreUbicacion, B.Email, A.Ubi_Prioridad, Ubi_FechaRegistra
FROM `capable-arbor-209819.MySql.qnt_Ubicaciones` A
     LEFT JOIN `capable-arbor-209819.Tablas_Reporteria.Email_Tutela` B
       ON A.Ubi_NombreUbicacion = B.Email
WHERE Ubi_TipoUbicacion = 'Email'
  AND (B.Email IS NULL OR A.Ubi_Prioridad > 0)
  AND A.Ubi_NombreUbicacion LIKE '%@%'
  AND A.ID_ContactoSalesforce IN (SELECT Contacto__c
                                  FROM `capable-arbor-209819.Tablas_Reporteria.maestra_clientes`
                                  WHERE Contacto__c IS NOT NULL AND ID_Cliente__c IS NOT NULL)
  AND UPPER(TRIM(A.Ubi_NombreUbicacion)) NOT IN (SELECT UPPER(TRIM(valor_localizacion))
                                                 FROM `capable-arbor-209819.modelo_datos_QNT.maestra_localizacion`
                                                 WHERE valor_localizacion LIKE '%@%' AND valor_localizacion IS NOT NULL);
