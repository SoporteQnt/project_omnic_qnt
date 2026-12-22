"""
Programaciones › Centro de control (bcrodriguez 22/12/2026): en una sola vista lo de HOY de
programaciones (Robot, Marcador, SMS, Email) y puentes, por operación y operador.

Los datos vienen de lo que ya existe (/api/programaciones/general y /api/ivr/puente); aquí solo
se decide a qué operación y operador pertenece cada uno, porque ninguna de las dos tablas lo guarda:
  1. los operadores escritos en la consulta ('QNT_JUD', 'MANTENIMIENTO-ESP-QNT'…), con la misma
     regla de operación de todo Omnic (informe_marcador.operacion, se recibe como parámetro);
  2. en los puentes: el flujo de Performance que lo activó (flujos_seguimiento.operacion) y las
     claves de sus rutas (RBK, DIGITAL, AVALOGIC…);
  3. palabras del nombre (MAN, JUD, RBK, SAT, DIGITAL, RECAUDO).
Lo que no se puede deducir queda en OTROS con adivinada=False y sin operador. Es una ayuda para
mirar: nunca decide qué se carga ni a quién.

Reglas puras: sin Flask, sin base de datos, sin red (tests/test_centro_control.py).
"""
import re

OPERACIONES = ("DIGITAL", "SATELITES", "MANTENIMIENTO", "RBK", "JURIDICO", "RECAUDO", "OTROS")

# Palabras del nombre / claves de rutas → operación (en orden: la primera que aparece gana el empate).
_PALABRAS = (
    (re.compile(r"\bMAN(T|TENIMIENTO)?\b|MANTENIMIENTO"), "MANTENIMIENTO"),
    (re.compile(r"\bJUD\b|JUR[IÍ]DIC|QNT_JUD"), "JURIDICO"),
    (re.compile(r"\bRBK|QNT_RBK|REBANCA"), "RBK"),
    (re.compile(r"\bSAT(S|ELITES?|ÉLITES?)?\b|SAT[EÉ]LITE|QNT_COBRO|AVALOGIC|\bCYC\b|\bAYS\b"), "SATELITES"),
    (re.compile(r"DIGITAL"), "DIGITAL"),
    (re.compile(r"RECAUDO"), "RECAUDO"),
)
# Literales de la consulta que pueden ser un operador: 'QNT_JUD', 'MANTENIMIENTO-ESP-QNT', 'CYC'…
_LITERAL = re.compile(r"'([A-Za-z0-9][A-Za-z0-9 _-]{1,40})'")
_FLUJO = re.compile(r"^\s*FLUJO\s+#?(\d+)\b", re.I)
_ALIAS_OPERACION = {"OTRA": "OTROS", "OTRAS": "OTROS", "SATÉLITES": "SATELITES", "JURÍDICO": "JURIDICO",
                    "MAN": "MANTENIMIENTO", "JUD": "JURIDICO", "SAT": "SATELITES"}


def normalizar_operacion(texto):
    """'Jurídico' / 'OTRA' / 'sat' → la operación de OPERACIONES ('' si no es ninguna)."""
    t = str(texto or "").strip().upper()
    t = _ALIAS_OPERACION.get(t, t)
    return t if t in OPERACIONES else ""


def _unicos(valores):
    vistos = []
    for v in valores:
        if v and v not in vistos:
            vistos.append(v)
    return vistos


def operaciones_por_palabras(texto):
    """Operaciones nombradas en un texto libre (nombre de la programación, clave de una ruta)."""
    t = str(texto or "").upper()
    return _unicos(op for patron, op in _PALABRAS if patron.search(t))


def operadores_en_consulta(sql, operacion_de):
    """
    [(operador, operación)] de los literales de la consulta que son operadores conocidos.
    operacion_de(operador) es informe_marcador.operacion: lo que devuelve OTROS no es operador
    (puede ser cualquier texto: 'CLIENTE CONTACTADO', '2026-12-01'…) y se descarta.
    """
    pares = []
    for lit in _LITERAL.findall(str(sql or "")):
        o = lit.strip().upper()
        op = operacion_de(o)
        if op and op != "OTROS" and (o, op) not in pares:
            pares.append((o, op))
    return pares


def asignar(texto_nombre, sql, operacion_de, extras=()):
    """
    {operaciones: [..], operadores: {operación: [operadores]}, adivinada: bool}.
    extras: operaciones ya sabidas por otra vía (flujo del puente, claves de las rutas), van primero.
    """
    pares = operadores_en_consulta(sql, operacion_de)
    ops = _unicos([normalizar_operacion(e) for e in extras]
                  + [op for _, op in pares]
                  + operaciones_por_palabras(texto_nombre))
    operadores = {}
    for o, op in pares:
        operadores.setdefault(op, []).append(o)
    if not ops:
        return {"operaciones": ["OTROS"], "operadores": {}, "adivinada": False}
    return {"operaciones": ops, "operadores": operadores, "adivinada": True}


def operacion_de_flujo(nombre_puente, puente_id, propia, flujos):
    """
    Operación del flujo de Performance al que pertenece un puente ('' si no se sabe).
    flujos: [{id, operacion, puentes: [ids de puentes de ESTE PC]}]. El id solo sirve para los
    puentes de este PC (los de otro PC tienen sus propios ids); el «Flujo N» del nombre, para todos.
    """
    for f in flujos or ():
        if propia and puente_id is not None and str(puente_id) in {str(x) for x in f.get("puentes") or ()}:
            return normalizar_operacion(f.get("operacion"))
    m = _FLUJO.match(str(nombre_puente or ""))
    if m:
        for f in flujos or ():
            if str(f.get("id")) == m.group(1):
                return normalizar_operacion(f.get("operacion"))
    return ""


def anotar_programacion(p, operacion_de, flujos=()):
    """Agrega operaciones/operadores/adivinada a una fila de /api/programaciones/general
    (las que nacen de un flujo se llaman «FLUJO N …»: van con la operación de ese flujo)."""
    nombre = " ".join(str(p.get(k) or "") for k in ("nombre", "destino", "mensaje"))
    extras = [operacion_de_flujo(p.get("nombre"), None, False, flujos)]
    p.update(asignar(nombre, p.get("consulta"), operacion_de, extras))
    return p


def anotar_puente(p, operacion_de, flujos):
    """Agrega operaciones/operadores/adivinada a un puente de /api/ivr/puente."""
    extras = [operacion_de_flujo(p.get("nombre"), p.get("id"), p.get("propia"), flujos)]
    for r in p.get("rutas") or ():
        extras += operaciones_por_palabras(r.get("clave"))
        op = operacion_de(str(r.get("clave") or "").upper())
        if op and op != "OTROS":
            extras.append(op)
    nombre = " ".join(str(p.get(k) or "") for k in ("nombre", "origen_nombre", "destino_texto"))
    p.update(asignar(nombre, p.get("consulta_sql"), operacion_de, extras))
    return p
