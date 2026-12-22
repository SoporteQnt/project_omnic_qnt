"""
google_chat.py — Publica mensajes en espacios de Google Chat con webhooks entrantes
(bcrodriguez 21/12/2026; primer uso: alertas de TMO del marcador en «Toma Comercial Analítica»).

Configuración (config.json, nunca en git: la URL del webhook trae llave y token y quien la
tenga puede escribir en el espacio):

    "google_chat": {
        "activo": false,                 # solo true en UNA copia, o cada mensaje sale dos veces
        "espacios": {"tmo": "https://chat.googleapis.com/v1/spaces/.../messages?key=...&token=..."}
    }

Reglas:
  - Los jobs solo envían con google_chat.activo = true (`enviar`).
  - En modo copia de prueba (WOLKVOX_COPIA_PRUEBA=1) nunca se envía nada.
  - Nunca se escribe la URL en el log (solo el nombre del espacio y el resultado).
  - No reintenta: un POST que llegó a Google ya quedó publicado; un error se devuelve y el
    llamador decide.

Prueba a mano (envía aunque activo sea false, nunca en copia de prueba):
    python google_chat.py prueba tmo ["texto"]

Sin Flask: `publicar` recibe la función de POST, para probarlo con un falso.
"""
import json
import os
import re
import sys
from datetime import datetime

import modo_prueba

TIMEOUT_SEG = 20
MAX_TEXTO = 4000          # Google Chat acepta ~32 KB; los mensajes largos se leen mal en el chat
PATRON_URL = re.compile(r"^https://chat\.googleapis\.com/v1/spaces/[^/]+/messages\?.*\bkey=.+&?.*\btoken=")


class ErrorGoogleChat(RuntimeError):
    """No se pudo publicar en Google Chat (configuración, bloqueo o respuesta de Google)."""


def leer_config(config: dict) -> dict:
    c = (config or {}).get("google_chat") or {}
    return {"activo": bool(c.get("activo", False)), "espacios": dict(c.get("espacios") or {})}


def url_espacio(cfg: dict, espacio: str) -> str:
    url = (cfg.get("espacios") or {}).get(espacio) or ""
    if not url:
        raise ErrorGoogleChat(f"No hay webhook para el espacio «{espacio}» en config.json google_chat.espacios")
    if not PATRON_URL.match(url):
        raise ErrorGoogleChat(f"El webhook del espacio «{espacio}» no parece una URL de Google Chat")
    return url


def id_espacio(url: str) -> str:
    m = re.search(r"/spaces/([^/]+)/", url or "")
    return m.group(1) if m else ""


def mencion_todos() -> str:
    return "<users/all>"


def mencion(user_id) -> str:
    """@mención de una persona: necesita el ID numérico de su cuenta de Google, no el nombre."""
    return f"<users/{user_id}>"


def cuerpo(texto: str, tarjeta: dict = None) -> dict:
    """Mensaje del webhook: texto (las @menciones solo funcionan aquí, no dentro de la
    tarjeta) y, opcional, una tarjeta cardsV2 ({"header", "sections"})."""
    texto = (texto or "").strip()
    if not texto and not tarjeta:
        raise ErrorGoogleChat("Mensaje vacío")
    if len(texto) > MAX_TEXTO:
        texto = texto[:MAX_TEXTO - 1] + "…"
    m = {"text": texto} if texto else {}
    if tarjeta:
        m["cardsV2"] = [{"cardId": tarjeta.get("id") or "omnic", "card": {k: v for k, v in tarjeta.items() if k != "id"}}]
    return m


def motivo_bloqueo(environ=None):
    if modo_prueba.es_copia_prueba(environ):
        return "Copia de prueba: no se publica en Google Chat"
    return None


def publicar(url: str, mensaje: dict, post, environ=None) -> dict:
    """POST del mensaje al webhook. `post(url, json=, timeout=)` como requests.post."""
    bloqueo = motivo_bloqueo(environ)
    if bloqueo:
        raise ErrorGoogleChat(bloqueo)
    r = post(url, json=mensaje, timeout=TIMEOUT_SEG)
    if getattr(r, "status_code", 0) != 200:
        # El cuerpo de error de Google no trae la URL; se corta por si acaso.
        raise ErrorGoogleChat(f"Google Chat respondió {getattr(r, 'status_code', '?')}: {str(getattr(r, 'text', ''))[:300]}")
    try:
        datos = r.json()
    except Exception:
        datos = {}
    return {"name": datos.get("name"), "hora": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}


def _post_requests(url, json=None, timeout=None):
    import requests
    return requests.post(url, json=json, timeout=timeout,
                         headers={"Content-Type": "application/json; charset=UTF-8"})


def _log(msg: str) -> None:
    # Nunca importar backend aquí: importarlo arranca el scheduler con las programaciones
    # reales (pasó el 21/12/2026 con el comando de prueba). Solo si la app ya lo cargó.
    backend = sys.modules.get("backend")
    if backend is not None and hasattr(backend, "log_activity"):
        try:
            backend.log_activity(msg)
            return
        except Exception:
            pass
    print(msg)


def enviar(config: dict, espacio: str, texto: str, post=None, environ=None, forzar: bool = False,
           tarjeta: dict = None) -> dict:
    """Publica `texto` en el espacio. Los jobs llaman sin forzar: con activo = false no envía
    y devuelve {"enviado": False, "motivo": ...}."""
    cfg = leer_config(config)
    if not cfg["activo"] and not forzar:
        return {"enviado": False, "motivo": "google_chat.activo = false en esta copia"}
    url = url_espacio(cfg, espacio)
    try:
        res = publicar(url, cuerpo(texto, tarjeta), post or _post_requests, environ=environ)
    except ErrorGoogleChat as e:
        _log(f"[GOOGLE CHAT] {espacio}: no se publicó ({e})")
        raise
    _log(f"[GOOGLE CHAT] {espacio}: mensaje publicado ({len(texto or '')} caracteres{', con tarjeta' if tarjeta else ''})")
    return {"enviado": True, **res}


def _cargar_config() -> dict:
    ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
    with open(ruta, encoding="utf-8") as f:
        return json.load(f)


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "prueba":
        esp = sys.argv[2]
        txt = sys.argv[3] if len(sys.argv) > 3 else (
            f"Prueba de Omnic ({datetime.now():%d/%m/%Y %H:%M}). Si ves este mensaje, el webhook funciona.")
        print(enviar(_cargar_config(), esp, txt, forzar=True))
    else:
        print("Uso: python google_chat.py prueba <espacio> [\"texto\"]")
