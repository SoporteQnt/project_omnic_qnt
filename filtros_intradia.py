"""
filtros_intradia.py — constructor de filtros de SMS › Subir apoyo (jcdelgadillo 18/12/2026: «como en Data Studio:
busco la variable del intradía y si es numérica me da rangos»).

Un filtro es un árbol de condiciones sobre `Campanas.Campanas_intradia`:
    {"union": "Y" | "O", "items": [ {"campo": "Saldo_Capital_cliente", "op": "entre", "valor": 2e6, "valor2": 1e7},
                                    {"union": "O", "items": [...]} ]}
Nadie escribe SQL: solo las columnas de CAMPOS (con su expresión) y los operadores de cada tipo; los valores van
siempre como parámetros de BigQuery. Puro (sin Flask ni red) salvo `sugerencias` y `contar`, que reciben el cliente.
"""
import re
from datetime import date, timedelta

P = "capable-arbor-209819"
I = f"{P}.Campanas.Campanas_intradia"

MAX_CONDICIONES = 30
MAX_NIVELES = 3
MAX_VALORES = 200


def _fecha_txt(col):   # fechas guardadas como texto 'AAAA-MM-DD…'
    return f"SAFE_CAST(SUBSTR({col}, 1, 10) AS DATE)"


# clave → (nombre que se ve, tipo, grupo, ayuda, expresión SQL opcional). tipo: num, cat, texto, fecha, bool.
# Fecha_Ultimo_contacto / Fecha_Primer_contacto: hora Colombia rotulada UTC → DATE(col), nunca con zona (CLAUDE.md).
CAMPOS = {
    # Plata
    "Saldo_Capital_cliente": ("Saldo capital", "num", "Plata", "Saldo de capital de todas sus obligaciones"),
    "Saldo_Total_cliente": ("Saldo total", "num", "Plata", "Capital más intereses"),
    "Saldo_Pagado_cliente": ("Saldo pagado", "num", "Plata", "Lo que ya ha pagado en total"),
    "Mejor_Oferta": ("Mejor oferta ($)", "num", "Plata", "Valor de la mejor oferta de pago"),
    "Mejor_Descuento": ("Mejor descuento", "num", "Plata", "Descuento de la mejor oferta"),
    "pct_mejor_oferta": ("% de la mejor oferta", "num", "Plata", "La mejor oferta como parte del saldo"),
    "Mejor_cuota": ("Mejor cuota", "num", "Plata", "Cuota de la mejor oferta"),
    "Productos_cliente": ("Número de productos", "num", "Plata", "Obligaciones que tiene con QNT"),
    "Valor_ultimo_pago": ("Valor del último pago", "num", "Plata", ""),
    "Recaudo_Mes_Pasado_1": ("Recaudo del mes pasado", "num", "Plata", ""),
    "Recaudo_Mes_Pasado_2": ("Recaudo de hace 2 meses", "num", "Plata", ""),
    "Recaudo_Mes_Pasado_3": ("Recaudo de hace 3 meses", "num", "Plata", ""),
    # Cliente
    "Entidad_principal": ("Banco", "cat", "Cliente", "Entidad principal de su deuda (sin el código de cartera: BANCOLOMBIA3P2 → BANCOLOMBIA)",
                          "TRIM(REGEXP_REPLACE(UPPER(Entidad_principal), r'[0-9]+(P[0-9]+)?$', ''))"),
    "Operado_Por__c": ("Operador", "cat", "Cliente", ""),
    "Edad__c": ("Edad", "num", "Cliente", "Ojo: es estimada en muchos clientes"),
    "Genero__c": ("Género", "cat", "Cliente", ""),
    "Ciudad": ("Ciudad", "cat", "Cliente", ""),
    "Nivel_p": ("Nivel P", "cat", "Cliente", "Prioridad del modelo (P1 = mejor)"),
    "nivel_intencion_pago": ("Intención de pago", "cat", "Cliente", ""),
    "Prioritario": ("Prioritario", "cat", "Cliente", ""),
    "nicho_mes": ("Nicho del mes", "cat", "Cliente", ""),
    "Campa_a_Principal__c": ("Campaña principal", "cat", "Cliente", ""),
    "Tipo_Plan": ("Tipo de plan", "cat", "Cliente", ""),
    "Etapa_Black": ("Etapa Black", "cat", "Cliente", ""),
    "ESTADO": ("Estado", "cat", "Cliente", ""),
    "SUB_ESTADO": ("Subestado", "cat", "Cliente", ""),
    # Mora
    "Dias_Mora": ("Días de mora", "num", "Mora", ""),
    "Altura_mora": ("Altura de mora", "num", "Mora", ""),
    "TiempoCastigo__c": ("Meses de castigo", "num", "Mora", ""),
    "Fecha_inicio_cliente": ("Cliente desde", "fecha", "Mora", "", _fecha_txt("Fecha_inicio_cliente")),
    # Contacto
    "localizado_historico": ("Estado de contacto hoy", "cat", "Contacto", "LOCALIZADO, PERDIDO o NO_LOCALIZADO"),
    "Estado_Contacto_Inicio_Mes": ("Estado de contacto al iniciar el mes", "cat", "Contacto", ""),
    "Fecha_Ultimo_contacto": ("Último contacto efectivo", "fecha", "Contacto", "", "DATE(Fecha_Ultimo_contacto)"),
    "Fecha_Primer_contacto": ("Primer contacto efectivo", "fecha", "Contacto", "", "DATE(Fecha_Primer_contacto)"),
    "Canal_Ult_Contacto": ("Canal del último contacto", "cat", "Contacto", ""),
    "Total_Barridos": ("Intensidad (días marcados)", "num", "Contacto", "Total de barridos del cliente"),
    "Num_Barridos_mes": ("Barridos este mes", "num", "Contacto", ""),
    "num_contacto_titular_mes": ("Contactos con el titular este mes", "num", "Contacto", ""),
    "Fecha_ultima_gestion": ("Última gestión", "fecha", "Contacto", ""),
    "Resultado_Detalle__c_mejor_gestion_mes": ("Resultado de la mejor gestión del mes", "cat", "Contacto", ""),
    "Explicacion__c_mejor_gestion_mes": ("Explicación de la mejor gestión del mes", "cat", "Contacto", ""),
    "Resultado_Detalle__c_ultima_gestion": ("Resultado de la última gestión", "cat", "Contacto", ""),
    "Explicacion__c_ultima_gestion": ("Explicación de la última gestión", "cat", "Contacto", ""),
    "LEY_CONTACTO": ("Ley de contacto", "cat", "Contacto", ""),
    "CANAL_LEY": ("Canal de la ley", "cat", "Contacto", ""),
    "Dia_Recomendado": ("Día recomendado", "cat", "Contacto", ""),
    "Hora_Recomendado": ("Hora recomendada", "cat", "Contacto", ""),
    # Acuerdos y pagos
    "Estado_Acuerdo_Pago_1": ("Estado del último acuerdo", "cat", "Acuerdos y pagos", ""),
    "Fecha_Acuerdo_de_Pago__c_1": ("Fecha del último acuerdo", "fecha", "Acuerdos y pagos", "",
                                   _fecha_txt("Fecha_Acuerdo_de_Pago__c_1")),
    "Canal_Acuerdo__c_1": ("Canal del último acuerdo", "cat", "Acuerdos y pagos", ""),
    "numero_acuerdos": ("Número de acuerdos", "num", "Acuerdos y pagos", ""),
    "Vr_Cuota_Mensual__c_1": ("Cuota mensual del acuerdo", "num", "Acuerdos y pagos", ""),
    "Valor_en_mora__c_1": ("Valor en mora del acuerdo", "num", "Acuerdos y pagos", ""),
    "Pago_mes_actual": ("Pagó este mes", "cat", "Acuerdos y pagos", "SI / NO"),
    "Fecha_Ultimo_Pago": ("Fecha del último pago", "fecha", "Acuerdos y pagos", "", _fecha_txt("Fecha_Ultimo_Pago")),
    # Jurídico
    "Judicializado__c": ("Judicializado", "bool", "Jurídico", ""),
    "Etapa_Judicial__c": ("Etapa judicial", "cat", "Jurídico", ""),
    "SubEtapa_Judicial__c": ("Subetapa judicial", "cat", "Jurídico", ""),
    "Enviado_JUD": ("Enviado a jurídico", "cat", "Jurídico", ""),
    # Tarjeta y mantenimiento
    "Estado__c_TDC": ("Estado de la tarjeta QNT", "cat", "Tarjeta y mantenimiento", ""),
    "Dias_Mora__c_TDC": ("Días de mora de la tarjeta", "num", "Tarjeta y mantenimiento", ""),
    "Division_Mantenimiento": ("División de mantenimiento", "cat", "Tarjeta y mantenimiento", ""),
    "Mant_Tipo_Plan": ("Plan de mantenimiento", "cat", "Tarjeta y mantenimiento", ""),
}

OPERADORES = {
    "num": {"igual": "es igual a", "distinto": "no es", "mayor": "mayor que", "mayor_igual": "mayor o igual a",
            "menor": "menor que", "menor_igual": "menor o igual a", "entre": "entre", "vacio": "está vacío",
            "no_vacio": "tiene dato"},
    "cat": {"en": "es uno de", "no_en": "no es ninguno de", "contiene": "contiene", "no_contiene": "no contiene",
            "vacio": "está vacío", "no_vacio": "tiene dato"},
    "fecha": {"ultimos": "en los últimos N días", "este_mes": "este mes", "mes_pasado": "el mes pasado",
              "antes": "antes del", "despues": "desde el", "entre": "entre", "vacio": "está vacío",
              "no_vacio": "tiene dato"},
    "bool": {"si": "es Sí", "no": "es No"},
}
OPERADORES["texto"] = OPERADORES["cat"]


class FiltroInvalido(ValueError):
    pass


def campo(clave: str) -> dict:
    c = CAMPOS.get(clave)
    if not c:
        raise FiltroInvalido(f"Variable desconocida: {clave}")
    return {"clave": clave, "nombre": c[0], "tipo": c[1], "grupo": c[2], "ayuda": c[3],
            "expr": c[4] if len(c) > 4 else f"`{clave}`"}


def catalogo() -> list:
    """Para la página: variables con nombre, tipo, grupo, ayuda y sus operadores."""
    return [{k: v for k, v in campo(c).items() if k != "expr"} | {"operadores": list(OPERADORES[CAMPOS[c][1]].items())}
            for c in CAMPOS]


def _num(v):
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        raise FiltroInvalido(f"«{v}» no es un número")


def _fecha(v):
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise FiltroInvalido(f"«{v}» no es una fecha")


class _Compilador:
    def __init__(self, hoy: date):
        self.hoy, self.params, self.n = hoy, [], 0

    def param(self, tipo, valor):
        from google.cloud import bigquery
        nombre = f"f{len(self.params)}"
        if isinstance(valor, list):
            self.params.append(bigquery.ArrayQueryParameter(nombre, tipo, valor))
        else:
            self.params.append(bigquery.ScalarQueryParameter(nombre, tipo, valor))
        return f"@{nombre}"

    def nodo(self, n, nivel=1) -> str:
        if "items" in n:
            if nivel > MAX_NIVELES:
                raise FiltroInvalido(f"Máximo {MAX_NIVELES} niveles de grupos")
            partes = [self.nodo(x, nivel + 1) for x in n.get("items") or []]
            partes = [p for p in partes if p]
            if not partes:
                return ""
            union = " OR " if str(n.get("union", "Y")).upper() == "O" else " AND "
            return "(" + union.join(partes) + ")"
        return self.condicion(n)

    def condicion(self, c) -> str:
        self.n += 1
        if self.n > MAX_CONDICIONES:
            raise FiltroInvalido(f"Máximo {MAX_CONDICIONES} condiciones")
        cp = campo(c.get("campo"))
        tipo, e, op = cp["tipo"], cp["expr"], c.get("op")
        if op not in OPERADORES[tipo]:
            raise FiltroInvalido(f"«{op}» no sirve para {cp['nombre']}")
        v, v2 = c.get("valor"), c.get("valor2")
        if op == "vacio":
            return f"({e} IS NULL" + (f" OR TRIM(CAST({e} AS STRING)) = '')" if tipo in ("cat", "texto") else ")")
        if op == "no_vacio":
            return f"({e} IS NOT NULL" + (f" AND TRIM(CAST({e} AS STRING)) != '')" if tipo in ("cat", "texto") else ")")
        if tipo == "num":
            simbolo = {"igual": "=", "distinto": "!=", "mayor": ">", "mayor_igual": ">=", "menor": "<", "menor_igual": "<="}
            if op == "entre":
                a, b = sorted((_num(v), _num(v2)))
                return f"({e} BETWEEN {self.param('FLOAT64', a)} AND {self.param('FLOAT64', b)})"
            return f"({e} {simbolo[op]} {self.param('FLOAT64', _num(v))})"
        if tipo in ("cat", "texto"):
            u = f"UPPER(TRIM(CAST({e} AS STRING)))"
            if op in ("en", "no_en"):
                lista = [str(x).strip().upper() for x in (v if isinstance(v, list) else [v]) if str(x).strip()]
                if not lista:
                    raise FiltroInvalido(f"Elige al menos un valor de {cp['nombre']}")
                if len(lista) > MAX_VALORES:
                    raise FiltroInvalido(f"Máximo {MAX_VALORES} valores en {cp['nombre']}")
                p = self.param("STRING", lista)
                return f"({u} IN UNNEST({p}))" if op == "en" else f"(IFNULL({u}, '') NOT IN UNNEST({p}))"
            palabra = str(v or "").strip().upper()
            if not palabra:
                raise FiltroInvalido(f"Escribe la palabra para {cp['nombre']}")
            p = self.param("STRING", palabra)
            return f"(STRPOS({u}, {p}) > 0)" if op == "contiene" else f"(STRPOS(IFNULL({u}, ''), {p}) = 0)"
        if tipo == "fecha":
            if op == "ultimos":
                dias = int(_num(v))
                return f"({e} >= {self.param('DATE', self.hoy - timedelta(days=dias))})"
            if op == "este_mes":
                return f"({e} >= {self.param('DATE', self.hoy.replace(day=1))})"
            if op == "mes_pasado":
                fin = self.hoy.replace(day=1) - timedelta(days=1)
                return f"({e} BETWEEN {self.param('DATE', fin.replace(day=1))} AND {self.param('DATE', fin)})"
            if op == "antes":
                return f"({e} < {self.param('DATE', _fecha(v))})"
            if op == "despues":
                return f"({e} >= {self.param('DATE', _fecha(v))})"
            a, b = sorted((_fecha(v), _fecha(v2)))
            return f"({e} BETWEEN {self.param('DATE', a)} AND {self.param('DATE', b)})"
        return f"(IFNULL({e}, FALSE) = {'TRUE' if op == 'si' else 'FALSE'})"


def compilar(arbol, hoy: date) -> tuple:
    """(condición SQL sobre el intradía o '' si no hay filtros, parámetros)."""
    if not arbol or not (arbol.get("items") if "items" in arbol else arbol.get("campo")):
        return "", []
    c = _Compilador(hoy)
    return c.nodo(arbol), c.params


def _valor_txt(v):
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, (int, float)) and abs(v) >= 1000:
        return f"{v:,.0f}".replace(",", ".")
    return str(v)


def frase(arbol, nivel=0) -> str:
    """El filtro en español («Saldo capital entre 2.000.000 y 10.000.000 Y Banco es uno de …»)."""
    if not arbol:
        return ""
    if "items" in arbol:
        partes = [frase(x, nivel + 1) for x in arbol.get("items") or []]
        partes = [p for p in partes if p]
        union = " O " if str(arbol.get("union", "Y")).upper() == "O" else " Y "
        txt = union.join(partes)
        return f"({txt})" if nivel and len(partes) > 1 else txt
    cp = CAMPOS.get(arbol.get("campo"))
    if not cp:
        return ""
    op = arbol.get("op")
    texto_op = OPERADORES[cp[1]].get(op, op)
    v, v2 = arbol.get("valor"), arbol.get("valor2")
    if op in ("vacio", "no_vacio", "este_mes", "mes_pasado", "si", "no"):
        return f"{cp[0]} {texto_op}"
    if op == "entre":
        return f"{cp[0]} entre {_valor_txt(v)} y {_valor_txt(v2)}"
    if op == "ultimos":
        return f"{cp[0]} en los últimos {_valor_txt(v)} días"
    if isinstance(v, list):
        v = ", ".join(map(str, v[:6])) + (f" y {len(v) - 6} más" if len(v) > 6 else "")
    return f"{cp[0]} {texto_op} {_valor_txt(v)}"


def condiciones_sueltas(arbol) -> list:
    """Las condiciones del primer nivel (para contar cuántos quita cada una)."""
    if not arbol:
        return []
    return list(arbol.get("items") or []) if "items" in arbol else [arbol]


# ══════════════════════════════════════════════════════════════════════
# BIGQUERY
# ══════════════════════════════════════════════════════════════════════

def sugerencias(client, clave: str, operaciones=None) -> dict:
    """
    Lo que se le sugiere al usuario para esa variable (un solo SELECT de una columna, pocos MB):
    num → mínimo, máximo y cuartiles con cuántos clientes caen en cada tramo; cat → valores con su cantidad;
    fecha → la más antigua y la más reciente.
    """
    from google.cloud import bigquery
    import apoyos_comercial as ac
    cp = campo(clave)
    e, tipo = cp["expr"], cp["tipo"]
    grupo = ac.bases().sql_grupo("Operado_Por__c")
    donde = "TRUE"
    params = []
    if operaciones:
        donde = f"{grupo} IN UNNEST(@ops)"
        params.append(bigquery.ArrayQueryParameter("ops", "STRING", list(operaciones)))
    cfg = bigquery.QueryJobConfig(query_parameters=params)
    if tipo == "num":
        sql = f"""
WITH v AS (SELECT Contacto__c, ANY_VALUE({e}) AS x FROM `{I}` WHERE {donde} GROUP BY 1)
SELECT COUNT(*) AS total, COUNTIF(x IS NULL) AS vacios, MIN(x) AS minimo, MAX(x) AS maximo,
       APPROX_QUANTILES(x, 4) AS q FROM v"""
        r = list(client.query(sql, job_config=cfg).result(timeout=60))[0]
        q = list(r.q or [])
        tramos = []
        if len(q) == 5:
            for i in range(4):
                tramos.append({"desde": q[i], "hasta": q[i + 1]})
            casos = ", ".join(f"COUNTIF(x >= {float(t['desde'])} AND x {'<=' if i == 3 else '<'} {float(t['hasta'])}) AS t{i}"
                              for i, t in enumerate(tramos))
            n = list(client.query(f"WITH v AS (SELECT Contacto__c, ANY_VALUE({e}) AS x FROM `{I}` WHERE {donde} GROUP BY 1) "
                                  f"SELECT {casos} FROM v", job_config=cfg).result(timeout=60))[0]
            for i, t in enumerate(tramos):
                t["clientes"] = n[f"t{i}"]
        return {"tipo": tipo, "total": r.total, "vacios": r.vacios, "minimo": r.minimo, "maximo": r.maximo,
                "tramos": tramos}
    if tipo in ("cat", "texto"):
        sql = f"""
WITH v AS (SELECT Contacto__c, ANY_VALUE(UPPER(TRIM(CAST({e} AS STRING)))) AS x FROM `{I}` WHERE {donde} GROUP BY 1)
SELECT IFNULL(NULLIF(x, ''), '(vacío)') AS valor, COUNT(*) AS clientes FROM v GROUP BY 1 ORDER BY 2 DESC LIMIT 120"""
        valores = [{"valor": r.valor, "clientes": r.clientes} for r in client.query(sql, job_config=cfg).result(timeout=60)]
        return {"tipo": tipo, "valores": valores}
    if tipo == "fecha":
        sql = f"""SELECT MIN({e}) AS minimo, MAX({e}) AS maximo, COUNTIF({e} IS NULL) AS vacios FROM `{I}` WHERE {donde}"""
        r = list(client.query(sql, job_config=cfg).result(timeout=60))[0]
        return {"tipo": tipo, "minimo": r.minimo.isoformat() if r.minimo else "",
                "maximo": r.maximo.isoformat() if r.maximo else "", "vacios": r.vacios}
    return {"tipo": tipo}


def contar(client, arbol, operaciones, operadores, hoy: date) -> dict:
    """
    Cuántos clientes del intradía (de esas operaciones / operadores) cumplen el filtro, y cuántos cumple cada condición
    del primer nivel sola (para ver cuál vacía la base). Es un conteo rápido: sin estrategia, exclusiones ni etapa.
    """
    from google.cloud import bigquery
    import apoyos_comercial as ac
    cond, params = compilar(arbol, hoy)
    sueltas = []
    for i, c in enumerate(condiciones_sueltas(arbol)):
        comp = _Compilador(hoy)
        comp.params = params   # comparte la lista: los nombres siguen la numeración
        sql_c = comp.nodo(c)
        sueltas.append((frase(c), sql_c))
    grupo = ac.bases().sql_grupo("Operado_Por__c")
    params = list(params) + [
        bigquery.ArrayQueryParameter("ops", "STRING", list(operaciones or [])),
        bigquery.ArrayQueryParameter("opers", "STRING", [o.upper() for o in operadores or []]),
    ]
    cols = ", ".join([f"COUNT(DISTINCT IF({cond or 'TRUE'}, Contacto__c, NULL)) AS total",
                      "COUNT(DISTINCT Contacto__c) AS universo"]
                     + [f"COUNT(DISTINCT IF({s or 'TRUE'}, Contacto__c, NULL)) AS c{i}" for i, (_, s) in enumerate(sueltas)])
    sql = f"""SELECT {cols} FROM `{I}`
WHERE (IFNULL(ARRAY_LENGTH(@ops), 0) = 0 OR {grupo} IN UNNEST(@ops))
  AND (IFNULL(ARRAY_LENGTH(@opers), 0) = 0 OR UPPER(IFNULL(Operado_Por__c, '')) IN UNNEST(@opers))"""
    r = list(client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params)).result(timeout=60))[0]
    return {"total": r.total, "universo": r.universo, "frase": frase(arbol),
            "condiciones": [{"frase": f, "clientes": r[f"c{i}"]} for i, (f, _) in enumerate(sueltas)]}
