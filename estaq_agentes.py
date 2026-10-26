"""
estaq_agentes.py — Tiempos de los agentes en EstaQ (Performance → Agentes).

Fuente: EstaQ › Agentes › "Hora de Conexion y Desconexion"
(informeLoginConexion.php, botón "Ver Datos"). Solo lectura: abre la página,
pide un día y lee la tabla; no cambia nada en EstaQ. El informe es de UN día
(no tiene rango), así que un mes = un pedido por día.

Columnas (las de EstaQ, una fila por agente y día):
  Fecha, Agente (usuario EstaQ, p. ej. Bertha.Daza), Extension, Turno,
  Hora Entrada, Hora Salida ("En Linea" si sigue conectado), Duracion Turno,
  Duracion Pausas, Pausas Laboradas, # Llamada Salida, # Ans, Primera/Ultima
  Llamada Salida, Tiempo Llamadas Salida, Hablado Salida, # Llamadas Cola de
  Entrada, Primera/Ultima Llamada Cola, Hablado Cola Entada, Tiempo Total
  Hablado, # Chat, Tiempo en chats, Tiempo Muerto, % Ocupacion.

Cómo calcula EstaQ (comprobado fila por fila con el 01/09/2026):
  Tiempo Total Hablado = Tiempo Llamadas Salida + Hablado Cola Entada
  Tiempo Muerto        = Duracion Turno − Duracion Pausas − Total Hablado − Tiempo en chats
                         (0 si da negativo: 22 de 1.797 filas de septiembre)
  % Ocupacion          = (Total Hablado + Tiempo en chats) ÷ Duracion Turno, tope 100 %,
                         redondeado hacia arriba en ,5 (56,5 → 57)
  KPI "Ocupacion Promedio" = promedio simple del % de cada agente del día (sin
                         redondear, con el tope); igual en los 23 días de septiembre.
Para un periodo se suman los segundos de cada día (ocupado con tope en el turno
del día) y se recalcula con la misma fórmula; el promedio como EstaQ es el de
las filas agente × día.

Cada día leído se guarda en cache/estaq_agentes/AAAA-MM-DD.json (un día
cerrado no cambia; hoy se vuelve a leer). Nada se escribe en BigQuery.

Cruce con SalesForce (User_RBK__c): EstaQ solo da "Nombre.Apellido"; se busca
el usuario cuyo nombre empieza por ese Nombre y contiene ese Apellido. Si hay
varios, se prefiere el que tuvo gestiones o llamadas en el periodo; si sigue
habiendo más de uno, NO se cruza (se muestra aparte) para no inventar.
CRUCES_MANUALES fija los casos que el nombre no resuelve.

Sin Flask: lo de EstaQ va en leer_dia/descargar; lo demás recibe datos.
CLI: python estaq_agentes.py descargar 2026-09   |   python estaq_agentes.py ver 2026-09-01 Bertha.Daza
"""

import json
import os
import re
import sys
import time
import unicodedata
from datetime import date, datetime, timedelta

PAGINA = "informeLoginConexion.php"
CARPETA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache", "estaq_agentes")

COLUMNAS = ("fecha", "agente", "extension", "turno", "hora_entrada", "hora_salida", "duracion_turno",
            "duracion_pausas", "pausas_laboradas", "llamadas_salida", "ans", "primera_salida",
            "ultima_salida", "tiempo_salida", "hablado_salida", "llamadas_cola", "primera_cola",
            "ultima_cola", "hablado_cola", "hablado_total", "chats", "tiempo_chat", "tiempo_muerto",
            "ocupacion")
TITULOS = ("Fecha", "Agente", "Extension", "Turno", "Hora Entrada", "Hora Salida", "Duracion Turno",
           "Duracion Pausas", "Pausas Laboradas", "# Llamada Salida", "# Ans", "Primera Llamada Salida",
           "Ultima Llamada Salida", "Tiempo Llamadas Salida", "Hablado Salida", "# Llamadas Cola de Entrada",
           "Primera Llamada Cola", "Ultima Llamada Cola", "Hablado Cola Entada", "Tiempo Total Hablado",
           "# Chat", "Tiempo en chats", "Tiempo Muerto", "% Ocupacion")
TIEMPOS = ("duracion_turno", "duracion_pausas", "tiempo_salida", "hablado_salida", "hablado_cola",
           "hablado_total", "tiempo_chat", "tiempo_muerto")
CONTEOS = ("llamadas_salida", "ans", "llamadas_cola", "chats")

# Usuarios de prueba de EstaQ: no son agentes.
USUARIOS_PRUEBA = ("PRUEBA.",)
# Usuario EstaQ (tal cual) → Id de User_RBK__c, para los que el nombre no resuelve.
CRUCES_MANUALES = {}

# Umbrales de la pestaña (fracción del turno). Septiembre 2026, agentes con 20 h
# o más de turno: ocupación p10 17 % / mediana 31 %; tiempo muerto mediana 39 %,
# p90 59 %; pausas mediana 26 %, p90 40 % (las pausas incluyen almuerzo).
OCUPACION_BAJA = 0.20      # menos de esto hablando/chateando → alerta
MUERTO_ALTO = 0.60         # más de esto del turno sin hablar ni chatear ni en pausa → alerta
PAUSAS_ALTAS = 0.40        # pausas por encima de esto del turno → alerta


# ---------------------------------------------------------------- utilidades

def a_segundos(texto):
    """'1:57:46' / '00:00:00' → segundos; vacío → 0."""
    t = str(texto or "").strip()
    m = re.fullmatch(r"(\d+):(\d{1,2}):(\d{1,2})", t)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) if m else 0


def a_hms(seg) -> str:
    seg = int(round(seg or 0))
    return f"{seg // 3600}:{seg % 3600 // 60:02d}:{seg % 60:02d}"


def _entero(texto) -> int:
    t = re.sub(r"[^\d]", "", str(texto or ""))
    return int(t) if t else 0


def _norm(texto) -> str:
    s = unicodedata.normalize("NFD", str(texto or "").upper())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return " ".join(re.sub(r"[^A-Z ]", " ", s).split())


def es_prueba(usuario: str) -> bool:
    return str(usuario or "").upper().startswith(USUARIOS_PRUEBA)


# ------------------------------------------------------------------ lectura

def fila_desde_celdas(celdas: list):
    """Una fila de la tabla (textos de las 24 celdas) → dict con los textos de
    EstaQ y los tiempos/conteos en número."""
    if len(celdas) != len(COLUMNAS):
        return None
    f = dict(zip(COLUMNAS, celdas))
    for k in TIEMPOS:
        f[k + "_seg"] = a_segundos(f[k])
    for k in CONTEOS:
        f[k + "_n"] = _entero(f[k])
    # Ocupado con el tope de EstaQ (nunca más que el turno).
    f["ocupado_seg"] = min(f["hablado_total_seg"] + f["tiempo_chat_seg"], f["duracion_turno_seg"])
    return f


def kpi_desde_texto(bloque: str) -> dict:
    """KPI que EstaQ pinta arriba (Agentes, Llamadas de Salida, Chats, Ocupacion Promedio)."""
    kpi = {}
    for clave, patron in (("agentes", r"Agentes ([\d.,]+)"), ("llamadas_salida", r"Llamadas de Salida ([\d.,]+)"),
                          ("chats", r"Chats ([\d.,]+)"), ("ocupacion", r"Ocupacion Promedio ([\d.,]+)%")):
        m = re.search(patron, bloque)
        if m:
            kpi[clave] = float(m.group(1).replace(",", "")) if clave == "ocupacion" else _entero(m.group(1))
    return kpi


def parsear_informe(html: str) -> dict:
    """Filas de la tabla y los KPI de arriba de la página."""
    if 'id="projectSpreadsheet"' not in html:
        raise ValueError("La página no trae la tabla del informe (¿sesión cortada?).")
    cuerpo = html[html.find("<tbody>"):html.find("</tbody>")]
    filas = []
    for tr in re.split(r"(?i)<tr[^>]*>", cuerpo)[1:]:
        f = fila_desde_celdas([re.sub(r"<[^>]+>", "", c).replace("&nbsp;", " ").strip()
                               for c in re.split(r"(?i)<td[^>]*>", tr)[1:]])
        if f:
            filas.append(f)
    bloque = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ",
                    html[html.find("KPI de Gestion"):html.find("% Ocupacion por Agente")]))
    return {"filas": filas, "kpi": kpi_desde_texto(bloque)}


def leer_dia(cliente, fecha: str, intentos: int = 5) -> dict:
    """Un día del informe desde EstaQ (cliente = EstaqClient). Si la sesión se
    corta (otro login con el mismo usuario), espera y vuelve a entrar."""
    from services.estaq_service import decodificar_pagina
    ultimo = None
    for _ in range(intentos):
        try:
            if not cliente.logged_in:
                cliente.login()
            h = decodificar_pagina(cliente.session.get(cliente._url(PAGINA), timeout=90).content)
            m = re.search(r'name="csrf_token" value="([^"]+)"', h)
            if not m:
                raise ValueError("sin formulario (sesión cortada)")
            r = cliente.session.post(cliente._url(PAGINA), timeout=180, headers={"Referer": cliente._url(PAGINA)},
                                     data={"csrf_token": m.group(1), "Fecha": fecha, "Area": "", "Area2": "",
                                           "Agente": "", "TMuerto": "30", "Directas": "No", "TiempoLogeado": ""})
            datos = parsear_informe(decodificar_pagina(r.content))
            datos.update({"fecha": fecha, "leido": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
            return datos
        except Exception as e:  # sesión cortada o EstaQ lento: reintentar
            ultimo = e
            cliente.logged_in = False
            time.sleep(20)
    raise RuntimeError(f"EstaQ no devolvió el informe de agentes del {fecha}: {ultimo}")


def _archivo(fecha: str) -> str:
    return os.path.join(CARPETA, f"{fecha}.json")


def guardado(fecha: str):
    try:
        with open(_archivo(fecha), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def descargar(desde: date, hasta: date, hoy: date = None, cliente=None, log=print) -> list:
    """Lee de EstaQ los días [desde, hasta] que no estén guardados (hoy siempre
    se relee) y los guarda. Devuelve las fechas leídas."""
    from services.estaq_service import EstaqClient, SESION_UNICA
    hoy = hoy or date.today()
    os.makedirs(CARPETA, exist_ok=True)
    leidos = []
    with SESION_UNICA:   # no cortar una carga del aplicativo en este proceso
        cliente = cliente or EstaqClient()
        d = desde
        while d <= hasta:
            f = d.isoformat()
            if d < hoy and guardado(f) is not None:
                d += timedelta(days=1)
                continue
            datos = leer_dia(cliente, f)
            with open(_archivo(f), "w", encoding="utf-8") as fh:
                json.dump(datos, fh, ensure_ascii=False)
            leidos.append(f)
            log(f"EstaQ agentes {f}: {len(datos['filas'])} filas · {datos['kpi']}")
            d += timedelta(days=1)
    return leidos


def dias_guardados(desde: date, hasta_excl: date) -> dict:
    """{fecha: datos} de los días del rango que ya están guardados."""
    out, d = {}, desde
    while d < hasta_excl:
        g = guardado(d.isoformat())
        if g is not None:
            out[d.isoformat()] = g
        d += timedelta(days=1)
    return out


# ------------------------------------------------------------------ cálculo

def _vacio() -> dict:
    return {**{k + "_seg": 0 for k in TIEMPOS}, **{k + "_n": 0 for k in CONTEOS}, "ocupado_seg": 0, "dias": 0}


def pct_estaq(fila: dict) -> float:
    """% Ocupacion de una fila como EstaQ, sin redondear (0-100)."""
    t = fila["duracion_turno_seg"]
    return min(100.0, (fila["hablado_total_seg"] + fila["tiempo_chat_seg"]) / t * 100) if t else 0.0


def tasas(x: dict) -> dict:
    """Indicadores de tiempo con la fórmula de EstaQ, sobre segundos sumados."""
    turno = x["duracion_turno_seg"]
    return {
        "ocupacion": x["ocupado_seg"] / turno if turno else None,
        "pct_muerto": x["tiempo_muerto_seg"] / turno if turno else None,
        "pct_pausas": x["duracion_pausas_seg"] / turno if turno else None,
        "pct_chat": x["tiempo_chat_seg"] / turno if turno else None,
        "contestadas_salida": x["ans_n"] / x["llamadas_salida_n"] if x["llamadas_salida_n"] else None,
        "turno_dia_seg": turno / x["dias"] if x["dias"] else None,
    }


def por_agente(dias: dict) -> dict:
    """Usuario EstaQ → tiempos sumados del periodo (+ días con turno)."""
    out = {}
    for f in sorted(dias):
        vistos = set()
        for fila in dias[f]["filas"]:
            u = fila["agente"]
            if es_prueba(u):
                continue
            a = out.setdefault(u, {"usuario": u, "extensiones": set(), **_vacio()})
            for k in TIEMPOS:
                a[k + "_seg"] += fila[k + "_seg"]
            for k in CONTEOS:
                a[k + "_n"] += fila[k + "_n"]
            a["ocupado_seg"] += fila["ocupado_seg"]
            if fila["extension"]:
                a["extensiones"].add(fila["extension"])
            if u not in vistos:
                a["dias"] += 1
                vistos.add(u)
    for a in out.values():
        a["extensiones"] = sorted(a["extensiones"])
        a.update(tasas(a))
    return out


def filas_por_agente(dias: dict) -> dict:
    """Usuario EstaQ → sus filas día a día con los textos tal cual los muestra EstaQ."""
    out = {}
    for f in sorted(dias):
        for fila in dias[f]["filas"]:
            if not es_prueba(fila["agente"]):
                out.setdefault(fila["agente"], []).append({c: fila[c] for c in COLUMNAS})
    return out


def kpis(dias: dict) -> dict:
    """Totales del periodo como los KPI de EstaQ (sin usuarios de prueba) y el
    promedio por día de los KPI que EstaQ mostró."""
    ag = por_agente(dias)
    tot = _vacio()
    for a in ag.values():
        for k in tot:
            if k != "dias":
                tot[k] += a[k]
    tot["dias"] = len(dias)
    pcts = [pct_estaq(f) for d in dias.values() for f in d["filas"] if not es_prueba(f["agente"])]
    con_turno = [d for d in dias.values() if d["filas"]]
    return {
        **tot, **tasas(tot), "agentes": len(ag), "dias_con_datos": len(con_turno),
        "agentes_dia": sum(len(d["filas"]) for d in con_turno) / len(con_turno) if con_turno else None,
        # Como el KPI de EstaQ, pero sobre todas las filas agente × día del periodo.
        "ocupacion_promedio": sum(pcts) / len(pcts) / 100 if pcts else None,
    }


def cruzar(usuarios_estaq, nombres: dict, con_actividad=frozenset()) -> dict:
    """Usuario EstaQ → {"id": Id | None, "motivo": texto}. nombres = Id →
    nombres conocidos de ese usuario (Name, Nombres__c + Apellidos__c de
    User_RBK__c y Agente de Campanas_Marcador: a veces solo uno trae el apellido
    que usa EstaQ); con_actividad = Ids con gestiones o llamadas en el periodo."""
    palabras = {i: [_norm(n).split() for n in ns if n] for i, ns in nombres.items()}
    out = {}
    for ue in usuarios_estaq:
        if ue in CRUCES_MANUALES:
            out[ue] = {"id": CRUCES_MANUALES[ue], "motivo": "manual"}
            continue
        partes = _norm(ue.replace(".", " ")).split()
        if len(partes) < 2:
            out[ue] = {"id": None, "motivo": "usuario sin apellido"}
            continue
        nombre, apellido = partes[0], partes[-1]
        cand = [i for i, lista in palabras.items()
                if any(ps and ps[0] == nombre and apellido in ps[1:] for ps in lista)]
        activos = [i for i in cand if i in con_actividad]
        elegidos = activos or cand
        if len(elegidos) == 1:
            out[ue] = {"id": elegidos[0], "motivo": "nombre"}
        elif not elegidos:
            out[ue] = {"id": None, "motivo": "no hay usuario de SalesForce con ese nombre"}
        else:
            out[ue] = {"id": None, "motivo": f"{len(elegidos)} usuarios de SalesForce con ese nombre"}
    return out


# ----------------------------------------------------------------------- CLI

def _cli(args):
    if len(args) >= 2 and args[0] == "descargar":
        a, m = map(int, args[1].split("-"))
        desde = date(a, m, 1)
        hasta = (date(a + m // 12, m % 12 + 1, 1) - timedelta(days=1))
        hoy = date.today()
        descargar(desde, min(hasta, hoy), hoy)
    elif len(args) >= 2 and args[0] == "ver":
        g = guardado(args[1])
        if g is None:
            print("Día no guardado; primero: python estaq_agentes.py descargar AAAA-MM")
            return
        for f in g["filas"]:
            if len(args) < 3 or f["agente"].lower() == args[2].lower():
                print("\t".join(f[c] for c in COLUMNAS))
        print(g["kpi"])
    else:
        print(__doc__)


if __name__ == "__main__":
    _cli(sys.argv[1:])
