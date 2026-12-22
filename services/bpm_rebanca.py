"""
services/bpm_rebanca.py — cargue de la licuadora al BPM de Rebanca (jcdelgadillo 13/11/2026).

Lo mismo que «Paso 4 cargue BPM» (notebook que se corría en VS Code): token con
POST /api/auth/login/rebanca-interno y POST /api/GenericFunctions/bulk-update con
{"tipoObjeto": "Contacto", "registros": [{"ID_salesforce", "con_campanaAccion"}]} en lotes de 5.000,
3 intentos por lote. El campo con_campanaAccion es el texto de la oferta que ve el asesor.

Credenciales en config.json → licuadora.bpm {url, usuario, clave} (nunca en el código).
La copia de prueba no carga nada (AccionBloqueadaEnCopia).
"""

import time

import requests

from modo_prueba import AccionBloqueadaEnCopia, es_copia_prueba

URL_DEFECTO = "https://apirebanca.qnt.com.co"
LOTE = 5000
INTENTOS = 3
PAUSA = 1


def config_bpm(config: dict) -> dict:
    c = ((config or {}).get("licuadora") or {}).get("bpm") or {}
    return {"url": (c.get("url") or URL_DEFECTO).rstrip("/"), "usuario": c.get("usuario") or "",
            "clave": c.get("clave") or ""}


def falta_config(config: dict) -> str | None:
    c = config_bpm(config)
    if not c["usuario"] or not c["clave"]:
        return "Falta el usuario o la clave del BPM en config.json (licuadora.bpm)."
    return None


def token(config: dict) -> str:
    c = config_bpm(config)
    r = requests.post(f"{c['url']}/api/auth/login/rebanca-interno",
                      json={"username": c["usuario"], "password": c["clave"]}, timeout=30)
    r.raise_for_status()
    return r.json()["token"]


def cargar(config: dict, registros, avance=lambda hechos, total, errores: None, detener=lambda: False) -> dict:
    """
    registros: DataFrame con ID_salesforce y con_campanaAccion. Devuelve total, exitosos, errores y
    los IDs de los lotes que fallaron (para reintentar solo esos).
    """
    if es_copia_prueba():
        raise AccionBloqueadaEnCopia("La copia de prueba no carga la licuadora al BPM.")
    falta = falta_config(config)
    if falta:
        raise RuntimeError(falta)
    c = config_bpm(config)
    tk = token(config)
    url = f"{c['url']}/api/GenericFunctions/bulk-update"
    total = len(registros)
    exitosos, fallidos, ultimo_error = 0, [], ""
    filas = registros[["ID_salesforce", "con_campanaAccion"]].fillna("").astype(str).to_dict("records")
    for i in range(0, total, LOTE):
        if detener():
            break
        lote = filas[i:i + LOTE]
        ok = False
        for intento in range(INTENTOS):
            try:
                r = requests.post(url, headers={"Authorization": f"Bearer {tk}", "Content-Type": "application/json"},
                                  json={"tipoObjeto": "Contacto", "registros": lote}, timeout=90)
                if r.status_code == 401:  # token vencido en una carga larga
                    tk = token(config)
                    continue
                cuerpo = r.json() if r.content else {}
                if r.status_code == 200 and cuerpo.get("success", True):
                    ok = True
                    break
                ultimo_error = f"HTTP {r.status_code}: {str(cuerpo.get('error') or r.text)[:200]}"
            except Exception as e:  # conexión, JSON inválido
                ultimo_error = str(e)[:200]
            time.sleep(PAUSA * (intento + 1))
        if ok:
            exitosos += len(lote)
        else:
            fallidos.extend(x["ID_salesforce"] for x in lote)
        avance(min(i + LOTE, total), total, len(fallidos))
        time.sleep(PAUSA)
    return {"total": total, "exitosos": exitosos, "errores": len(fallidos), "fallidos": fallidos,
            "ultimo_error": ultimo_error if fallidos else ""}
