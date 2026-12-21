#Copia de Tablas_Mensuales.Interacciones_2026 (IT) mientras su programacion falla. Cambios:
#  - sin Landing (PostgreSQL caido desde el 06/12/2026); inbound en vivo (MySQL), y si falla, las llamadas que ya tenia esta tabla
#  - todo lo demas igual a la de IT (IVR solo Info3 = 'audio', WhatsApp solo primera conversacion): mismo dato que daria la suya
#  - año fijo 2026 (la original filtra por el año de hoy y en enero perderia 2026)
CREATE OR REPLACE TABLE `capable-arbor-209819.Temporal.Interacciones_2026_Omnic` AS



#Para Control SMS

SELECT a.Contacto__c, "SMS" as Canal_de_interaccion, cast(DONE_AT as date) as Fecha_interaccion, "Click" as Tipo_inter,right(cast(a.to as string),10) as Telefono ,b.email_1 Email ,b.Operado_Por__c, Id_campana as Tipo_de_Base,Id_Mensaje_ as ID,"" as Agente_llamada, "" as Objetivo_Financiero, "" as puntaje_crediticio ,Cast (Fecha_Ultima_gestion as Date) Fecha_Ultima_gestion, date_diff(Fecha,Fecha_ultima_gestion,day) as Dias_Sin_Gestion, cast (Fecha_Ultimo_contacto as Date) Fecha_Ultimo_contacto,date_diff(Fecha,cast (Fecha_Ultimo_contacto as date),day) as Dias_Sin_Contacto,Fecha_Acuerdo_de_Pago__c_1,Vr_Cuota_Mensual__c_1, Vr_Cuota_Inicial__c_1,Fecha_Cuota_Inicial__c_1,Fecha_Ultimo_Pago,Recaudo_Mes_Actual, Altura_mora, Recaudo_Mes_Pasado_1, Recaudo_Mes_Pasado_2, Recaudo_Mes_Pasado_3 From `Mensajeria.Mensajeria_SMS` as a left join (SELECT * From `Campanas.Campanas_intradia`) as b on a.Contacto__c = b.Contacto__c  

Where Clicks is not null

and a.CONTACTO__C is not null

AND cast(Done_At as string) >= '2026'



Union all 



#Para Control Mail

SELECT a.Contacto__c, "MAIL" as Canal_de_interaccion ,cast(DONE_AT as date) as Fecha_interaccion, case when clicks is null then "OPEN" else "OPEN+CLICK" end as Tipo_inter ,b.telefono_1 as Telefono ,a.to as Email , b.Operado_Por__c, Id_campana as Tipo_de_Base,Id_Mensaje_ as ID_Audio, "" as Agente_llamada, "" as Objetivo_Financiero, "" as puntaje_crediticio , Cast (Fecha_Ultima_gestion as Date) Fecha_Ultima_gestion, date_diff(Fecha,Fecha_ultima_gestion,day) as Dias_Sin_Gestion, cast (Fecha_Ultimo_contacto as Date) Fecha_Ultimo_contacto,date_diff(Fecha,cast (Fecha_Ultimo_contacto as date),day) as Dias_Sin_Contacto,Fecha_Acuerdo_de_Pago__c_1,Vr_Cuota_Mensual__c_1, Vr_Cuota_Inicial__c_1,Fecha_Cuota_Inicial__c_1,Fecha_Ultimo_Pago,Recaudo_Mes_Actual, Altura_mora, Recaudo_Mes_Pasado_1, Recaudo_Mes_Pasado_2, Recaudo_Mes_Pasado_3 From `Mensajeria.Email` as a left join (SELECT * From `Campanas.Campanas_intradia`) as b on a.Contacto__c = b.Contacto__c  

Where OPENS is not null

and a.CONTACTO__C is not null

AND cast(Done_At as string)>= '2026'



Union all



#--INBOUND_INICIO (interacciones_temporal.py cambia este bloque por las llamadas ya guardadas si la conexion MySQL falla)
#Para Control LL Inb

Select  Client_id Contacto__c, "LLAMADAS_INBOUND" as Canal_de_interaccion, cast(substr(call_date,1,10) as date) as Fecha_interaccion,"Call" as Tipo_inter, ani as Telefono,b.email_1 Email, b.Operado_Por__c, "" as Tipo_de_Base,"" as ID_Audio, Agente as Agente_Llamada, "" as Objetivo_Financiero, "" as puntaje_crediticio , Cast (Fecha_Ultima_gestion as Date) Fecha_Ultima_gestion, date_diff(Fecha,Fecha_ultima_gestion,day) as Dias_Sin_Gestion, cast (Fecha_Ultimo_contacto as Date) Fecha_Ultimo_contacto,date_diff(Fecha,cast (Fecha_Ultimo_contacto as date),day) as Dias_Sin_Contacto,Fecha_Acuerdo_de_Pago__c_1,Vr_Cuota_Mensual__c_1, Vr_Cuota_Inicial__c_1,Fecha_Cuota_Inicial__c_1,Fecha_Ultimo_Pago,Recaudo_Mes_Actual, Altura_mora, Recaudo_Mes_Pasado_1, Recaudo_Mes_Pasado_2, Recaudo_Mes_Pasado_3 from EXTERNAL_QUERY("qntkubo.us.ivrwolkvox","SELECT * FROM ivrdatacapture;") as a left join (Select * from `Campanas.Campanas_intradia` ) as b on b.Contacto__c = a.client_id 

where cast(substr(call_date,1,10) as string) >= '2026' 

and opcion = "1"
#--INBOUND_FIN

Union all

#Para Control Canal Directo



SELECT contacto__c,Canal_de_interaccion, Fecha_interaccion , Tipo_inter, Telefono, Email,  Operado_Por__c, "" as Tipo_de_Base,"" as ID_Audio,"" as Agente_llamada, objetivo_financiero, Cast(puntaje_crediticio as String) puntaje_crediticio,  Fecha_Ultima_gestion, Dias_Sin_Gestion, Fecha_Ultimo_contacto, Dias_Sin_Contacto,Fecha_Acuerdo_de_Pago__c_1,Vr_Cuota_Mensual__c_1, Vr_Cuota_Inicial__c_1,Fecha_Cuota_Inicial__c_1,Fecha_Ultimo_Pago,Recaudo_Mes_Actual, Altura_mora, Recaudo_Mes_Pasado_1, Recaudo_Mes_Pasado_2, Recaudo_Mes_Pasado_3 FROM

(SELECT c.contacto__c, "CANAL_DIRECTO" as Canal_de_interaccion, Cast (fecha_diagnostico as date) Fecha_interaccion ,etapa_diagnostico as Tipo_inter, numero_celular as Telefono,correo_electronico Email,  d.Operado_Por__c,"" as Agente_llamada, objetivo_financiero, Cast(puntaje_crediticio as String) puntaje_crediticio,  Cast (Fecha_Ultima_gestion as Date) Fecha_Ultima_gestion, date_diff(Fecha,Fecha_ultima_gestion,day) as Dias_Sin_Gestion, cast (Fecha_Ultimo_contacto as Date) Fecha_Ultimo_contacto,date_diff(Fecha,cast (Fecha_Ultimo_contacto as date),day) as Dias_Sin_Contacto,Fecha_Acuerdo_de_Pago__c_1,Vr_Cuota_Mensual__c_1, Vr_Cuota_Inicial__c_1,Fecha_Cuota_Inicial__c_1,Fecha_Ultimo_Pago,Recaudo_Mes_Actual, Altura_mora, Recaudo_Mes_Pasado_1, Recaudo_Mes_Pasado_2, Recaudo_Mes_Pasado_3,

From (Select * From `Canal_Directo.Canal_directo_clientes` as a left join (Select * from `Tablas_Reporteria.maestra_producto` ) as b on b.Id_Cliente__c = a.numero_identificacion 

where cast(fecha_diagnostico as string) >= '2026'

and contacto__c is not null) as c left join (select * From `Campanas.Campanas_intradia`) as d on c.contacto__c = d.contacto__c)





Union all 



#Para Control Cosechas

SELECT Contacto__c, "NUEVOS_LOCALIZADOS" as Canal_de_interaccion ,Cast(Fecha_Primer_contacto as Date) Fecha_interaccion, "LOCALIZADO_MES" as Tipo_inter, Telefono_1 as Telefono,email_1 Email, Operado_Por__c, "" as Tipo_de_Base,"" as ID_Audio,"" as Agente_llamada, "" as Objetivo_Financiero, "" as puntaje_crediticio ,  Cast (Fecha_Ultima_gestion as Date) Fecha_Ultima_gestion, date_diff(Fecha,Fecha_ultima_gestion,day) as Dias_Sin_Gestion, cast (Fecha_Ultimo_contacto as Date) Fecha_Ultimo_contacto,date_diff(Fecha,cast (Fecha_Ultimo_contacto as date),day) as Dias_Sin_Contacto,Fecha_Acuerdo_de_Pago__c_1,Vr_Cuota_Mensual__c_1, Vr_Cuota_Inicial__c_1,Fecha_Cuota_Inicial__c_1,Fecha_Ultimo_Pago,Recaudo_Mes_Actual, Altura_mora, Recaudo_Mes_Pasado_1, Recaudo_Mes_Pasado_2, Recaudo_Mes_Pasado_3  From `Campanas.Campanas_intradia`

where cast(Fecha_Primer_contacto as string) >= '2026'



Union All



#Para Control Whapp



Select * From (with messages as (

SELECT min(fecha_mensaje) as fecha_mensaje_inicial,max(fecha_mensaje) as fecha_mensaje_final, celular_destino,cedula, STRING_AGG(CONCAT(direccion, ': ', mensaje,'\n') ORDER BY fecha_mensaje) AS all_messages FROM 

    `capable-arbor-209819.SalesForce.Datos_TeleAmigo_WP` 

where celular_destino>0

GROUP BY 

    celular_destino,cedula

/*having  

extract(month from cast(substr(fecha_mensaje_final,1,10) as date))=extract(month from current_date()) and

extract(year from cast(substr(fecha_mensaje_final,1,10) as date))=extract(year from current_date())*/),

wa_messages as (select cedula,fecha_mensaje_inicial,fecha_mensaje_final,celular_destino,all_messages from messages

where not(

upper(all_messages) like "%NO SOY%" or upper(all_messages) like "%NO ME LLAMO%")

and starts_with (all_messages, 'ENTRADA')

),

wa_messages_2 as (

select a.*, 

    replace(

        replace(

            REGEXP_REPLACE(

                REGEXP_REPLACE(

                    replace(UPPER(all_messages),"LEY 1581 DE 2012",""),r'[^0-9$ ]', ''),

                     r'\s+' , ' ')

                     ,"111401","")

                     ,"11614","")

                     AS only_numbers

   FROM 

 wa_messages as a ),

extracted_numbers AS (

  SELECT cedula,

    celular_destino,

    REGEXP_EXTRACT_ALL(only_numbers, r'\d+') AS all_numbers

  FROM 

    wa_messages_2

),

filtered_numbers AS (

  SELECT cedula,

    celular_destino,

    number

  FROM 

    extracted_numbers,

    UNNEST(all_numbers) AS number

  WHERE 

    LENGTH(number) BETWEEN 6 AND 10

),

contacto as (select  Contacto__c,Name from Motor_Localizacion.telefono_unico)

, contacto_cedula as (

select distinct celular_destino,b.Contacto__c,2 as prioridad from filtered_numbers as a inner join `capable-arbor-209819.Tablas_Reporteria.maestra_clientes` as b 

on a.number=b.ID_Cliente__c

union all 

select  distinct celular_destino,b.Contacto__c,1 as prioridad from filtered_numbers as a inner join `capable-arbor-209819.Tablas_Reporteria.maestra_clientes` as b 

on a.cedula=b.ID_Cliente__c

union all

select distinct celular_destino,Contacto__c  ,3 as prioridad

FROM wa_messages  left join contacto   on cast(celular_destino as string)=Name)

, agregado_contacto as (

SELECT *

FROM (

  SELECT

      *,

      ROW_NUMBER()

          OVER (PARTITION BY Contacto__c)

          row_number

  FROM contacto_cedula

  order by prioridad)

WHERE row_number = 1 

 ), pre_base as (

SELECT 

  a.fecha_mensaje_inicial,a.fecha_mensaje_final,a.celular_destino,a.all_messages,b.Contacto__c 

FROM 

  wa_messages as a left join agregado_contacto as b on a.celular_destino=b.celular_destino

)

select post.Contacto__c,"I WHATSAPP" as Canal_de_interaccion, cast(substr(fecha_mensaje_inicial,1,10) as date) as Fecha_interaccion ,"Whapp Entrada" as Tipo_inter, right(cast(celular_destino as string),10) as Telefono, email_1 Email ,post.Operado_Por__c, "" as Tipo_de_Base,"" as ID_Audio, "" as Agente_llamada, "" as Objetivo_Financiero, "" as puntaje_crediticio ,Cast (Fecha_Ultima_gestion as Date) Fecha_Ultima_gestion, date_diff(Fecha,Fecha_ultima_gestion,day) as Dias_Sin_Gestion, cast (Fecha_Ultimo_contacto as Date) Fecha_Ultimo_contacto,date_diff(Fecha,cast (Fecha_Ultimo_contacto as date),day) as Dias_Sin_Contacto,Fecha_Acuerdo_de_Pago__c_1,Vr_Cuota_Mensual__c_1, Vr_Cuota_Inicial__c_1,Fecha_Cuota_Inicial__c_1,Fecha_Ultimo_Pago,Recaudo_Mes_Actual, Altura_mora, Recaudo_Mes_Pasado_1, Recaudo_Mes_Pasado_2, Recaudo_Mes_Pasado_3

from pre_base AS pre INNER JOIN `Campanas.Campanas_intradia` as post on pre.Contacto__c=post.Contacto__c

where Cast(fecha_mensaje_inicial as String) >= '2026' )



       Union all



# Para Control IVR 



SELECT  a.Contacto__c, "IVR" as Canal_de_interaccion, cast(fecha_Envio as date) as Fecha_interaccion,  resultado as Tipo_inter ,left(cast(Telefono as string),10) as Telefono ,email_1 Email ,Operado_Por__c,Tipo_de_Base,ID_Audio, "" as Agente_llamada, "" as Objetivo_Financiero, "" as puntaje_crediticio ,Cast (Fecha_Ultima_gestion as Date) Fecha_Ultima_gestion, date_diff(b.Fecha,Fecha_ultima_gestion,day) as Dias_Sin_Gestion, cast (Fecha_Ultimo_contacto as Date) Fecha_Ultimo_contacto,date_diff(b.Fecha,cast (Fecha_Ultimo_contacto as date),day) as Dias_Sin_Contacto,Fecha_Acuerdo_de_Pago__c_1,Vr_Cuota_Mensual__c_1, Vr_Cuota_Inicial__c_1,Fecha_Cuota_Inicial__c_1,Fecha_Ultimo_Pago,Recaudo_Mes_Actual,  Altura_mora, Recaudo_Mes_Pasado_1, Recaudo_Mes_Pasado_2, Recaudo_Mes_Pasado_3 FROM

(SELECT Info1 as Contacto__c, Telefono1 as Telefono, cast(Fecha as string) as fecha_Envio,resultado, Info4 as Tipo_de_Base, Info5 as ID_Audio From `SalesForce.Campanas_Marcador`

 Where resultado in ('Efectiva Audio 1','Contestada sin Procesar')

 and lower (Info3) = "audio")

        as a 

       left join 

       (SELECT * From `Campanas.Campanas_intradia`) as b on a.Contacto__c = b.Contacto__c



       Where a.Contacto__c is not null

       and a.fecha_Envio >= '2026'