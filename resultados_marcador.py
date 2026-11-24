"""
resultados_marcador.py — Resultado de negocio de las campañas del marcador
(contactos, nuevos localizados, acuerdos, clientes con recaudo y recaudo) junto
al total de la empresa leído con las mismas fuentes del Inicio, para que las
cifras cuadren entre Marcador › Tablero, Marcador › En vivo y el Inicio.

Total de la empresa (con "Este mes" da lo mismo que los cuadros del Inicio, que
siguen las reglas del comité, contacto.inicio_comite):
  - contacto: Contactos_Dias_Habiles_2 (Contactos por Fecha_Gestion__c);
  - nuevos localizados: filas de Contacto (contacto.agregado_mes, Nuevo_Localizado);
  - acuerdos y su valor (cuota 1): Acuerdo_Pago__c con las reglas del comité;
  - clientes con recaudo: contacto.sql_clientes_recaudo (cada cliente una vez por
    mes, en la fecha de su primer pago);
  - recaudo: reporteMes (entidades habilitadas) el mes en curso y
    Recaudo_Dias_Habiles_2 los meses cerrados, por Fecha_Pago__c.

Del marcador (parte del total, cliente por cliente y con las mismas fuentes):
  - contacto: cada fila de Contacto (cliente × día, la última gestión "Cliente
    contactado" del día, la misma de Performance › Diario) va a la campaña que
    llamó al cliente por última vez ese día antes de la gestión (FechaMod, con
    MARCADOR_TOLERANCIA_MIN de margen, como Seguimiento tareas). Contactos =
    primer contacto del mes de cada cliente (Contacto_Mes + Nuevo_Localizado,
    como Contactos_Dias_Habiles); los recontactos van aparte;
  - acuerdo del comité de la fecha D: si el cliente tuvo un contacto del
    marcador entre D − VENTANA_ACUERDO y D; va a la campaña de ese último contacto;
  - pago de la fecha D: si el cliente tuvo un contacto del marcador entre
    D − VENTANA_PAGO y D. Clientes con recaudo = primer pago del mes del cliente
    (como el Inicio); recaudo = Valor_Pago_Producto de reporteMes el mes en curso.
    Recaudo_Dias_Habiles_2 no trae el cliente: en meses cerrados el recaudo del
    marcador sale de RegistroPagoProducto (mismos filtros de Recaudo_Dias_Habiles)
    y puede no sumar igual que el total.
Los contactos que se buscan para atribuir empiezan VENTANA_PAGO días antes del
periodo; lo que se cuenta es lo que pasó dentro del periodo. Los filtros del
tablero (tipo, búsqueda, campaña, operación) se aplican a la campaña a la que
quedó atribuido cada resultado y a la operación actual del cliente.

Sin Flask: el cliente de BigQuery llega como parámetro.
"""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from google.cloud import bigquery

import contacto as ct
import dashboard_marcador as dm

VENTANA_ACUERDO = 7
VENTANA_PAGO = 30
MAX_DIAS = 92

CAMPOS = ("contactos", "recontactos", "nuevos", "acuerdos", "valor_acuerdos", "clientes_recaudo", "recaudo")

CACHE_HOY = 300       # periodos que incluyen hoy
CACHE_CERRADO = 3600  # periodos ya cerrados (en contacto._guardado)


def _meses(desde: date, hasta: date) -> list:
    salida, m = [], ct.mes_de(desde)
    while m <= ct.mes_de(hasta):
        salida.append(m)
        m = ct.mes_de(ct.fin_mes(m) + timedelta(days=1))
    return salida


def _contactos_sql(client, desde: date, hasta: date, hoy: date) -> str:
    """Filas de Contacto (cliente × día) de los meses que toca el periodo."""
    return "\n    UNION ALL\n    ".join(
        f"SELECT Contacto__c, Fecha_Gestion, Fecha_Gestion_Col, Tipo_Contacto FROM ({ct.sql_filas_mes(client, m, hoy)})"
        for m in _meses(desde, hasta))


def _acuerdos_sql(desde: date) -> str:
    """Acuerdos del comité cliente por cliente: las mismas filas que cuenta
    contacto.sql_acuerdos_comite (una por acuerdo; valor = cuota 1; los que
    Salesforce aún no trae, de MySql). La última versión de cada Id se elige
    desde el 1 de enero, como el Inicio."""
    return f"""SELECT Contacto__c, SAFE_CAST(Fecha AS DATE) AS fecha, IFNULL(Vr_Cuota_1__c, 0) AS valor
    FROM ({ct.sql_filas_acuerdo_comite(date(desde.year, 1, 1))})
    WHERE {ct._sql_con_meta_dia('Fecha', 'Operado_Por__c')} AND SAFE_CAST(Fecha AS DATE) BETWEEN @desde AND @hasta"""


def _recaudo_sql(desde: date, hasta: date, hoy: date) -> str:
    """Pagos (cliente, fecha, valor) para el recaudo: reporteMes como el Inicio el
    mes en curso; RegistroPagoProducto los meses cerrados (Recaudo_Dias_Habiles_2,
    la fuente del Inicio para esos meses, no trae el cliente)."""
    ini_mes = ct.inicio_mes(ct.mes_de(hoy))
    partes = []
    if hasta >= ini_mes:
        partes.append(f"""SELECT Contacto__c AS c, SAFE_CAST(Fecha AS DATE) AS fecha, Valor AS v
    FROM ({ct.sql_filas_recaudo_mes()})
    WHERE {ct._sql_con_meta('Operado_Por__c')}
      AND Fecha BETWEEN '{max(desde, ini_mes).isoformat()}' AND '{min(hasta, hoy).isoformat()}'""")
    if desde < ini_mes:
        partes.append(f"""SELECT a.Contacto__c AS c, SAFE_CAST(SUBSTR(a.Fecha_Pago__c, 1, 10) AS DATE) AS fecha,
           IFNULL(a.Valor_Pago_Producto, 0) AS v
    FROM `{ct.P}.Tablas_Reporteria.RegistroPagoProducto` a
    JOIN prod ON prod.Oportunidad_Producto__c = a.Oportunidad_Producto__c
    WHERE (LOWER(a.Canal__c) NOT IN (SELECT LOWER(Canal_Pago) FROM `{ct.P}.Produccion.Canal_Pagos_Excluir_Tableros`)
           OR a.Canal__c IS NULL)
      AND SUBSTR(a.Fecha_Pago__c, 1, 10) BETWEEN '{desde.isoformat()}' AND '{min(hasta, ini_mes - timedelta(days=1)).isoformat()}'""")
    return "\n    UNION ALL\n    ".join(partes)


def sql_marcador(client, desde: date, hasta: date, hoy: date) -> str:
    """Resultados atribuidos a cada campaña por día y grupo de operación del cliente."""
    ini = desde - timedelta(days=VENTANA_PAGO)
    grupo = dm._GRUPO_OPERACION_SQL.replace("Operado_Por__c", "i.Operado_Por__c")
    return f"""
WITH llamadas AS (
  SELECT DISTINCT CodCampanna AS id, TRIM(Info1) AS c, Fecha AS dia,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) AS t
  FROM `{dm.TABLA_MARCADOR}`
  WHERE Fecha BETWEEN @ini AND @hasta AND IFNULL(TRIM(Info1), '') != ''
    AND IFNULL(resultado, '') != 'No Marcado' AND NOT STARTS_WITH(IFNULL(resultado, ''), 'Pendiente Marcar')
),
camp AS (
  SELECT CodCampanna AS id, ANY_VALUE(Tipo) AS Tipo, TRIM(REGEXP_REPLACE(ANY_VALUE(Nombre), r'\\s+', ' ')) AS Nombre
  FROM `{dm.TABLA_MARCADOR}` WHERE Fecha BETWEEN @ini AND @hasta GROUP BY 1
),
contactos AS (
  SELECT * FROM (
    {_contactos_sql(client, ini, hasta, hoy)})
  WHERE Fecha_Gestion BETWEEN @ini AND @hasta
),
-- Cada contacto, a la campaña que llamó al cliente por última vez ese día antes de la gestión.
con_m AS (
  SELECT k.Contacto__c AS c, k.Fecha_Gestion AS dia, k.Fecha_Gestion_Col AS t, k.Tipo_Contacto AS tipo, l.id
  FROM contactos k
  JOIN llamadas l ON l.c = k.Contacto__c AND l.dia = k.Fecha_Gestion
                 AND l.t <= DATETIME_ADD(k.Fecha_Gestion_Col, INTERVAL {ct.MARCADOR_TOLERANCIA_MIN} MINUTE)
  QUALIFY ROW_NUMBER() OVER (PARTITION BY k.Contacto__c, k.Fecha_Gestion ORDER BY l.t DESC, l.id DESC) = 1
),
acuerdos AS (
    {_acuerdos_sql(desde)}
),
-- Cada acuerdo, a la campaña del último contacto del marcador de los {VENTANA_ACUERDO} días anteriores.
acu_m AS (
  SELECT a.Contacto__c AS c, a.fecha, a.valor, m.id
  FROM (SELECT *, ROW_NUMBER() OVER () AS n FROM acuerdos) a
  JOIN con_m m ON m.c = a.Contacto__c AND m.dia BETWEEN DATE_SUB(a.fecha, INTERVAL {VENTANA_ACUERDO} DAY) AND a.fecha
  QUALIFY ROW_NUMBER() OVER (PARTITION BY a.n ORDER BY m.t DESC, m.id DESC) = 1
),
prod AS (
  SELECT Oportunidad_Producto__c, ANY_VALUE(Operado_Por__c) AS Operado_Por__c
  FROM `{ct.P}.Tablas_Reporteria.reporteMes` WHERE Catalogo_Entidad > 0 GROUP BY 1
),
-- Clientes con recaudo como contacto.sql_clientes_recaudo: primer pago del mes
-- de cada cliente (domingo → lunes), sin operadores prohibidos.
pagos_crudos AS (
  SELECT a.Contacto__c AS c, IFNULL(prod.Operado_Por__c, 'SIN ASIGNACION') AS Operado_Por__c,
         SAFE_CAST(SUBSTR(a.Fecha_Pago__c, 1, 10) AS DATE) AS f0
  FROM ({ct.sql_registro_pago_producto(ct.inicio_mes(ct.mes_de(desde)).isoformat())}) a
  JOIN prod ON prod.Oportunidad_Producto__c = a.Oportunidad_Producto__c
  WHERE (LOWER(a.Canal__c) NOT IN (SELECT LOWER(Canal_Pago) FROM `{ct.P}.Produccion.Canal_Pagos_Excluir_Tableros`)
         OR a.Canal__c IS NULL)
    AND a.Fecha_Pago__c < '{(hasta + timedelta(days=1)).isoformat()}'
),
primeros AS (
  SELECT c, fecha FROM (
    SELECT c, IF(EXTRACT(DAYOFWEEK FROM f0) = 1, DATE_ADD(f0, INTERVAL 1 DAY), f0) AS fecha
    FROM pagos_crudos WHERE f0 IS NOT NULL AND {ct.sql_permitido('Operado_Por__c')})
  QUALIFY ROW_NUMBER() OVER (PARTITION BY c, FORMAT_DATE('%Y-%m', fecha) ORDER BY fecha) = 1
),
cli_m AS (
  SELECT p.c, p.fecha, m.id
  FROM primeros p
  JOIN con_m m ON m.c = p.c AND m.dia BETWEEN DATE_SUB(p.fecha, INTERVAL {VENTANA_PAGO} DAY) AND p.fecha
  WHERE p.fecha BETWEEN @desde AND @hasta
  QUALIFY ROW_NUMBER() OVER (PARTITION BY p.c, p.fecha ORDER BY m.t DESC, m.id DESC) = 1
),
valores AS (
  SELECT *, ROW_NUMBER() OVER () AS n FROM (
    {_recaudo_sql(desde, hasta, hoy)})
  WHERE fecha IS NOT NULL
),
val_m AS (
  SELECT p.c, p.fecha, p.v, m.id
  FROM valores p
  JOIN con_m m ON m.c = p.c AND m.dia BETWEEN DATE_SUB(p.fecha, INTERVAL {VENTANA_PAGO} DAY) AND p.fecha
  QUALIFY ROW_NUMBER() OVER (PARTITION BY p.n ORDER BY m.t DESC, m.id DESC) = 1
),
eventos AS (
  SELECT dia AS Fecha, id, c, IF(tipo != 'Recontacto_Mes', 1, 0) AS contactos, IF(tipo = 'Recontacto_Mes', 1, 0) AS recontactos,
         IF(tipo = 'Nuevo_Localizado', 1, 0) AS nuevos, 0 AS acuerdos, 0.0 AS valor_acuerdos, 0 AS clientes_recaudo, 0.0 AS recaudo
  FROM con_m
  UNION ALL SELECT fecha, id, c, 0, 0, 0, 1, CAST(valor AS FLOAT64), 0, 0.0 FROM acu_m
  UNION ALL SELECT fecha, id, c, 0, 0, 0, 0, 0.0, 1, 0.0 FROM cli_m
  UNION ALL SELECT fecha, id, c, 0, 0, 0, 0, 0.0, 0, CAST(v AS FLOAT64) FROM val_m
),
ev AS (
  SELECT e.*, e.id AS CodCampanna, e.c AS Info1, k.Tipo, k.Nombre
  FROM eventos e LEFT JOIN camp k ON k.id = e.id
)
SELECT ev.Fecha AS fecha, ev.CodCampanna AS campana_id, ANY_VALUE(ev.Tipo) AS tipo, ANY_VALUE(ev.Nombre) AS nombre,
       IF(i.Contacto__c IS NULL, '{dm.SIN_OPERACION}', {grupo}) AS grupo,
       SUM(contactos) AS contactos, SUM(recontactos) AS recontactos, SUM(nuevos) AS nuevos,
       SUM(acuerdos) AS acuerdos, ROUND(SUM(valor_acuerdos)) AS valor_acuerdos,
       SUM(clientes_recaudo) AS clientes_recaudo, ROUND(SUM(recaudo)) AS recaudo,
       -- cada acuerdo con su valor (En vivo los muestra uno por uno; bcrodriguez 23/11/2026)
       ARRAY_AGG(IF(ev.acuerdos = 1, STRUCT(ev.Info1 AS cliente, CAST(ev.Fecha AS STRING) AS fecha,
                                           ROUND(ev.valor_acuerdos) AS valor, i.Operado_Por__c AS operador), NULL)
                 IGNORE NULLS) AS lista_acuerdos
FROM ev
LEFT JOIN (SELECT Contacto__c, ANY_VALUE(Operado_Por__c) AS Operado_Por__c
           FROM `{dm.TABLA_INTRADIA}` GROUP BY Contacto__c) i ON i.Contacto__c = ev.Info1
WHERE {dm._FILTRO}
GROUP BY 1, 2, 5"""


def _sql_contactos_empresa(desde: date, hasta: date) -> str:
    """Contacto único del mes por fecha, como el Inicio (Contactos_Dias_Habiles_2, sin filtro de prohibidos)."""
    return f"""SELECT SUM(Contactos) AS contactos FROM `{ct.P}.Tablas_Reporteria.Contactos_Dias_Habiles_2`
WHERE Fecha_Gestion__c BETWEEN '{desde.isoformat()}' AND '{hasta.isoformat()}'"""


def _comite_anio(client, anio: int, hoy: date) -> dict:
    """{"acuerdos": filas f, g, o, n, valor; "recaudo": filas f, g, o, n} del año:
    las mismas del Inicio (contacto.inicio_comite) para el año en curso."""
    if anio == hoy.year:
        c = ct.inicio_comite(client, hoy)
        return {k: [f for filas in c[k].values() for f in filas] for k in ("acuerdos", "recaudo")}

    def calcular():
        ini, fin = date(anio, 1, 1), date(anio + 1, 1, 1)
        return {"acuerdos": [f for f in ct._filas(client, ct.sql_acuerdos_comite(ini)) if (f["f"] or "")[:4] == str(anio)],
                "recaudo": ct._filas(client, ct.sql_recaudo_meses_cerrados(ini, fin))}
    return ct._guardado(("comite_anio_cerrado", anio), ct.TTL_CERRADO, calcular)


def _clientes_recaudo(client, anio: int, hoy: date) -> list:
    if anio == hoy.year:
        return [f for filas in ct.clientes_recaudo_anio(client, hoy).values() for f in filas]
    return ct._guardado(("clientes_recaudo_anio_completo", anio), ct.TTL_CERRADO,
                        lambda: ct._filas(client, ct.sql_clientes_recaudo(anio)))


def total_empresa(client, desde: date, hasta: date, hoy: date) -> dict:
    """Totales de la empresa en el periodo con las fuentes del Inicio."""
    d, h = desde.isoformat(), hasta.isoformat()
    meses = _meses(desde, hasta)
    anios = range(desde.year, hasta.year + 1)
    dentro = lambda filas: [f for f in filas if d <= (f.get("f") or "") <= h]
    with ThreadPoolExecutor(max_workers=6) as pool:
        f_contactos = pool.submit(lambda: ct._filas(client, _sql_contactos_empresa(desde, hasta))[0])
        f_comite = [pool.submit(_comite_anio, client, a, hoy) for a in anios]
        f_agregado = [pool.submit(ct.agregado_mes, client, m, hoy) for m in meses]
        f_clientes = [pool.submit(_clientes_recaudo, client, a, hoy) for a in anios]
        contactos = f_contactos.result()
        comite = [x.result() for x in f_comite]
        acuerdos = dentro([f for c in comite for f in c["acuerdos"]])
        recaudo = dentro([f for c in comite for f in c["recaudo"]])
        agregado = dentro([f for x in f_agregado for f in x.result()])
        clientes = dentro([f for x in f_clientes for f in x.result()])
    return {
        "por_operacion": por_operacion(agregado, acuerdos, clientes, recaudo),
        "contactos": int(contactos.get("contactos") or 0),
        "nuevos": int(sum(f["n"] for f in agregado if f["t"] == "Nuevo_Localizado")),
        "acuerdos": int(sum(f["n"] for f in acuerdos)),
        "valor_acuerdos": round(sum(f.get("valor") or 0 for f in acuerdos)),
        "clientes_recaudo": int(sum(f["n"] for f in clientes)),
        "recaudo": round(sum(f["n"] or 0 for f in recaudo)),
    }


def por_operacion(agregado: list, acuerdos: list, clientes: list, recaudo: list) -> dict:
    """Total de la empresa por operación de En vivo (informe_marcador.operacion: DIGITAL,
    SATELITES, MANTENIMIENTO, RBK, JURIDICO, RECAUDO, OTROS) por el operador de cada fila del
    Inicio, para que las tarjetas de En vivo se filtren con la pestaña de la operación
    (bcrodriguez 23/11/2026). El contacto sale de las filas de contacto del Inicio
    (Contacto_Mes + Nuevo_Localizado), como total_empresa_operacion: Contactos_Dias_Habiles_2 no
    trae el operador. Pura: se prueba con listas a mano."""
    import informe_marcador as im
    out = {}

    def op(f):
        nombre = im.operacion(f.get("o")) if f.get("o") else "SIN DATOS"
        return out.setdefault(nombre, {c: 0 for c in ("contactos", "nuevos", "acuerdos", "valor_acuerdos",
                                                      "clientes_recaudo", "recaudo")})
    for f in agregado:
        if f.get("t") in ("Contacto_Mes", "Nuevo_Localizado"):
            x = op(f)
            x["contactos"] += int(f.get("n") or 0)
            x["nuevos"] += int(f.get("n") or 0) if f["t"] == "Nuevo_Localizado" else 0
    for f in acuerdos:
        x = op(f)
        x["acuerdos"] += int(f.get("n") or 0)
        x["valor_acuerdos"] += f.get("valor") or 0
    for f in clientes:
        op(f)["clientes_recaudo"] += int(f.get("n") or 0)
    for f in recaudo:
        op(f)["recaudo"] += f.get("n") or 0
    for x in out.values():
        x["valor_acuerdos"], x["recaudo"] = round(x["valor_acuerdos"]), round(x["recaudo"])
    return out


def grupo_operador(operador: str) -> str:
    """Grupo de dashboard_marcador (_GRUPO_OPERACION_SQL) de un operador, en Python."""
    o = (operador or "").strip()
    if o in ("DIGITAL_2", "DIGITAL_MONTOS_BAJOS", "DIGITAL_1", "DIGITAL_ESPECIAL"):
        return "DIGITAL"
    if o in ("QNT_RBK_2", "QNT_RBK_1.2", "QNT_RBK_1.1"):
        return "RBK"
    if o in ("QNT_RECAUDO", "QNT_PERSONA_JURIDICA", "QNT_JUD"):
        return "MONTOS_ALTOS"
    if dm.es_satelite(o):
        return "SATELITES"
    if "MANT" in o.upper():
        return "MANTENIMIENTO"
    return "OTRO"


def total_empresa_operacion(client, desde: date, hasta: date, hoy: date, operacion: str = "") -> dict:
    """Totales de la empresa en el periodo con las fuentes del Inicio, filtrados por operación
    (valor de dashboard_marcador.leer_operacion: G:grupo, O:operador, SIN) por el operador de cada
    fila del Inicio. El contacto (primer contacto del mes) sale siempre de las filas de contacto del
    Inicio (Contacto_Mes + Nuevo_Localizado, las mismas de las que sale lo del marcador): la tabla
    Contactos_Dias_Habiles_2 de la tarjeta del Inicio no trae el operador, incluye los operadores
    prohibidos y hoy llega atrasada (28/10/2026 a las 17 h: 291 contra 491), así que contra ella la
    parte del marcador saldría inflada. Lo demás da igual que total_empresa. También devuelve por día
    y el catálogo de operaciones del periodo para el filtro (grupos con sus operadores y su contacto)."""
    grupos, operadores, sin, operacion = dm.leer_operacion(operacion)
    d, h = desde.isoformat(), hasta.isoformat()
    dentro = lambda filas: [f for f in filas if d <= (f.get("f") or "") <= h]
    with ThreadPoolExecutor(max_workers=6) as pool:
        f_comite = [pool.submit(_comite_anio, client, a, hoy) for a in range(desde.year, hasta.year + 1)]
        f_agregado = [pool.submit(ct.agregado_mes, client, m, hoy) for m in _meses(desde, hasta)]
        f_clientes = [pool.submit(_clientes_recaudo, client, a, hoy) for a in range(desde.year, hasta.year + 1)]

        comite = [x.result() for x in f_comite]
        agregado = dentro([f for x in f_agregado for f in x.result()])
        clientes = dentro([f for x in f_clientes for f in x.result()])
        acuerdos = dentro([f for c in comite for f in c["acuerdos"]])
        recaudo = dentro([f for c in comite for f in c["recaudo"]])

    # Catálogo para el filtro: operadores del periodo por grupo, con su primer contacto del mes.
    por_op = {}
    for f in agregado:
        if f.get("t") in ("Contacto_Mes", "Nuevo_Localizado"):
            por_op[f.get("o") or ""] = por_op.get(f.get("o") or "", 0) + int(f.get("n") or 0)
    catalogo = {}
    for o, n in por_op.items():
        g = grupo_operador(o) if o else dm.SIN_OPERACION
        x = catalogo.setdefault(g, {"grupo": g, "llamadas": 0, "operadores": []})
        x["llamadas"] += n
        if o:
            x["operadores"].append({"operador": o, "llamadas": n})
    orden = dm.GRUPOS_OPERACION + [dm.SIN_OPERACION]
    catalogo = sorted(catalogo.values(), key=lambda x: orden.index(x["grupo"]) if x["grupo"] in orden else 99)
    for x in catalogo:
        x["operadores"].sort(key=lambda y: -y["llamadas"])
    pasa = (lambda f: True) if not operacion else (
        lambda f: ((not f.get("o")) and sin) or (f.get("o") and (f["o"] in operadores or grupo_operador(f["o"]) in grupos)))
    # Por día (las tareas viven en un día): mismas fuentes; el contacto sin filtro, de Contactos_Dias_Habiles_2.
    por_dia = {}
    def dia(f):
        return por_dia.setdefault((f.get("f") or "")[:10], {"fecha": (f.get("f") or "")[:10], **{c: 0 for c in
                                   ("contactos", "nuevos", "acuerdos", "valor_acuerdos", "clientes_recaudo", "recaudo")}})
    for f in agregado:
        if pasa(f) and f.get("t") in ("Contacto_Mes", "Nuevo_Localizado"):
            x = dia(f)
            x["nuevos"] += int(f["n"]) if f["t"] == "Nuevo_Localizado" else 0
            x["contactos"] += int(f["n"])
    for f in acuerdos:
        if pasa(f):
            x = dia(f); x["acuerdos"] += int(f["n"]); x["valor_acuerdos"] += f.get("valor") or 0
    for f in clientes:
        if pasa(f):
            dia(f)["clientes_recaudo"] += int(f["n"])
    for f in recaudo:
        if pasa(f):
            dia(f)["recaudo"] += f["n"] or 0
    por_dia = sorted(({**x, "valor_acuerdos": round(x["valor_acuerdos"]), "recaudo": round(x["recaudo"])}
                      for k, x in por_dia.items() if d <= k <= h), key=lambda x: x["fecha"])
    ag = [f for f in agregado if pasa(f)]
    return {"por_dia": por_dia,
        "contactos": int(sum(f["n"] for f in ag if f["t"] in ("Contacto_Mes", "Nuevo_Localizado"))),
        "nuevos": int(sum(f["n"] for f in ag if f["t"] == "Nuevo_Localizado")),
        "acuerdos": int(sum(f["n"] for f in acuerdos if pasa(f))),
        "valor_acuerdos": round(sum(f.get("valor") or 0 for f in acuerdos if pasa(f))),
        "clientes_recaudo": int(sum(f["n"] for f in clientes if pasa(f))),
        "recaudo": round(sum(f["n"] or 0 for f in recaudo if pasa(f))),
        "catalogo": catalogo, "operacion": operacion,
    }


def _vacio() -> dict:
    return {c: 0 for c in CAMPOS}


def _sumar(destino: dict, fila: dict) -> dict:
    for c in CAMPOS:
        destino[c] += fila.get(c) or 0
    return destino


def armar(filas: list, empresa: dict) -> dict:
    """
    Totales del marcador, por campaña, por día y por grupo de operación, con la
    parte de cada uno sobre el total de la empresa (pura, sin BigQuery). Un
    resultado puede ir a una campaña que llamó antes del periodo (un acuerdo de
    hoy tras un contacto de ayer): cuenta en el total y en su campaña.
    """
    total, por_campana, por_dia, por_grupo = _vacio(), {}, {}, {}
    for f in filas:
        _sumar(total, f)
        cid = str(f.get("campana_id") or "")
        c = por_campana.setdefault(cid, {"campana_id": cid, "nombre": f.get("nombre"), "tipo": f.get("tipo"),
                                         **_vacio(), "lista_acuerdos": []})
        _sumar(c, f)
        # Cada acuerdo con su valor (cuota 1), el cliente, el día y su operador de hoy.
        c["lista_acuerdos"].extend({"cliente": a.get("cliente"), "fecha": a.get("fecha"),
                                    "valor": round(a.get("valor") or 0), "operador": a.get("operador") or ""}
                                   for a in (f.get("lista_acuerdos") or []))
        _sumar(por_dia.setdefault(f["fecha"], {"fecha": f["fecha"], **_vacio()}), f)
        _sumar(por_grupo.setdefault(f["grupo"], {"grupo": f["grupo"], **_vacio()}), f)
    for c in por_campana.values():
        c["lista_acuerdos"].sort(key=lambda a: (a["fecha"] or "", a["valor"]), reverse=True)   # más reciente y mayor primero
    for x in [total, *por_campana.values(), *por_dia.values(), *por_grupo.values()]:
        x["valor_acuerdos"] = round(x["valor_acuerdos"])
        x["recaudo"] = round(x["recaudo"])
    parte = {c: (round(100.0 * total[c] / empresa[c], 1) if empresa.get(c) else None)
             for c in ("contactos", "nuevos", "acuerdos", "valor_acuerdos", "clientes_recaudo", "recaudo")}
    orden_grupos = dm.GRUPOS_OPERACION + [dm.SIN_OPERACION]
    return {
        "marcador": total, "empresa": empresa, "parte": parte,
        "por_campana": por_campana,
        # campaña × día, para comparar un grupo de campañas con la empresa día por día (Ciclo de clientes)
        "por_campana_dia": [{"campana_id": str(f.get("campana_id") or ""), "fecha": f["fecha"], **{c: f.get(c) or 0 for c in CAMPOS}}
                            for f in filas],
        "por_dia": sorted(por_dia.values(), key=lambda x: x["fecha"]),
        "por_grupo": sorted(por_grupo.values(), key=lambda x: orden_grupos.index(x["grupo"]) if x["grupo"] in orden_grupos else 99),
    }


def obtener_resultados(client, desde: date, hasta: date, hoy: date, tipo: str = "", buscar: str = "",
                       campana: str = "", operacion: str = "") -> dict:
    """Resultado de negocio del marcador y total de la empresa en el periodo."""
    if (hasta - desde).days > MAX_DIAS:
        raise ValueError("El rango máximo es de 3 meses.")
    op_grupos, op_operadores, op_sin, operacion = dm.leer_operacion(operacion)
    tipo = tipo if tipo in dm.TIPOS else ""
    buscar = dm.normalizar_busqueda(buscar)
    campana = str(campana or "").strip()
    campana = campana if re.fullmatch(r"\d{1,20}", campana) else ""
    clave = ("resultados", desde.isoformat(), hasta.isoformat(), tipo, buscar, campana, operacion)
    ttl = CACHE_HOY if hasta >= hoy else CACHE_CERRADO

    def calcular():
        params = dm._parametros_filtro(desde, hasta, tipo, buscar, campana, op_grupos, op_operadores, op_sin) + [
            bigquery.ScalarQueryParameter("ini", "DATE", desde - timedelta(days=VENTANA_PAGO))]
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_filas = pool.submit(dm._ejecutar, client, sql_marcador(client, desde, hasta, hoy), params)
            f_empresa = pool.submit(total_empresa, client, desde, hasta, hoy)
            return f_filas.result(), f_empresa.result()
    # contacto._guardado: los pedidos iguales que llegan juntos (En vivo, Tablero y la evaluación del
    # Ciclo piden los mismos días) esperan una sola consulta en vez de correr una cada uno.
    filas, empresa = ct._guardado(clave, ttl, calcular)
    datos = armar(filas, empresa)
    return {"desde": desde.isoformat(), "hasta": hasta.isoformat(), "operacion": operacion, **datos,
            "reglas": {"ventana_acuerdo": VENTANA_ACUERDO, "ventana_pago": VENTANA_PAGO,
                       "tolerancia_min": ct.MARCADOR_TOLERANCIA_MIN}}
