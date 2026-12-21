import sys,time; sys.path.insert(0,'.')
from google.cloud import bigquery
from conexion_bigquery import get_bigquery_client
c=get_bigquery_client(); P='capable-arbor-209819'; L=sys.argv[1]; out=sys.argv[2]; COND=sys.argv[3]
SQL=f"""
WITH kk AS (SELECT ID_salesforce s,LTRIM(REGEXP_REPLACE(con_numeroDocumento,r'\\D',''),'0') d,DATE(con_fechaNacimiento) n FROM `{P}.MySql.qnt_Contacto` QUALIFY ROW_NUMBER() OVER(PARTITION BY ID_salesforce ORDER BY con_fechaActualiza DESC)=1),
mm AS (SELECT LTRIM(CAST(IDENTIFICACION AS STRING),'0') d,DATE(FECHA_NACIMIENTO) f,COUNT(*) OVER(PARTITION BY DATE(FECHA_NACIMIENTO)) rep FROM `{P}.Tablas_Reporteria.Modelo_datos_maestra_cliente` WHERE FECHA_NACIMIENTO IS NOT NULL QUALIFY ROW_NUMBER() OVER(PARTITION BY d ORDER BY FECHA_NACIMIENTO DESC)=1),
td AS (SELECT Contacto__c s,MAX(SAFE_CAST(SUBSTR(CAST(fecha_nacimiento AS STRING),1,10) AS DATE)) f FROM `{P}.Terceros.Terceros_Demografico` GROUP BY 1),
conf AS (SELECT kk.s, REGEXP_CONTAINS(kk.d,r'^1\\d{{9}}$') nuip, COALESCE(td.f, IF(mm.rep<=300 AND EXTRACT(YEAR FROM mm.f)>=1925,mm.f,NULL), IF(EXTRACT(MONTH FROM kk.n)=1 AND EXTRACT(DAY FROM kk.n)=1,NULL,kk.n)) real FROM kk LEFT JOIN mm USING(d) LEFT JOIN td USING(s)),
joven AS (SELECT s FROM conf WHERE nuip OR real>DATE_SUB(CURRENT_DATE('America/Bogota'),INTERVAL 45 YEAR)),
i AS (SELECT * FROM `{P}.Campanas.Campanas_intradia` WHERE localizado_historico=@l AND IFNULL(Operado_Por__c,'')!='PAZ_SALVO' AND {COND}
  QUALIFY ROW_NUMBER() OVER(PARTITION BY Contacto__c ORDER BY Contacto__c)=1),
k AS (SELECT ID_salesforce s,con_numeroDocumento doc,con_tipoDocumento tdoc,DATE(con_fechaNacimiento) nac,UPPER(con_tipoContrato) tc,UPPER(con_tipoEmpleo) te,UPPER(con_tipoVinculacion) tv
  FROM `{P}.MySql.qnt_Contacto` WHERE ID_salesforce IN (SELECT Contacto__c FROM i)
  QUALIFY ROW_NUMBER() OVER(PARTITION BY ID_salesforce ORDER BY con_fechaActualiza DESC)=1),
pen AS (
  SELECT DISTINCT Id x FROM `{P}.SalesForce.Contact` WHERE UPPER(Tipo_Contrato__c)='PENSIONADO' OR UPPER(Tipo_Empleo__c)='PENSIONADO'
  UNION DISTINCT SELECT Contacto__c FROM `{P}.Terceros.Terceros_Laboral` WHERE UPPER(tipo_contrato) LIKE 'PENSION%' AND Contacto__c IS NOT NULL
  UNION DISTINCT SELECT Contacto__c FROM `{P}.Satelite_GENNIALS_BPO.Mareigua_2025_07` WHERE UPPER(TIPO_VINCULACION) LIKE '%PENSION%'),
falle AS (SELECT DISTINCT Contacto__c x FROM `{P}.Terceros.Terceros_Demografico` WHERE UPPER(estado_registraduria) LIKE '%FALLEC%' OR UPPER(estado_adres) LIKE '%FALLEC%'),
tt AS (SELECT DISTINCT RIGHT(REGEXP_REPLACE(CAST(Telefono AS STRING),r'\\D',''),10) t FROM `{P}.Tablas_Reporteria.Telefonos_Tutela`),
tel0 AS (SELECT Contacto__c,telefono,estado,orden_estado,prioridad_familia FROM `{P}.Temporal.Omnic_Telefonos_Estado`
  WHERE tipo='celular' AND Contacto__c IN (SELECT Contacto__c FROM i) AND REGEXP_CONTAINS(telefono,r'^3\\d{{9}}$')),
tel AS (SELECT Contacto__c,
   STRING_AGG(IF(ok,telefono,NULL),'|' ORDER BY orden_estado,prioridad_familia,telefono) cels, COUNTIF(ok) ncel, COUNTIF(NOT ok) ncel_fuera
  FROM (SELECT t.*, NOT IFNULL(prioridad_familia,1)=0 AND estado IN ('contacto','contesta','buzon','no_contesta','sin_probar','por_confirmar') AND t.telefono NOT IN (SELECT t FROM tt WHERE t IS NOT NULL) ok FROM tel0 t) GROUP BY 1),
em0 AS (SELECT DISTINCT Contacto__c,LOWER(TRIM(Name)) m,Prioridad__c p FROM `{P}.Tablas_Reporteria.Arreglo_Emails_NUEVO` WHERE Contacto__c IS NOT NULL
  AND REGEXP_CONTAINS(LOWER(TRIM(Name)),r'^[a-z0-9._%+\\-]+@[a-z0-9\\-]+(\\.[a-z0-9\\-]+)*\\.[a-z]{{2,}}$')),
comp AS (SELECT m,COUNT(DISTINCT Contacto__c) n FROM em0 GROUP BY 1),
em AS (SELECT Contacto__c,STRING_AGG(IF(ok,m,NULL),'|' ORDER BY p,m) mails,COUNTIF(ok) nmail,COUNTIF(NOT ok) nmail_fuera FROM
  (SELECT e.*, comp.n=1 AND m NOT IN (SELECT LOWER(TRIM(Email)) FROM `{P}.Tablas_Reporteria.Email_Tutela` WHERE Email IS NOT NULL) ok FROM em0 e JOIN comp USING(m) WHERE e.Contacto__c IN (SELECT Contacto__c FROM i)) GROUP BY 1),
ac AS (SELECT Contacto__c x,MAX(UPPER(Estado__c) LIKE '%PYS%') pys,MAX(UPPER(Estado__c) IN ('VIGENTE','PENDIENTE APROBACION','GENERADO')) vig FROM `{P}.Temporal.Omnic_Acuerdos_Ultima` GROUP BY 1)
SELECT i.Contacto__c,i.NombreCompleto nombre,k.* EXCEPT(s),i.Edad__c edad,conf.nuip,conf.real nac_real,DATE(i.Fecha_Ultimo_contacto) ult_contacto,i.Canal_Ult_Contacto canal_ult,i.Genero__c genero,i.Ciudad ciudad,i.Operado_Por__c operador,i.Entidad_principal entidad,i.Mareigua mareigua,
 i.Saldo_Total_cliente saldo_total,i.Saldo_Capital_cliente saldo_cap,i.Altura_mora mora,i.TiempoCastigo__c castigo,i.CANAL_LEY,i.Etapa_Judicial__c etapa,i.SubEtapa_Judicial__c subetapa,
 i.Judicializado__c jud,IFNULL(i.Recaudo_Mes_Actual,0)>0 rec,pen.x IS NOT NULL pensionado,falle.x IS NOT NULL fallecido,ac.pys,ac.vig,i.Estado_Acuerdo_Pago_1 est_ac,
 tel.* EXCEPT(Contacto__c),em.* EXCEPT(Contacto__c)
FROM i LEFT JOIN conf ON conf.s=i.Contacto__c LEFT JOIN k ON k.s=i.Contacto__c LEFT JOIN pen ON pen.x=i.Contacto__c LEFT JOIN falle ON falle.x=i.Contacto__c LEFT JOIN ac ON ac.x=i.Contacto__c
LEFT JOIN tel ON tel.Contacto__c=i.Contacto__c LEFT JOIN em ON em.Contacto__c=i.Contacto__c"""
t=time.time()
j=c.query(SQL,job_config=bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter('l','STRING',L)])); j.result(timeout=200)
print(L,'BQ',round(time.time()-t),'s',round(j.total_bytes_processed/1e9,1),'GB',flush=True)
d=j.to_dataframe(); d.to_parquet(out); print(L,len(d),d.Contacto__c.nunique(),'total',round(time.time()-t),'s')
