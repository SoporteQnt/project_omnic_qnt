"""
Modo copia de prueba.

Con la variable de entorno WOLKVOX_COPIA_PRUEBA=1 la aplicación arranca como
copia de prueba y omite escrituras automáticas a producción:
  - no inicia las descargas CDR/AMD ni el bigquery_processor programado
    (backend.init_auto_download_on_startup), que escriben en
    Operacion_Analitica.Embudos_Robot_Advanced;
  - no escribe en Temporal.WolkvoxLog (app.guardar_wolkvox_log);
  - no sincroniza campañas a BigQuery (POST /config-bigquery/sync);
  - solo actúa sobre la campaña 20213 del servidor 'prueba', que debe apuntar
    a wv0016.wolkvox.com: iniciar, detener, limpiar, cargar, AutoCampaign,
    handlers de API, flujo de campañas, buscador de programaciones y limpieza
    diaria rechazan cualquier otro servidor, host o campaña
    (motivo_bloqueo_objetivo); el Tablero solo muestra la 20213;
  - bloquea el reporte CDR de toda la instancia y /api/invoke;
  - marca como 'bloqueado_copia' las programaciones fuera de lo permitido,
    desactiva esas AutoCampaigns y no deja crearlas ni reactivarlas;
  - revisa carpeta y puerto al arrancar (proteger_arranque_copia_prueba).

Sin la variable (o con cualquier otro valor) todo funciona como siempre.
"""

import os
import sys
from urllib.parse import urlsplit

VARIABLE_COPIA_PRUEBA = "WOLKVOX_COPIA_PRUEBA"
PUERTO_APP_REAL = 5000
SERVIDOR_PRUEBA = "prueba"
# Única instancia y única campaña sobre las que puede actuar la copia de prueba.
HOST_PERMITIDO = "wv0016.wolkvox.com"
CAMPANAS_PERMITIDAS = ("20213",)


class AccionBloqueadaEnCopia(RuntimeError):
    """Acción sobre Wolkvox rechazada porque la copia de prueba solo actúa sobre 'prueba'."""


def es_copia_prueba(environ=None) -> bool:
    """True solo si WOLKVOX_COPIA_PRUEBA vale exactamente '1'."""
    entorno = os.environ if environ is None else environ
    return str(entorno.get(VARIABLE_COPIA_PRUEBA, "")).strip() == "1"


def motivo_bloqueo_servidor(server_name, environ=None):
    """
    En copia de prueba, devuelve por qué se rechaza actuar sobre server_name
    (cualquier servidor que no sea exactamente 'prueba'). Fuera de la copia de
    prueba, o si es 'prueba', devuelve None.
    """
    if not es_copia_prueba(environ):
        return None
    if server_name == SERVIDOR_PRUEBA:
        return None
    return (
        f"Bloqueado en copia de prueba (WOLKVOX_COPIA_PRUEBA=1): solo se permite "
        f"actuar sobre el servidor '{SERVIDOR_PRUEBA}', no sobre '{server_name}'."
    )


def exigir_servidor_prueba(server_name, environ=None) -> None:
    """Lanza AccionBloqueadaEnCopia si motivo_bloqueo_servidor rechaza el servidor."""
    motivo = motivo_bloqueo_servidor(server_name, environ)
    if motivo:
        raise AccionBloqueadaEnCopia(motivo)


def url_base_de_config(url_config) -> str:
    """URL base a partir del valor 'url' de un servidor (URL completa o prefijo tipo 0016)."""
    valor = str(url_config or "").strip().rstrip("/")
    if not valor:
        return ""
    if valor.lower().startswith(("http://", "https://")):
        return valor
    return f"https://wv{valor}.wolkvox.com"


def host_de_url(url) -> str:
    """Host (sin credenciales ni puerto por defecto) de una URL, en minúsculas."""
    try:
        return (urlsplit(str(url or "").strip()).hostname or "").lower()
    except ValueError:
        return ""


def url_config_servidor_prueba() -> str:
    """Valor 'url' del servidor 'prueba' en config.json ('' si no existe)."""
    try:
        from servers import get_server
        servidor = get_server(SERVIDOR_PRUEBA) or {}
    except Exception:
        return ""
    return str(servidor.get("url") or "")


def motivo_bloqueo_destino(url, environ=None, url_config_prueba=None):
    """
    En copia de prueba, rechaza una URL cuyo host no sea el del servidor
    'prueba' (cubre URLs fijas o configuradas que apunten a otro servidor).
    Además, el servidor 'prueba' debe apuntar a HOST_PERMITIDO.
    """
    if not es_copia_prueba(environ):
        return None
    if url_config_prueba is None:
        url_config_prueba = url_config_servidor_prueba()
    host_prueba = host_de_url(url_base_de_config(url_config_prueba))
    if host_prueba != HOST_PERMITIDO:
        return (
            f"Bloqueado en copia de prueba (WOLKVOX_COPIA_PRUEBA=1): el servidor "
            f"'{SERVIDOR_PRUEBA}' debe apuntar a {HOST_PERMITIDO}, no a "
            f"'{host_prueba or 'sin URL configurada'}'."
        )
    host = host_de_url(url)
    if host == host_prueba:
        return None
    return (
        f"Bloqueado en copia de prueba (WOLKVOX_COPIA_PRUEBA=1): el destino "
        f"'{host or 'sin host'}' no es el servidor '{SERVIDOR_PRUEBA}' "
        f"('{host_prueba}')."
    )


def _normalizar_campana(campaign_id) -> str:
    return str(campaign_id if campaign_id is not None else "").strip()


def motivo_bloqueo_campana(campaign_id, environ=None):
    """En copia de prueba, rechaza cualquier campaña fuera de CAMPANAS_PERMITIDAS."""
    if not es_copia_prueba(environ):
        return None
    if _normalizar_campana(campaign_id) in CAMPANAS_PERMITIDAS:
        return None
    return (
        f"Bloqueado en copia de prueba (WOLKVOX_COPIA_PRUEBA=1): solo se permite "
        f"la campaña {', '.join(CAMPANAS_PERMITIDAS)}, no '{campaign_id}'."
    )


def motivo_bloqueo_objetivo(server_name, campaign_id, url=None, environ=None):
    """
    En copia de prueba, por qué se rechaza actuar sobre (servidor, campaña[, url]).
    Permitido solo: servidor 'prueba', campaña permitida y, si se da la URL,
    host del servidor 'prueba' (que debe ser HOST_PERMITIDO).
    """
    motivo = motivo_bloqueo_servidor(server_name, environ) or motivo_bloqueo_campana(campaign_id, environ)
    if motivo or url is None:
        return motivo
    return motivo_bloqueo_destino(url, environ)


def exigir_objetivo_permitido(server_name, campaign_id, url=None, environ=None) -> None:
    """Lanza AccionBloqueadaEnCopia si motivo_bloqueo_objetivo rechaza el objetivo."""
    motivo = motivo_bloqueo_objetivo(server_name, campaign_id, url, environ)
    if motivo:
        raise AccionBloqueadaEnCopia(motivo)


def motivo_bloqueo_solo_lectura_global(nombre, environ=None):
    """En copia de prueba se bloquean las consultas que no son de una campaña concreta."""
    if not es_copia_prueba(environ):
        return None
    return (
        f"Bloqueado en copia de prueba (WOLKVOX_COPIA_PRUEBA=1): {nombre} no está "
        f"disponible; la copia solo actúa sobre la campaña {', '.join(CAMPANAS_PERMITIDAS)}."
    )


def id_de_campana_wolkvox(fila) -> str:
    """ID de campaña de una fila de Wolkvox (campaign_id, o '20213 - Nombre' en 'campaign')."""
    if not isinstance(fila, dict):
        return ""
    for clave in ("campaign_id", "id"):
        valor = _normalizar_campana(fila.get(clave))
        if valor:
            return valor
    nombre = _normalizar_campana(fila.get("campaign"))
    return nombre.split("-")[0].strip() if nombre else ""


def puerto_configurado(environ=None) -> int:
    """Mismo cálculo que app.run: PORT o 5000. Lanza ValueError si PORT no es un número."""
    entorno = os.environ if environ is None else environ
    return int(str(entorno.get("PORT", str(PUERTO_APP_REAL))).strip())


def _normalizar(ruta) -> str:
    return os.path.normcase(os.path.realpath(str(ruta)))


def revisar_arranque_copia(ruta_app, carpeta_actual, environ):
    """
    Revisa el arranque de una copia de prueba.
    Devuelve (lineas_informativas, errores). Sin errores → se puede arrancar.
    """
    ruta_app = os.path.realpath(str(ruta_app))
    carpeta_copia = os.path.dirname(ruta_app)
    carpeta_actual = os.path.realpath(str(carpeta_actual))

    errores = []
    try:
        puerto = puerto_configurado(environ)
        texto_puerto = str(puerto)
    except ValueError:
        puerto = None
        texto_puerto = f"{environ.get('PORT')!r} (inválido)"
        errores.append(f"PORT={environ.get('PORT')!r} no es un número de puerto válido.")

    info = [
        "🧪 ================= COPIA DE PRUEBA (WOLKVOX_COPIA_PRUEBA=1) =================",
        f"🧪 app.py en ejecución: {ruta_app}",
        f"🧪 Carpeta actual:      {carpeta_actual}",
        f"🧪 Puerto:              {texto_puerto}",
    ]

    if _normalizar(carpeta_actual) != _normalizar(carpeta_copia):
        errores.append(
            f"La carpeta actual ({carpeta_actual}) no es la carpeta de la copia "
            f"({carpeta_copia}). Entra a la carpeta de la copia (cd) antes de arrancar: "
            f"config.py busca config.json primero en la carpeta actual."
        )
    if puerto == PUERTO_APP_REAL:
        errores.append(
            f"El puerto {PUERTO_APP_REAL} es el de la aplicación real. "
            f"Define PORT con otro puerto (por ejemplo, $env:PORT = \"5001\")."
        )
    return info, errores


def _escribir(linea, salida):
    try:
        print(linea, file=salida, flush=True)
    except UnicodeEncodeError:
        # Consola sin soporte de emojis: se imprime igual, sin los caracteres raros.
        print(linea.encode("ascii", "replace").decode("ascii"), file=salida, flush=True)


def proteger_arranque_copia_prueba(ruta_app, environ=None, carpeta_actual=None,
                                   salida=None, terminar=None) -> None:
    """
    Si WOLKVOX_COPIA_PRUEBA=1: imprime ruta del app.py, carpeta actual y puerto
    (líneas que empiezan por 🧪) y, si la carpeta actual no es la de la copia o
    el puerto es 5000, imprime el error y termina el proceso sin arrancar.
    Sin la variable no hace nada.
    """
    entorno = os.environ if environ is None else environ
    if not es_copia_prueba(entorno):
        return
    carpeta_actual = os.getcwd() if carpeta_actual is None else carpeta_actual
    salida = sys.stdout if salida is None else salida
    terminar = sys.exit if terminar is None else terminar

    info, errores = revisar_arranque_copia(ruta_app, carpeta_actual, entorno)
    for linea in info:
        _escribir(linea, salida)
    if errores:
        _escribir("❌ ARRANQUE CANCELADO: la copia de prueba no se inició.", salida)
        for error in errores:
            _escribir(f"❌ {error}", salida)
        terminar(2)
        return
    _escribir("🧪 Revisión de arranque OK: carpeta y puerto de la copia.", salida)
