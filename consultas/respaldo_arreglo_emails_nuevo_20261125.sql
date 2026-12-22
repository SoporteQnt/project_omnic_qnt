CREATE OR REPLACE TABLE Tablas_Reporteria.Arreglo_Emails_NUEVO AS 
SELECT DISTINCT B.Contacto__c,REPLACE(REPLACE(REPLACE(correo, '\n', ''),';',''),',','')  Name,id_origen_dato,
       CASE WHEN id_origen_dato IN ('RECONOCER') THEN 1
            WHEN id_origen_dato IN ('UBICA') THEN 2
            WHEN id_origen_dato IN ('BANCO') THEN 3
            WHEN id_origen_dato IN ('CLARO') THEN 4
            WHEN id_origen_dato IN ('GESTION') THEN 5
            ELSE 6
       END Prioridad__c,fecha_localizacion
FROM (select * from (
select fecha_localizacion,identificacion, id_localizacion, valor_localizacion, id_origen_dato, REGEXP_REPLACE(upper(valor_localizacion),r'^[0-9]+','') as correo from `modelo_datos_QNT.maestra_localizacion` where id_localizacion = 4 and valor_localizacion not like ('%NOINFOR%')  and valor_localizacion not like ('%NOTIEN%')and valor_localizacion not like ('%NUNCAHATENIDO%') and valor_localizacion not like ('%orlandoolaya%') and valor_localizacion not like ('%NOUSA%')
and valor_localizacion not like ('%SINCORREO%')
and valor_localizacion not like ('%NOCORREO%')
and valor_localizacion not like ('%XXXX%')
and valor_localizacion not like ('%NOLOSABE%')
and valor_localizacion not like ('%NOBRINDA%') and upper(valor_localizacion) not like ('%Luisrojas@gmail.com%')) where REGEXP_CONTAINS(correo, r'@GMAIL|@YAHOO|@HOTMAIL|@UNE|@OUTLOOK|@MISENA|@LIVE|.EDU|.GOV|.ORG|@MSN|@ICLOUD') and length(correo)>15 and  REGEXP_CONTAINS(correo, r'@')) A LEFT JOIN `capable-arbor-209819.Tablas_Reporteria.maestra_clientes` B
     ON A.identificacion=B.ID_Cliente__c
WHERE id_localizacion=4 and correo <> 'LUISROJAS@GMAIL.COM'
##Quitar en caso de falla desde el union hasta la tabla 
union all 
SELECT *except(rw) from 
(SELECT *, row_number() over(partition by Contacto__c order by fecha_localizacion) as rw from `Digital.Correos_nuevos`
)
where rw =1
ORDER BY Prioridad__c;