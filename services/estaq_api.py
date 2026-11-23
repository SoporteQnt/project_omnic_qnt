"""
services/estaq_api.py — API de EstaQ para agregar registros a una campaña que ya existe
(Solati_MarcadorAdd, la misma llamada que hace el nodo [66] de los flujos Wolkvox 61153/61171/61174).

    POST {base_url}/Solati_MarcadorAdd.php?cliente={cliente}&token={token}
    {"idcamp": "<campaña EstaQ>", "estaqueue": "1",
     "data": [{"id", "telefono1", "nombre", "consdirec", "token_url_adminfo", "oblig"}, ...]}

Cada registro crea una tarea REAL en el marcador. Credenciales en config.json, sección
"estaq" → "api": {"base_url", "cliente", "token"} (nunca en el código). La respuesta no está
documentada: se guarda el texto tal cual (recortado) para revisarlo.
"""
import json
import logging
import os

import requests

logger = logging.getLogger(__name__)

CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config.json")
TIMEOUT = 60   # el flujo de Wolkvox usa 60 s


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


def agregar_registros(idcamp: str, data: list, config: dict = None) -> dict:
    """
    Agrega los registros a la campaña idcamp. Devuelve {"status", "texto"}.
    No reintenta: un POST repetido duplicaría tareas en el marcador.
    """
    cfg = config or get_api_config()
    if not cfg.get("cliente") or not cfg.get("token"):
        raise EstaqApiError("Falta la API de EstaQ en config.json (estaq → api → cliente y token).")
    if not data:
        raise EstaqApiError("No hay registros para enviar.")
    url = f"{cfg['base_url']}/Solati_MarcadorAdd.php"
    cuerpo = {"idcamp": str(idcamp), "estaqueue": "1", "data": data}
    try:
        r = requests.post(url, params={"cliente": cfg["cliente"], "token": cfg["token"]},
                          json=cuerpo, timeout=TIMEOUT)
    except requests.RequestException as exc:
        # Sin el token en el mensaje.
        raise EstaqApiError(f"No se pudo llamar a la API de EstaQ: {type(exc).__name__}") from None
    texto = (r.text or "").strip()[:1000]
    logger.info("EstaQ API: campaña %s, %s registros → HTTP %s: %s", idcamp, len(data), r.status_code, texto[:200])
    return {"status": r.status_code, "texto": texto}
