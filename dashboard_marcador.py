"""
dashboard_marcador.py — Dashboard de campañas del marcador (EstaQ).

Lee SalesForce.Campanas_Marcador: una fila por registro de la base en una
campaña (CodCampanna), con su resultado final y cuántas veces se marcó
(conteo_llamadas). TotalBase y Pendientes son de la campaña completa: en
algunas campañas los registros pendientes no vienen como filas, por eso el
avance se calcula con TotalBase - Pendientes.

Clasificación de resultados:
  - contestado: alguien atendió (agente, audio, cola, opción, WhatsApp)
  - maquina:    máquina contestadora / buzón
  - no_contesta: marcado sin respuesta, ocupado o por remarcar
  - desconectado: número desconectado
  - pendiente:  sin marcar todavía (No Marcado, Pendiente Marcar Telefono N)
Positivos IVR (solo campañas IVR: Audio, Cola, ColaOpcion), en dos clases:
  - Escuchó: "Efectiva Audio 1" (oyó el audio completo).
  - Interactuó: marcó 1 (lo haya atendido un asesor o no), pidió WhatsApp o
    pasó a la cola / a un asesor.
Transferidos a agente = "Predictivo - Contesto Agente" en el Predictivo.
Los dos son ramas de los contestados (no un paso del otro): contestados =
positivos IVR + transferidos + otros contestados. El % de positivos va sobre los
registros cargados de las campañas IVR (filas_ivr), como el benchmark del área.

Además de las cifras, el dashboard trae análisis con reglas fijas (sin IA
externa): campañas para escalar / mantener / revisar, recomendación por
campaña, mejor franja horaria, rentabilidad por intento e insights. Esas
funciones no usan BigQuery (reciben las filas), para poder probarlas.

No hay fuente de conversión final ni de leads por agente en esta tabla: no se
calculan hasta que exista.

Sin Flask ni base local: el cliente de BigQuery llega como parámetro.
"""

import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from google.cloud import bigquery

PROJECT_ID = "capable-arbor-209819"
TABLA_MARCADOR = f"{PROJECT_ID}.SalesForce.Campanas_Marcador"
# Campanas_Marcador trae algunas filas repetidas idénticas (misma llamada, mismo
# id_audio: ~1,5 % de los positivos el 2026-10-14). Todas las consultas leen esta
# subconsulta, que las deja una sola vez dentro del rango de fechas.
MARCADOR_SIN_REPETIDOS = f"(SELECT DISTINCT * FROM `{TABLA_MARCADOR}` WHERE Fecha BETWEEN @desde AND @hasta)"

TIPOS = ["Audio", "Cola", "ColaOpcion", "Predictivo"]
CATEGORIAS = ["contestado", "maquina", "no_contesta", "desconectado", "pendiente", "otro"]

RESULTADOS_CONTESTADO = ["Predictivo - Contesto Agente", "Efectiva Audio 1", "Contestada sin Procesar",
                         "Ingreso Cola", "Cola Opcion (Marco 1)", "Envia WhatsApp"]
# Positivos IVR (decidido con jcdelgadillo el 2026-10-20). "Contestada sin
# Procesar" ya no es positivo: colgó antes de oír el audio.
TIPOS_IVR = ["Audio", "Cola", "ColaOpcion"]
RESULTADOS_ESCUCHO = ["Efectiva Audio 1"]
RESULTADOS_INTERACTUO = ["Cola Opcion (Marco 1)", "Envia WhatsApp", "Predictivo - Contesto Agente", "Ingreso Cola"]
RESULTADOS_POSITIVO_IVR = RESULTADOS_ESCUCHO + RESULTADOS_INTERACTUO
RESULTADO_TRANSFERIDO = "Predictivo - Contesto Agente"  # transferido solo fuera del IVR (Predictivo)
ESCUCHO, INTERACTUO = "Escuchó", "Interactuó"

# Acción comercial sugerida para cada clase de positivo IVR.
ACCION_POSITIVO = {
    INTERACTUO: "Alta prioridad: gestionar con asesor ya",
    ESCUCHO: "Recontactar con asesor",
}


def clase_positivo(resultado, tipo) -> str | None:
    """Escuchó / Interactuó para un resultado de una campaña IVR; None si no es positivo IVR."""
    if tipo not in TIPOS_IVR:
        return None
    if resultado in RESULTADOS_INTERACTUO:
        return INTERACTUO
    return ESCUCHO if resultado in RESULTADOS_ESCUCHO else None

# Clasificación de campañas (decidido con analítica el 2026-10-09): toda
# campaña entra a un grupo (con menos de MIN_MARCADOS_DECISION marcados se
# avisa que es preliminar); escalar si la
# contactabilidad supera el promedio general en UMBRAL_PUNTOS o más, revisar si
# está UMBRAL_PUNTOS o más por debajo. Máximo MAX_POR_GRUPO por grupo.
MIN_MARCADOS_DECISION = 500
UMBRAL_PUNTOS = 5.0
MAX_POR_GRUPO = 5
# Contactabilidad por debajo de esta fracción del promedio → suspender.
FRACCION_SUSPENDER = 0.5

# Horas e intentos con muy poco volumen no entran a las conclusiones.
MIN_MARCADOS_HORA = 30
FRACCION_MIN_HORA = 0.01
MIN_REGISTROS_INTENTO = 100
# Minuto a minuto: promedio móvil de VENTANA_MINUTOS; un minuto (o una ventana)
# con menos marcados que estos mínimos queda sin valor (hueco en la gráfica).
VENTANA_MINUTOS = 15
MIN_MARCADOS_MINUTO = 10
MIN_MARCADOS_VENTANA = 30
# Gráfica de campañas más rentables.
MAX_RANKING = 10
# Un intento deja de ser rentable cuando su tasa cae por debajo de esta
# fracción de la tasa del primer intento.
FRACCION_CAIDA_INTENTO = 0.5

LARGO_MAX_BUSQUEDA = 100

CACHE_SEGUNDOS = 300
_cache = {}

# Operación del cliente: Info1 del marcador es el Contacto__c, que cruza con
# Campanas_intradia (Operado_Por__c, uno por contacto). Es la operación ACTUAL
# del cliente (foto del intradía), no la del día de la llamada. Los grupos son
# los de bigquery_processor.calcular_grupo_operador (sin operador → OTRO);
# los registros que no cruzan con el intradía quedan como "Sin operación".
TABLA_INTRADIA = f"{PROJECT_ID}.Campanas.Campanas_intradia"
GRUPOS_OPERACION = ["DIGITAL", "RBK", "MONTOS_ALTOS", "SATELITES", "MANTENIMIENTO", "OTRO"]
SIN_OPERACION = "SIN"

_GRUPO_OPERACION_SQL = """
  CASE
    WHEN Operado_Por__c IN ('DIGITAL_2', 'DIGITAL_MONTOS_BAJOS', 'DIGITAL_1', 'DIGITAL_ESPECIAL') THEN 'DIGITAL'
    WHEN Operado_Por__c IN ('QNT_RBK_2', 'QNT_RBK_1.2', 'QNT_RBK_1.1') THEN 'RBK'
    WHEN Operado_Por__c IN ('QNT_RECAUDO', 'QNT_PERSONA_JURIDICA', 'QNT_JUD') THEN 'MONTOS_ALTOS'
    WHEN Operado_Por__c IN ('GENNIALS_BPO_2', 'GENNIALS_BPO', 'HELLO_BPO', 'MAPNOVA', 'ESTA_BIEN_GROUP',
                            'QNT_COBRO') THEN 'SATELITES'
    WHEN STRPOS(UPPER(IFNULL(Operado_Por__c, '')), 'MANT') > 0 THEN 'MANTENIMIENTO'
    ELSE 'OTRO'
  END"""

_CATEGORIA_SQL = """
  CASE
    WHEN resultado IN UNNEST(@contestado) THEN 'contestado'
    WHEN resultado = 'Maquina Contestadora' THEN 'maquina'
    WHEN resultado IN ('Marcado, no contestado', 'Ocupado', 'Remarcar') THEN 'no_contesta'
    WHEN resultado = 'Desconectado' THEN 'desconectado'
    WHEN resultado = 'No Marcado' OR STARTS_WITH(IFNULL(resultado, ''), 'Pendiente Marcar') THEN 'pendiente'
    ELSE 'otro'
  END"""

# Búsqueda: parte del ID o del nombre (sin mayúsculas, tildes ni espacios dobles,
# igual que normalizar_busqueda). campana: ID exacto (detalle de una campaña).
_FILTRO = """Fecha BETWEEN @desde AND @hasta AND (@tipo = '' OR Tipo = @tipo)
      AND (@campana = '' OR CodCampanna = @campana)
      AND (@buscar = '' OR STRPOS(IFNULL(CodCampanna, ''), @buscar) > 0
           OR STRPOS(REGEXP_REPLACE(NORMALIZE(LOWER(REGEXP_REPLACE(IFNULL(Nombre, ''), r'\\s+', ' ')), NFD),
                                    r'\\pM', ''), @buscar) > 0)
      -- Operación (varias a la vez): un registro entra si su operador o su grupo
      -- está entre los elegidos, o si se eligió "Sin operación" y no cruza. Una lista
      -- vacía llega como NULL: por eso IFNULL(ARRAY_LENGTH(...), 0).
      AND ((IFNULL(ARRAY_LENGTH(@op_grupos), 0) = 0 AND IFNULL(ARRAY_LENGTH(@op_operadores), 0) = 0 AND NOT @op_sin)
           OR (@op_sin AND IFNULL(Info1, '') NOT IN (
                 SELECT Contacto__c FROM `""" + TABLA_INTRADIA + """` WHERE Contacto__c IS NOT NULL))
           OR Info1 IN (
                 SELECT Contacto__c FROM `""" + TABLA_INTRADIA + """`
                 WHERE Operado_Por__c IN UNNEST(@op_operadores)
                    OR """ + _GRUPO_OPERACION_SQL + """ IN UNNEST(@op_grupos)))"""

_CONTEOS = """
  COUNTIF(categoria != 'pendiente') AS marcados,
  COUNTIF(categoria = 'contestado') AS contestados,
  COUNTIF(categoria = 'maquina') AS maquina,
  COUNTIF(categoria = 'no_contesta') AS no_contesta,
  COUNTIF(categoria = 'desconectado') AS desconectado,
  COUNTIF(categoria = 'otro') AS otro"""


def _base(columnas=""):
    """Subconsulta con la categoría de cada fila (y columnas extra)."""
    return f"""
      SELECT *, {_CATEGORIA_SQL} AS categoria {columnas}
      FROM {MARCADOR_SIN_REPETIDOS}
      WHERE {_FILTRO}"""


CONSULTAS = {
    "campanas": f"""
      SELECT
        CodCampanna AS campana_id,
        TRIM(REGEXP_REPLACE(ANY_VALUE(Nombre), r'\\s+', ' ')) AS nombre,
        ANY_VALUE(Tipo) AS tipo,
        MIN(Fecha) AS fecha,
        MAX(SAFE_CAST(TotalBase AS INT64)) AS base,
        MAX(SAFE_CAST(Pendientes AS INT64)) AS pendientes,
        COUNT(*) AS filas,
        {_CONTEOS},
        COUNTIF(Tipo IN UNNEST(@tipos_ivr)) AS filas_ivr,
        COUNTIF(Tipo IN UNNEST(@tipos_ivr) AND resultado IN UNNEST(@positivo_ivr)) AS positivos_ivr,
        COUNTIF(Tipo IN UNNEST(@tipos_ivr) AND resultado IN UNNEST(@escucho)) AS escucho,
        COUNTIF(Tipo IN UNNEST(@tipos_ivr) AND resultado IN UNNEST(@interactuo)) AS interactuo,
        COUNTIF(resultado = 'Contestada sin Procesar') AS sin_procesar,
        COUNTIF(IFNULL(Tipo, '') NOT IN UNNEST(@tipos_ivr) AND resultado = @transferido) AS transferidos,
        COUNTIF(resultado = @transferido) AS al_agente,
        SUM(IFNULL(SAFE_CAST(conteo_llamadas AS INT64), 0)) AS llamadas,
        SUM(IFNULL(SAFE_CAST(Tiempo_Hablado AS INT64), 0)) AS segundos_hablados,
        COUNTIF(Agente IS NOT NULL) AS atendidas_agente,
        COUNTIF(IFNULL(TRIM(Info1), '') != '') AS con_cliente,
        FORMAT_DATETIME('%Y-%m-%d %H:%M', MIN(SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod))) AS primera,
        FORMAT_DATETIME('%Y-%m-%d %H:%M', MAX(SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod))) AS ultima
      FROM ({_base()})
      GROUP BY CodCampanna""",
    "dias": f"""
      SELECT Fecha AS fecha, {_CONTEOS}, COUNT(DISTINCT CodCampanna) AS campanas
      FROM ({_base()})
      GROUP BY Fecha ORDER BY Fecha""",
    "resultados": f"""
      SELECT IFNULL(resultado, '(sin resultado)') AS resultado, ANY_VALUE(categoria) AS categoria, COUNT(*) AS registros
      FROM ({_base()})
      GROUP BY 1 ORDER BY registros DESC""",
    "horas": f"""
      SELECT hora, {_CONTEOS}
      FROM ({_base(", EXTRACT(HOUR FROM SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod)) AS hora")})
      WHERE hora IS NOT NULL
      GROUP BY hora ORDER BY hora""",
    "intentos": f"""
      SELECT LEAST(IFNULL(SAFE_CAST(conteo_llamadas AS INT64), 0), 10) AS intentos, {_CONTEOS}
      FROM ({_base()})
      GROUP BY intentos ORDER BY intentos""",
    "ultima_llamada": f"""
      SELECT FORMAT_DATETIME('%Y-%m-%d %H:%M:%S', MAX(SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod))) AS momento
      FROM ({_base()})
      WHERE categoria != 'pendiente'""",
    "minutos": f"""
      SELECT FORMAT_DATETIME('%H:%M', momento) AS minuto, {_CONTEOS}
      FROM ({_base(", SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) AS momento")})
      WHERE momento IS NOT NULL
      GROUP BY minuto ORDER BY minuto""",
}


def _pct(parte, total):
    return round(100.0 * parte / total, 1) if total else 0.0


def _con_porcentajes(fila):
    """Agrega % contactabilidad, máquina, no contesta y desconectado sobre lo marcado."""
    marcados = fila.get("marcados") or 0
    fila["pct_contacto"] = _pct(fila.get("contestados") or 0, marcados)
    fila["pct_maquina"] = _pct(fila.get("maquina") or 0, marcados)
    fila["pct_no_contesta"] = _pct(fila.get("no_contesta") or 0, marcados)
    fila["pct_desconectado"] = _pct(fila.get("desconectado") or 0, marcados)
    if "positivos_ivr" in fila:
        fila["pct_positivos_cargados"] = _pct(fila.get("positivos_ivr") or 0, fila.get("filas_ivr") or 0)
    return fila


def _serializar(valor):
    if isinstance(valor, date):
        return valor.isoformat()
    if isinstance(valor, float):
        return round(valor, 1)
    return valor


def _ejecutar(client, sql, params):
    job = client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params))
    return [{k: _serializar(v) for k, v in fila.items()} for fila in job.result()]


def normalizar_busqueda(texto) -> str:
    """Texto de búsqueda en minúsculas, sin tildes ni espacios dobles (igual que en _FILTRO)."""
    texto = " ".join(str(texto or "").split())[:LARGO_MAX_BUSQUEDA].lower()
    texto = unicodedata.normalize("NFD", texto)
    return "".join(c for c in texto if not unicodedata.combining(c))


def _num(valor) -> str:
    """Número con punto de miles (formato Colombia)."""
    return f"{int(valor or 0):,}".replace(",", ".")


def _p(valor) -> str:
    """Porcentaje con coma decimal (formato Colombia)."""
    return f"{valor:.1f}".replace(".", ",") + " %"


def _pts(valor) -> str:
    """Puntos porcentuales con coma decimal (sin el símbolo %)."""
    return f"{valor:.1f}".replace(".", ",")


def _hora(h) -> str:
    return f"{int(h):02d}:00"


# ─── Totales y validación ────────────────────────────────────────────────

_SUMABLES = ("filas", "marcados", "contestados", "maquina", "no_contesta", "desconectado", "otro",
             "filas_ivr", "positivos_ivr", "escucho", "interactuo", "sin_procesar", "transferidos", "al_agente",
             "llamadas", "segundos_hablados", "atendidas_agente")


def _base_campana(c) -> int:
    """Base de una campaña: TotalBase, pero nunca menor que los registros que trae la tabla."""
    return max(c.get("base") or 0, c.get("filas") or 0)


def armar_resumen(campanas):
    """Totales generales y por tipo a partir de las filas por campaña (sin BigQuery)."""
    def sumar(filas):
        total = {k: sum(f.get(k) or 0 for f in filas) for k in _SUMABLES}
        total["campanas"] = len(filas)
        total["base"] = sum(_base_campana(f) for f in filas)
        total["pendientes"] = sum((f.get("pendientes") or 0) for f in filas)
        total["avance"] = _pct(total["base"] - total["pendientes"], total["base"])
        total["pct_gestionado"] = _pct(total["marcados"], total["base"])
        total["sin_marcar"] = total["base"] - total["marcados"]
        total["pct_sin_marcar"] = _pct(total["sin_marcar"], total["base"])
        total["otros_contestados"] = total["contestados"] - total["positivos_ivr"] - total["transferidos"]
        total["pct_positivos"] = _pct(total["positivos_ivr"], total["contestados"])
        total["pct_transferidos"] = _pct(total["transferidos"], total["contestados"])
        total["pct_otros_contestados"] = _pct(total["otros_contestados"], total["contestados"])
        total["pct_positivos_marcados"] = _pct(total["positivos_ivr"], total["marcados"])
        total["sin_contacto"] = total["maquina"] + total["no_contesta"] + total["desconectado"]
        total["pct_sin_contacto"] = _pct(total["sin_contacto"], total["marcados"])
        total["llamadas_por_registro"] = round(total["llamadas"] / total["marcados"], 2) if total["marcados"] else 0
        total["segundos_promedio"] = (round(total["segundos_hablados"] / total["atendidas_agente"])
                                      if total["atendidas_agente"] else 0)
        return _con_porcentajes(total)

    por_tipo = {t: sumar([c for c in campanas if c.get("tipo") == t]) for t in TIPOS}
    # Tipos que no están en TIPOS (si aparece uno nuevo) también se muestran, para que la suma cuadre.
    for t in sorted({c.get("tipo") or "(sin tipo)" for c in campanas} - set(TIPOS)):
        por_tipo[t] = sumar([c for c in campanas if (c.get("tipo") or "(sin tipo)") == t])
    return sumar(campanas), {t: v for t, v in por_tipo.items() if v["campanas"]}


def validar_totales(total, por_tipo, dias, horas, intentos, minutos=()) -> list:
    """
    Revisa que las cifras cuadren entre sí. Devuelve la lista de problemas
    (vacía si todo cuadra); la pantalla los muestra como aviso.
    """
    problemas = []
    suma_cats = sum(total[k] for k in ("contestados", "maquina", "no_contesta", "desconectado", "otro"))
    if suma_cats != total["marcados"]:
        problemas.append(f"Los resultados suman {_num(suma_cats)} y los marcados son {_num(total['marcados'])}.")
    if total["positivos_ivr"] + total["transferidos"] > total["contestados"]:
        problemas.append("Positivos IVR + transferidos superan a los contestados.")
    if total["marcados"] > total["base"]:
        problemas.append(f"Los marcados ({_num(total['marcados'])}) superan la base ({_num(total['base'])}).")
    for nombre, filas in (("tipo", list(por_tipo.values())), ("día", dias), ("intento", intentos)):
        for campo in ("marcados", "contestados"):
            suma = sum(f.get(campo) or 0 for f in filas)
            if filas and suma != total[campo]:
                problemas.append(f"Los {campo} por {nombre} suman {_num(suma)} y el total es {_num(total[campo])}.")
    # Las horas excluyen registros sin FechaMod: pueden sumar menos, nunca más.
    if sum(h.get("marcados") or 0 for h in horas) > total["marcados"]:
        problemas.append("Los marcados por hora superan el total.")
    # Minutos y horas salen de la misma FechaMod: deben sumar lo mismo.
    for campo in ("marcados", "contestados"):
        en_horas = sum(h.get(campo) or 0 for h in horas)
        en_minutos = sum(m.get(campo) or 0 for m in minutos)
        if minutos and en_minutos != en_horas:
            problemas.append(f"Los {campo} por minuto suman {_num(en_minutos)} y por hora {_num(en_horas)}.")
    return problemas


# ─── Análisis (reglas fijas) ─────────────────────────────────────────────

_CAUSAS = {
    "maquina": ("Máquina contestadora", "probar otras franjas horarias y ajustar la detección de máquina"),
    "no_contesta": ("No contesta", "cambiar la franja horaria de marcación"),
    "desconectado": ("Desconectado", "depurar los teléfonos de la base"),
}


def causa_principal(fila) -> dict:
    """Mayor causa de no contacto de una fila (campaña o total), con su % sobre lo marcado y la acción."""
    clave = max(_CAUSAS, key=lambda k: fila.get(k) or 0)
    nombre, accion = _CAUSAS[clave]
    return {"clave": clave, "nombre": nombre, "pct": _pct(fila.get(clave) or 0, fila.get("marcados") or 0),
            "accion": accion}


def recomendar_campana(c, promedio) -> dict:
    """
    Recomendación para una campaña (Escalar / Mantener / Revisar, el mismo
    nombre del grupo de clasificar_campanas) con su justificación en cifras.
    promedio: contactabilidad de referencia (%), la del tipo de la campaña.
    """
    # Texto corto y en lenguaje sencillo (porcentajes enteros); las cifras con
    # decimales están en las tarjetas del detalle.
    marcados = c.get("marcados") or 0
    pct = c.get("pct_contacto") or 0.0
    dif = round(pct - promedio, 1)
    puntos = int(abs(dif) + 0.5)
    base = f"Contesta el {_ent(pct)} de los marcados ({_num(c.get('contestados'))} de {_num(marcados)})"
    tipo = f"las campañas de su tipo ({_ent(promedio)})"
    causa = causa_principal(c)
    falla = f"Lo que más falla: {causa['nombre'].lower()} ({_ent(causa['pct'])})"
    # La acción siempre cuadra con el grupo de clasificar_campanas. En Revisar,
    # la justificación dice si basta con ajustar o hay que pausarla. Con pocos
    # marcados se clasifica igual, con la advertencia de que es preliminar.
    aviso = (f" Ojo: solo {_num(marcados)} marcados (menos de {_num(MIN_MARCADOS_DECISION)}), "
             f"la cifra puede cambiar al seguir marcando." if marcados < MIN_MARCADOS_DECISION else "")
    if not marcados:
        return {"accion": "Revisar", "justificacion":
                "Aún no tiene registros marcados. Qué hacer: revisar que la campaña esté activa y con base cargada."}
    if pct < promedio * FRACCION_SUSPENDER and dif <= -UMBRAL_PUNTOS:
        return {"accion": "Revisar", "justificacion":
                f"{base}, menos de la mitad que {tipo}. {falla}. Qué hacer: pausarla y revisar la base "
                f"antes de seguir.{aviso}"}
    if dif <= -UMBRAL_PUNTOS:
        return {"accion": "Revisar", "justificacion":
                f"{base}, {puntos} puntos menos que {tipo}. {falla}. Qué hacer: {causa['accion']}.{aviso}"}
    if dif >= UMBRAL_PUNTOS:
        return {"accion": "Escalar", "justificacion":
                f"{base}, {puntos} puntos más que {tipo}. Funciona bien: darle más volumen.{aviso}"}
    return {"accion": "Mantener", "justificacion":
            f"{base}, parecido a {tipo}. Qué hacer: seguir igual.{aviso}"}


def clasificar_campanas(campanas, promedio) -> dict:
    """
    Campañas que requieren una decisión. Cada campaña se compara con el
    promedio de su tipo (c["promedio_tipo"]; si no lo trae, con promedio):
    Audio, Cola y Predictivo tienen contactabilidades naturalmente distintas.
    Todas las campañas entran a un grupo (las de menos de MIN_MARCADOS_DECISION
    marcados quedan marcadas con "poco_volumen"); máximo MAX_POR_GRUPO prioritarias:
      - escalar: contactabilidad ≥ promedio + UMBRAL_PUNTOS, por contactos generados;
      - revisar: ≤ promedio − UMBRAL_PUNTOS (o sin marcados), por marcados sin contacto;
      - mantener: el resto, por volumen marcado.
    Cada grupo trae sus MAX_POR_GRUPO prioritarias ("campanas"), el grupo
    completo ("todas") y los totales.
    """
    grupos = {"escalar": [], "mantener": [], "revisar": []}
    for c in campanas:
        # Redondeada a 1 decimal, igual que recomendar_campana: sin redondeo,
        # 31,3 − 36,3 da −4,9999… y una campaña justo en el límite quedaba en
        # Mantener con recomendación Revisar.
        dif = round((c.get("pct_contacto") or 0) - c.get("promedio_tipo", promedio), 1)
        if not c.get("marcados"):
            grupo = "revisar"  # sin marcar nada: hay que ver por qué
        else:
            grupo = "escalar" if dif >= UMBRAL_PUNTOS else "revisar" if dif <= -UMBRAL_PUNTOS else "mantener"
        grupos[grupo].append(c)

    orden = {
        "escalar": lambda c: c.get("contestados") or 0,
        "revisar": lambda c: (c.get("marcados") or 0) - (c.get("contestados") or 0),
        "mantener": lambda c: c.get("marcados") or 0,
    }
    salida = {}
    for grupo, filas in grupos.items():
        filas.sort(key=orden[grupo], reverse=True)
        items = [{
            "campana_id": c.get("campana_id"), "nombre": c.get("nombre"), "tipo": c.get("tipo"),
            "marcados": c.get("marcados"), "contestados": c.get("contestados"),
            "sin_contacto": (c.get("marcados") or 0) - (c.get("contestados") or 0),
            "pct_contacto": c.get("pct_contacto"),
            "promedio_tipo": c.get("promedio_tipo", promedio),
            "diferencia": round((c.get("pct_contacto") or 0) - c.get("promedio_tipo", promedio), 1),
            "causa": causa_principal(c),
            "recomendacion": c.get("recomendacion"),
            "poco_volumen": (c.get("marcados") or 0) < MIN_MARCADOS_DECISION,
        } for c in filas]
        salida[grupo] = {
            "total": len(filas),
            "campanas": items[:MAX_POR_GRUPO],  # prioritarias
            "todas": items,                      # el grupo completo, en el mismo orden
            "sin_contacto": sum((c.get("marcados") or 0) - (c.get("contestados") or 0) for c in filas),
            "contestados": sum(c.get("contestados") or 0 for c in filas),
        }
    return salida


def validar_clasificacion(clasificacion, campanas, total) -> list:
    """Los tres grupos deben cubrir todas las campañas y sumar los totales."""
    problemas = []
    grupos = [clasificacion[g] for g in ("escalar", "mantener", "revisar")]
    en_grupos = sum(g["total"] for g in grupos)
    if en_grupos != len(campanas):
        problemas.append(f"Escalar + mantener + revisar suman {_num(en_grupos)} campañas y hay {_num(len(campanas))}.")
    contestados = sum(g["contestados"] for g in grupos)
    if contestados != total["contestados"]:
        problemas.append(f"Los contestados de los grupos suman {_num(contestados)} y el total es "
                         f"{_num(total['contestados'])}.")
    sin_contacto = sum(g["sin_contacto"] for g in grupos)
    if sin_contacto != total["marcados"] - total["contestados"]:
        problemas.append(f"Los sin contacto de los grupos suman {_num(sin_contacto)} y el total es "
                         f"{_num(total['marcados'] - total['contestados'])}.")
    return problemas


def analizar_horas(horas, total_marcados) -> dict | None:
    """
    Mejor y peor franja de 2 horas seguidas (o de 1 hora, si no alcanza) por
    contactabilidad. Solo horas con volumen suficiente (MIN_MARCADOS_HORA y
    FRACCION_MIN_HORA de lo marcado). La peor franja nunca se solapa con la
    mejor. Devuelve None si no hay dos franjas separadas para comparar.
    """
    minimo = max(MIN_MARCADOS_HORA, total_marcados * FRACCION_MIN_HORA)
    validas = {h["hora"]: h for h in horas if (h.get("marcados") or 0) >= minimo}
    dobles = []
    for hora, h in validas.items():
        siguiente = validas.get(hora + 1)
        if siguiente:
            marcados = h["marcados"] + siguiente["marcados"]
            contestados = h["contestados"] + siguiente["contestados"]
            dobles.append({"desde": _hora(hora), "hasta": _hora(hora + 2), "marcados": marcados,
                           "contestados": contestados, "pct_contacto": _pct(contestados, marcados)})
    sueltas = [{"desde": _hora(h["hora"]), "hasta": _hora(h["hora"] + 1), "marcados": h["marcados"],
                "contestados": h["contestados"], "pct_contacto": h["pct_contacto"]}
               for h in validas.values()]

    def mejor_y_peor(franjas):
        """La de menor rendimiento no puede compartir horas con la mejor (07-09 vs
        08-10 compararía la hora 08 consigo misma)."""
        if len(franjas) < 2:
            return None, None
        mejor = max(franjas, key=lambda f: f["pct_contacto"])
        separadas = [f for f in franjas if f["hasta"] <= mejor["desde"] or f["desde"] >= mejor["hasta"]]
        return (mejor, min(separadas, key=lambda f: f["pct_contacto"])) if separadas else (None, None)

    # Franjas de 2 horas; si no hay dos que no se crucen (p. ej. un día con solo
    # 3 horas marcadas), horas sueltas.
    mejor, peor = mejor_y_peor(dobles)
    if mejor is None:
        mejor, peor = mejor_y_peor(sueltas)
    if mejor is None:
        return None
    horas_ordenadas = sorted(validas.values(), key=lambda h: h["pct_contacto"], reverse=True)
    return {
        "mejor": mejor, "peor": peor,
        "diferencia": round(mejor["pct_contacto"] - peor["pct_contacto"], 1),
        "mejores_horas": horas_ordenadas[:2], "peores_horas": horas_ordenadas[-2:][::-1],
        "minimo_marcados": int(minimo),
    }


def analizar_intentos(intentos) -> dict | None:
    """
    Rentabilidad por intento. Una fila de 'intentos' agrupa los registros que
    terminaron con k llamadas; los que llegaron al intento k son los que
    terminaron en k o más. Por eso:
      tasa del intento k = contestados con k llamadas / registros con k o más llamadas.
    El corte es el primer intento (≥2) cuya tasa cae por debajo de
    FRACCION_CAIDA_INTENTO de la del primero; solo intentos con al menos
    MIN_REGISTROS_INTENTO registros. El 10 agrupa 10 o más: su tasa acumula
    varios intentos (acumulado=True) y no entra al corte.
    """
    filas = sorted((i for i in intentos if (i.get("intentos") or 0) >= 1), key=lambda i: i["intentos"])
    total_contestados = sum(i.get("contestados") or 0 for i in filas)
    if not filas or not total_contestados:
        return None
    restantes = sum(i.get("marcados") or 0 for i in filas)
    tabla = []
    for i in filas:
        llegaron = restantes
        restantes -= i.get("marcados") or 0
        tabla.append({
            "intento": i["intentos"], "llegaron": llegaron, "contestados": i.get("contestados") or 0,
            "tasa": _pct(i.get("contestados") or 0, llegaron),
            "pct_de_contactos": _pct(i.get("contestados") or 0, total_contestados),
            "maquina": i.get("maquina") or 0, "no_contesta": i.get("no_contesta") or 0,
            "acumulado": i["intentos"] >= 10,
        })
    primero = tabla[0]
    corte = None
    for fila in tabla[1:]:
        if fila["acumulado"]:
            break
        if fila["llegaron"] >= MIN_REGISTROS_INTENTO and fila["tasa"] < primero["tasa"] * FRACCION_CAIDA_INTENTO:
            corte = fila["intento"]
            break
    acumulado = 0.0
    rentables_pct = None
    for fila in tabla:
        if corte is not None and fila["intento"] >= corte:
            break
        acumulado += fila["pct_de_contactos"]
        rentables_pct = round(acumulado, 1)
    predominante = None
    if corte is not None:
        cola = [f for f in tabla if f["intento"] >= corte]
        maquina = sum(f["maquina"] for f in cola)
        no_contesta = sum(f["no_contesta"] for f in cola)
        predominante = "No contesta" if no_contesta >= maquina else "Máquina contestadora"
    return {
        "tabla": tabla, "primer_intento": primero, "corte": corte,
        "max_recomendado": (corte - 1) if corte else None,
        "pct_contactos_rentables": rentables_pct, "predominante_tras_corte": predominante,
    }


def campanas_destacadas(campanas) -> dict | None:
    """
    Campañas más y menos rentables del filtro. Rentable = más contactos por
    registro marcado (contactabilidad); solo campañas con al menos
    MIN_MARCADOS_DECISION marcados. No hay costos por campaña en el marcador.
    """
    elegibles = [c for c in campanas if (c.get("marcados") or 0) >= MIN_MARCADOS_DECISION]
    if not elegibles:
        return None
    campos = ("campana_id", "nombre", "tipo", "marcados", "contestados", "pct_contacto", "promedio_tipo",
              "positivos_ivr", "transferidos")

    def corta(c):
        return {k: c.get(k) for k in campos}

    ranking = sorted(elegibles, key=lambda c: (c.get("pct_contacto") or 0, c.get("contestados") or 0),
                     reverse=True)
    return {
        "mas_rentable": corta(ranking[0]),
        "menos_rentable": corta(ranking[-1]),
        "mas_contactos": corta(max(elegibles, key=lambda c: c.get("contestados") or 0)),
        "ranking": [corta(c) for c in ranking[:MAX_RANKING]],
        "elegibles": len(elegibles),
    }


def analizar_minutos(minutos) -> list:
    """
    Contactabilidad por minuto del día (hora del último intento), con el
    promedio móvil de los VENTANA_MINUTOS minutos anteriores (incluido el
    actual). Un minuto o ventana con poco volumen queda en None.
    """
    def a_entero(hhmm):
        h, m = hhmm.split(":")
        return int(h) * 60 + int(m)

    por_minuto = {a_entero(f["minuto"]): f for f in minutos}
    salida = []
    for f in minutos:
        m = a_entero(f["minuto"])
        ventana = [por_minuto[k] for k in range(m - VENTANA_MINUTOS + 1, m + 1) if k in por_minuto]
        marcados_v = sum(v["marcados"] for v in ventana)
        contestados_v = sum(v["contestados"] for v in ventana)
        salida.append({
            "minuto": f["minuto"], "marcados": f["marcados"], "contestados": f["contestados"],
            "pct_contacto": _pct(f["contestados"], f["marcados"]) if f["marcados"] >= MIN_MARCADOS_MINUTO else None,
            "pct_ventana": _pct(contestados_v, marcados_v) if marcados_v >= MIN_MARCADOS_VENTANA else None,
            "marcados_ventana": marcados_v,
        })
    return salida


def analizar_positivos(total) -> dict:
    """Positivos IVR por clase (Interactuó, Escuchó), con su % sobre los positivos, sobre los
    registros cargados de las campañas IVR y la acción comercial."""
    positivos = total.get("positivos_ivr") or 0
    tipos = [
        {"tipo": nombre, "campo": campo, "cantidad": total.get(campo) or 0,
         "pct": _pct(total.get(campo) or 0, positivos),
         "pct_cargados": _pct(total.get(campo) or 0, total.get("filas_ivr") or 0), "accion": ACCION_POSITIVO[nombre]}
        for nombre, campo in ((INTERACTUO, "interactuo"), (ESCUCHO, "escucho"))
    ]
    return {"total": positivos, "pct_marcados": total.get("pct_positivos_marcados") or 0.0,
            "pct_cargados": total.get("pct_positivos_cargados") or 0.0, "filas_ivr": total.get("filas_ivr") or 0,
            "tipos": tipos}


def _ent(valor) -> str:
    """Porcentaje entero (redondeo hacia arriba en ,5) para frases cortas."""
    return f"{int((valor or 0) + 0.5)} %"


def generar_insights(total, clasificacion, horas, intentos, positivos) -> list:
    """
    Máximo 5 conclusiones cortas, en lenguaje sencillo: [{"tema", "texto"}].
    Las cifras exactas (con decimales y universo) están en cada sección.
    """
    insights = []
    if horas:
        m, p = horas["mejor"], horas["peor"]
        insights.append({"tema": "Mejor horario", "texto":
            f"De {m['desde']} a {m['hasta']} contesta el {_ent(m['pct_contacto'])}; de {p['desde']} a "
            f"{p['hasta']}, solo el {_ent(p['pct_contacto'])}. Concentrar la marcación en la mejor franja."})
    if intentos:
        texto = f"El primer intento trae el {_ent(intentos['primer_intento']['pct_de_contactos'])} de los contactos."
        if intentos["corte"]:
            texto += f" Después del intento {intentos['max_recomendado']} ya casi no rinde: reciclar la base."
        insights.append({"tema": "Intentos", "texto": texto})
    escalar = clasificacion["escalar"]
    if escalar["total"]:
        insights.append({"tema": "Escalar", "texto":
            f"{escalar['total']} campañas rinden más que su tipo y aportan el "
            f"{_ent(_pct(escalar['contestados'], total['contestados']))} de los contactos. Darles más volumen."})
    revisar = clasificacion["revisar"]
    if revisar["total"]:
        insights.append({"tema": "Revisar", "texto":
            f"{revisar['total']} campañas rinden menos que su tipo y dejan {_num(revisar['sin_contacto'])} "
            f"registros sin contacto. Revisar sus bases."})
    if total["marcados"]:
        causa = causa_principal(total)
        de_cada_10 = int(total["pct_sin_contacto"] / 10 + 0.5)
        insights.append({"tema": "Sin contacto", "texto":
            f"De cada 10 marcados, {de_cada_10} no contestan; la causa principal es "
            f"{causa['nombre'].lower()}."})
    if len(insights) < 5 and positivos["total"]:
        t = max(positivos["tipos"], key=lambda x: x["cantidad"])
        insights.append({"tema": "Positivos", "texto":
            f"El {_ent(t['pct'])} de los positivos es {t['tipo']}: {t['accion'].lower()}."})
    return insights[:5]


# ─── Semáforo de cada sección ────────────────────────────────────────────
# Prioridad para el negocio: "bueno" (azul), "atencion" (naranja), "critico"
# (rojo). Umbrales propuestos el 2026-10-09, pendientes de confirmar con
# negocio; se ajustan aquí. Cada par es (límite de bueno, límite de atención).
SEMAFORO = {
    # contactabilidad (contestados / marcados), %: bueno >= 35, atención >= 25
    "contactabilidad": (35.0, 25.0),
    # base gestionada (marcados / base), %: bueno >= 70, atención >= 50
    "gestion": (70.0, 50.0),
    # positivos IVR / registros cargados de campañas IVR, %: bueno >= 10 (benchmark
    # del área para perdidos y no localizados), atención >= 6 (propuesto el 2026-10-20)
    "positivos": (10.0, 6.0),
    # sin contacto / marcados, % (menos es mejor): bueno <= 60, atención <= 70
    "sin_contacto": (60.0, 70.0),
    # diferencia mejor vs. peor franja, pts (menos es mejor): bueno <= 10, atención <= 20
    "franjas": (10.0, 20.0),
    # registros que llegaron a intentos de baja rentabilidad / marcados, %
    # (menos es mejor): bueno <= 10, atención <= 20
    "intentos": (10.0, 20.0),
    # campañas en Revisar / campañas con volumen para decidir, % (menos es mejor)
    "revisar": (25.0, 50.0),
}


def _nivel(valor, umbrales, mayor_es_mejor=True):
    bueno, atencion = umbrales
    if mayor_es_mejor:
        return "bueno" if valor >= bueno else "atencion" if valor >= atencion else "critico"
    return "bueno" if valor <= bueno else "atencion" if valor <= atencion else "critico"


def _regla(umbrales, mayor_es_mejor=True, unidad=" %"):
    signo = "≥" if mayor_es_mejor else "≤"
    return f"bueno {signo} {_pts(umbrales[0])}{unidad}, atención {signo} {_pts(umbrales[1])}{unidad}"


def semaforos(total, por_tipo, dias, clasificacion, horas, intentos) -> dict:
    """
    Nivel de cada sección del dashboard para el negocio, con el motivo en cifras
    (la pantalla lo muestra al pasar el mouse sobre el cuadrado de color).
    """
    s = {}

    def poner(clave, nivel, motivo):
        s[clave] = {"nivel": nivel, "motivo": motivo}

    u = SEMAFORO["contactabilidad"]
    poner("contactabilidad", _nivel(total["pct_contacto"], u),
          f"Contactabilidad {_p(total['pct_contacto'])} ({_regla(u)}).")
    u = SEMAFORO["gestion"]
    poner("embudo", _nivel(total["pct_gestionado"], u),
          f"Base gestionada {_p(total['pct_gestionado'])} ({_regla(u)}).")
    u = SEMAFORO["positivos"]
    poner("positivos", _nivel(total["pct_positivos_cargados"], u),
          f"Positivos IVR: {_p(total['pct_positivos_cargados'])} de lo cargado en campañas IVR ({_regla(u)}).")
    u = SEMAFORO["sin_contacto"]
    poner("calidad", _nivel(total["pct_sin_contacto"], u, False),
          f"Sin contacto: {_p(total['pct_sin_contacto'])} de lo marcado ({_regla(u, False)}).")
    u = SEMAFORO["franjas"]
    if horas:
        poner("horarios", _nivel(horas["diferencia"], u, False),
              f"{_pts(horas['diferencia'])} pts entre la mejor y la peor franja ({_regla(u, False, ' pts')}).")
    else:
        poner("horarios", "atencion", "No hay suficientes horas con volumen para comparar franjas.")
    u = SEMAFORO["intentos"]
    if intentos and intentos["corte"] and total["marcados"]:
        fila = next(f for f in intentos["tabla"] if f["intento"] == intentos["corte"])
        pct_tarde = _pct(fila["llegaron"], total["marcados"])
        poner("intentos", _nivel(pct_tarde, u, False),
              f"El {_p(pct_tarde)} de lo marcado llegó al intento {intentos['corte']} o más, donde la tasa cae "
              f"a menos de la mitad ({_regla(u, False)}).")
    else:
        poner("intentos", "bueno", "Ningún intento cae a menos de la mitad de la tasa del primero.")
    u = SEMAFORO["revisar"]
    decididas = sum(clasificacion[g]["total"] for g in ("escalar", "mantener", "revisar"))
    pct_revisar = _pct(clasificacion["revisar"]["total"], decididas)
    nivel_revisar = _nivel(pct_revisar, u, False) if decididas else "atencion"
    motivo_revisar = (f"{clasificacion['revisar']['total']} de {decididas} campañas están en Revisar: "
                      f"{_p(pct_revisar)} ({_regla(u, False)}).")
    for clave in ("campanas", "ranking", "todas"):
        poner(clave, nivel_revisar, motivo_revisar)
    # Grupos: su significado para el negocio.
    poner("escalar", "bueno", "Rinden más que su tipo: oportunidad de crecer.")
    poner("mantener", "atencion", "En línea con su tipo: vigilar.")
    poner("revisar", "critico", "Rinden menos que su tipo: requieren intervención.")
    # Detalle operativo
    u = SEMAFORO["contactabilidad"]
    poner("minutos", s["contactabilidad"]["nivel"], s["contactabilidad"]["motivo"])
    if por_tipo:
        peor_tipo, v = min(por_tipo.items(), key=lambda kv: kv[1]["pct_contacto"])
        poner("tipos", _nivel(v["pct_contacto"], u),
              f"Tipo con menor contactabilidad: {peor_tipo}, {_p(v['pct_contacto'])} ({_regla(u)}).")
    if dias:
        ultimo = dias[-1]
        poner("dias", _nivel(ultimo["pct_contacto"], u),
              f"Último día ({ultimo['fecha']}): contactabilidad {_p(ultimo['pct_contacto'])} ({_regla(u)}).")
    poner("resultados", s["calidad"]["nivel"], s["calidad"]["motivo"])
    # Insights: el peor nivel de las secciones principales.
    orden = {"bueno": 0, "atencion": 1, "critico": 2}
    principales = ("contactabilidad", "embudo", "positivos", "calidad", "horarios", "intentos", "campanas")
    peor = max(principales, key=lambda k: orden[s[k]["nivel"]])
    poner("insights", s[peor]["nivel"], f"Peor nivel entre las secciones principales. {s[peor]['motivo']}")
    return s


# ─── Operaciones (opciones del filtro) ───────────────────────────────────

_SQL_OPERACIONES = f"""
  SELECT IF(i.Contacto__c IS NULL, 'SIN', {_GRUPO_OPERACION_SQL.replace('Operado_Por__c', 'i.Operado_Por__c')}) AS grupo,
         IFNULL(i.Operado_Por__c, '') AS operador,
         COUNT(*) AS marcados
  FROM {MARCADOR_SIN_REPETIDOS} m
  -- Un registro por contacto (el intradía trae algunos Contacto__c repetidos).
  LEFT JOIN (SELECT Contacto__c, ANY_VALUE(Operado_Por__c) AS Operado_Por__c
             FROM `{TABLA_INTRADIA}` GROUP BY Contacto__c) i ON i.Contacto__c = m.Info1
  WHERE m.Fecha BETWEEN @desde AND @hasta AND (@tipo = '' OR m.Tipo = @tipo)
    AND m.resultado != 'No Marcado' AND NOT STARTS_WITH(IFNULL(m.resultado, ''), 'Pendiente Marcar')
  GROUP BY 1, 2"""


def listar_operaciones(client, desde: date, hasta: date, tipo: str = "") -> list:
    """
    Grupos de operación con sus operadores y registros marcados en el periodo:
    [{"grupo", "marcados", "operadores": [{"operador", "marcados"}]}]. El grupo
    SIN agrupa lo que no cruza con el intradía.
    """
    clave = ("operaciones", desde.isoformat(), hasta.isoformat(), tipo)
    guardado = _cache.get(clave)
    if guardado and time.time() - guardado[0] < CACHE_SEGUNDOS:
        return guardado[1]
    filas = _ejecutar(client, _SQL_OPERACIONES, [
        bigquery.ScalarQueryParameter("desde", "DATE", desde),
        bigquery.ScalarQueryParameter("hasta", "DATE", hasta),
        bigquery.ScalarQueryParameter("tipo", "STRING", tipo),
    ])
    grupos = {}
    for f in filas:
        g = grupos.setdefault(f["grupo"], {"grupo": f["grupo"], "marcados": 0, "operadores": []})
        g["marcados"] += f["marcados"]
        if f["grupo"] != SIN_OPERACION:
            # Sin Operado_Por__c: cuenta en su grupo (OTRO) pero no se elige aparte.
            if f["operador"]:
                g["operadores"].append({"operador": f["operador"], "marcados": f["marcados"]})
    orden = GRUPOS_OPERACION + [SIN_OPERACION]
    salida = sorted(grupos.values(), key=lambda g: orden.index(g["grupo"]) if g["grupo"] in orden else 99)
    for g in salida:
        g["operadores"].sort(key=lambda o: -o["marcados"])
    _cache[clave] = (time.time(), salida)
    return salida


MAX_OPCIONES_OPERACION = 60


def leer_operacion(valor) -> tuple:
    """
    Valor del filtro → (grupos, operadores, sin_operacion, valor_normalizado).
    Varias opciones separadas por coma: "G:DIGITAL" (grupo), "O:DIGITAL_2"
    (operador), "SIN" (sin operación); "" = todas. Lo inválido se ignora.
    """
    grupos, operadores, sin = set(), set(), False
    for parte in str(valor or "").split(",")[:MAX_OPCIONES_OPERACION]:
        parte = parte.strip()
        if parte == SIN_OPERACION:
            sin = True
        elif parte.startswith("G:") and parte[2:] in GRUPOS_OPERACION:
            grupos.add(parte[2:])
        elif parte.startswith("O:") and re.fullmatch(r"[\w.\- ]{1,60}", parte[2:]):
            operadores.add(parte[2:])
    grupos, operadores = sorted(grupos), sorted(operadores)
    normal = ",".join([f"G:{g}" for g in grupos] + [f"O:{o}" for o in operadores] + ([SIN_OPERACION] if sin else []))
    return grupos, operadores, sin, normal


# ─── Datos del dashboard ─────────────────────────────────────────────────

def _parametros_filtro(desde, hasta, tipo, buscar, campana, op_grupos, op_operadores, op_sin) -> list:
    return [
        bigquery.ScalarQueryParameter("desde", "DATE", desde),
        bigquery.ScalarQueryParameter("hasta", "DATE", hasta),
        bigquery.ScalarQueryParameter("tipo", "STRING", tipo),
        bigquery.ScalarQueryParameter("buscar", "STRING", buscar),
        bigquery.ScalarQueryParameter("campana", "STRING", campana),
        bigquery.ArrayQueryParameter("op_grupos", "STRING", op_grupos),
        bigquery.ArrayQueryParameter("op_operadores", "STRING", op_operadores),
        bigquery.ScalarQueryParameter("op_sin", "BOOL", op_sin),
        bigquery.ScalarQueryParameter("transferido", "STRING", RESULTADO_TRANSFERIDO),
        bigquery.ArrayQueryParameter("contestado", "STRING", RESULTADOS_CONTESTADO),
        bigquery.ArrayQueryParameter("positivo_ivr", "STRING", RESULTADOS_POSITIVO_IVR),
        bigquery.ArrayQueryParameter("escucho", "STRING", RESULTADOS_ESCUCHO),
        bigquery.ArrayQueryParameter("interactuo", "STRING", RESULTADOS_INTERACTUO),
        bigquery.ArrayQueryParameter("tipos_ivr", "STRING", TIPOS_IVR),
    ]


# ─── Agentes: llamadas que reciben, hoy y lo normal por hora ──────────────
# Solo el predictivo pasa llamadas a agentes (columna Agente de Campanas_Marcador;
# EstaQ no publica los agentes logueados, así que "agentes" = asesores distintos
# que recibieron llamadas). BigQuery llega ~30 min tarde: "ahora" es la última
# hora antes de la última llamada registrada. "Normal" = promedio por hora de los
# días con llamadas a agentes de las últimas semanas, del mismo tipo de día
# (lunes a viernes, o sábado), con los mismos filtros.

DIAS_HISTORIA_AGENTES = 35
HORAS_JORNADA = range(7, 19)   # franjas de 7:00 a 18:59 (las campañas cierran a las 19:00)

_AGENTE_SQL = "NULLIF(TRIM(CAST(Agente AS STRING)), '')"

_SQL_RITMO = f"""
  WITH b AS (
    SELECT CodCampanna, momento, {_AGENTE_SQL} AS agente
    FROM ({_base(", SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) AS momento")})
    WHERE Fecha = @hasta AND categoria != 'pendiente' AND momento IS NOT NULL),
  u AS (SELECT MAX(momento) AS ultima FROM b),
  a AS (SELECT b.* FROM b WHERE agente IS NOT NULL)
  SELECT
    FORMAT_DATETIME('%H:%M', (SELECT ultima FROM u)) AS ultima,
    FORMAT_DATETIME('%H:%M', (SELECT MIN(momento) FROM a)) AS primera_agente,
    (SELECT COUNT(*) FROM a) AS llamadas_agente,
    (SELECT COUNT(DISTINCT agente) FROM a) AS agentes_dia,
    (SELECT COUNT(DISTINCT agente) FROM a, u WHERE momento > DATETIME_SUB(u.ultima, INTERVAL 30 MINUTE)) AS agentes_30,
    (SELECT COUNT(DISTINCT agente) FROM a, u WHERE momento > DATETIME_SUB(u.ultima, INTERVAL 60 MINUTE)) AS agentes_60,
    (SELECT COUNT(*) FROM a, u WHERE momento > DATETIME_SUB(u.ultima, INTERVAL 60 MINUTE)) AS llamadas_60,
    (SELECT ARRAY_AGG(STRUCT(hora, llamadas, agentes) ORDER BY hora) FROM (
       SELECT EXTRACT(HOUR FROM momento) AS hora, COUNT(*) AS llamadas, COUNT(DISTINCT agente) AS agentes
       FROM a GROUP BY hora)) AS por_hora,
    (SELECT ARRAY_AGG(STRUCT(campana_id, agentes, agentes_30)) FROM (
       SELECT CodCampanna AS campana_id, COUNT(DISTINCT agente) AS agentes,
              COUNT(DISTINCT IF(momento > DATETIME_SUB(u.ultima, INTERVAL 30 MINUTE), agente, NULL)) AS agentes_30
       FROM a, u GROUP BY CodCampanna)) AS por_campana"""

# Lo normal por hora: días anteriores (sin domingos) del mismo tipo que el día pedido.
_SQL_AGENTES_HISTORIA = f"""
  WITH d AS (
    SELECT Fecha, EXTRACT(HOUR FROM momento) AS hora, COUNT(*) AS llamadas, COUNT(DISTINCT agente) AS agentes
    FROM (
      SELECT Fecha, momento, {_AGENTE_SQL} AS agente
      FROM ({_base(", SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) AS momento")})
      WHERE Fecha < @dia AND EXTRACT(DAYOFWEEK FROM Fecha) != 1
        AND (EXTRACT(DAYOFWEEK FROM Fecha) = 7) = @sabado
        AND categoria != 'pendiente' AND momento IS NOT NULL)
    WHERE agente IS NOT NULL
    GROUP BY Fecha, hora)
  SELECT hora, SUM(llamadas) AS llamadas, SUM(agentes) AS agentes,
         (SELECT COUNT(DISTINCT Fecha) FROM d) AS dias
  FROM d GROUP BY hora ORDER BY hora"""


def _a_minutos(hhmm):
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", (hhmm or "").strip())
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def _hhmm(minutos):
    return f"{int(minutos // 60) % 24:02d}:{int(minutos % 60):02d}"


def _variacion(hoy, normal):
    """Diferencia de hoy contra lo normal, en % (None si no hay normal)."""
    return round((hoy - normal) / normal * 100) if normal else None


def calcular_agentes(f: dict, historia: list, es_hoy: bool) -> dict:
    """
    Agentes del día (pura, sin BigQuery).
      f: fila de _SQL_RITMO; historia: filas de _SQL_AGENTES_HISTORIA.
    Ahora = la última hora antes de la última llamada registrada:
      llamadas a agentes por minuto = llamadas_60 ÷ 60 (o ÷ los minutos con
      llamadas a agentes, si todavía no llevan una hora), × 15, 30 y 60;
      por agente = llamadas por hora ÷ agentes de esa hora.
    Por hora (7 a 18 h): hoy vs normal (promedio por día de la historia).
    Esta hora: la hora de la última llamada; como va a medias, lo normal se
    prorratea por los minutos que lleva (normal × minutos ÷ 60).
    Próxima hora: lo normal de la hora siguiente (ahí se ve el bajón del break).
    """
    f = f or {}
    dias = max((h.get("dias") or 0) for h in historia) if historia else 0
    normal = {h["hora"]: {"llamadas": round((h.get("llamadas") or 0) / dias),
                          "agentes": round((h.get("agentes") or 0) / dias)} for h in historia} if dias else {}
    hoy = {h["hora"]: h for h in (f.get("por_hora") or [])}
    ultima = _a_minutos(f.get("ultima"))
    primera = _a_minutos(f.get("primera_agente"))
    salida = {
        "ultima": f.get("ultima"), "es_hoy": es_hoy, "dias_historia": dias,
        "agentes_30": f.get("agentes_30") or 0, "agentes_dia": f.get("agentes_dia") or 0,
        "llamadas_agente": f.get("llamadas_agente") or 0, "por_campana": f.get("por_campana") or [],
    }
    horas = []
    for h in HORAS_JORNADA:
        n = normal.get(h) or {}
        d = hoy.get(h) or {}
        horas.append({"hora": h, "etiqueta": f"{h}:00",
                      "hoy": d.get("llamadas") or 0, "agentes_hoy": d.get("agentes") or 0,
                      "normal": n.get("llamadas") or 0, "agentes_normal": n.get("agentes") or 0,
                      "en_curso": ultima is not None and ultima // 60 == h,
                      "futura": ultima is not None and h > ultima // 60})
    salida["horas"] = horas
    if not salida["llamadas_agente"] or ultima is None or primera is None:
        return {**salida, "estado": "sin_llamadas"}

    minutos = min(60, max(1, ultima - primera))
    por_minuto = (f.get("llamadas_60") or 0) / minutos
    agentes_hora = f.get("agentes_60") or salida["agentes_30"]
    salida.update(
        estado="ok",
        por_minuto=round(por_minuto, 1),
        cada={"15": round(por_minuto * 15), "30": round(por_minuto * 30), "60": round(por_minuto * 60)},
        agentes_60=agentes_hora,
        por_agente_hora=round(por_minuto * 60 / agentes_hora, 1) if agentes_hora else None,
    )
    h_actual = ultima // 60
    transcurridos = ultima % 60 + 1
    d, n = hoy.get(h_actual) or {}, normal.get(h_actual) or {}
    normal_a_hoy = round((n.get("llamadas") or 0) * transcurridos / 60)
    salida["esta_hora"] = {
        "hora": h_actual, "desde": f"{h_actual}:00", "hasta": f.get("ultima"), "minutos": transcurridos,
        "hoy": d.get("llamadas") or 0, "agentes": d.get("agentes") or 0,
        "normal": normal_a_hoy, "normal_hora": n.get("llamadas") or 0, "agentes_normal": n.get("agentes") or 0,
        "variacion": _variacion(d.get("llamadas") or 0, normal_a_hoy),
    }
    sig = normal.get(h_actual + 1)
    if sig and h_actual + 1 in HORAS_JORNADA:
        salida["proxima_hora"] = {"hora": h_actual + 1, "normal": sig["llamadas"], "agentes_normal": sig["agentes"],
                                  "variacion": _variacion(sig["llamadas"], n.get("llamadas") or 0)}
    # Lo que va del día contra lo normal hasta la misma hora.
    normal_dia = sum(v["llamadas"] for hh, v in normal.items() if hh < h_actual) + normal_a_hoy
    salida["dia"] = {"hoy": salida["llamadas_agente"], "normal": normal_dia,
                     "variacion": _variacion(salida["llamadas_agente"], normal_dia),
                     "normal_total": sum(v["llamadas"] for v in normal.values())}
    return salida


def obtener_ritmo(client, dia: date, ahora_min: int, es_hoy: bool, tipo: str = "", buscar: str = "",
                  campana: str = "", operacion: str = "") -> dict:
    """Agentes de un día con los mismos filtros del tablero (hoy: caché 3 min;
    lo normal por hora: caché 1 hora)."""
    from datetime import timedelta
    op_grupos, op_operadores, op_sin, operacion = leer_operacion(operacion)
    tipo = tipo if tipo in TIPOS else ""
    buscar = normalizar_busqueda(buscar)
    campana = str(campana or "").strip()
    campana = campana if re.fullmatch(r"\d{1,20}", campana) else ""
    filtros = (tipo, buscar, campana, operacion)

    def leer(clave, segundos, sql, desde, extra=()):
        guardado = _cache.get(clave)
        if not guardado or time.time() - guardado[0] >= segundos:
            params = _parametros_filtro(desde, dia, tipo, buscar, campana, op_grupos, op_operadores, op_sin) + list(extra)
            guardado = (time.time(), _ejecutar(client, sql, params))
            _cache[clave] = guardado
        return guardado[1]

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_hoy = pool.submit(leer, ("agentes_hoy", dia.isoformat()) + filtros, 180, _SQL_RITMO, dia)
        f_hist = pool.submit(leer, ("agentes_historia", dia.isoformat()) + filtros, 3600, _SQL_AGENTES_HISTORIA,
                             dia - timedelta(days=DIAS_HISTORIA_AGENTES),
                             [bigquery.ScalarQueryParameter("dia", "DATE", dia),
                              bigquery.ScalarQueryParameter("sabado", "BOOL", dia.weekday() == 5)])
        filas_hoy, historia = f_hoy.result(), f_hist.result()
    datos = calcular_agentes(filas_hoy[0] if filas_hoy else {}, historia, es_hoy)
    # "dia" lo pisa el resumen del día de calcular_agentes cuando hay llamadas: la fecha va en "fecha".
    return {"dia": dia.isoformat(), "fecha": dia.isoformat(), "ahora": _hhmm(ahora_min),
            "dia_sabado": dia.weekday() == 5, **datos}


# ─── Detalle de un minuto (gráfica minuto a minuto) ──────────────────────

_SQL_MINUTO = f"""
  SELECT b.CodCampanna AS campana_id,
    TRIM(REGEXP_REPLACE(ANY_VALUE(b.Nombre), r'\\s+', ' ')) AS nombre,
    ANY_VALUE(b.Tipo) AS tipo,
    IF(i.Contacto__c IS NULL, 'SIN', {_GRUPO_OPERACION_SQL.replace('Operado_Por__c', 'i.Operado_Por__c')}) AS grupo,
    IFNULL(i.Operado_Por__c, '') AS operador,
    COUNTIF(b.categoria != 'pendiente') AS marcados,
    COUNTIF(b.categoria = 'contestado') AS contestados,
    COUNTIF(b.categoria = 'maquina') AS maquina,
    COUNTIF(b.categoria = 'no_contesta') AS no_contesta
  FROM ({_base(", SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) AS momento")}) b
  LEFT JOIN (SELECT Contacto__c, ANY_VALUE(Operado_Por__c) AS Operado_Por__c
             FROM `{TABLA_INTRADIA}` GROUP BY Contacto__c) i ON i.Contacto__c = b.Info1
  WHERE b.momento IS NOT NULL AND FORMAT_DATETIME('%H:%M', b.momento) BETWEEN @min_desde AND @min_hasta
  GROUP BY 1, 4, 5"""


def detalle_minuto(client, desde: date, hasta: date, minuto: str, ventana: int = 1, tipo: str = "",
                   buscar: str = "", campana: str = "", operacion: str = "") -> dict:
    """
    De qué campañas y operaciones vienen los registros de un minuto del día
    (hora del último intento, sumando los días del periodo), con los mismos
    filtros del dashboard. ventana=15: los 15 minutos que terminan en ese minuto
    (la línea azul de la gráfica).
    """
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(minuto or "")):
        raise ValueError("Minuto inválido (HH:MM).")
    ventana = VENTANA_MINUTOS if int(ventana or 1) > 1 else 1
    h, m = map(int, minuto.split(":"))
    ini = max(0, h * 60 + m - ventana + 1)
    min_desde = f"{ini // 60:02d}:{ini % 60:02d}"
    op_grupos, op_operadores, op_sin, operacion = leer_operacion(operacion)
    tipo = tipo if tipo in TIPOS else ""
    buscar = normalizar_busqueda(buscar)
    campana = str(campana or "").strip()
    campana = campana if re.fullmatch(r"\d{1,20}", campana) else ""
    params = _parametros_filtro(desde, hasta, tipo, buscar, campana, op_grupos, op_operadores, op_sin) + [
        bigquery.ScalarQueryParameter("min_desde", "STRING", min_desde),
        bigquery.ScalarQueryParameter("min_hasta", "STRING", minuto),
    ]
    filas = _ejecutar(client, _SQL_MINUTO, params)

    def juntar(clave):
        grupos = {}
        for f in filas:
            k = clave(f)
            g = grupos.setdefault(k, {"marcados": 0, "contestados": 0, "maquina": 0, "no_contesta": 0})
            for c in ("marcados", "contestados", "maquina", "no_contesta"):
                g[c] += f[c] or 0
        salida = []
        for k, g in grupos.items():
            if not g["marcados"]:
                continue
            salida.append({**dict(k), **_con_porcentajes(g)})
        return sorted(salida, key=lambda x: -x["marcados"])

    campanas = juntar(lambda f: (("campana_id", f["campana_id"]), ("nombre", f["nombre"]), ("tipo", f["tipo"])))
    total = _con_porcentajes({c: sum(x[c] for x in campanas) for c in ("marcados", "contestados", "maquina", "no_contesta")})
    operadores = juntar(lambda f: (("grupo", f["grupo"]), ("operador", f["operador"])))
    grupos = juntar(lambda f: (("grupo", f["grupo"]),))
    for lista in (campanas, operadores, grupos):
        for x in lista:
            x["pct_del_minuto"] = _pct(x["marcados"], total["marcados"])
    return {"minuto": minuto, "desde_minuto": min_desde, "ventana": ventana, "operacion": operacion,
            "total": total, "campanas": campanas, "grupos": grupos, "operadores": operadores}


# ─── Excel de positivos (mismos filtros del dashboard) ───────────────────
# Una fila por registro de Campanas_Marcador con resultado positivo: la hoja
# "Positivos IVR" (campañas IVR, con su clase Escuchó / Interactuó) suma lo mismo
# que la tarjeta Positivos IVR y la hoja "Transferidos a agente" (Predictivo) lo
# mismo que Transferidos. Los datos del cliente son
# los de Campanas_intradia (foto actual), como la operación del dashboard.
# Un día completo trae unos 30.000 positivos y tarda ~90 s (bajar de BigQuery
# sin BigQuery Storage + escribir el Excel); por encima de MAX_FILAS_EXCEL_POSITIVOS
# se pide acotar el filtro.
MAX_FILAS_EXCEL_POSITIVOS = 50_000

# Positivo IVR en una campaña IVR o transferido en el Predictivo.
_ES_POSITIVO = """((Tipo IN UNNEST(@tipos_ivr) AND resultado IN UNNEST(@positivo_ivr))
      OR (IFNULL(Tipo, '') NOT IN UNNEST(@tipos_ivr) AND resultado = @transferido))"""

_SQL_POSITIVOS = f"""
  SELECT
    b.Fecha, b.FechaMod AS Fecha_Ultimo_Intento, b.CodCampanna AS Campana_ID,
    TRIM(REGEXP_REPLACE(IFNULL(b.Nombre, ''), r'\\s+', ' ')) AS Campana, b.Tipo,
    b.resultado AS Resultado, b.Info1 AS Contacto__c, i.NombreCompleto AS Nombre_Cliente,
    b.Telefono1 AS Telefono_Marcado, SAFE_CAST(b.conteo_llamadas AS INT64) AS Intentos,
    b.user AS Asesor, b.ColaDestino AS Cola_Destino,
    i.Operado_Por__c AS Operador,
    IF(i.Contacto__c IS NULL, 'Sin operación', {_GRUPO_OPERACION_SQL.replace('Operado_Por__c', 'i.Operado_Por__c')}) AS Grupo_Operacion,
    i.Entidad_principal, i.Saldo_Capital_cliente, i.Saldo_Total_cliente, i.Altura_mora, i.Dias_Mora,
    i.Mejor_Oferta, i.Mejor_Descuento, i.Mejor_cuota, i.Acuerdos_vigentes,
    i.Telefono_1, i.Telefono_2, i.Telefono_3, i.email_1, i.Ciudad,
    i.Fecha_Ultimo_contacto, i.Canal_Ult_Contacto,
    i.Fecha_ultima_gestion, i.Resultado_Principal__c_ultima_gestion AS Resultado_Ultima_Gestion,
    i.URL_Cliente__c
  FROM (SELECT * FROM {MARCADOR_SIN_REPETIDOS} WHERE {_FILTRO} AND {_ES_POSITIVO}) b
  LEFT JOIN (SELECT * FROM `{TABLA_INTRADIA}` WHERE Contacto__c IS NOT NULL
             QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c) = 1) i
    ON i.Contacto__c = b.Info1
  ORDER BY b.Fecha DESC, b.CodCampanna, b.FechaMod"""


def excel_positivos(client, desde: date, hasta: date, tipo: str = "", buscar: str = "",
                    campana: str = "", operacion: str = "") -> tuple:
    """
    Excel (bytes, nombre de archivo) con los positivos del filtro: hoja Resumen,
    Positivos IVR (con la acción sugerida) y Transferidos a agente.
    """
    import io
    import pandas as pd

    op_grupos, op_operadores, op_sin, operacion = leer_operacion(operacion)
    tipo = tipo if tipo in TIPOS else ""
    buscar = normalizar_busqueda(buscar)
    campana = str(campana or "").strip()
    campana = campana if re.fullmatch(r"\d{1,20}", campana) else ""
    params = _parametros_filtro(desde, hasta, tipo, buscar, campana, op_grupos, op_operadores, op_sin)
    contar = f"SELECT COUNT(*) AS n FROM {MARCADOR_SIN_REPETIDOS} WHERE {_FILTRO} AND {_ES_POSITIVO}"
    filas = _ejecutar(client, contar, params)[0]["n"]
    if filas > MAX_FILAS_EXCEL_POSITIVOS:
        miles = lambda n: f"{n:,}".replace(",", ".")
        raise ValueError(f"Con estos filtros hay {miles(filas)} positivos y la descarga admite hasta "
                         f"{miles(MAX_FILAS_EXCEL_POSITIVOS)}. Acorta las fechas o filtra por tipo, operación o campaña.")
    job = client.query(_SQL_POSITIVOS, job_config=bigquery.QueryJobConfig(query_parameters=params))
    df = job.result().to_dataframe()
    for columna in df.columns:  # Excel no acepta fechas con zona horaria
        if isinstance(df[columna].dtype, pd.DatetimeTZDtype):
            df[columna] = df[columna].dt.tz_localize(None)

    es_ivr = df["Tipo"].isin(TIPOS_IVR)
    ivr = df[es_ivr].copy()
    clase = [clase_positivo(r, t) for r, t in zip(ivr["Resultado"], ivr["Tipo"])]
    ivr.insert(ivr.columns.get_loc("Resultado") + 1, "Positivo", clase)
    ivr.insert(ivr.columns.get_loc("Positivo") + 1, "Accion_Sugerida", ivr["Positivo"].map(ACCION_POSITIVO))
    transferidos = df[~es_ivr]
    filtros = [("Desde", desde.isoformat()), ("Hasta", hasta.isoformat()), ("Tipo", tipo or "Todos"),
               ("Operación", operacion or "Todas"), ("Búsqueda", buscar or campana or "—")]
    conteos = [("Positivos IVR", len(ivr))]
    conteos += [(f"  {c}", int((ivr["Positivo"] == c).sum())) for c in (INTERACTUO, ESCUCHO)]
    conteos += [("Transferidos a agente", len(transferidos)),
                ("Contactos distintos (las dos hojas)", int(df["Contacto__c"].nunique()))]
    resumen = pd.DataFrame(filtros + [("", "")] + conteos, columns=["Dato", "Valor"])

    bio = io.BytesIO()
    with pd.ExcelWriter(bio, engine="openpyxl") as writer:
        resumen.to_excel(writer, sheet_name="Resumen", index=False)
        ivr.to_excel(writer, sheet_name="Positivos IVR", index=False)
        transferidos.to_excel(writer, sheet_name="Transferidos a agente", index=False)
        for hoja in writer.sheets.values():
            hoja.freeze_panes = "A2"
            for col in hoja.columns:
                largo = max((len(str(c.value)) for c in col[:200] if c.value is not None), default=8)
                hoja.column_dimensions[col[0].column_letter].width = min(max(largo + 2, 10), 45)
    sufijo = f"_{campana}" if campana else ""
    return bio.getvalue(), f"positivos_marcador_{desde.isoformat()}_a_{hasta.isoformat()}{sufijo}.xlsx"


def obtener_dashboard(client, desde: date, hasta: date, tipo: str = "", buscar: str = "",
                      campana: str = "", operacion: str = "") -> dict:
    """
    Datos del dashboard para el rango de fechas y, opcionalmente, el tipo de
    campaña, la operación (ver leer_operacion), una búsqueda (parte del ID o
    del nombre) o una campaña exacta.
    """
    op_grupos, op_operadores, op_sin, operacion = leer_operacion(operacion)
    tipo = tipo if tipo in TIPOS else ""
    buscar = normalizar_busqueda(buscar)
    campana = str(campana or "").strip()
    campana = campana if re.fullmatch(r"\d{1,20}", campana) else ""
    clave = (desde.isoformat(), hasta.isoformat(), tipo, buscar, campana, operacion)
    guardado = _cache.get(clave)
    if guardado and time.time() - guardado[0] < CACHE_SEGUNDOS:
        return guardado[1]

    params = _parametros_filtro(desde, hasta, tipo, buscar, campana, op_grupos, op_operadores, op_sin)
    with ThreadPoolExecutor(max_workers=len(CONSULTAS) + 1) as pool:
        futuros = {nombre: pool.submit(_ejecutar, client, sql, params) for nombre, sql in CONSULTAS.items()}
        futuro_ops = pool.submit(listar_operaciones, client, desde, hasta, tipo)
        datos = {nombre: futuro.result() for nombre, futuro in futuros.items()}
        operaciones = futuro_ops.result()

    campanas = [_con_porcentajes(c) for c in datos["campanas"]]
    # Con filtro de operación, TotalBase/Pendientes son de toda la campaña (todas
    # las operaciones): la base pasa a ser solo los registros de esa operación.
    if operacion:
        for c in campanas:
            c["base"] = c.get("filas") or 0
            c["pendientes"] = (c.get("filas") or 0) - (c.get("marcados") or 0)
    for c in campanas:
        base = _base_campana(c)
        # La columna Base muestra la misma base de los cálculos y del total: si
        # TotalBase de EstaQ es menor que los registros, quedaba Base < Marcados.
        c["base"] = base
        c["avance"] = _pct(base - (c.get("pendientes") or 0), base)
        # Sin marcar = base − marcados: cuadra con el embudo (la columna Pendientes
        # de EstaQ es otra foto y no coincide con las filas).
        c["sin_marcar"] = base - (c.get("marcados") or 0)
        c["pct_gestionado"] = _pct(c.get("marcados") or 0, base)
        c["llamadas_por_registro"] = round(c["llamadas"] / c["marcados"], 2) if c["marcados"] else 0
    campanas.sort(key=lambda c: (c.get("fecha") or "", c["marcados"]), reverse=True)
    total, por_tipo = armar_resumen(campanas)
    # Cada campaña se compara con el promedio de su tipo (ver clasificar_campanas)
    # en el periodo SIN la búsqueda (con la misma operación): si no, una campaña
    # buscada sola se compararía consigo misma. La consulta sin búsqueda queda en caché.
    filtrado = bool(buscar or campana)
    referencia = obtener_dashboard(client, desde, hasta, tipo, operacion=operacion) if filtrado else None
    ref_total = referencia["total"] if referencia else total
    ref_por_tipo = referencia["por_tipo"] if referencia else por_tipo
    promedio = ref_total["pct_contacto"]
    for c in campanas:
        c["promedio_tipo"] = ref_por_tipo.get(c.get("tipo") or "(sin tipo)", ref_total)["pct_contacto"]
        c["recomendacion"] = recomendar_campana(c, c["promedio_tipo"])

    dias = [_con_porcentajes(d) for d in datos["dias"]]
    horas = [_con_porcentajes(h) for h in datos["horas"]]
    intentos = [_con_porcentajes(i) for i in datos["intentos"]]
    clasificacion = clasificar_campanas(campanas, promedio)
    analisis_horas = analizar_horas(horas, total["marcados"])
    analisis_intentos = analizar_intentos(intentos)
    positivos = analizar_positivos(total)

    resultado = {
        "desde": desde.isoformat(),
        "hasta": hasta.isoformat(),
        "tipo": tipo,
        "buscar": buscar,
        "campana": campana,
        "operacion": operacion,
        "operaciones": operaciones,
        # Hora del último registro de llamada (FechaMod de lo ya marcado) con los filtros.
        "ultima_llamada": (datos["ultima_llamada"][0] or {}).get("momento") if datos["ultima_llamada"] else None,
        "total": total,
        "por_tipo": por_tipo,
        "dias": dias,
        "resultados": datos["resultados"],
        "horas": horas,
        "intentos": intentos,
        "minutos": analizar_minutos(datos["minutos"]),
        "destacadas": campanas_destacadas(campanas),
        "campanas": campanas,
        "causa_principal": causa_principal(total) if total["marcados"] else None,
        "clasificacion": clasificacion,
        "analisis_horas": analisis_horas,
        "analisis_intentos": analisis_intentos,
        "positivos": positivos,
        "insights": generar_insights(total, clasificacion, analisis_horas, analisis_intentos, positivos),
        "semaforos": semaforos(total, por_tipo, dias, clasificacion, analisis_horas, analisis_intentos),
        "validacion": (validar_totales(total, por_tipo, dias, horas, intentos, datos["minutos"])
                       + validar_clasificacion(clasificacion, campanas, total)),
        "reglas": {
            "min_marcados": MIN_MARCADOS_DECISION, "umbral_puntos": UMBRAL_PUNTOS,
            "max_por_grupo": MAX_POR_GRUPO,
            # Promedios de referencia (por tipo, en el periodo sin la búsqueda).
            "promedios_tipo": {t: v["pct_contacto"] for t, v in ref_por_tipo.items()},
            "referencia_sin_busqueda": filtrado,
            # Umbrales del semáforo: la pantalla colorea cada tarjeta con ellos.
            "semaforo": SEMAFORO,
        },
        "generado": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    _cache[clave] = (time.time(), resultado)
    return resultado
