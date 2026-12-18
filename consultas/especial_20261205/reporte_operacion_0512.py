"""Reporte del día por operación (jcdelgadillo 05/12/2026): contactos efectivos (clientes, gestiones sin web/FB/IG) y acuerdos
de hoy en toda la operación, y cuánto de eso viene de los clientes de las tareas del Ciclo de hoy (contacto/acuerdo de un cliente de la tarea).
Operación = la de hoy en el intradía (6 grupos). Acuerdos con las reglas del comité (Salesforce + MySql, que llega en minutos),
sin el filtro de operadores con meta; valor = cuota 1."""
import os, sys, warnings
RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, RAIZ); sys.path.insert(0, os.path.join(RAIZ, "consultas", "catalogo")); os.chdir(RAIZ)
sys.stdout.reconfigure(encoding="utf-8", errors="replace"); warnings.filterwarnings("ignore")
from datetime import datetime
import pytz
from google.cloud import bigquery
from conexion_bigquery import get_bigquery_client
import contacto as ct, ciclo as ci, ciclo_bq as cb, bases as bs
P = "capable-arbor-209819"
G = bs.sql_grupo("i.Operado_Por__c")
hoy = datetime.now(pytz.timezone(ci.TZ))
sql = f"""
WITH i AS (SELECT Contacto__c, ANY_VALUE(Operado_Por__c) AS Operado_Por__c FROM `{P}.Campanas.Campanas_intradia` GROUP BY 1),
op AS (SELECT Contacto__c AS cli, {G} AS operacion FROM i),
tar AS (SELECT DISTINCT c.Contacto__c AS cli FROM `{cb.tabla('Clientes')}` c JOIN `{cb.tabla('Tareas')}` t ON t.id = c.tarea_id
        WHERE t.estado = 'aprobada' AND t.fecha_envio = @hoy AND t.canal != 'SMS'),
con AS (SELECT DISTINCT ID_ContactoSalesforce AS cli FROM `{P}.MySql.qnt_GestionOportunidad`
        WHERE DATE(ges_fechaGestion) = @hoy AND UPPER(ges_estadoContacto) IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO')
          AND UPPER(IFNULL(ges_canal, '')) NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM')),
acu AS (SELECT Contacto__c AS cli, COUNT(*) AS n, SUM(Vr_Cuota_1__c) AS valor
        FROM ({ct.sql_filas_acuerdo_comite(hoy.date())}) WHERE Fecha = CAST(@hoy AS STRING) GROUP BY 1),
u AS (SELECT cli FROM con UNION DISTINCT SELECT cli FROM acu)
SELECT IFNULL(op.operacion, 'SIN OPERACION') AS operacion,
  COUNTIF(con.cli IS NOT NULL) AS contactos, COUNTIF(con.cli IS NOT NULL AND tar.cli IS NOT NULL) AS contactos_tareas,
  IFNULL(SUM(acu.n), 0) AS acuerdos, IFNULL(SUM(IF(tar.cli IS NOT NULL, acu.n, 0)), 0) AS acuerdos_tareas,
  IFNULL(SUM(acu.valor), 0) AS valor_cuota1
FROM u LEFT JOIN op USING (cli) LEFT JOIN con USING (cli) LEFT JOIN acu USING (cli) LEFT JOIN tar USING (cli)
GROUP BY 1 ORDER BY contactos DESC"""
c = get_bigquery_client()
j = c.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter("hoy", "DATE", hoy.date())]))
d = j.to_dataframe()
print(f"Corte {hoy:%H:%M} · {bs._gb(j)} GB")
print(d.to_string(index=False))
print("TOTAL", d[["contactos", "contactos_tareas", "acuerdos", "acuerdos_tareas", "valor_cuota1"]].sum().to_dict())
