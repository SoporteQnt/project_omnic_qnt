"""Simulación de los 5 teléfonos del intradía SIN depender de Omnic (26/11/2026, no toca producción).

Misma definición que consultas/telefonos_intradia_simulacion.py, pero solo con tablas que ya están en
BigQuery y que la cadena de it@ puede leer (nada de Temporal.Omnic_*):
- Teléfono del contacto (T1), P4 (primer contacto) y P5 (más días con contacto): gestiones MySql + Salesforce.
- Bloqueos: tutela (Telefonos_Tutela), lista negra (Telefonos_Familia_2), de otro cliente (otro cliente fue
  titular ahí y este nunca), desconectado 2+ seguidos (marcador + gestiones), prioridad 0 y equivocado
  solo si el número nunca tuvo contacto de este cliente.
- Orden de T2, T3 (y T1 sin contacto): el orden actual de Motor_Localizacion.Telefonos_orden_2 (orden_final);
  lo que no esté ahí va después por días con contacto, último contacto, prioridad, celular, menos barridos.
- El relleno NO va en Telefono_1: columna aparte (Telefono_relleno), solo para el marcador.

python consultas/telefonos_intradia_sin_omnic.py            → dry run (GB)
python consultas/telefonos_intradia_sin_omnic.py --correr   → crea la tabla
python consultas/telefonos_intradia_sin_omnic.py --resumen  → compara con hoy y con la versión con Omnic
"""
import sys; sys.path.insert(0, r"C:\Users\jcdelgadillo\descarga\Python_Qnt-")
from google.cloud import bigquery
from conexion_bigquery import get_bigquery_client

P = "capable-arbor-209819"
MODELO = "--modelo" in sys.argv   # orden con el modelo de teléfono, coeficientes fijos escritos en el SQL
DESTINO = f"{P}.Temporal.Omnic_Telefonos_Intradia_SinOmnic" + ("_Modelo" if MODELO else "")
CON_OMNIC = f"{P}.Temporal.Omnic_Telefonos_Intradia_Prueba"
VOZ = "('MARCADOR AUTOMATICO','LLAMADA','LLAMADA INBOUND','LLAMADA OUTBOUND')"
WEB = "('PAGINA WEB','FACEBOOK','INSTAGRAM')"
CONTESTA = "('Efectiva Audio 1','Predictivo - Contesto Agente','Cola Opcion (Marco 1)','Ingreso Cola','Envia WhatsApp','Contestada sin Procesar')"


def norm(col):
    return (f"(SELECT CASE WHEN REGEXP_CONTAINS(t, r'^(57)?(3\\d{{9}}|60\\d{{8}})$') THEN RIGHT(t, 10) "
            f"WHEN REGEXP_CONTAINS(t, r'^(57)?[1-8]\\d{{7}}$') THEN CONCAT('60', RIGHT(t, 8)) END "
            f"FROM UNNEST([REGEXP_REPLACE(IFNULL(CAST({col} AS STRING), ''), r'\\D', '')]) t)")


if MODELO:
    import modelo_telefono as mt
    PUNTAJE = mt.sql_puntaje(mt.cargar(), "em0", "CURRENT_DATE('America/Bogota')")   # literales: no lee nada de Omnic
    ORDEN = "em.p DESC, em.fult DESC"
else:
    PUNTAJE = "0"
    ORDEN = ("em.orden_final IS NULL, em.orden_final, em.dias DESC, em.fult DESC, IFNULL(em.prio, 0) DESC, "
             "IF(STARTS_WITH(em.tel, '3'), 0, 1), em.barridos")
CLASES = ("contacto", "tercero", "contesta", "buzon", "no_contesta", "desconectado", "equivocado")
CONTEOS_V = ", ".join(f"COUNTIF(ventana AND clase = '{c}') AS {c}" for c in CLASES)
RECIENTES_V = ", ".join(f"MAX(IF(ventana AND clase = '{c}', f, NULL)) AS ult_{c}" for c in ("contacto", "contesta", "equivocado", "desconectado"))

SQL = f"""
CREATE OR REPLACE TABLE `{DESTINO}` CLUSTER BY Contacto__c
OPTIONS (description = 'Simulacion 5 telefonos del intradia sin Omnic (prueba 26/11/2026)',
         expiration_timestamp = TIMESTAMP_ADD(CURRENT_TIMESTAMP(), INTERVAL 30 DAY)) AS
WITH i AS (
  SELECT Contacto__c, ANY_VALUE(localizado_historico) AS loc, ANY_VALUE(Operado_Por__c) AS operador,
    ANY_VALUE({norm('Telefono_1')}) AS a1, ANY_VALUE({norm('Telefono_2')}) AS a2, ANY_VALUE({norm('Telefono_3')}) AS a3,
    ANY_VALUE({norm('Tel_Prioridad_4')}) AS a4, ANY_VALUE({norm('Tel_Prioridad_5')}) AS a5
  FROM `{P}.Campanas.Campanas_intradia` GROUP BY 1
),
fam AS (
  SELECT Contacto__c AS cli, Telefono_Depurado AS tel, MAX(Prioridad__c) AS prio, MAX(Dias_Contacto) AS dias_fam,
    MAX(Fecha_Ultimo_Contacto__c) AS fult_fam, MIN(IFNULL(Barridos, 0)) AS barridos
  FROM `{P}.Motor_Localizacion.Telefonos_Familia_2`
  WHERE Contacto__c IN (SELECT Contacto__c FROM i) AND IFNULL(Telefono_Depurado, '') != ''
  GROUP BY 1, 2
),
ln AS (SELECT DISTINCT Telefono_Depurado AS tel FROM `{P}.Motor_Localizacion.Telefonos_Familia_2`
       WHERE IFNULL(FECHA_LISTANEGRA, '') != ''),
tut AS (SELECT DISTINCT RIGHT(REGEXP_REPLACE(IFNULL(Telefono, ''), r'\\D', ''), 10) AS tel
        FROM `{P}.Tablas_Reporteria.Telefonos_Tutela`),
ord2 AS (SELECT Contacto__c AS cli, Telefono_Depurado AS tel, MIN(orden_final) AS orden_final
         FROM `{P}.Motor_Localizacion.Telefonos_orden_2` GROUP BY 1, 2),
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
-- contactos efectivos de TODOS los clientes (sirven también para saber de quién es cada número)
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
ct_all AS (
  SELECT g0.cli, COALESCE({norm('g0.nombre')}, {norm('ub.nombre')}) AS tel, IF(g0.canal IN {VOZ}, 'voz', 'digital') AS tipo,
    MAX(g0.f) AS f_ult, MIN(g0.f) AS f_primero, COUNT(DISTINCT DATE(g0.f)) AS dias, COUNT(*) AS n
  FROM g0 LEFT JOIN ub ON ub.Id = g0.ubic
  WHERE g0.canal NOT IN {WEB}
  GROUP BY 1, 2, 3 HAVING tel IS NOT NULL
),
titular AS (SELECT tel, COUNT(DISTINCT cli) AS n_tit FROM ct_all GROUP BY 1),
ct AS (SELECT * FROM ct_all WHERE cli IN (SELECT Contacto__c FROM i)),
ctel AS (SELECT cli, tel, SUM(dias) AS dias_ct, MAX(f_ult) AS fult_ct FROM ct GROUP BY 1, 2),
-- historia de resultados por número (gestiones de asesor + marcador) para equivocados y desconectados seguidos
ev AS (
  SELECT ID_ContactoSalesforce AS cli, {norm('ges_ubicacionContactoName')} AS tel, ges_fechaGestion AS f,
    CASE
      WHEN UPPER(ges_estadoContacto) IN ('CLIENTE CONTACTADO','CLIENTE_CONTACTADO') AND UPPER(IFNULL(ges_canal, '')) NOT IN {WEB} THEN 'contacto'
      WHEN UPPER(ges_resultadoPrincipal) IN ('EQUIVOCADO', 'NO PERTENECE') OR UPPER(ges_resultadoDetalle) = 'TERCERO NO RELACIONADO' THEN 'equivocado'
      WHEN UPPER(ges_estadoContacto) = 'CONTACTO CON TERCERO' THEN 'tercero'
      WHEN UPPER(ges_resultadoPrincipal) IN ('SERVICIO SUSPENDIDO', 'DAÑADO', 'BLOQUEADO') THEN 'desconectado'
      WHEN UPPER(ges_resultadoPrincipal) IN ('BUZON DE VOZ', 'TELÉFONO APAGADO') THEN 'buzon'
      WHEN UPPER(ges_resultadoPrincipal) IN ('NO CONTESTA', 'NO CONTACTO') THEN 'no_contesta'
    END AS clase, 1 AS llamadas,
    ges_fechaGestion >= DATETIME_SUB(CURRENT_DATETIME('America/Bogota'), INTERVAL 24 MONTH) AS ventana
  FROM `{P}.MySql.qnt_GestionOportunidad`
  WHERE ID_ContactoSalesforce IN (SELECT Contacto__c FROM i)
  UNION ALL
  SELECT cli, tel, r.f,
    CASE
      WHEN r.resultado IN {CONTESTA} THEN 'contesta'
      WHEN r.resultado = 'Maquina Contestadora' THEN 'buzon'
      WHEN r.resultado IN ('Marcado, no contestado', 'Ocupado') THEN 'no_contesta'
      WHEN r.resultado = 'Desconectado' THEN 'desconectado'
    END, r.llamadas, r.f >= DATETIME '2024-12-01'
  FROM (
    SELECT TRIM(Info1) AS cli, {norm('Telefono1')} AS tel,
      ARRAY_AGG(STRUCT(resultado, GREATEST(IFNULL(SAFE_CAST(conteo_llamadas AS INT64), 1), 1) AS llamadas, COALESCE(SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', Fecha_Llamada), DATETIME(Fecha)) AS f)
                ORDER BY Fecha DESC LIMIT 1)[OFFSET(0)] AS r
    FROM `{P}.SalesForce.Campanas_Marcador`
    WHERE IFNULL(TRIM(Telefono2), '') = '' AND TRIM(Info1) IN (SELECT Contacto__c FROM i) AND IFNULL(TRIM(Telefono1), '') != ''
    GROUP BY CAST(CodCampanna AS STRING), 1, 2
  )
),
pt AS (
  SELECT cli, tel, COUNTIF(clase = 'equivocado') AS equivocado_hist,
    ARRAY_AGG(clase ORDER BY f DESC LIMIT 20) AS ultimas,
    -- variables del modelo, con la misma ventana con que se entrenó (gestiones 24 meses, marcador desde 12/2024)
    COUNTIF(ventana) AS veces, SUM(IF(ventana, llamadas, 0)) AS llamadas, MAX(IF(ventana, f, NULL)) AS ult_intento,
    ARRAY_AGG(IF(ventana, clase, NULL) IGNORE NULLS ORDER BY f DESC LIMIT 1)[SAFE_OFFSET(0)] AS ultimo_resultado,
    {CONTEOS_V},
    {RECIENTES_V}
  FROM ev WHERE clase IS NOT NULL AND tel IS NOT NULL GROUP BY 1, 2
),
-- universo: la familia del cliente + los números con contacto efectivo (aunque estén fuera de la familia)
univ AS (SELECT cli, tel FROM fam UNION DISTINCT SELECT cli, tel FROM ctel),
em0 AS (
  SELECT u.cli, u.tel, IF(STARTS_WITH(u.tel, '3'), 'celular', 'fijo') AS tipo,
    pt.veces, pt.llamadas, pt.ult_intento, pt.ultimo_resultado, {", ".join("pt." + c for c in CLASES)},
    pt.ult_contacto, pt.ult_contesta, pt.ult_equivocado, pt.ult_desconectado, fam.prio, fam.barridos, ord2.orden_final,
    GREATEST(IFNULL(fam.dias_fam, 0), IFNULL(ctel.dias_ct, 0)) AS dias,
    GREATEST(IFNULL(DATETIME(fam.fult_fam, 'America/Bogota'), DATETIME '1900-01-01'), IFNULL(ctel.fult_ct, DATETIME '1900-01-01')) AS fult,
    ctel.tel IS NOT NULL AS tuvo_contacto,
    IFNULL((SELECT IFNULL(MIN(IF(x != 'desconectado', o, NULL)), ARRAY_LENGTH(pt.ultimas)) FROM UNNEST(pt.ultimas) x WITH OFFSET o), 0)
      AS desconectado_seguidos,
    CASE
      WHEN tut.tel IS NOT NULL THEN 'tutela'
      WHEN ln.tel IS NOT NULL THEN 'lista_negra'
      WHEN ctel.tel IS NULL AND IFNULL(titular.n_tit, 0) > 0 THEN 'ajeno'
      WHEN IFNULL((SELECT IFNULL(MIN(IF(x != 'desconectado', o, NULL)), ARRAY_LENGTH(pt.ultimas)) FROM UNNEST(pt.ultimas) x WITH OFFSET o), 0) >= 2
        THEN 'desconectado'
      WHEN fam.prio = 0 AND ctel.tel IS NULL THEN 'prioridad_0'
      WHEN IFNULL(pt.equivocado_hist, 0) > 0 AND ctel.tel IS NULL THEN 'equivocado_sin_contacto'
    END AS bloqueo
  FROM univ u
  LEFT JOIN fam ON fam.cli = u.cli AND fam.tel = u.tel
  LEFT JOIN ctel ON ctel.cli = u.cli AND ctel.tel = u.tel
  LEFT JOIN pt ON pt.cli = u.cli AND pt.tel = u.tel
  LEFT JOIN ord2 ON ord2.cli = u.cli AND ord2.tel = u.tel
  LEFT JOIN titular ON titular.tel = u.tel
  LEFT JOIN tut ON tut.tel = u.tel
  LEFT JOIN ln ON ln.tel = u.tel
),
em AS (SELECT em0.*, {PUNTAJE} AS p FROM em0),
ctu AS (SELECT ct.* FROM ct JOIN em ON em.cli = ct.cli AND em.tel = ct.tel WHERE em.bloqueo IS NULL),
tcx AS (SELECT cli, tel, tipo FROM ctu
        QUALIFY ROW_NUMBER() OVER (PARTITION BY cli ORDER BY IF(tipo = 'voz', 0, 1), f_ult DESC, tel) = 1),
p4x AS (SELECT cli, tel FROM ctu
        QUALIFY ROW_NUMBER() OVER (PARTITION BY cli ORDER BY IF(tipo = 'voz', 0, 1), f_primero, tel) = 1),
p5x AS (SELECT cli, tel FROM (SELECT cli, tel, LOGICAL_OR(tipo = 'voz') AS voz, SUM(dias) AS dias, SUM(n) AS n, MAX(f_ult) AS f_ult
                              FROM ctu GROUP BY 1, 2)
        QUALIFY ROW_NUMBER() OVER (PARTITION BY cli ORDER BY IF(voz, 0, 1), dias DESC, n DESC, f_ult DESC, tel) = 1),
ordx AS (
  SELECT em.cli, em.tel,
    ROW_NUMBER() OVER (PARTITION BY em.cli ORDER BY {ORDEN}, em.tel) AS rn
  FROM em LEFT JOIN tcx ON tcx.cli = em.cli AND tcx.tel = em.tel
  WHERE em.bloqueo IS NULL AND tcx.tel IS NULL
),
resto AS (SELECT cli, ARRAY_AGG(tel ORDER BY rn LIMIT 3) AS r FROM ordx GROUP BY 1),
cinco AS (
  SELECT i.Contacto__c, tcx.tel AS tc, tcx.tipo AS tc_tipo,
    ARRAY_CONCAT(IF(tcx.tel IS NULL, ARRAY<STRING>[], [tcx.tel]), IFNULL(resto.r, ARRAY<STRING>[])) AS lista
  FROM i LEFT JOIN tcx ON tcx.cli = i.Contacto__c LEFT JOIN resto ON resto.cli = i.Contacto__c
),
rell AS (
  SELECT cli, tel, bloqueo FROM em
  WHERE bloqueo IN ('equivocado_sin_contacto', 'desconectado', 'prioridad_0')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY cli ORDER BY
    CASE bloqueo WHEN 'equivocado_sin_contacto' THEN 0 WHEN 'desconectado' THEN 1 ELSE 2 END,
    {ORDEN.replace("em.", "")}, tel) = 1
)
SELECT i.Contacto__c, i.loc AS localizado_historico, i.operador,
  c.lista[SAFE_OFFSET(0)] AS n1, c.lista[SAFE_OFFSET(1)] AS n2, c.lista[SAFE_OFFSET(2)] AS n3, p4.tel AS n4, p5.tel AS n5,
  c.tc IS NOT NULL AS n1_es_tc, c.tc_tipo,
  IF(c.lista[SAFE_OFFSET(0)] IS NULL, r.tel, NULL) AS telefono_relleno,
  IF(c.lista[SAFE_OFFSET(0)] IS NULL, r.bloqueo, NULL) AS relleno_motivo,
  i.a1, i.a2, i.a3, i.a4, i.a5
FROM i LEFT JOIN cinco c USING (Contacto__c)
  LEFT JOIN p4x p4 ON p4.cli = i.Contacto__c LEFT JOIN p5x p5 ON p5.cli = i.Contacto__c
  LEFT JOIN rell r ON r.cli = i.Contacto__c
"""


def resumen(c):
    import pandas as pd
    import modelo_telefono as mt
    import telefonos_estado as te
    pd.set_option("display.width", 250)
    run = lambda q: c.query(q).result().to_dataframe(create_bqstorage_client=False)
    S, O = f"`{DESTINO}`", f"`{CON_OMNIC}`"
    print("== De dónde sale el Telefono_1 (sin Omnic)")
    print(run(f"""SELECT IFNULL(localizado_historico,'(total)') loc, COUNT(*) clientes, COUNTIF(n1_es_tc) t1_tc,
      COUNTIF(n1 IS NOT NULL AND NOT n1_es_tc) t1_orden, COUNTIF(n1 IS NULL AND telefono_relleno IS NOT NULL) solo_relleno,
      COUNTIF(n1 IS NULL AND telefono_relleno IS NULL) sin_nada, COUNTIF(a1 IS NULL) a1_vacio_hoy,
      COUNTIF(n4 IS NOT NULL) p4, COUNTIF(n5 IS NOT NULL) p5
      FROM {S} GROUP BY ROLLUP(localizado_historico) ORDER BY clientes DESC""").to_string(index=False))
    print("\n== Sin Omnic vs con Omnic (mismos clientes)")
    print(run(f"""SELECT IFNULL(s.localizado_historico,'(total)') loc, COUNT(*) clientes,
      COUNTIF(IFNULL(s.n1,'')=IFNULL(o.n1,'')) t1_igual, COUNTIF(s.n1_es_tc AND o.n1_es_tc AND s.n1=o.n1) tc_igual,
      COUNTIF(o.n1_es_tc) tc_con_omnic, COUNTIF(s.n1_es_tc) tc_sin_omnic,
      COUNTIF(IFNULL(s.n2,'')=IFNULL(o.n2,'')) t2_igual, COUNTIF(IFNULL(s.n3,'')=IFNULL(o.n3,'')) t3_igual,
      COUNTIF(IFNULL(s.n4,'')=IFNULL(o.n4,'')) p4_igual, COUNTIF(IFNULL(s.n5,'')=IFNULL(o.n5,'')) p5_igual,
      COUNTIF(o.n1_relleno) relleno_con_omnic, COUNTIF(s.telefono_relleno IS NOT NULL) relleno_sin_omnic
      FROM {S} s JOIN {O} o USING (Contacto__c) GROUP BY ROLLUP(s.localizado_historico) ORDER BY clientes DESC""").T.to_string())
    # Medición (solo para comparar, no es parte del proceso): estado de Omnic y contactos esperados del modelo
    p = mt.sql_puntaje(mt.cargar(), "e", "CURRENT_DATE('America/Bogota')")
    E = f"`{te.tabla_lectura()}`"
    q = f"""
    WITH pos AS (
      SELECT 'hoy' v, k, Contacto__c, tel FROM {S}, UNNEST([STRUCT('T1' AS k, a1 AS tel), ('T2', a2), ('T3', a3)])
      UNION ALL SELECT 'con_omnic', k, Contacto__c, tel FROM {O}, UNNEST([STRUCT('T1' AS k, IF(n1_relleno, NULL, n1) AS tel), ('T2', n2), ('T3', n3)])
      UNION ALL SELECT 'sin_omnic', k, Contacto__c, tel FROM {S}, UNNEST([STRUCT('T1' AS k, n1 AS tel), ('T2', n2), ('T3', n3)])
    ),
    ee AS (SELECT e.Contacto__c, e.telefono, e.estado, 1/(1+EXP(-{p})) AS prob FROM {E} e)
    SELECT v, k, COUNTIF(tel IS NOT NULL) llenos, COUNTIF(ee.estado = 'equivocado') equivocado_omnic,
      COUNTIF(ee.estado IN ('desconectado','lista_negra','ajeno','fuera_familia')) otro_no_marcable_omnic,
      ROUND(SUM(ee.prob)) contactos_esperados
    FROM pos LEFT JOIN ee ON ee.Contacto__c = pos.Contacto__c AND ee.telefono = pos.tel
    GROUP BY ROLLUP(v, k) HAVING v IS NOT NULL ORDER BY v, k"""
    print("\n== Medición con el modelo (solo para comparar)")
    print(run(q).to_string(index=False))
    print("\n== Motivo del relleno")
    print(run(f"""SELECT IFNULL(localizado_historico,'(nulo)') loc, relleno_motivo, COUNT(*) n FROM {S}
      WHERE telefono_relleno IS NOT NULL GROUP BY 1, 2 ORDER BY 1, 3 DESC""").to_string(index=False))


if __name__ == "__main__":
    c = get_bigquery_client()
    if "--resumen" in sys.argv:
        resumen(c)
        sys.exit()
    gb = c.query(SQL, job_config=bigquery.QueryJobConfig(dry_run=True)).total_bytes_processed / 1e9
    print(f"Leería {gb:.1f} GB")
    if "--correr" in sys.argv:
        j = c.query(SQL)
        j.result()
        print("listo", round(j.total_bytes_processed / 1e9, 1), "GB", c.get_table(DESTINO).num_rows, "filas")
