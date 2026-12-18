--    CREATE OR REPLACE TABLE Motor_Localizacion.Telefonos_top3 AS
--    select tel_1.Contacto__c,tel_1.Telefono as Telefono_1, tel_1.Tipo_Ubicacion__c as Tipo_Ubicacion__c_1, tel_1.Prioridad__c as Prioridad__c_1,
--    tel_1.Franja as Franja_1,/*IVR1.Analisis*/ NULL as Analisis_IVR_1, tel_2.Telefono AS Telefono_2,tel_2.Tipo_Ubicacion__c as Tipo_Ubicacion__c_2, tel_2.Prioridad__c as Prioridad__c_2,
  --  tel_2.Franja as Franja_2,/*IVR2.Analisis*/ NULL   as Analisis_IVR_2,
    --tel_3.Telefono AS Telefono_3,tel_3.Tipo_Ubicacion__c as Tipo_Ubicacion__c_3, tel_3.Prioridad__c as Prioridad__c_3,
    --tel_3.Franja as Franja_3,/*IVR3.Analisis*/ NULL  as Analisis_IVR_3,
      --          from  (SELECT * FROM Motor_Localizacion.Telefonos_orden WHERE ORDEN_FINAL=1) AS tel_1 /*left join IVR AS IVR1 on tel_1.Telefono_1=IVR1.Telefono  */
        --        left join (SELECT * FROM Motor_Localizacion.Telefonos_orden WHERE ORDEN_FINAL=2) AS tel_2 on tel_1.Contacto__c =tel_2.Contacto__c /*left join IVR AS IVR2 on tel_2.Telefono_2=IVR2.Telefono  */
          --      left join (SELECT * FROM Motor_Localizacion.Telefonos_orden WHERE ORDEN_FINAL=3) AS tel_3 on tel_1.Contacto__c =tel_3.Contacto__c /*left join IVR AS IVR3 on tel_3.Telefono_3=IVR3.Telefono  */


    CREATE OR REPLACE TABLE Motor_Localizacion.Telefonos_top3 AS
    select tel_1.Contacto__c,tel_1.Telefono_Depurado as Telefono_1, '' Tipo_Ubicacion__c_1, cast(null as int64) Prioridad__c_1,
    '' Franja_1,/*IVR1.Analisis*/ NULL as Analisis_IVR_1, tel_2.Telefono_Depurado AS Telefono_2,'' as Tipo_Ubicacion__c_2, cast(null as int64) as Prioridad__c_2,
   '' as Franja_2,/*IVR2.Analisis*/ NULL   as Analisis_IVR_2,
    tel_3.Telefono_Depurado AS Telefono_3,'' Tipo_Ubicacion__c_3, cast(null as int64) as Prioridad__c_3,
    '' as Franja_3,/*IVR3.Analisis*/ NULL  as Analisis_IVR_3,
                from  (SELECT * FROM Motor_Localizacion.Telefonos_orden_2 WHERE ORDEN_FINAL=1) AS tel_1 /*left join IVR AS IVR1 on tel_1.Telefono_1=IVR1.Telefono  */
                left join (SELECT * FROM Motor_Localizacion.Telefonos_orden_2 WHERE ORDEN_FINAL=2) AS tel_2 on tel_1.Contacto__c =tel_2.Contacto__c /*left join IVR AS IVR2 on tel_2.Telefono_2=IVR2.Telefono  */
                left join (SELECT * FROM Motor_Localizacion.Telefonos_orden_2 WHERE ORDEN_FINAL=3) AS tel_3 on tel_1.Contacto__c =tel_3.Contacto__c /*left join IVR AS IVR3 on tel_3.Telefono_3=IVR3.Telefono  */