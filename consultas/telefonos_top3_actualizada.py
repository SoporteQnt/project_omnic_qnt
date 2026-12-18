"""top3_actualizada: Telefono_1 del intradía = teléfono del último contacto efectivo (jcdelgadillo 15/12/2026).

Reemplazo de la consulta programada de IT `Motor_Localizacion.Telefonos_top3` (it@qnt.com.co, todos los días 23:30 UTC = 18:30 Colombia),
que es de donde el intradía (`Campanas.Campanas_intradia`, SELECT * de top3) saca Telefono_1..3.
Solo cambia Telefono_1; mismas columnas, mismo nombre de tabla, nada depende de Omnic:
  - Telefono_1 = teléfono del contacto (TC, la misma regla de /bases e Infobip): el número del
    último contacto efectivo del cliente en toda la historia (MySql + Salesforce): celular antes que fijo (el fijo
    solo si nunca contestó en un celular, 16/12/2026), voz antes que digital (formularios web/FB/IG no cuentan),
    y si ese número está bloqueado (tutela, lista negra, 2+ desconectados seguidos) el siguiente con contacto. Si el cliente no tiene TC, el primer
    celular del orden de hoy de Telefonos_orden_2 (16/12/2026), y el fijo solo si no tiene ningún celular.
  - Telefono_2 y Telefono_3 = el orden de hoy de Telefonos_orden_2 sin repetir el Telefono_1.
Regla del TC = `consultas/telefonos_intradia_sin_omnic.py` (= 99,6 % a la versión con Omnic que usa Infobip).

python consultas/telefonos_top3_actualizada.py            → dry run (GB) de la consulta para IT
python consultas/telefonos_top3_actualizada.py --sql      → escribe consultas/telefonos_top3_actualizada.sql (para IT)
python consultas/telefonos_top3_actualizada.py --prueba   → la corre a Temporal.Omnic_Telefonos_top3_Actualizada (vence en 30 días)
python consultas/telefonos_top3_actualizada.py --resumen  → compara la prueba con el top3 de hoy
"""
import os
import sys

sys.path.insert(0, r"C:\Users\jcdelgadillo\descarga\Python_Qnt-")
from google.cloud import bigquery
from conexion_bigquery import get_bigquery_client

P = "capable-arbor-209819"
PRUEBA = f"{P}.Temporal.Omnic_Telefonos_top3_Actualizada"
DESTINO_IT = "Motor_Localizacion.Telefonos_top3"
VOZ = "('MARCADOR AUTOMATICO','LLAMADA','LLAMADA INBOUND','LLAMADA OUTBOUND')"
WEB = "('PAGINA WEB','FACEBOOK','INSTAGRAM')"
CONTESTA = "('Efectiva Audio 1','Predictivo - Contesto Agente','Cola Opcion (Marco 1)','Ingreso Cola','Envia WhatsApp','Contestada sin Procesar')"


def norm(col):
    """Teléfono a 10 dígitos (celular 3xxxxxxxxx o fijo 60xxxxxxxx), como Telefono_Depurado."""
    return (f"(SELECT CASE WHEN REGEXP_CONTAINS(t, r'^(57)?(3\\d{{9}}|60\\d{{8}})$') THEN RIGHT(t, 10) "
            f"WHEN REGEXP_CONTAINS(t, r'^(57)?[1-8]\\d{{7}}$') THEN CONCAT('60', RIGHT(t, 8)) END "
            f"FROM UNNEST([REGEXP_REPLACE(IFNULL(CAST({col} AS STRING), ''), r'\\D', '')]) t)")


CUERPO = f"""
WITH
-- clientes: la base madre de teléfonos (la misma de la que sale Telefonos_orden_2)
i AS (SELECT DISTINCT Contacto__c FROM `{P}.Motor_Localizacion.Telefonos_Familia_2` WHERE IFNULL(Contacto__c, '') != ''),
ln AS (SELECT DISTINCT Telefono_Depurado AS tel FROM `{P}.Motor_Localizacion.Telefonos_Familia_2`
       WHERE IFNULL(FECHA_LISTANEGRA, '') != ''),
tut AS (SELECT DISTINCT RIGHT(REGEXP_REPLACE(IFNULL(Telefono, ''), r'\\D', ''), 10) AS tel
        FROM `{P}.Tablas_Reporteria.Telefonos_Tutela`),
ub AS (
  SELECT ID_UbicacionSalesforce AS Id, ANY_VALUE(Ubi_NombreUbicacion) AS nombre FROM `{P}.MySql.qnt_Ubicaciones`
  WHERE ID_UbicacionSalesforce IS NOT NULL GROUP BY 1
  UNION ALL
  SELECT Id, ANY_VALUE(Name) FROM `{P}.BK_SF.ContactLocation__BK_20251218`
  WHERE Id NOT IN (SELECT ID_UbicacionSalesforce FROM `{P}.MySql.qnt_Ubicaciones` WHERE ID_UbicacionSalesforce IS NOT NULL) GROUP BY 1
),
sf AS (
  SELECT Contacto__c, Fecha_Gestion__c, Canal__c, Ubicacion_Contacto__c, Estado_Contacto__c, IsDeleted
  FROM `{P}.SalesForce.Gestion_Oportunidad__c`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY SystemModstamp DESC, LastModifiedDate DESC) = 1
),
-- contactos efectivos de toda la historia (MySql + Salesforce); el número sale de la gestión o de su ubicación
g0 AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f, UPPER(IFNULL(ges_canal, '')) AS canal,
    ges_ubicacionContactoName AS nombre, ges_ubicacionContacto AS ubic
  FROM `{P}.MySql.qnt_GestionOportunidad`
  WHERE UPPER(ges_estadoContacto) IN ('CLIENTE CONTACTADO','CLIENTE_CONTACTADO') AND IFNULL(ID_ContactoSalesforce, '') != ''
  UNION ALL
  SELECT Contacto__c, DATETIME(Fecha_Gestion__c, 'America/Bogota'), UPPER(IFNULL(Canal__c, '')), NULL, Ubicacion_Contacto__c
  FROM sf WHERE UPPER(Estado_Contacto__c) IN ('CLIENTE CONTACTADO','CLIENTE_CONTACTADO') AND NOT IFNULL(IsDeleted, FALSE)
    AND IFNULL(Contacto__c, '') != ''
),
ct AS (
  SELECT g0.cli, COALESCE({norm('g0.nombre')}, {norm('ub.nombre')}) AS tel, IF(g0.canal IN {VOZ}, 'voz', 'digital') AS tipo,
    MAX(g0.f) AS f_ult
  FROM g0 LEFT JOIN ub ON ub.Id = g0.ubic
  WHERE g0.canal NOT IN {WEB} AND g0.cli IN (SELECT Contacto__c FROM i)
  GROUP BY 1, 2, 3 HAVING tel IS NOT NULL
),
ctel AS (SELECT DISTINCT cli, tel FROM ct),
-- últimos resultados de cada número con contacto (asesor + marcador), para los desconectados seguidos
ev AS (
  SELECT ID_ContactoSalesforce AS cli, {norm('ges_ubicacionContactoName')} AS tel, ges_fechaGestion AS f,
    CASE
      WHEN UPPER(ges_estadoContacto) IN ('CLIENTE CONTACTADO','CLIENTE_CONTACTADO') AND UPPER(IFNULL(ges_canal, '')) NOT IN {WEB} THEN 'contacto'
      WHEN UPPER(ges_resultadoPrincipal) IN ('EQUIVOCADO', 'NO PERTENECE') OR UPPER(ges_resultadoDetalle) = 'TERCERO NO RELACIONADO' THEN 'equivocado'
      WHEN UPPER(ges_estadoContacto) = 'CONTACTO CON TERCERO' THEN 'tercero'
      WHEN UPPER(ges_resultadoPrincipal) IN ('SERVICIO SUSPENDIDO', 'DAÑADO', 'BLOQUEADO') THEN 'desconectado'
      WHEN UPPER(ges_resultadoPrincipal) IN ('BUZON DE VOZ', 'TELÉFONO APAGADO') THEN 'buzon'
      WHEN UPPER(ges_resultadoPrincipal) IN ('NO CONTESTA', 'NO CONTACTO') THEN 'no_contesta'
    END AS clase
  FROM `{P}.MySql.qnt_GestionOportunidad`
  WHERE ID_ContactoSalesforce IN (SELECT cli FROM ctel)
  UNION ALL
  SELECT cli, tel, r.f,
    CASE
      WHEN r.resultado IN {CONTESTA} THEN 'contesta'
      WHEN r.resultado = 'Maquina Contestadora' THEN 'buzon'
      WHEN r.resultado IN ('Marcado, no contestado', 'Ocupado') THEN 'no_contesta'
      WHEN r.resultado = 'Desconectado' THEN 'desconectado'
    END
  FROM (
    SELECT TRIM(Info1) AS cli, {norm('Telefono1')} AS tel,
      ARRAY_AGG(STRUCT(resultado, COALESCE(SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', Fecha_Llamada), DATETIME(Fecha)) AS f)
                ORDER BY Fecha DESC LIMIT 1)[OFFSET(0)] AS r
    FROM `{P}.SalesForce.Campanas_Marcador`
    WHERE IFNULL(TRIM(Telefono2), '') = '' AND TRIM(Info1) IN (SELECT cli FROM ctel) AND IFNULL(TRIM(Telefono1), '') != ''
    GROUP BY CAST(CodCampanna AS STRING), 1, 2
  )
),
desc_seg AS (
  SELECT cli, tel,
    (SELECT IFNULL(MIN(IF(x != 'desconectado', o, NULL)), ARRAY_LENGTH(u)) FROM UNNEST(u) x WITH OFFSET o) AS seguidos
  FROM (SELECT ev.cli, ev.tel, ARRAY_AGG(ev.clase ORDER BY ev.f DESC LIMIT 20) AS u
        FROM ev JOIN ctel USING (cli, tel) WHERE ev.clase IS NOT NULL GROUP BY 1, 2)
),
-- teléfono del contacto: celular antes que fijo (16/12/2026: el fijo solo si nunca contestó en un celular),
-- luego voz antes que digital y el más reciente, que no esté bloqueado
tc AS (
  SELECT ct.cli, ct.tel, ct.tipo FROM ct
  LEFT JOIN tut ON tut.tel = ct.tel
  LEFT JOIN ln ON ln.tel = ct.tel
  LEFT JOIN desc_seg d ON d.cli = ct.cli AND d.tel = ct.tel
  WHERE tut.tel IS NULL AND ln.tel IS NULL AND IFNULL(d.seguidos, 0) < 2
  QUALIFY ROW_NUMBER() OVER (PARTITION BY ct.cli ORDER BY IF(STARTS_WITH(ct.tel, '3'), 0, 1), IF(ct.tipo = 'voz', 0, 1), ct.f_ult DESC, ct.tel) = 1
),
-- orden de hoy (Telefonos_orden_2) sin el teléfono del contacto
hoy AS (
  SELECT o.Contacto__c AS cli, ARRAY_AGG(o.Telefono_Depurado ORDER BY o.ORDEN_FINAL, o.Telefono_Depurado) AS r
  FROM `{P}.Motor_Localizacion.Telefonos_orden_2` o
  LEFT JOIN tc ON tc.cli = o.Contacto__c AND tc.tel = o.Telefono_Depurado
  WHERE tc.tel IS NULL AND IFNULL(o.Telefono_Depurado, '') != ''
  GROUP BY 1
),
-- Telefono_1: el teléfono del contacto; sin contacto, el primer celular del orden de hoy (16/12/2026),
-- y el primero del orden (fijo) solo si no hay ningún celular
uno AS (
  SELECT cli, tc.tel AS tc, tc.tipo AS tc_tipo, IFNULL(hoy.r, ARRAY<STRING>[]) AS r,
    COALESCE(tc.tel,
             (SELECT x FROM UNNEST(hoy.r) x WITH OFFSET k WHERE STARTS_WITH(x, '3') ORDER BY k LIMIT 1),
             hoy.r[SAFE_OFFSET(0)]) AS t1
  FROM hoy FULL OUTER JOIN tc USING (cli)
),
-- Telefono_2 y Telefono_3: el orden de hoy sin repetir el Telefono_1
lista AS (
  SELECT cli, tc, tc_tipo,
    ARRAY_CONCAT(IF(t1 IS NULL, ARRAY<STRING>[], [t1]),
                 ARRAY(SELECT x FROM UNNEST(r) x WITH OFFSET k WHERE x != t1 ORDER BY k LIMIT 2)) AS t
  FROM uno
)
"""

COLUMNAS_IT = """SELECT cli AS Contacto__c, t[SAFE_OFFSET(0)] AS Telefono_1, '' AS Tipo_Ubicacion__c_1, CAST(NULL AS INT64) AS Prioridad__c_1,
  '' AS Franja_1, NULL AS Analisis_IVR_1, t[SAFE_OFFSET(1)] AS Telefono_2, '' AS Tipo_Ubicacion__c_2, CAST(NULL AS INT64) AS Prioridad__c_2,
  '' AS Franja_2, NULL AS Analisis_IVR_2,
  t[SAFE_OFFSET(2)] AS Telefono_3, '' AS Tipo_Ubicacion__c_3, CAST(NULL AS INT64) AS Prioridad__c_3,
  '' AS Franja_3, NULL AS Analisis_IVR_3"""


def sql_it():
    """La consulta que IT pone en su consulta programada (mismo destino y columnas que hoy)."""
    return (f"-- top3_actualizada: Telefonos_top3 con Telefono_1 = teléfono del último contacto efectivo, QNT Analítica 15/12/2026.\n"
            f"-- Solo cambia Telefono_1 (celular primero); Telefono_2/3 siguen el orden de Telefonos_orden_2 sin repetir el Telefono_1.\n"
            f"CREATE OR REPLACE TABLE {DESTINO_IT} AS\n{CUERPO}\n{COLUMNAS_IT}\nFROM lista\n")


def ascii_sql(sql):
    """Solo ASCII (un .sql con tildes llegó dañado por correo el 19/11): dentro de textos '…' la letra va como \\uXXXX
    (BigQuery la lee igual) y en comentarios y el resto se quita la tilde."""
    import unicodedata
    out, en_texto, en_coment = [], False, False
    for k, ch in enumerate(sql):
        if en_coment:
            en_coment = ch != "\n"
        elif ch == "'":
            en_texto = not en_texto
        elif not en_texto and sql.startswith("--", k):
            en_coment = True
        if ord(ch) < 128:
            out.append(ch)
        elif en_texto:
            out.append("\\u%04x" % ord(ch))
        else:
            out.append(unicodedata.normalize("NFKD", ch).encode("ascii", "ignore").decode())
    return "".join(out)


def sql_prueba():
    return (f"CREATE OR REPLACE TABLE `{PRUEBA}` CLUSTER BY Contacto__c\n"
            f"OPTIONS (description = 'Prueba top3_actualizada (15/12/2026)',\n"
            f"         expiration_timestamp = TIMESTAMP_ADD(CURRENT_TIMESTAMP(), INTERVAL 30 DAY)) AS\n{CUERPO}\n"
            f"{COLUMNAS_IT}, tc IS NOT NULL AS t1_es_tc, tc_tipo\nFROM lista\n")


def resumen(c):
    import pandas as pd
    pd.set_option("display.width", 250)
    run = lambda q: c.query(q).result().to_dataframe(create_bqstorage_client=False)
    N, H, I = f"`{PRUEBA}`", f"`{P}.Motor_Localizacion.Telefonos_top3`", f"`{P}.Campanas.Campanas_intradia`"
    print("== Toda la base (top3 de hoy vs nuevo)")
    print(run(f"""SELECT COUNT(*) clientes, COUNTIF(h.Contacto__c IS NULL) nuevos_en_top3, COUNTIF(n.Contacto__c IS NULL) salen_de_top3,
      COUNTIF(n.t1_es_tc) t1_es_tc, COUNTIF(n.tc_tipo='digital') tc_digital,
      COUNTIF(n.Telefono_1 = h.Telefono_1) t1_igual, COUNTIF(n.Telefono_1 != h.Telefono_1) t1_cambia,
      COUNTIF(n.Telefono_1 IS NOT NULL AND h.Telefono_1 IS NULL) t1_llenado,
      COUNTIF(n.Telefono_1 != h.Telefono_1 AND n.Telefono_1 NOT IN (IFNULL(h.Telefono_2,''), IFNULL(h.Telefono_3,''))) t1_numero_nuevo,
      COUNTIF(IFNULL(n.Telefono_2,'') = IFNULL(h.Telefono_2,'')) t2_igual, COUNTIF(IFNULL(n.Telefono_3,'') = IFNULL(h.Telefono_3,'')) t3_igual,
      COUNTIF(n.Telefono_1 IN (n.Telefono_2, n.Telefono_3) OR n.Telefono_2 = n.Telefono_3) repetidos
      FROM {N} n FULL OUTER JOIN {H} h USING (Contacto__c)""").T.to_string())
    print("\n== Clientes del intradía, por localizado_historico")
    print(run(f"""SELECT IFNULL(i.loc,'(total)') loc, COUNT(*) clientes, COUNTIF(n.t1_es_tc) t1_es_tc,
      COUNTIF(n.Telefono_1 != h.Telefono_1) t1_cambia, COUNTIF(n.Telefono_1 IS NULL) t1_vacio_nuevo, COUNTIF(h.Telefono_1 IS NULL) t1_vacio_hoy
      FROM (SELECT Contacto__c, ANY_VALUE(IFNULL(localizado_historico,'(nulo)')) loc FROM {I} GROUP BY 1) i
      LEFT JOIN {N} n USING (Contacto__c) LEFT JOIN {H} h USING (Contacto__c)
      GROUP BY ROLLUP(i.loc) ORDER BY clientes DESC""").to_string(index=False))


if __name__ == "__main__":
    if "--sql" in sys.argv:
        ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "telefonos_top3_actualizada.sql")
        with open(ruta, "w", encoding="ascii", newline="\n") as f:
            f.write(ascii_sql(sql_it()))
        print("escrito", ruta)
        sys.exit()
    c = get_bigquery_client()
    if "--resumen" in sys.argv:
        resumen(c)
    elif "--prueba" in sys.argv:
        j = c.query(ascii_sql(sql_prueba()))   # la misma versión ASCII que recibe IT
        j.result()
        print("listo", PRUEBA, "GB", round((j.total_bytes_processed or 0) / 1e9, 1),
              "seg", round((j.ended - j.started).total_seconds()))
    else:
        j = c.query(sql_prueba(), job_config=bigquery.QueryJobConfig(dry_run=True))
        print("dry run GB", round(j.total_bytes_processed / 1e9, 1))
