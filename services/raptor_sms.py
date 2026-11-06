"""
services/raptor_sms.py - Envío de SMS por la API de Raptor desde SMS › Enviar (jtortiz 06/11/2026).

Misma preparación que el envío por COCOM/Infobip (services/sms_service.py): plantilla, columna de
teléfono, exclusiones, lista negra, "ya recibió SMS hoy" y números de control. Solo cambia por
dónde sale. El envío sigue la lógica del Colab "ENVÍO MASIVO SMS - RAPTOR" (bcrodriguez):
  - POST /send SMS por SMS (client signos-tech-q, country_code 57, phone sin el 57, cost_center,
    texto en base64; shorten_urls acorta los links escritos en el texto);
  - MAX_WORKERS envíos a la vez; máximo BLOQUE SMS cada INTERVALO_MINUTOS;
  - reintenta solo si no salió (error de conexión, 429, 5xx); un timeout NO se reintenta porque
    el SMS pudo haber salido (queda como "incierto").
Corre en segundo plano (un envío grande tarda: 30.000 SMS ≥ 15 min) y deja el avance en TRABAJOS.
Un envío de Raptor a la vez (el límite de velocidad es de la cuenta); otro espera en cola.

Al terminar cada bloque guarda (por si Omnic se apaga a mitad de camino):
  - Mensajeria.Omnic_SMS_Raptor_Envios: una fila por SMS con su message_id (para los clics);
  - Temporal.SmsLog: para que "ya recibió SMS hoy" funcione entre COCOM y Raptor y salga en el
    Historial de envíos. resultado 'ENVIADO_RAPTOR' (también los inciertos) o 'FALLIDO';
    bulk_id 'RAPTOR-<trabajo>'; el polling de Infobip no los toma (solo mira PENDIENTE/ENVIADO...).
La copia de prueba (modo_prueba) no envía.
"""

import base64
import json
import logging
import os
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from uuid import uuid4

import requests

from services.sms_service import (
    SinDestinatariosSms, SmsServiceError, guardar_sms_log, mensajes_de_control, preparar_sms,
    telefono_10, verificar_duplicados, verificar_lista_negra,
)

logger = logging.getLogger(__name__)

TABLA_ENVIOS = "capable-arbor-209819.Mensajeria.Omnic_SMS_Raptor_Envios"
BASE_URL = "https://qivc46tntj.execute-api.us-east-1.amazonaws.com/prod"
CLIENT_ID = "signos-tech-q"
COUNTRY_CODE = 57
COST_CENTER = 1            # el del Colab (pendiente confirmar con Raptor: "38 en el aplicativo")
MAX_WORKERS = 5            # envíos simultáneos
BLOQUE = 8000              # máximo BLOQUE SMS cada INTERVALO_MINUTOS
INTERVALO_MINUTOS = 5
MAX_REINTENTOS = 2
TIMEOUT = 20
RESULTADO_OK = "ENVIADO_RAPTOR"
RESULTADO_FALLIDO = "FALLIDO"

TRABAJOS = {}              # id → estado del envío (en memoria)
_candado_trabajos = threading.Lock()
_un_envio_a_la_vez = threading.Lock()


# ---------------------------------------------------------------- configuración

def config_raptor(config_general: dict = None) -> dict:
    """Sección "Raptor" de config.json con lo necesario para enviar."""
    if config_general is None:
        ruta = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.json")
        with open(ruta, encoding="utf-8") as f:
            config_general = json.load(f)
    r = dict(config_general.get("Raptor") or {})
    if not (r.get("x-api-key") or "").strip():
        raise SmsServiceError("Falta 'x-api-key' en la sección 'Raptor' de config.json: no se puede enviar por Raptor.")
    base = (r.get("base_url") or "").strip()
    if not base:
        detalle = (r.get("url") or r.get("url-") or "").strip()
        base = detalle.split("/reports/")[0] if "/reports/" in detalle else BASE_URL
    r["base_url"] = base.rstrip("/")
    return r


# ---------------------------------------------------------------- cliente

class RaptorSender:
    """POST /send de Raptor, una sesión HTTP por hilo (como el Colab)."""

    def __init__(self, cfg: dict):
        self.url = f"{cfg['base_url']}/send"
        self.headers = {"x-api-key": cfg["x-api-key"].strip(), "Content-Type": "application/json"}
        self.client = cfg.get("client") or CLIENT_ID
        self.cost_center = int(cfg.get("cost_center") or COST_CENTER)
        self._local = threading.local()

    def _session(self):
        if not hasattr(self._local, "s"):
            s = requests.Session()
            s.headers.update(self.headers)
            self._local.s = s
        return self._local.s

    def enviar(self, telefono: str, texto: str) -> dict:
        """{ok, message_id, parts, error, incierto}. telefono: 10 dígitos (sin el 57)."""
        payload = {"client": self.client, "country_code": COUNTRY_CODE, "phone": telefono,
                   "cost_center": self.cost_center, "is_flash": 0, "shorten_urls": True,
                   "body": base64.b64encode(texto.encode("utf-8")).decode("ascii")}
        vacio = {"ok": False, "message_id": "", "parts": None, "error": "", "incierto": False}
        ultimo_error = ""
        for intento in range(1, MAX_REINTENTOS + 1):
            try:
                resp = self._session().post(self.url, json=payload, timeout=TIMEOUT)
            except requests.exceptions.Timeout:
                # Pudo haber salido: NO se reintenta para no duplicar
                return {**vacio, "incierto": True, "error": "Timeout: estado incierto, revisar antes de reenviar"}
            except requests.exceptions.RequestException as e:
                ultimo_error = f"Conexión: {e}"[:300]            # no salió: es seguro reintentar
                time.sleep(2 * intento)
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                ultimo_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
                time.sleep(2 * intento)
                continue
            try:
                data = resp.json()
            except ValueError:
                return {**vacio, "error": f"HTTP {resp.status_code}: {resp.text[:200]}"}
            d = data.get("data") or {}
            ok = resp.status_code in (200, 201) and str(data.get("sent", "")).lower() == "yes"
            return {"ok": ok, "message_id": d.get("message_id") or "", "parts": d.get("parts"),
                    "incierto": False,
                    "error": data.get("error_message") or ("" if ok else f"HTTP {resp.status_code}: {resp.text[:200]}")}
        return {**vacio, "error": ultimo_error}


# ---------------------------------------------------------------- filas a guardar (puras)

def _clave(texto) -> str:
    t = unicodedata.normalize("NFKD", str(texto))
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in t if not unicodedata.combining(c)).lower())


def _de_la_fila(row: dict, *nombres) -> str:
    """Valor de la primera columna de la fila cuyo nombre normalizado está en `nombres`."""
    buscados = {_clave(n) for n in nombres}
    for k, v in (row or {}).items():
        if _clave(k) in buscados and v not in (None, ""):
            return str(v).strip()
    return None


def filas_envios(items: list, *, campana: str, usuario: str, ahora_utc: datetime) -> list:
    """Filas para Mensajeria.Omnic_SMS_Raptor_Envios (una por SMS intentado)."""
    salida = []
    for it in items:
        r = it.get("raptor") or {}
        hora = it.get("hora_envio")
        salida.append({
            "message_id": r.get("message_id") or None,
            "telefono": int(re.sub(r"\D", "", it["phone"])),
            "fecha_envio": hora.strftime("%Y-%m-%dT%H:%M:%S") if hora else None,
            "partes": int(r["parts"]) if str(r.get("parts") or "").isdigit() else None,
            "enviado": bool(r.get("ok")),
            "error": r.get("error") or None,
            "texto": it.get("text"),
            "campana": campana or None,
            "Id_campana": _de_la_fila(it.get("row"), "Id_campana", "Id Campana", "IdCampana"),
            "Id_Mensaje_": _de_la_fila(it.get("row"), "Id_Mensaje_", "Id Mensaje", "IdMensaje"),
            "usuario": usuario or None,
            "cargado": ahora_utc.isoformat(),
            "clic": None, "fecha_clic": None, "clic_consultado": None,
        })
    return salida


def _guardar_envios(client, filas: list):
    """Agrega las filas a Omnic_SMS_Raptor_Envios con una carga (no consulta)."""
    from google.cloud import bigquery
    if not filas:
        return
    esquema = client.get_table(TABLA_ENVIOS).schema
    client.load_table_from_json(
        filas, TABLA_ENVIOS,
        job_config=bigquery.LoadJobConfig(schema=esquema, write_disposition="WRITE_APPEND")).result()


# ---------------------------------------------------------------- envío

def preparar_envio(rows, plantilla, client, config_infobip: dict, allow_resend: bool):
    """(items a enviar, detalles, cuántos son números de control). Igual que el envío por COCOM."""
    prepared, details = preparar_sms(rows, plantilla)
    if client:
        phones = [it["phone"] for it in prepared]
        bloqueados = verificar_lista_negra(client, phones)
        duplicados = verificar_duplicados(client, phones)
        permitidos = [it for it in prepared if it["phone"] not in bloqueados]
        if not allow_resend and duplicados:
            permitidos = [it for it in permitidos if it["phone"] not in duplicados]
        details.update({"excluidos_lista_negra": len(bloqueados), "duplicados_hoy": len(duplicados),
                        "total_validos": len(permitidos)})
        prepared = permitidos
    if not prepared:
        raise SinDestinatariosSms("No hay destinatarios válidos después de aplicar las validaciones.")
    control = mensajes_de_control(prepared, plantilla, config_infobip or {}, details.get("phone_column"))
    return control + prepared, details, len(control)


def _actualizar(trabajo_id, **cambios):
    with _candado_trabajos:
        TRABAJOS[trabajo_id].update(cambios)


def estado(trabajo_id) -> dict:
    with _candado_trabajos:
        t = TRABAJOS.get(trabajo_id)
        return dict(t) if t else None


def detener(trabajo_id) -> bool:
    with _candado_trabajos:
        t = TRABAJOS.get(trabajo_id)
        if not t or t["estado"] in ("terminado", "error", "detenido"):
            return False
        t["detener"] = True
        return True


def iniciar_envio(rows, plantilla, *, client, config_general: dict, campaign: str = "", usuario: str = "",
                  query_sql: str = "", allow_resend: bool = False, al_terminar=None) -> dict:
    """Valida y prepara (en la petición, para responder errores al momento) y envía en segundo
    plano. Devuelve {trabajo_id, a_enviar, control, details}. al_terminar(resumen) al final."""
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        raise SmsServiceError("Copia de prueba (WOLKVOX_COPIA_PRUEBA=1): aquí no se envían SMS. "
                              "Validar y vista previa sí funcionan.")
    cfg = config_raptor(config_general)
    items, details, n_control = preparar_envio(rows, plantilla, client, config_general.get("infobip") or {},
                                               allow_resend)
    trabajo_id = uuid4().hex[:10]
    with _candado_trabajos:
        TRABAJOS[trabajo_id] = {
            "id": trabajo_id, "estado": "en_cola", "total": len(items), "control": n_control,
            "hechos": 0, "enviados": 0, "fallidos": 0, "inciertos": 0, "bloque": 0,
            "bloques": -(-len(items) // BLOQUE), "campana": campaign, "usuario": usuario,
            "inicio": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "fin": None, "error": None,
            "siguiente_bloque": None, "registro": {"envios": 0, "smslog": 0, "errores": []},
            "errores_ejemplo": [], "detener": False,
        }
    hilo = threading.Thread(target=_correr, name=f"raptor-{trabajo_id}", daemon=True,
                            args=(trabajo_id, items, plantilla, cfg, client, campaign, usuario, query_sql,
                                  al_terminar))
    hilo.start()
    return {"trabajo_id": trabajo_id, "a_enviar": len(items) - n_control, "control": n_control,
            "details": details}


def _correr(trabajo_id, items, plantilla, cfg, client, campaign, usuario, query_sql, al_terminar):
    import pytz
    co = pytz.timezone("America/Bogota")
    t0 = time.time()
    try:
        with _un_envio_a_la_vez:
            _actualizar(trabajo_id, estado="enviando")
            sender = RaptorSender(cfg)
            bulk = f"RAPTOR-{trabajo_id}"
            bloques = [items[i:i + BLOQUE] for i in range(0, len(items), BLOQUE)]
            for n, bloque in enumerate(bloques, 1):
                if estado(trabajo_id).get("detener"):
                    break
                inicio_bloque = time.time()
                _actualizar(trabajo_id, bloque=n, siguiente_bloque=None)

                def tarea(it):
                    if estado(trabajo_id).get("detener"):
                        return it, None
                    it["hora_envio"] = datetime.now(co).replace(tzinfo=None)
                    return it, sender.enviar(telefono_10(it["phone"]), it["text"])

                hechos = []
                with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
                    for fut in as_completed([ex.submit(tarea, it) for it in bloque]):
                        it, r = fut.result()
                        if r is None:
                            continue
                        it["raptor"] = r
                        it["message_id"], it["bulk_id"] = r.get("message_id") or "", bulk
                        hechos.append(it)
                        with _candado_trabajos:
                            t = TRABAJOS[trabajo_id]
                            t["hechos"] += 1
                            if r["ok"]:
                                t["enviados"] += 1
                            elif r["incierto"]:
                                t["inciertos"] += 1
                            else:
                                t["fallidos"] += 1
                                if len(t["errores_ejemplo"]) < 5 and r.get("error"):
                                    t["errores_ejemplo"].append(r["error"][:200])
                _guardar_bloque(trabajo_id, client, hechos, campaign, usuario, plantilla)

                if n < len(bloques) and not estado(trabajo_id).get("detener"):
                    espera = INTERVALO_MINUTOS * 60 - (time.time() - inicio_bloque)
                    if espera > 0:
                        _actualizar(trabajo_id, siguiente_bloque=datetime.fromtimestamp(time.time() + espera)
                                    .strftime("%H:%M:%S"))
                        fin_espera = time.time() + espera
                        while time.time() < fin_espera and not estado(trabajo_id).get("detener"):
                            time.sleep(2)
            final = "detenido" if estado(trabajo_id).get("detener") else "terminado"
            _actualizar(trabajo_id, estado=final, fin=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        siguiente_bloque=None)
    except Exception as e:
        logger.exception(f"❌ Envío Raptor {trabajo_id}: {e}")
        _actualizar(trabajo_id, estado="error", error=f"{type(e).__name__}: {e}"[:400],
                    fin=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    resumen = estado(trabajo_id)
    resumen["duracion"] = round(time.time() - t0, 1)
    if al_terminar:
        try:
            al_terminar(resumen)
        except Exception:
            logger.exception("❌ Envío Raptor: no se pudo registrar el final")


def _guardar_bloque(trabajo_id, client, hechos, campaign, usuario, plantilla):
    """Guarda lo enviado en el bloque en Omnic_SMS_Raptor_Envios y SmsLog. Un error al guardar no
    deshace el envío: queda en el avance para que se vea."""
    if not hechos or not client:
        return
    errores = []
    try:
        _guardar_envios(client, filas_envios(hechos, campana=campaign, usuario=usuario,
                                             ahora_utc=datetime.now(timezone.utc)))
        guardadas_envios = len(hechos)
    except Exception as e:
        logger.error(f"❌ Envío Raptor {trabajo_id}: no se guardó en {TABLA_ENVIOS}: {e}")
        errores.append(f"Omnic_SMS_Raptor_Envios: {e}"[:300])
        guardadas_envios = 0
    guardadas_log = 0
    salieron = [it for it in hechos if it["raptor"]["ok"] or it["raptor"]["incierto"]]
    no_salieron = [it for it in hechos if not (it["raptor"]["ok"] or it["raptor"]["incierto"])]
    for grupo, resultado in ((salieron, RESULTADO_OK), (no_salieron, RESULTADO_FALLIDO)):
        if grupo:
            r = guardar_sms_log(client, grupo, campaign=campaign, usuario=usuario, bulk_ids=[],
                                reenvios=set(), status=resultado, plantilla=plantilla)
            guardadas_log += r["guardados"]
            errores += [f"SmsLog: {x}" for x in r["errores"]]
    with _candado_trabajos:
        reg = TRABAJOS[trabajo_id]["registro"]
        reg["envios"] += guardadas_envios
        reg["smslog"] += guardadas_log
        reg["errores"] = (reg["errores"] + errores)[:5]
