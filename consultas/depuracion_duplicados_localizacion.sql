/*******************************************************************************************************************************
*                                           Maestra localizacion                                                               *
********************************************************************************************************************************
* Consulta programada "Depuracion de duplicados de localizacion".                                                              *
* Respaldo de la version anterior (solo el DELETE): consultas/respaldo_depuracion_duplicados_localizacion_20261125.sql          *
*                                                                                                                              *
* Cambio propuesto 25/11/2026 (jcdelgadillo): la maestra no recibia correos nuevos por ningun proceso automatico (solo cargas   *
* manuales). Paso 1 agrega cada correo de MySql.qnt_Ubicaciones (tipo Email: asesores, cliente, landing...) que el cliente     *
* todavia no tenga en la maestra; paso 2 es la depuracion de duplicados de siempre, sin cambios.                               *
* Columnas de los correos nuevos, iguales a los correos que ya tiene la maestra:                                               *
*   tipo_id = Tipo_ID__c del cliente (Tablas_Reporteria.maestra_clientes), id_localizacion = 4 (correo),                       *
*   score_localizacion = 2, id_tipo_entidad_origen = 9011876602 (el de los correos QNT/RECONOCER/UBICA),                        *
*   id_origen_dato = Ubi_EntidadOrigen en mayusculas (CLIENTE, LANDING, BANCO...), fecha = Ubi_FechaLocalizacion o Registra,     *
*   id_chip / id_tipo_relacion_cliente / id_tipo_localizacion / fechas de score y contacto directo = NULL.                     *
* Se recomienda programarla todos los dias antes de Arreglo_Emails_Nuevo (20:30 UTC), por ejemplo 20:00 UTC.                   *
*******************************************************************************************************************************/

-- Paso 1: correos nuevos de qnt_Ubicaciones
INSERT INTO modelo_datos_QNT.maestra_localizacion
  (tipo_id, identificacion, fecha_localizacion, id_localizacion, valor_localizacion, score_localizacion, id_chip,
   id_tipo_relacion_cliente, id_tipo_localizacion, id_tipo_entidad_origen, id_origen_dato, fecha_score_localizacion,
   fecha_contacto_directo)
SELECT SAFE_CAST(c.Tipo_ID__c AS INT64)      AS tipo_id,
       c.ID_Cliente__c                        AS identificacion,
       TIMESTAMP(u.fecha)                     AS fecha_localizacion,
       4                                      AS id_localizacion,
       u.valor                                AS valor_localizacion,
       2                                      AS score_localizacion,
       CAST(NULL AS STRING)                   AS id_chip,
       CAST(NULL AS STRING)                   AS id_tipo_relacion_cliente,
       CAST(NULL AS STRING)                   AS id_tipo_localizacion,
       9011876602                             AS id_tipo_entidad_origen,
       u.origen                               AS id_origen_dato,
       CAST(NULL AS TIMESTAMP)                AS fecha_score_localizacion,
       CAST(NULL AS TIMESTAMP)                AS fecha_contacto_directo
FROM (SELECT ID_ContactoSalesforce,
             TRIM(Ubi_NombreUbicacion) AS valor,
             UPPER(TRIM(IFNULL(Ubi_EntidadOrigen, 'QNT_UBICACIONES'))) AS origen,
             IFNULL(Ubi_FechaLocalizacion, Ubi_FechaRegistra) AS fecha
      FROM `MySql.qnt_Ubicaciones`
      WHERE Ubi_TipoUbicacion = 'Email'
        AND ID_ContactoSalesforce IS NOT NULL
        AND Ubi_NombreUbicacion LIKE '%@%'
      QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_ContactoSalesforce, UPPER(TRIM(Ubi_NombreUbicacion))
                                 ORDER BY IFNULL(Ubi_FechaLocalizacion, Ubi_FechaRegistra), ID_Ubicacion) = 1) u
JOIN (SELECT Contacto__c, ANY_VALUE(ID_Cliente__c) AS ID_Cliente__c, ANY_VALUE(Tipo_ID__c) AS Tipo_ID__c
      FROM `Tablas_Reporteria.maestra_clientes`
      WHERE Contacto__c IS NOT NULL AND ID_Cliente__c IS NOT NULL
      GROUP BY Contacto__c) c
  ON c.Contacto__c = u.ID_ContactoSalesforce
WHERE NOT EXISTS (SELECT 1
                  FROM modelo_datos_QNT.maestra_localizacion m
                  WHERE m.id_localizacion = 4
                    AND m.identificacion = c.ID_Cliente__c
                    AND UPPER(TRIM(m.valor_localizacion)) = UPPER(u.valor));

-- Paso 2: depuracion de duplicados (sin cambios)
DELETE modelo_datos_QNT.maestra_localizacion
WHERE CONCAT(TIPO_ID,IDENTIFICACION,valor_localizacion,id_origen_dato,fecha_localizacion)
      IN (SELECT CONCAT(TIPO_ID,IDENTIFICACION,valor_localizacion,id_origen_dato,fecha_localizacion)
          FROM(SELECT *, ROW_NUMBER()OVER(PARTITION BY TIPO_ID,IDENTIFICACION,valor_localizacion,id_origen_dato order by fecha_localizacion asc) as rn
               FROM `capable-arbor-209819.modelo_datos_QNT.maestra_localizacion`
              )
          WHERE RN>1
          ORDER BY TIPO_ID,IDENTIFICACION,valor_localizacion,id_origen_dato,RN
         );
