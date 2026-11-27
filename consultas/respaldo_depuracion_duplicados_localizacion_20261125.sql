/*******************************************************************************************************************************
*                                           Maestra localizacion                                                               *
********************************************************************************************************************************
* OBJ: Creación del censo de datos de localización.                                                                            *
* Descripción: Tomar todas las fuentes de información incluyendo Ubicación de salesforce y determinar el historial de gestiones*
*              de cada número y eliminar los telefonos de listas negras .                                                      *
*******************************************************************************************************************************/ 

DELETE modelo_datos_QNT.maestra_localizacion
WHERE CONCAT(TIPO_ID,IDENTIFICACION,valor_localizacion,id_origen_dato,fecha_localizacion) 
      IN (SELECT CONCAT(TIPO_ID,IDENTIFICACION,valor_localizacion,id_origen_dato,fecha_localizacion) 
          FROM(SELECT *, ROW_NUMBER()OVER(PARTITION BY TIPO_ID,IDENTIFICACION,valor_localizacion,id_origen_dato order by fecha_localizacion asc) as rn
               FROM `capable-arbor-209819.modelo_datos_QNT.maestra_localizacion` 
              )
          WHERE RN>1
          ORDER BY TIPO_ID,IDENTIFICACION,valor_localizacion,id_origen_dato,RN
         )