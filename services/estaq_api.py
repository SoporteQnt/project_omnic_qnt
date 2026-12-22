"""
services/estaq_api.py — API oficial de EstaQ (bcrodriguez 22/11/2026; lecturas desde 04/12/2026).

La especificación OpenAPI 3.0.3 está en {base_url}/api-openapi.php?cliente={cliente}&token={token}
(sin cliente responde «Cliente no enviado»). Autenticación con el token de config.json, sección
"estaq" → "api": {"base_url", "cliente", "token"} (nunca en el código; ESTAQ_API_CLIENTE /
ESTAQ_API_TOKEN los reemplazan). La API NO usa la sesión web: no toma SESION_UNICA, no corta la
sesión de Omnic ni la del navegador de nadie y responde en 1–2 s.

Límite (medido el 04/12/2026): con el token en el encabezado Authorization, EstaQ deja ~9
autenticaciones cada 30 s y luego responde HTTP 429 «Demasiados intentos de autenticacion. Reintente
en N segundos» (Retry-After); con ?token= en la URL, 15 llamadas en 8 s pasaron sin 429. Por eso todo
va con ?token=. El cupo es del token y lo comparten los flujos de Wolkvox y las otras copias de Omnic
(el 23–24/11 el puente recibió 429 en su primera llamada): ante un 429 se espera lo que diga EstaQ
(hasta ESPERA_MAX_429) y se intenta UNA vez más. Un 429 es un rechazo en la autenticación, antes de
procesar nada: repetirlo no duplica tareas, ni siquiera en Solati_MarcadorAdd.

Lo que usa Omnic:
  - Campanna_Listado.php?JSON=1         listado(): todas las campañas de esas fechas (de cualquier
                                        usuario) con líneas (Factor), estado, cola, vueltas, creador.
  - Solati_MarcadorEstado.php           estado_campana(): estado, líneas (LlamadasSimultaneas),
                                        total de la base, marcados, pendientes, resumen por estado.
  - Solati_MarcadorEstadoTelefonos.php  telefonos(): los registros de la campaña («Ver Teléfonos»),
                                        2.000 por página, filtros status (código) y fecha (FechaMod).
  - Solati_MarcadorAdd.php              agregar_registros(): suma registros a una campaña que ya existe
                                        (tareas REALES; la misma llamada del nodo [66] de los flujos
                                        Wolkvox 61153/61171/61174), en producción desde el 22/11/2026.

La API NO tiene subir/bajar líneas, pausar/reanudar, borrar campaña o base, ni la configuración de
remarcado: eso sigue con los enlaces de la página (estaq_service.EstaqClient + SESION_UNICA). Tiene
crear campaña (Solati_Marcador.php), subir audio (Campanna_SubirAudio.php) y reciclar
(Solati_MarcadorReciclar.php), que Omnic todavía no usa: la creación por API no trae
ModoAvanceRegistro, SubTipo, TipoMarcador ni el WhatsApp de la triple vía, y una campaña creada con
data=[] queda pausada sin forma de reanudarla por API (docs/marcador.md).
"""
import json
import logging
import os
import re
import time
import unicodedata

import requests

logger = logging.getLogger(__name__)

CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config.json")
TIMEOUT = 60   # el flujo de Wolkvox usa 60 s
TIMEOUT_LECTURA = 120
POR_PAGINA = 2000          # Solati_MarcadorEstadoTelefonos devuelve máximo 2.000 por página
MAX_PAGINAS = 200          # 400.000 registros: ninguna campaña llega ahí
ESPERA_MAX_429 = 35        # segundos que se espera a EstaQ tras un 429 antes del único reintento

# Estado de la campaña (columna Estado de Campanna_Listado; los mismos valores del filtro del listado web).
ESTADOS_CAMPANA = {"0": "Programada", "1": "Terminada", "2": "Pausada", "3": "En ejecución",
                   "4": "Terminada por fecha"}

# Código «status» de cada registro → el texto que muestra «Ver Teléfonos» y que llega a BigQuery
# (Campanas_Marcador.resultado). Medido el 04/12/2026 cruzando la API con BigQuery registro por
# registro (12.723 registros de 8 campañas + los raros de 15 días, sin una sola diferencia); 2, 4 y 70
# salen de la documentación de la API (Solati_MarcadorReciclar y Solati_Marcador).
ESTADOS_TELEFONO = {
    0: "No Marcado",
    1: "Contestada sin Procesar",
    2: "No Efectiva",
    4: "Otro Horario",
    11: "Marcado, no contestado",
    17: "Ocupado",
    38: "Desconectado",
    70: "Efectiva Primer T2S",
    80: "Maquina Contestadora",
    91: "Predictivo - Contesto Agente",
    92: "Cola Opcion (Marco 1)",
    93: "Efectiva Audio 1",
    94: "Ingreso Cola",
    95: "Envia WhatsApp",
    96: "Pendiente Marcar Telefono 2",
    97: "Pendiente Marcar Telefono 3",
    98: "Pendiente Marcar Telefono 4",
    126: "Remarcar",
}


class EstaqApiError(Exception):
    pass


def get_api_config() -> dict:
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
            estaq = json.load(fh).get("estaq", {}) or {}
    except Exception:
        estaq = {}
    api = estaq.get("api", {}) or {}
    return {
        "base_url": (api.get("base_url") or estaq.get("base_url") or "https://estaqueue.udpsa.com").rstrip("/"),
        "cliente": os.environ.get("ESTAQ_API_CLIENTE") or api.get("cliente", ""),
        "token": os.environ.get("ESTAQ_API_TOKEN") or api.get("token", ""),
    }


def configurada() -> bool:
    cfg = get_api_config()
    return bool(cfg["cliente"] and cfg["token"])


# ─── reglas puras (sin red) ──────────────────────────────────────────────────

def _normalizar(texto) -> str:
    t = unicodedata.normalize("NFKD", str(texto or ""))
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", t).strip().lower()


def _entero(valor):
    try:
        return int(str(valor).strip())
    except (TypeError, ValueError):
        return None


def estado_telefono(codigo) -> str:
    """Texto del estado de un registro (93 → 'Efectiva Audio 1'); uno que no está en la tabla → 'Estado 93'."""
    n = _entero(codigo)
    if n is None:
        return ""
    return ESTADOS_TELEFONO.get(n, f"Estado {n}")


def codigos_de(textos) -> list:
    """
    Códigos de los estados ['Efectiva Audio 1', 'Cola Opcion (Marco 1)'] → [93, 92] (sin tildes,
    mayúsculas ni espacios dobles). None si alguno no está en ESTADOS_TELEFONO: entonces hay que
    leer todos los registros y filtrar por texto.
    """
    por_texto = {_normalizar(t): c for c, t in ESTADOS_TELEFONO.items()}
    codigos = []
    for t in textos or []:
        c = por_texto.get(_normalizar(t))
        if c is None:
            return None
        if c not in codigos:
            codigos.append(c)
    return codigos


def estado_campana_texto(valor) -> str:
    """Estado de la campaña con los nombres del listado web: '2' → 'Pausada', 'En ejecucion' →
    'En ejecución', 'Terminada por Fecha' → 'Terminada por fecha'."""
    v = str(valor if valor is not None else "").strip()
    if v in ESTADOS_CAMPANA:
        return ESTADOS_CAMPANA[v]
    por_texto = {_normalizar(t): t for t in ESTADOS_CAMPANA.values()}
    return por_texto.get(_normalizar(v), v)


def _hhmm(valor) -> str:
    m = re.match(r"\s*(\d{1,2}):(\d{2})", str(valor or ""))
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else ""


def campana_de_listado(x: dict) -> dict:
    """Una fila de Campanna_Listado (JSON) con las claves de estaq_service.leer_listado_campanas que
    trae la API (id, tipo, creador, nombre, inicio, fin, horario, lineas, estado, reintentos) más
    las suyas (estado_codigo, cola, extension, modo, pasadas, pasadas_inicial, inicio_marcacion,
    ultima_modificacion). No trae progreso ni los enlaces de acciones del listado web."""
    pasadas, inicial = _entero(x.get("NroPasadas")), _entero(x.get("NroPasadasInicial"))
    hora_ini, hora_fin = _hhmm(x.get("HoraInicio")), _hhmm(x.get("HoraFinal"))
    return {
        "id": str(x.get("Codigo") or "").strip(),
        "nombre": re.sub(r"\s+", " ", str(x.get("Nombre") or "")).strip(),
        "tipo": str(x.get("Tipo") or "").strip(),
        "creador": str(x.get("user") or "").strip(),
        "inicio": str(x.get("DiaInicio") or "")[:10],
        "fin": str(x.get("DiaFinal") or x.get("DiaInicio") or "")[:10],
        "horario": f"{hora_ini} - {hora_fin}" if hora_ini and hora_fin else "",
        "lineas": _entero(x.get("Factor")),
        "estado": estado_campana_texto(x.get("Estado")),
        "estado_codigo": str(x.get("Estado") or "").strip(),
        "cola": str(x.get("ColaDestino") or "").strip(),
        "extension": str(x.get("ExtensionDestino") or "").strip(),
        "modo": str(x.get("TipoMarcador") or "").strip(),
        "pasadas": pasadas,
        "pasadas_inicial": inicial,
        "reintentos": [pasadas, inicial] if pasadas is not None and inicial is not None else None,
        "inicio_marcacion": str(x.get("FechaInicioMarcacion") or ""),
        "ultima_modificacion": str(x.get("FechaUltimaModificacion") or ""),
    }


def registro_de_api(x: dict) -> dict:
    """Un registro de Solati_MarcadorEstadoTelefonos con las claves de la ventana «Ver Teléfonos»
    (EstaqClient.registros_campana): CodCliente, NombreCliente, Teléfono (el 1), Estado (texto),
    # Llamadas, Agente, Últ. Modific., Info 1…Info 10; más Telefono 2–4, Adminfo, Direccion, Ciudad,
    audio y «Estado código»."""
    def txt(clave):
        v = x.get(clave)
        return "" if v is None else str(v).strip()
    salida = {
        "CodCliente": txt("CodCliente"),
        "NombreCliente": txt("NombreCliente"),
        "Teléfono": txt("Telefono1"),
        "Estado": estado_telefono(x.get("status")),
        "Estado código": _entero(x.get("status")),
        "# Llamadas": txt("ContadorLlamadas"),
        "Agente": txt("user"),
        "Últ. Modific.": txt("FechaMod"),
    }
    for i in range(1, 11):
        salida[f"Info {i}"] = txt(f"Info{i}")
    for i in (2, 3, 4):
        salida[f"Telefono {i}"] = txt(f"Telefono{i}")
    for clave in ("Adminfo", "Direccion", "Ciudad", "audio"):
        salida[clave] = txt(clave)
    return salida


def espera_429(status: int, cabeceras: dict, texto: str):
    """Segundos a esperar antes del único reintento si EstaQ respondió 429 por el límite de
    autenticaciones (Retry-After o «Reintente en N segundos»), o None si no hay que reintentar
    (otra respuesta, o una espera mayor a ESPERA_MAX_429)."""
    if int(status or 0) != 429:
        return None
    segundos = _entero((cabeceras or {}).get("Retry-After"))
    if segundos is None:
        m = re.search(r"reintente en (\d+)", _normalizar(texto))
        segundos = int(m.group(1)) if m else 5
    return segundos + 1 if 0 <= segundos <= ESPERA_MAX_429 else None


def estado_de_respuesta(d: dict) -> dict:
    """Respuesta de Solati_MarcadorEstado → {id, estado (nombre del listado), lineas, tiempo_ring,
    total, marcados, pendientes, porcentaje, estados (el resumen tal cual)}."""
    e = d.get("estadosmarcacion") or {}
    return {
        "id": str(d.get("id_campa") or ""),
        "estado": estado_campana_texto(d.get("estado")),
        "lineas": _entero(d.get("LlamadasSimultaneas")),
        "tiempo_ring": _entero(d.get("TiempoRing")),
        "total": _entero(e.get("TotalBase")),
        "marcados": _entero(e.get("Marcados")),
        "pendientes": _entero(e.get("Pendientes")),
        "porcentaje": _entero(e.get("Porcentaje")),
        "estados": e,
    }


# ─── llamadas (lecturas) ─────────────────────────────────────────────────────

def _post(url: str, params: dict, cfg: dict, **kwargs) -> requests.Response:
    """POST con ?cliente=&token= (ver el límite en el encabezado del módulo); si EstaQ responde 429 por
    el límite de autenticaciones, espera lo que diga y lo intenta UNA vez más. Sin los reintentos
    automáticos de urllib3: esos escriben la URL (con el token) en el log."""
    params = {"cliente": cfg["cliente"], "token": cfg["token"], **params}
    r = requests.post(url, params=params, **kwargs)
    espera = espera_429(r.status_code, r.headers, r.text)
    if espera is not None:
        logger.warning("EstaQ API: límite de autenticaciones (HTTP 429) en %s; se espera %s s y se reintenta una vez.",
                       url.rsplit("/", 1)[-1], espera)
        time.sleep(espera)
        r = requests.post(url, params=params, **kwargs)
    return r


def _consultar(pagina: str, params: dict, cfg: dict = None, timeout: int = TIMEOUT_LECTURA) -> dict:
    """POST de lectura. Devuelve el JSON; lanza EstaqApiError (sin el token en el mensaje)."""
    cfg = cfg or get_api_config()
    if not cfg.get("cliente") or not cfg.get("token"):
        raise EstaqApiError("Falta la API de EstaQ en config.json (estaq → api → cliente y token).")
    # Es una lectura (aunque vaya por POST): un corte de conexión se reintenta una vez.
    for intento in (1, 2):
        try:
            r = _post(f"{cfg['base_url']}/{pagina}", params, cfg, headers={"Accept": "application/json"},
                      timeout=timeout)
            break
        except (requests.ConnectionError, requests.Timeout) as exc:
            if intento == 2:
                raise EstaqApiError(f"No se pudo llamar a la API de EstaQ ({pagina}): {type(exc).__name__}") from None
            time.sleep(2)
        except requests.RequestException as exc:
            raise EstaqApiError(f"No se pudo llamar a la API de EstaQ ({pagina}): {type(exc).__name__}") from None
    try:
        datos = r.json()
    except ValueError:
        raise EstaqApiError(f"La API de EstaQ ({pagina}) respondió HTTP {r.status_code} sin JSON.") from None
    if r.status_code == 401:
        raise EstaqApiError(f"La API de EstaQ rechazó el token ({pagina}): {datos.get('msg') or 'HTTP 401'}.")
    if r.status_code == 429:
        raise EstaqApiError(f"La API de EstaQ está en su límite de autenticaciones ({pagina}): "
                            f"{datos.get('msg') or 'HTTP 429'}")
    if not isinstance(datos, dict):
        raise EstaqApiError(f"La API de EstaQ ({pagina}) devolvió una respuesta inesperada.")
    return datos


def listado(desde: str = None, hasta: str = None, cfg: dict = None) -> list:
    """
    Campañas de EstaQ (todas, de cualquier usuario; también los logueos «Agente») con las claves de
    campana_de_listado. Sin fechas, las de hoy y las vigentes (como el listado web); con desde/hasta
    (AAAA-MM-DD), las de esas fechas.
    """
    params = {"JSON": 1}
    if desde:
        params.update(FechaInicial=desde, FechaFinal=hasta or desde)
    datos = _consultar("Campanna_Listado.php", params, cfg)
    if "LISTADO" not in datos:
        raise EstaqApiError(f"La API de EstaQ no devolvió el listado: {datos.get('msg') or list(datos)[:5]}")
    return [campana_de_listado(x) for x in datos.get("LISTADO") or [] if str(x.get("Codigo") or "").strip()]


def estado_campana(campana_id, cfg: dict = None):
    """Estado en vivo de una campaña (estado_de_respuesta), o None si EstaQ no la encuentra."""
    cid = re.sub(r"\D", "", str(campana_id or ""))
    if not cid:
        return None
    datos = _consultar("Solati_MarcadorEstado.php", {"id_campa": cid, "tabla": "Telefonos"}, cfg, timeout=TIMEOUT)
    if str(datos.get("status")) != "1":
        if "no encontrada" in _normalizar(datos.get("msg")):
            return None
        raise EstaqApiError(f"La API de EstaQ no dio el estado de la campaña #{cid}: {datos.get('msg') or datos}")
    return estado_de_respuesta(datos)


def telefonos(campana_id, status=None, fecha: str = None, cfg: dict = None) -> list:
    """
    Registros de la campaña («Ver Teléfonos») con las claves de registro_de_api, todas las páginas.
    status: un código o una lista (una consulta por código: así el puente lee solo los positivos);
    fecha: solo los modificados desde 'AAAA-MM-DD HH:MM:SS'. Un registro repetido entre páginas
    (EstaQ ordena por última modificación y la campaña sigue marcando) sale una vez.
    Una campaña que no existe devuelve [] (la API no lo distingue de una vacía).
    """
    cid = re.sub(r"\D", "", str(campana_id or ""))
    if not cid:
        raise EstaqApiError("Falta el ID de la campaña.")
    cfg = cfg or get_api_config()
    codigos = [None] if status is None else ([status] if isinstance(status, (int, str)) else list(status))
    salida, vistos = [], set()
    for codigo in codigos:
        for pagina in range(1, MAX_PAGINAS + 1):
            params = {"id_campa": cid, "tabla": "Telefonos", "pagina": pagina}
            if codigo is not None:
                params["status"] = int(codigo)
            if fecha:
                params["fecha"] = fecha
            datos = _consultar("Solati_MarcadorEstadoTelefonos.php", params, cfg)
            if str(datos.get("status")) != "1":
                raise EstaqApiError(f"La API de EstaQ no dio los registros de la campaña #{cid}: "
                                    f"{datos.get('msg') or datos}")
            filas = datos.get("data") or []
            for x in filas:
                clave = (str(x.get("CodCliente")), str(x.get("Telefono1")))
                if clave not in vistos:
                    vistos.add(clave)
                    salida.append(registro_de_api(x))
            limite = _entero(datos.get("limite_pagina")) or POR_PAGINA
            total = _entero(datos.get("total")) or 0
            if len(filas) < limite or pagina * limite >= total:
                break
    return salida


# ─── escritura ───────────────────────────────────────────────────────────────

def agregar_registros(idcamp: str, data: list, config: dict = None) -> dict:
    """
    Agrega los registros a la campaña idcamp (Solati_MarcadorAdd). Devuelve {"status", "texto"}.
        POST {base_url}/Solati_MarcadorAdd.php?cliente={cliente}&token={token}
        {"idcamp": "<campaña EstaQ>", "estaqueue": "1",
         "data": [{"id", "telefono1"…"telefono4", "nombre" (Info1), "consdirec" (Info2),
                   "oblig" (Info3), "identidad" (Info4), "token_url_adminfo" (Adminfo)}, ...]}
    No reintenta (un POST repetido duplicaría tareas en el marcador), salvo tras un HTTP 429 del
    límite de autenticaciones: ese lo rechaza EstaQ antes de procesar nada (_post). Responde
    {"status":1,"id_campa","cantidad_registros","registros_creados" (total de la campaña),"msg"};
    se guarda el texto tal cual (recortado) para revisarlo.
    """
    cfg = config or get_api_config()
    if not cfg.get("cliente") or not cfg.get("token"):
        raise EstaqApiError("Falta la API de EstaQ en config.json (estaq → api → cliente y token).")
    if not data:
        raise EstaqApiError("No hay registros para enviar.")
    url = f"{cfg['base_url']}/Solati_MarcadorAdd.php"
    cuerpo = {"idcamp": str(idcamp), "estaqueue": "1", "data": data}
    try:
        r = _post(url, {}, cfg, json=cuerpo, timeout=TIMEOUT)
    except requests.RequestException as exc:
        # Sin el token en el mensaje.
        raise EstaqApiError(f"No se pudo llamar a la API de EstaQ: {type(exc).__name__}") from None
    texto = (r.text or "").strip()[:1000]
    logger.info("EstaQ API: campaña %s, %s registros → HTTP %s: %s", idcamp, len(data), r.status_code, texto[:200])
    return {"status": r.status_code, "texto": texto}


def reciclar(idcamp, estado: int, nro_veces: int = None, config: dict = None) -> int:
    """
    Vuelve a «No Marcado» (status 0) los registros de la campaña que están en ese estado
    (Solati_MarcadorReciclar; bcrodriguez 17/12/2026: remarcar los «Contestada sin Procesar» que
    quedan). nro_veces: solo los que llevan menos marcaciones que eso. Devuelve registros_afectados.
    No reintenta (salvo el 429 de _post): reciclar dos veces sí devolvería a la cola lo que ya se
    volvió a marcar. Lanza EstaqApiError si EstaQ no confirma.
    """
    cfg = config or get_api_config()
    cid = re.sub(r"\D", "", str(idcamp or ""))
    if not cfg.get("cliente") or not cfg.get("token"):
        raise EstaqApiError("Falta la API de EstaQ en config.json (estaq → api → cliente y token).")
    if not cid:
        raise EstaqApiError("Falta el ID de la campaña.")
    params = {"idcamp": cid, "estaqueue": 1, "estado": int(estado)}
    if nro_veces:
        params["nroVeces"] = int(nro_veces)
    try:
        r = _post(f"{cfg['base_url']}/Solati_MarcadorReciclar.php", params, cfg,
                  headers={"Accept": "application/json"}, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise EstaqApiError(f"No se pudo llamar a la API de EstaQ: {type(exc).__name__}") from None
    try:
        datos = r.json()
    except ValueError:
        raise EstaqApiError(f"La API de EstaQ respondió HTTP {r.status_code} sin JSON al reciclar.") from None
    logger.info("EstaQ API: reciclar campaña %s estado %s → HTTP %s: %s", cid, estado, r.status_code,
                str(datos)[:200])
    if not 200 <= r.status_code < 300 or not isinstance(datos, dict) or str(datos.get("status")) != "1":
        msg = datos.get("msg") if isinstance(datos, dict) else None
        raise EstaqApiError(f"EstaQ no recicló la campaña #{cid}: {msg or f'HTTP {r.status_code}'}")
    return _entero(datos.get("registros_afectados")) or 0
