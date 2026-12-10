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

Cruce con SalesForce (User_RBK__c), ver cruzar(): primero el Id y el nombre
completo que EstaQ guarda de cada usuario (Tablas_Reporteria.Agentes_pausas),
siempre que coincidan con SalesForce; si no, el usuario "Nombre.Apellido". Si
hay dudas NO se cruza (se muestra aparte) para no inventar. CRUCES_MANUALES
fija los casos que no se resuelven solos.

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
from functools import lru_cache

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
    return _norm_texto(str(texto or ""))


# El cruce compara los mismos nombres cientos de miles de veces (hoy 28/10/2026: 1,36 M
# llamadas, 70 s de la página): cada texto se normaliza una sola vez.
@lru_cache(maxsize=200_000)
def _norm_texto(texto: str) -> str:
    s = unicodedata.normalize("NFD", texto.upper())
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
    return corregir_tiempos(f)


def corregir_tiempos(f: dict) -> dict:
    """EstaQ a veces trae una fila imposible: turno negativo y pausas de cientos
    de miles de horas (02/10/2026 Alejandro.Bejarano: turno "-3:50:31", pausas
    "497492:07:28"; 16/06 angela.rabe 4,4 M de horas), que en un mes daban
    "323,9 h en pausas por cada 10 h de turno". Las pausas y el tiempo muerto
    nunca pasan del turno (el turno negativo queda en 0). Los textos de EstaQ y
    su % de ocupación no se tocan."""
    turno = max(0, f.get("duracion_turno_seg") or 0)
    for k in ("duracion_pausas_seg", "tiempo_muerto_seg"):
        if (f.get(k) or 0) > turno:
            f[k] = turno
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
            d = json.load(f)
    except (OSError, ValueError):
        return None
    for fila in d.get("filas", []):   # los días guardados antes del arreglo traen los segundos sin corregir
        corregir_tiempos(fila)
    return d


def completo(fecha: str) -> bool:
    """El día está guardado y se leyó después de terminar. Si el aplicativo se
    apagó a media jornada (27/10/2026: última lectura 16:56, 8.152 llamadas
    contra 9.040 de EstaQ al cierre), el día queda a medias y se vuelve a leer."""
    g = guardado(fecha)
    return g is not None and str(g.get("leido", ""))[:10] > fecha


def descargar(desde: date, hasta: date, hoy: date = None, cliente=None, log=print, candado=True, intentos=5) -> list:
    """Lee de EstaQ los días [desde, hasta] que no estén guardados (hoy siempre
    se relee) y los guarda. Devuelve las fechas leídas. candado=False cuando
    quien llama ya tiene SESION_UNICA (actualizar_hoy)."""
    from contextlib import nullcontext
    from services.estaq_service import EstaqClient, SESION_UNICA
    hoy = hoy or date.today()
    os.makedirs(CARPETA, exist_ok=True)
    leidos = []
    with (SESION_UNICA if candado else nullcontext()):   # no cortar una carga del aplicativo en este proceso
        cliente = cliente or EstaqClient()
        d = desde
        while d <= hasta:
            f = d.isoformat()
            if d < hoy and completo(f):
                d += timedelta(days=1)
                continue
            datos = leer_dia(cliente, f, intentos)
            with open(_archivo(f), "w", encoding="utf-8") as fh:
                json.dump(datos, fh, ensure_ascii=False)
            leidos.append(f)
            log(f"EstaQ agentes {f}: {len(datos['filas'])} filas · {datos['kpi']}")
            d += timedelta(days=1)
    return leidos


def actualizar_hoy(hoy: date, log=print, espera: float = 0) -> bool:
    """Relee el informe de hoy y la foto en vivo (job del aplicativo cada 2 min
    en horario), con la misma sesión. Si otra parte del aplicativo está usando
    EstaQ (carga, avisos, En vivo) se salta el turno: EstaQ deja una sola sesión
    por usuario."""
    from services.estaq_service import EstaqClient, SESION_UNICA
    # espera > 0 (botón "Actualizar EstaQ"): espera esos segundos a que se desocupe la sesión
    # única en vez de saltar el turno; nunca corta una carga, la espera.
    if not (SESION_UNICA.acquire(timeout=espera) if espera else SESION_UNICA.acquire(blocking=False)):
        return False
    try:
        cliente = EstaqClient()
        descargar(hoy, hoy, hoy, cliente=cliente, log=log, candado=False)
        try:
            datos = leer_en_vivo(cliente)
            with open(os.path.join(CARPETA, ARCHIVO_EN_VIVO), "w", encoding="utf-8") as fh:
                json.dump(datos, fh, ensure_ascii=False)
            guardar_campanas(hoy, datos)
        except Exception as e:   # la foto en vivo es un extra: no tumba el informe del día
            log(f"EstaQ en vivo: no se pudo leer ({e})")
        if not _colas_al_dia(hoy):
            try:   # colas (skills) de cada agente: foto del día, cada 30 min con la misma sesión
                colas = leer_colas(cliente)
                with open(_archivo_colas(hoy.isoformat()), "w", encoding="utf-8") as fh:
                    json.dump(colas, fh, ensure_ascii=False)
            except Exception as e:
                log(f"EstaQ colas: no se pudieron leer ({e})")
        return True
    finally:
        SESION_UNICA.release()


# ------------------------------------------------------------- colas (skills)

# EstaQ › Configuración de colas (ConfiguracionColas.php): cada cola (skill) con su
# prioridad y los usuarios de EstaQ asignados, cada uno con su prioridad (P:n). La
# página también tiene formularios para ELIMINAR colas y agentes: aquí solo se lee
# con GET, nunca se envía nada. EstaQ solo muestra la configuración de AHORA (no
# guarda historia), así que se guarda una foto por día (colas_<día>.json, la última
# lectura del día): un día pasado muestra los skills que tenía ese día. Antes del
# 28/10/2026 no hay fotos.
PAGINA_COLAS = "ConfiguracionColas.php"
LEER_COLAS_CADA = 30 * 60   # la configuración cambia poco: se relee cada 30 min


def parsear_colas(pagina: str) -> list:
    """[{"cola": "9042", "nombre": "QNT COBRO 2", "prioridad": 0, "agentes": [{"usuario", "prioridad"}]}]."""
    import html as _html
    colas = []
    for bloque in re.split(r'(?i)<div class="accordion-item">', pagina)[1:]:
        m = re.search(r"(\d{3,6})\s*-\s*([^|<]+?)\s*\|\s*Prioridad:\s*(-?\d+)", _html.unescape(bloque))
        if not m:
            continue
        agentes = [{"usuario": u, "prioridad": int(p)} for u, p in re.findall(
            r'name="agentesEliminar\[\]"\s+value="([^"]+)".*?\(P:\s*(-?\d+)\)', bloque, re.S)]
        colas.append({"cola": m.group(1), "nombre": " ".join(m.group(2).split()), "prioridad": int(m.group(3)),
                      "agentes": agentes})
    return colas


def leer_colas(cliente) -> dict:
    colas = parsear_colas(_decodificar(cliente.session.get(cliente._url(PAGINA_COLAS), timeout=90).content))
    if not colas:
        raise ValueError("la página de colas no trajo colas (¿sesión cortada?)")
    return {"colas": colas, "leido": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}


def _decodificar(contenido: bytes) -> str:
    from services.estaq_service import decodificar_pagina
    return decodificar_pagina(contenido)


def _archivo_colas(fecha: str) -> str:
    return os.path.join(CARPETA, f"colas_{fecha}.json")


def colas_dia(fecha: str) -> dict:
    """Foto de las colas de un día ({} si ese día no se tomó)."""
    try:
        with open(_archivo_colas(fecha), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def colas_rango(desde: date, hasta_excl: date) -> dict:
    """Skills de los días del rango que tienen foto: {"usuarios": usuario EstaQ →
    [{"cola", "nombre", "prioridad", "dias"}] (dias = en cuántos días del rango la
    tuvo; la de más días y mejor prioridad primero), "dias": días con foto,
    "leido": la última lectura}. Un día sin foto no se rellena con otro."""
    usuarios, dias, leido, d = {}, [], None, desde
    while d < hasta_excl:
        foto = colas_dia(d.isoformat())
        if foto.get("colas"):
            dias.append(d.isoformat())
            leido = foto.get("leido") or leido
            vistos = set()
            for c in foto["colas"]:
                for a in c["agentes"]:
                    k = (a["usuario"], c["cola"])
                    if k in vistos:
                        continue
                    vistos.add(k)
                    xs = usuarios.setdefault(a["usuario"], {})
                    x = xs.setdefault(c["cola"], {"cola": c["cola"], "nombre": c["nombre"], "prioridad": a["prioridad"], "dias": 0})
                    x["dias"] += 1
                    x["prioridad"] = a["prioridad"]   # la del día más reciente
        d += timedelta(days=1)
    return {"usuarios": {u: sorted(xs.values(), key=lambda x: (-x["dias"], x["prioridad"], x["cola"]))
                         for u, xs in usuarios.items()},
            "dias": dias, "leido": leido}


def _colas_al_dia(hoy: date) -> bool:
    try:
        return time.time() - os.path.getmtime(_archivo_colas(hoy.isoformat())) < LEER_COLAS_CADA
    except OSError:
        return False


# ------------------------------------------------------------- en vivo

# EstaQ › Agentes › Información de Agentes (AgentesInfo.php): la página carga cada
# 10 s ConfiguracionAgentesAjax.php, que trae el estado de cada agente EN ESTE
# MOMENTO (solo lectura). Cada fila del "Resumen operativo" lleva, escondida en
# su onclick VerDetalle(estado, filas), la lista de agentes de ese estado.
PAGINA_EN_VIVO = "ConfiguracionAgentesAjax.php?user=&detalleAg=2&Area=0&minutos=3"
ARCHIVO_EN_VIVO = "en_vivo.json"
ESTADOS_EN_VIVO = {   # clave de EstaQ → (texto, orden, es pausa)
    "EnPausaExcedido": ("Pausa excedida", 0, True), "EnLineaSinUso2": ("Sin uso crítico", 1, False),
    "TurnoExcedido": ("Turno excedido", 2, False), "EnPausa": ("En pausa", 3, True),
    "EnLineaSinUso": ("Sin uso", 4, False), "EnLineaRing": ("Timbrando", 5, False),
    "EnLinea": ("En línea", 6, False), "offline": ("Desconectado", 9, False),
}
# Pausas que son trabajo (no descanso): atender WhatsApp, cargar acuerdos, etc.
PAUSAS_TRABAJO = ("WHATSAPP", "CARGANDO ACUERDO", "ACTIVIDAD OPERATIVA", "CORPORATIVO", "BACKOFFICE")


def es_pausa_trabajo(nombre: str) -> bool:
    return any(p in _norm(nombre) for p in (_norm(x) for x in PAUSAS_TRABAJO))


def parsear_en_vivo(pagina: str) -> dict:
    """Agentes por estado y el resumen de EstaQ (% activos, mayor pausa…)."""
    import html as _html
    # La lista escondida trae solo el número de la campaña; la tabla visible, "número : nombre".
    nombres_campana = {n: " ".join(t.split()) for n, t in re.findall(r"(?i)>(\d{3,8})</a>\s*:\s*([^<]+)", _html.unescape(pagina))}
    unicode_ = lambda t: re.sub(r"\\u([0-9a-fA-F]{4})", lambda x: chr(int(x.group(1), 16)), t)
    agentes = []
    for m in re.finditer(r'VerDetalle\(&quot;(\w+)&quot;,\s*&quot;(.*?)&quot;,\s*&quot;', pagina, re.S):
        clave = m.group(1)
        filas = _html.unescape(m.group(2)).replace('\\"', '"').replace("\\/", "/")
        texto, orden, pausa = ESTADOS_EN_VIVO.get(clave, (clave, 8, False))
        for tr in re.split(r"(?i)<tr[^>]*>", filas)[1:]:
            celdas = [_html.unescape(re.sub(r"<[^>]+>", " ", c)).split() for c in re.split(r"(?i)<td[^>]*>", tr)[1:]]
            celdas = [unicode_(" ".join(c)) for c in celdas]
            if not celdas or not celdas[0]:
                continue
            celdas += [""] * (7 - len(celdas))
            a = {"usuario": celdas[0], "extension": celdas[1], "estado": clave, "estado_txt": texto, "orden": orden,
                 "conectado_desde": celdas[2]}
            if pausa:
                a.update({"pausa": celdas[4], "pausa_duracion": celdas[3], "pausa_trabajo": es_pausa_trabajo(celdas[4])})
            else:
                camp = celdas[4]
                num = camp.split(":", 1)[0].strip()
                a.update({"campana": camp.split(":", 1)[1].strip() if ":" in camp else nombres_campana.get(num, camp),
                          "ultima_llamada": celdas[5], "hablado_salida": celdas[6]})
            agentes.append(a)
    texto = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", pagina[:pagina.find("Listado de agentes")]))
    resumen = {}
    for clave, patron in (("pct_activos", r"% activos (\d+)%"), ("activos", r"(\d+) de \d+ agentes"),
                          ("total", r"\d+ de (\d+) agentes"), ("pct_pausa", r"% en pausa (\d+)%"),
                          ("alertas", r"Alertas criticas (\d+)"), ("disponibles_sin_uso", r"Disponibles sin uso (\d+)")):
        x = re.search(patron, texto)
        if x:
            resumen[clave] = int(x.group(1))
    for clave, patron in (("mayor_pausa", r"Mayor pausa ([\d:]+) Agente (\S+)"),
                          ("mayor_inactividad", r"Mayor inactividad ([\d:]+) Agente (\S+)")):
        x = re.search(patron, texto)
        if x:
            resumen[clave] = {"tiempo": x.group(1), "agente": x.group(2)}
    agentes = [a for a in agentes if not es_prueba(a["usuario"])]
    agentes.sort(key=lambda a: (a["orden"], a["usuario"]))
    return {"agentes": agentes, "resumen": resumen}


def leer_en_vivo(cliente) -> dict:
    """La foto en vivo de EstaQ (cliente ya con sesión: la toma actualizar_hoy)."""
    from services.estaq_service import decodificar_pagina
    if not cliente.logged_in:
        cliente.login()
    cliente.session.get(cliente._url("AgentesInfo.php"), timeout=60)
    r = cliente.session.get(cliente._url(f"{PAGINA_EN_VIVO}&t={int(time.time() * 1000)}"), timeout=90,
                            headers={"Referer": cliente._url("AgentesInfo.php"), "X-Requested-With": "XMLHttpRequest"})
    datos = parsear_en_vivo(decodificar_pagina(r.content))
    if not datos["agentes"]:
        raise ValueError("la página en vivo no trajo agentes (¿sesión cortada?)")
    datos["leido"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return datos


def _archivo_campanas(fecha: str) -> str:
    return os.path.join(CARPETA, f"campanas_{fecha}.json")


def guardar_campanas(hoy: date, datos: dict) -> None:
    """Campaña de logueo de cada usuario en el día (la última que tuvo): el
    informe de conexión no la trae y sirve para darle operación a quien se
    conectó sin gestionar (RBKS LOGUEOS → RBK…) y separar VALORO LOGUEOS."""
    f = hoy.isoformat()
    mapa = campanas_dia(f)
    mapa.update({a["usuario"]: a["campana"] for a in datos.get("agentes", []) if a.get("campana")})
    with open(_archivo_campanas(f), "w", encoding="utf-8") as fh:
        json.dump(mapa, fh, ensure_ascii=False)
    # Minutos de cada usuario en cada campaña (la operación del asesor es la campaña donde
    # más estuvo en la mañana, campanas_principales): cada foto suma el tiempo desde la
    # anterior del día (el job pasa cada 2 min), como mucho MAX_MIN_FOTO.
    mins = minutos_dia(f)
    leido = datos.get("leido") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ahora = datetime.strptime(leido, "%Y-%m-%d %H:%M:%S")
    previa = mins.pop("_ultima", None)
    paso = MIN_FOTO
    if previa:
        paso = min(MAX_MIN_FOTO, max(0.0, (ahora - datetime.strptime(previa, "%Y-%m-%d %H:%M:%S")).total_seconds() / 60))
    for a in datos.get("agentes", []):
        if a.get("campana"):
            c = mins.setdefault(a["usuario"], {}).setdefault(a["campana"], {"m": 0, "am": 0})
            c["m"] = round(c["m"] + paso, 1)
            if ahora.hour < HORA_FIN_MANANA:
                c["am"] = round(c["am"] + paso, 1)
    mins["_ultima"] = leido
    with open(_archivo_minutos(f), "w", encoding="utf-8") as fh:
        json.dump(mins, fh, ensure_ascii=False)
    # Pausas vistas en el día (quien está en pausa no trae campaña): sirven para saber
    # quién estuvo en Capacitación aunque no gestionara.
    pausas = pausas_dia(f)
    for a in datos.get("agentes", []):
        if a.get("pausa") and a["pausa"] not in pausas.setdefault(a["usuario"], []):
            pausas[a["usuario"]].append(a["pausa"])
    with open(_archivo_pausas(f), "w", encoding="utf-8") as fh:
        json.dump(pausas, fh, ensure_ascii=False)


def _archivo_pausas(fecha: str) -> str:
    return os.path.join(CARPETA, f"pausas_{fecha}.json")


def pausas_dia(fecha: str) -> dict:
    """Usuario EstaQ → pausas en que se le vio ese día (vacío si no hubo foto en vivo)."""
    try:
        with open(_archivo_pausas(fecha), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def pausas_rango(desde: date, hasta_excl: date) -> dict:
    out, d = {}, desde
    while d < hasta_excl:
        for u, ps in pausas_dia(d.isoformat()).items():
            out.setdefault(u, []).extend(p for p in ps if p not in out[u])
        d += timedelta(days=1)
    return out


# Campaña o pausa de EstaQ que dice que la persona está en capacitación (no gestiona).
CAPACITACION = ("CAPACITACION", "FORMACION", "INDUCCION")


def es_capacitacion(texto) -> bool:
    return any(p in _norm(texto or "") for p in CAPACITACION)


def campanas_dia(fecha: str) -> dict:
    """Usuario EstaQ → campaña de logueo del día (vacío si no se tomó foto en vivo)."""
    try:
        with open(_archivo_campanas(fecha), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def campanas_rango(desde: date, hasta_excl: date) -> dict:
    """Usuario EstaQ → su campaña del día más reciente del rango que la tenga; si
    en el rango no hay foto de esa persona (días antes del 28/10/2026 o
    desconectada en todas las fotos), la del día guardado más cercano, antes o
    después: cada persona casi siempre se loguea en la misma campaña."""
    out, d = {}, desde
    while d < hasta_excl:
        out.update(campanas_dia(d.isoformat()))
        d += timedelta(days=1)
    try:
        dias = sorted(f[len("campanas_"):-len(".json")] for f in os.listdir(CARPETA)
                      if re.fullmatch(r"campanas_\d{4}-\d{2}-\d{2}\.json", f))
    except OSError:
        dias = []

    def distancia(f):
        dia = date.fromisoformat(f)
        return (desde - dia).days if dia < desde else (dia - hasta_excl).days + 1 if dia >= hasta_excl else 0
    # Del más lejano al más cercano: el más cercano queda encima; los del rango no se tocan.
    otros = {}
    for f in sorted(dias, key=distancia, reverse=True):
        otros.update(campanas_dia(f))
    return {**otros, **out}


# ------------------------------------------------------- operación por campaña

# La operación (equipo) de cada asesor sale de la campaña de EstaQ en que se loguea, no de
# los clientes que gestionó: los apoyos (un asesor de QNT_COBRO que atiende clientes de
# SATELITE_1) no lo cambian de operación, y los nuevos quedan ubicados desde su primer día
# sin mantener una lista a mano (decidido con jcdelgadillo 29/10/2026; la PLANTA del
# equipo tenía 24 asesores activos por fuera). Campaña donde más estuvo en la mañana:
# a esa hora casi todos están en su campaña y los apoyos de la tarde no pesan.
MIN_FOTO = 2            # minutos que cuenta la primera foto del día (el job pasa cada 2 min)
MAX_MIN_FOTO = 5        # si se saltaron fotos (EstaQ ocupado, app apagada) no se inventa más
HORA_FIN_MANANA = 12

# (palabras del nombre de la campaña o pausa, grupo de Omnic, equipo como lo nombra la
# operación). En orden: PBX DIGITAL antes que DIGITAL; PRBKM = Programa de
# rebancarización, lo trabajan los agentes de Valoro; DIGITAL 1 y DIGITAL 2 entran por
# la misma campaña (DIGITAL LOGUEO) y se muestran juntos.
EQUIPOS_CAMPANA = (
    (("VALORO", "PRBKM"), "VALORO", "VALORO"),
    (("MORACERO",), "MORACERO", "MORACERO"),
    (CAPACITACION, "CAPACITACION", "CAPACITACIÓN"),
    (("SAC",), "SAC", "SERVICIO AL CLIENTE"),
    (("TDC", "TDR", "RELACIONAMIENTO"), "TDR", "TDR / RELACIONAMIENTO"),
    (("CYC",), "EXTERNOS", "CYC"),
    (("AYS",), "EXTERNOS", "AYS"),  # satélite desde 12/2026
    (("QNT COBRO",), "EXTERNOS", "QNT_COBRO"),
    (("AVALOGIC",), "EXTERNOS", "AVALOGIC"),
    (("VICBRA",), "EXTERNOS", "VICBRA"),
    (("ALVIA TECH", "ALVIA"), "EXTERNOS", "ALVIA_TECH"),
    (("HELLO BPO", "HELLO"), "EXTERNOS", "HELLO_BPO"),
    (("GENNIALS",), "EXTERNOS", "GENNIALS_BPO"),
    (("SATELITE",), "EXTERNOS", "SATELITE_1"),
    (("PBX DIGITAL",), "DIGITAL", "DIGITAL INBOUND"),
    (("RBK",), "RBK", "RBK"),
    (("JUD", "JURIDICO"), "JURIDICO", "JURIDICO"),
    (("MANTENIMIENTO",), "MANTENIMIENTO", "MANTENIMIENTO"),
    (("RECAUDO",), "RECAUDO", "RECAUDOS"),
    (("DIGITAL",), "DIGITAL", "DIGITAL"),
)


@lru_cache(maxsize=2_000)
def equipo_de_campana(texto) -> tuple:
    """Campaña de logueo (o pausa) → (grupo, equipo), o None si el nombre no dice la
    operación (campañas que son solo un número, como 174952). RBKS LOGUEOS → (RBK, RBK),
    QNT COBRO LOGUEOS → (EXTERNOS, QNT_COBRO), break sac → (SAC, SERVICIO AL CLIENTE)."""
    # QNT_COBRO_2 (satélite desde nov-2026): _norm borra los dígitos y lo confundiría con QNT COBRO.
    if re.search(r"COBRO[ _-]*(2|DOS)(?![0-9])", str(texto or "").upper()):
        return "EXTERNOS", "QNT_COBRO_2"
    nombre = _norm(texto)
    for palabras, grupo, equipo in EQUIPOS_CAMPANA:
        if any(re.search(rf"\b{p}S?\b", nombre) for p in palabras):
            return grupo, equipo
    return None


def minutos_dia(fecha: str) -> dict:
    """Usuario → {campaña: {"m": minutos del día, "am": minutos antes de las 12}} (+ "_ultima")."""
    try:
        with open(_archivo_minutos(fecha), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _archivo_minutos(fecha: str) -> str:
    # No empieza por "campanas_": campanas_rango toma esos archivos como días de campañas.
    return os.path.join(CARPETA, f"minutos_campanas_{fecha}.json")


def campanas_principales(desde: date, hasta_excl: date) -> tuple:
    """(usuario → campaña principal del rango, usuario → {campaña: minutos}). Principal =
    la de más minutos en la mañana; si no estuvo en la mañana, la de más minutos del día.
    Solo días con fotos contadas (desde el 29/10/2026); los demás usan campanas_rango."""
    tot, d = {}, desde
    while d < hasta_excl:
        for u, cs in minutos_dia(d.isoformat()).items():
            if u.startswith("_"):
                continue
            for c, x in cs.items():
                t = tot.setdefault(u, {}).setdefault(c, [0.0, 0.0])
                t[0] += x.get("am", 0)
                t[1] += x.get("m", 0)
        d += timedelta(days=1)
    principal = {u: max(cs.items(), key=lambda kv: (kv[1][0], kv[1][1]))[0] for u, cs in tot.items()}
    minutos = {u: {c: round(v[1]) for c, v in sorted(cs.items(), key=lambda kv: -kv[1][1])} for u, cs in tot.items()}
    return principal, minutos


def en_vivo(hoy: date):
    """Última foto en vivo guardada, si es de hoy."""
    try:
        with open(os.path.join(CARPETA, ARCHIVO_EN_VIVO), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    return d if str(d.get("leido", "")).startswith(hoy.isoformat()) else None


def faltantes(desde: date, hasta: date) -> list:
    """Días de [desde, hasta] sin archivo guardado o leído a medias (antes de
    terminar el día), del más reciente al más antiguo."""
    out, d = [], hasta
    while d >= desde:
        if not completo(d.isoformat()):
            out.append(d)
        d -= timedelta(days=1)
    return out


def completar_anio(hoy: date, maximo: int = 2, log=print) -> list:
    """Baja hasta `maximo` días del año (1 de enero → ayer) que falten (job del
    aplicativo cada 2 min). Toma SESION_UNICA sin esperar: si EstaQ está en uso
    se salta el turno. Pocos intentos por día para no tener la sesión ocupada."""
    from services.estaq_service import EstaqClient, SESION_UNICA
    pendientes = faltantes(date(hoy.year, 1, 1), hoy - timedelta(days=1))[:maximo]
    if not pendientes or not SESION_UNICA.acquire(blocking=False):
        return []
    try:
        cliente, leidos = EstaqClient(), []
        for d in pendientes:
            leidos += descargar(d, d, hoy, cliente=cliente, log=log, candado=False, intentos=2)
        return leidos
    finally:
        SESION_UNICA.release()


def en_linea(fila: dict) -> bool:
    """El agente sigue conectado (EstaQ pone "En Linea" en Hora Salida)."""
    return _norm(fila.get("hora_salida")) == "EN LINEA"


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
    ultimo = dias[max(dias)] if dias else {}
    return {
        **tot, **tasas(tot), "agentes": len(ag), "dias_con_datos": len(con_turno),
        # Último día leído: conectados en ese momento ("En Linea") y los KPI tal
        # cual los pinta EstaQ (incluyen usuarios de prueba) para un solo día.
        "ultimo_dia": max(dias) if dias else None, "leido": ultimo.get("leido"),
        "en_linea": sum(1 for f in ultimo.get("filas", []) if en_linea(f) and not es_prueba(f["agente"])),
        "kpi_estaq_dia": ultimo.get("kpi") if len(dias) == 1 else None,
        "agentes_dia": sum(len(d["filas"]) for d in con_turno) / len(con_turno) if con_turno else None,
        # Como el KPI de EstaQ, pero sobre todas las filas agente × día del periodo.
        "ocupacion_promedio": sum(pcts) / len(pcts) / 100 if pcts else None,
    }


METODOS_CRUCE = {
    "id": "Id de SalesForce guardado en EstaQ",
    "completo": "nombre completo guardado en EstaQ",
    "parcial": "nombre del usuario de EstaQ",
    "manual": "cruce manual",
}


def _palabra_igual(x: str, y: str) -> bool:
    """Misma palabra, termina en I o en Y, o a una le falta solo la última letra (5 letras o más):
    SalesForce tiene apellidos cortados ("Gutierre" por Gutierrez, "Ramire"
    por Ramirez; validado 27/10/2026 con sus fechas de gestión)."""
    if x == y:
        return True
    # Final en I o en Y: "Yuli" (EstaQ) = "Yuly" (SalesForce), Leidi/Leidy (27/10/2026).
    if len(x) == len(y) >= 4 and x[:-1] == y[:-1] and {x[-1], y[-1]} == {"I", "Y"}:
        return True
    corta, larga = (x, y) if len(x) < len(y) else (y, x)
    return len(corta) >= 5 and len(larga) == len(corta) + 1 and larga.startswith(corta)


def coincide_nombre(a: str, b: str) -> bool:
    """Dos nombres de la misma persona: iguales sin tildes ni mayúsculas, o uno
    contiene todas las palabras del otro (mínimo 2) y empiezan igual
    ("Johana Lorena Ordonez" ⊂ "Johana Lorena Palacios Ordoñez"). Cada palabra
    compara con _palabra_igual."""
    pa, pb = _norm(a).split(), _norm(b).split()
    if not pa or not pb:
        return False
    corto, largo = (pa, pb) if len(pa) <= len(pb) else (pb, pa)
    if len(corto) < 2 and corto != largo:
        return False
    return _palabra_igual(corto[0], largo[0]) and all(any(_palabra_igual(x, y) for y in largo) for x in corto)


def personas_distintas(nombres_completos) -> list:
    """Agrupa los nombres completos que EstaQ guardó para un usuario: más de un
    grupo = el usuario lo usaron personas distintas en el periodo."""
    grupos = []
    for n in sorted({x for x in nombres_completos if _norm(x)}, key=lambda x: -len(_norm(x).split())):
        if not any(coincide_nombre(n, g[0]) for g in grupos):
            grupos.append([n])
    return [g[0] for g in grupos]


def cruzar(usuarios_estaq, nombres: dict, con_actividad=frozenset(), persona=None, registro=None) -> dict:
    """Usuario EstaQ → {"id", "metodo", "nombre_estaq", "motivo"}.

    nombres = Id → nombres conocidos en SalesForce (Name y Nombres__c +
    Apellidos__c de todas las versiones del Id, y Agente de Campanas_Marcador);
    con_actividad = Ids con gestiones o llamadas en el periodo; persona = Id →
    clave de la persona (varias Id con el mismo nombre son la misma persona);
    registro = usuario EstaQ → {"nombres": nombres completos, "ids": Ids de
    SalesForce} que EstaQ guarda (Tablas_Reporteria.Agentes_pausas).

    Orden (se cruza solo si los datos coinciden):
      1. el Id que guarda EstaQ, si su nombre en SalesForce coincide con el
         nombre completo de EstaQ (o con el usuario, si no hay nombre);
      2. el nombre completo de EstaQ igual a un nombre de SalesForce;
      3. el usuario Nombre.Apellido: primero el PRIMER nombre; si nadie, otro
         nombre de pila antes del apellido entre los que tienen actividad
         (Carolina.Huertas = Nidia Carolina Huertas Moreno). Si EstaQ tiene el
         nombre completo y no coincide con el elegido, no se cruza.
    Un usuario que EstaQ asignó a dos personas distintas en el periodo no se
    cruza (septiembre 2026: Laura.Garcia = Laura Marcela Garcia Manzano y
    Laura Valentina Garcia Rodriguez)."""
    palabras = {i: [_norm(n).split() for n in ns if n] for i, ns in nombres.items()}
    persona = persona or {}
    registro = registro or {}

    def una_por_persona(ids):
        vistas, out = set(), []
        for i in sorted(ids, key=lambda i: (i not in con_actividad, i)):
            p = persona.get(i, i)
            if p not in vistas:
                vistas.add(p)
                out.append(i)
        return out

    def nombre_de(i, completo):
        return any(coincide_nombre(completo, n) for n in nombres.get(i, []) if n)

    out = {}
    for ue in usuarios_estaq:
        reg = dict(registro.get(ue) or {})
        if not reg.get("nombres") and reg.get("nombres_90"):
            # EstaQ aún no mandó eventos de este usuario en las fechas elegidas (hoy llega
            # con atraso): se usan los nombres e Ids de los 90 días anteriores (si fueron
            # dos personas, no se cruza).
            reg = {"nombres": reg["nombres_90"], "ids": reg.get("ids_90") or []}
        completos = personas_distintas(reg.get("nombres") or [])
        completo = completos[0] if len(completos) == 1 else ""
        base = {"nombre_estaq": " / ".join(completos)}
        if ue in CRUCES_MANUALES:
            out[ue] = {**base, "id": CRUCES_MANUALES[ue], "metodo": "manual", "motivo": ""}
            continue
        if len(completos) > 1:
            out[ue] = {**base, "id": None, "metodo": "",
                       "motivo": f"EstaQ asignó este usuario a {len(completos)} personas en el periodo"}
            continue
        partes = _norm(ue.replace(".", " ")).split()
        nombre, apellido = (partes[0], partes[-1]) if len(partes) >= 2 else ("", "")

        def por_usuario(i):
            return bool(nombre) and any(ps and _palabra_igual(ps[0], nombre) and any(_palabra_igual(apellido, p) for p in ps[1:])
                                        for ps in palabras.get(i, []))

        # 1. Id que guarda EstaQ, validado con el nombre.
        ids = [i for i in reg.get("ids") or [] if i in nombres]
        if ids:
            validos = una_por_persona(i for i in ids if (nombre_de(i, completo) if completo else por_usuario(i)))
            if len(validos) == 1:
                out[ue] = {**base, "id": validos[0], "metodo": "id", "motivo": ""}
                continue
            if not validos:
                sf = "; ".join(sorted({n for i in ids for n in nombres[i][:1]}))
                out[ue] = {**base, "id": None, "metodo": "",
                           "motivo": f"EstaQ guarda el Id de \"{sf}\", que no coincide con su nombre en EstaQ"}
                continue
        # 2. Nombre completo de EstaQ.
        if completo:
            cand = una_por_persona(i for i in nombres if any(_norm(n) == _norm(completo) for n in nombres[i] if n))
            if not cand:
                cand = una_por_persona(i for i in nombres if nombre_de(i, completo))
            activos = [i for i in cand if i in con_actividad]
            elegidos = activos or cand
            if len(elegidos) == 1:
                out[ue] = {**base, "id": elegidos[0], "metodo": "completo", "motivo": ""}
                continue
        # 3. Usuario Nombre.Apellido.
        if not nombre:
            out[ue] = {**base, "id": None, "metodo": "", "motivo": "usuario sin apellido"}
            continue
        cand = [i for i in palabras if por_usuario(i)]
        if not cand:   # otro nombre de pila antes del apellido: solo con actividad en el periodo
            cand = [i for i, lista in palabras.items() if i in con_actividad
                    and any(nombre in ps and apellido in ps[ps.index(nombre) + 1:] for ps in lista)]
        if completo:   # lo que diga EstaQ manda: el elegido debe coincidir con su nombre completo
            cand = [i for i in cand if nombre_de(i, completo)]
        activos = una_por_persona(i for i in cand if i in con_actividad)
        elegidos = activos or una_por_persona(cand)
        if len(elegidos) == 1:
            out[ue] = {**base, "id": elegidos[0], "metodo": "parcial", "motivo": ""}
        elif not elegidos:
            out[ue] = {**base, "id": None, "metodo": "",
                       "motivo": "no hay usuario de SalesForce con ese nombre" + (" completo" if completo else "")}
        else:
            out[ue] = {**base, "id": None, "metodo": "",
                       "motivo": f"{len(elegidos)} usuarios de SalesForce con ese nombre"}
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
