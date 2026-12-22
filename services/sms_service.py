#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from datetime import timedelta

import json
import re
import time 
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple, Set
from uuid import uuid4
from database import db, ProgramacionSms
import requests
import logging
import pandas as pd
from services.sms_variables import columna_de_variable, parecidas, resolver_variables
from services.errores import marcar_claro
from services.variables import poner_ids

logger = logging.getLogger(__name__)
COLOMBIA_TZ = timezone(timedelta(hours=-5))

# ========== CONSTANTES ==========
PHONE_COLUMNS = (
    "celular", "telefono", "teléfono", "tel", "movil", "móvil", "phone",
    "numero", "número", "telephone", "tel1", "cel", "cellphone",
)
VARIABLE_PATTERN = re.compile(r"{{\s*([^{}]+?)\s*}}")
SMS_LOG_TABLE = "capable-arbor-209819.Temporal.SmsLog"
SCHEDULE_TABLE = "capable-arbor-209819.Temporal.ProgramacionSMS"
BLACKLIST_TABLE = "capable-arbor-209819.Tablas_Reporteria.Telefonos_Tutela"

# 🔥 NUEVO: Tabla para reportes de entrega
SMS_DELIVERY_REPORTS_TABLE = "capable-arbor-209819.Temporal.SmsDeliveryReports"

BATCH_SIZE = 100
MAX_WORKERS = 3
MAX_REINTENTOS = 2

# 🔥 NUEVO: Configuración de polling
POLLING_BATCH_SIZE = 1000
POLLING_MAX_HOURS = 48  # Solo consultar mensajes de las últimas 48h

# SmsLog se guarda en INSERTs de esta cantidad de filas: cada fila lleva 14
# parámetros y BigQuery no acepta tantos parámetros en una sola consulta (un
# envío grande se quedaba sin registrar).
SMS_LOG_FILAS_POR_INSERT = 500


class SmsServiceError(Exception):
    """Error que se puede mostrar de forma segura en la interfaz."""
    pass


class SinDestinatariosSms(SmsServiceError):
    """Lista negra y duplicados del día quitaron a todos: no se llamó a Infobip.
    En una vuelta de una recurrente cada N minutos es una vuelta sin envío, no un error."""


# ==================================================
# 📡 CLIENTE INFOBIP V2 (CON ACORTAMIENTO)
# ==================================================

class InfobipSenderV2:
    def __init__(self, api_key: str, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"App {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json"
        })

    def enviar_lote(self, lista_mensajes: List[Dict], reintentos: int = MAX_REINTENTOS) -> Dict:
        """
        Envía un lote de mensajes a Infobip con acortamiento de URLs y devuelve
        su respuesta. Si no sale lanza SmsServiceError con la causa en claro
        (sin conexión, límite, clave, rechazo de Infobip). Solo se reintenta
        cuando el lote seguro no salió: no conectó, 429 (límite) o 503. Si
        Infobip no respondió a tiempo el lote pudo haber salido: no se reintenta
        (duplicaría los SMS).
        """
        url = f"{self.base_url}/sms/2/text/advanced"

        payload = {
            "messages": lista_mensajes,
            "urlOptions": {
                "shortenUrl": True,
                "trackClicks": True,
                "removeProtocol": False
            }
        }

        logger.info(f"📤 Enviando lote de {len(payload['messages'])} SMS a Infobip (URLs se acortarán automáticamente)")
        logger.debug(f"📦 Payload: {json.dumps(payload, ensure_ascii=False)[:500]}...")

        motivo = ""
        for intento in range(1, reintentos + 1):
            try:
                resp = self.session.post(url, json=payload, timeout=(6, 60))
            except requests.exceptions.ConnectTimeout as e:
                motivo = "Sin conexión con Infobip: no se pudo conectar. Revisa el internet del equipo."
                logger.warning(f"⚠️ Intento {intento}/{reintentos}: {e}")
            except requests.exceptions.ConnectionError as e:
                if not re.search(r"NewConnectionError|Failed to establish|NameResolution|getaddrinfo", str(e)):
                    # Se cortó con el lote ya enviado: pudo haber salido.
                    logger.error(f"❌ Infobip cortó la conexión durante el envío del lote: {e}")
                    raise marcar_claro(SmsServiceError(
                        "Infobip cortó la conexión durante el envío: el lote pudo haber salido. "
                        "Revisa el dashboard antes de reenviar."))
                motivo = "Sin conexión con Infobip: no se pudo conectar. Revisa el internet del equipo."
                logger.warning(f"⚠️ Intento {intento}/{reintentos}: {e}")
            except requests.exceptions.Timeout as e:
                logger.error(f"❌ Infobip no respondió a tiempo al enviar el lote: {e}")
                raise marcar_claro(SmsServiceError(
                    "Infobip no respondió a tiempo: el lote pudo haber salido. Revisa el dashboard antes de reenviar."))
            else:
                if resp.status_code in (200, 201):
                    logger.info(f"✅ Lote enviado exitosamente (URLs acortadas)")
                    return resp.json()
                detalle = _detalle_infobip(resp)
                logger.warning(f"⚠️ Intento {intento}/{reintentos}: Infobip respondió {resp.status_code} {detalle}")
                motivo = _motivo_http_infobip(resp.status_code, detalle)
                if resp.status_code not in (429, 503):
                    raise marcar_claro(SmsServiceError(motivo))
            if intento < reintentos:
                time.sleep((5 if "límite" in motivo else 2) * intento)
        raise marcar_claro(SmsServiceError(motivo or "Infobip no aceptó el lote."))


def _detalle_infobip(resp) -> str:
    """Texto del error que manda Infobip (requestError.serviceException), o el inicio del cuerpo."""
    try:
        excepcion = (resp.json().get("requestError") or {}).get("serviceException") or {}
        if excepcion:
            return f"{excepcion.get('messageId', '')}: {excepcion.get('text', '')}".strip(": ")
    except ValueError:
        pass
    return (resp.text or "")[:200]


def _motivo_http_infobip(codigo: int, detalle: str) -> str:
    """Causa en claro de una respuesta de Infobip que no es 200."""
    if codigo in (401, 403):
        return f"Infobip rechazó la clave de acceso (api_key en config.json): revísala. (HTTP {codigo})"
    if codigo == 429:
        return "Infobip no deja enviar tantos lotes seguidos (límite de la API, HTTP 429): espera unos minutos."
    if codigo == 503:
        return "Infobip no está disponible en este momento (HTTP 503): intenta en unos minutos."
    if "credit" in detalle.lower() or "balance" in detalle.lower():
        return f"Sin saldo en Infobip: recarga la cuenta para poder enviar. ({detalle})"
    return f"Infobip rechazó el lote (HTTP {codigo}): {detalle or 'sin detalle'}"


# Motivos de rechazo por mensaje (status.name de Infobip) → texto claro.
MOTIVOS_RECHAZO = {
    "REJECTED_NOT_ENOUGH_CREDITS": "sin saldo en Infobip (recarga la cuenta)",
    "REJECTED_DESTINATION": "número de destino inválido o bloqueado",
    "REJECTED_INVALID_DESTINATION": "número de destino inválido",
    "REJECTED_PREFIX_MISSING": "número sin indicativo de país",
    "REJECTED_SENDER": "remitente (sender_id) no permitido",
    "REJECTED_ROUTE_NOT_AVAILABLE": "ruta no disponible para ese operador",
    "REJECTED_FLOODING_FILTER": "Infobip los frenó por repetidos (filtro anti-flood)",
    "REJECTED_NETWORK": "la red del operador no está disponible",
}


def resumen_filtros_sms(total_filas: int, details: Dict) -> str:
    """'144 registros · 112 excluidos (110 ya recibieron hoy, 2 en lista negra)' para la consola."""
    partes = [(details.get("duplicados_hoy") or 0, "ya recibieron hoy"),
              (details.get("excluidos_lista_negra") or 0, "en lista negra"),
              (details.get("invalid_numbers") or 0, "sin número válido")]
    partes += [(n, str(motivo)) for motivo, n in (details.get("excluidos_reglas") or {}).items()]
    partes = [(n, texto) for n, texto in partes if n]
    texto = f"{total_filas} registros"
    if partes:
        texto += (f" · {sum(n for n, _ in partes)} excluidos ("
                  + ", ".join(f"{n} {t}" for n, t in sorted(partes, key=lambda x: -x[0])) + ")")
    return texto


def motivo_rechazo(nombre: str) -> str:
    return MOTIVOS_RECHAZO.get(nombre) or str(nombre).replace("REJECTED_", "").replace("_", " ").lower()


def resumen_envio_sms(total: int, enviados: int, errores: List[str], rechazos: Dict[str, int]) -> str:
    """
    Resultado de un envío en una frase clara para la pantalla: cuántos salieron
    y, si faltaron, por qué (rechazos de Infobip por mensaje o lotes que no salieron).
    """
    if total and enviados == total:
        return f"{enviados} SMS enviados."
    partes = [f"{enviados} de {total} SMS enviados."]
    if rechazos:
        detalle = "; ".join(f"{motivo_rechazo(m)} ({n})" for m, n in sorted(rechazos.items(), key=lambda x: -x[1]))
        partes.append(f"Infobip rechazó {sum(rechazos.values())}: {detalle}.")
    if errores:
        partes.append(f"Lotes que no salieron: {errores[0]}")
    return " ".join(partes)


# ==================================================
# 📱 LIMPIEZA DE NÚMEROS
# ==================================================

def telefono_10(valor: Any) -> str:
    """Últimos 10 dígitos del teléfono (sin 57 ni signos), para comparar formatos distintos."""
    return re.sub(r"\D", "", str(valor or ""))[-10:]


def limpiar_numero(value: Any) -> Optional[str]:
    """Limpia y normaliza número de teléfono al formato E.164 de Colombia."""
    if value is None:
        return None
    
    # Convertir a string y eliminar todo lo que no sea dígito
    num = re.sub(r"\D", "", str(value))
    
    if not num:
        return None
    
    # Caso 1: Ya está en formato 57 + 10 dígitos (ej: 573001234567)
    if num.startswith("57") and len(num) == 12:
        return num
    
    # Caso 2: Número colombiano de 10 dígitos que empieza con 3
    if len(num) == 10 and num.startswith("3"):
        return "57" + num
    
    # Caso 3: Solo dígitos sin código de país - asumir Colombia
    if len(num) == 10:
        return "57" + num
    
    # Caso 4: Ya tiene código de país diferente
    if len(num) > 10:
        return num
    
    # Caso 5: Muy corto, inválido
    logger.debug(f"Número inválido (muy corto): {num}")
    return None


# ==================================================
# 🧠 MANEJO DE VARIABLES
# ==================================================

def extraer_variables(texto: str) -> List[str]:
    """Variables {{nombre}} de la plantilla, sin espacios de sobra ni repetidas."""
    vistas = []
    for variable in VARIABLE_PATTERN.findall(texto or ""):
        if variable.strip() not in vistas:
            vistas.append(variable.strip())
    return vistas


def texto_variable(valor: Any) -> str:
    """Valor de la base como va en el SMS: vacío si es nulo; 1250000.0 → '1250000'."""
    if valor is None:
        return ""
    if isinstance(valor, float):
        if valor != valor:  # NaN
            return ""
        if valor.is_integer():
            return str(int(valor))
    texto = str(valor).strip()
    return "" if texto.lower() in ("nan", "none", "null", "nat", "<na>") else texto


def remover_tildes(texto: str) -> str:
    """Elimina tildes del texto para evitar problemas con encoding SMS."""
    nfkd_form = unicodedata.normalize('NFKD', texto)
    return "".join([c for c in nfkd_form if not unicodedata.combining(c)])


def ids_en_callback(datos: Dict, id_mensaje: str = "", id_campana: str = "") -> Dict:
    """
    IDs del constructor en las columnas 'Id Mensaje' / 'Id Campaña' del
    callbackData, en lugar de los de la consulta, para que el reporte de
    Infobip muestre los asignados (misma regla que email: variables.poner_ids).
    """
    return poner_ids(datos, id_mensaje, id_campana)


def validar_variables(rows: List[Dict], variables: List[str]) -> Tuple[List[str], Dict[str, int]]:
    """
    Variables que no están en la base y, de las que sí, cuántas filas las
    traen vacías. La columna se busca como en sms_variables: sin mayúsculas,
    tildes, espacios ni guiones bajos, o por un alias ({{nombre}} → Nombre Cliente).
    """
    if not rows:
        return [], {}
    columnas = resolver_variables(rows[0].keys(), variables)
    faltantes = [v for v in variables if v not in columnas]
    vacias = {}
    for var, col in columnas.items():
        vacios_count = sum(1 for row in rows if not texto_variable(row.get(col)))
        if vacios_count > 0:
            vacias[var] = vacios_count
    return faltantes, vacias


def construir_mensaje(row: Dict, plantilla: str, variables: List[str],
                      columnas: Optional[Dict[str, str]] = None) -> str:
    """
    Mensaje con las variables reemplazadas por los datos de la fila.
    columnas: {variable: columna} ya resuelto (resolver_variables); si no
    viene se resuelve con las columnas de la fila.
    """
    if columnas is None:
        columnas = resolver_variables(row.keys(), variables)

    def valor(m):
        col = columnas.get(m.group(1).strip())
        # Función y no texto de reemplazo: un valor con '\' rompía re.sub.
        return texto_variable(row.get(col)) if col is not None else ""

    return remover_tildes(VARIABLE_PATTERN.sub(valor, plantilla))


def detectar_columna_telefono(rows: List[Dict]) -> str:
    """Detecta la columna de teléfono en los datos (case-insensitive)."""
    if not rows:
        raise SmsServiceError("La consulta no devolvió registros.")
    
    columns = {str(key).strip().lower(): str(key) for key in rows[0]}
    
    for candidate in PHONE_COLUMNS:
        if candidate in columns:
            return columns[candidate]
    # Telefono_1, Teléfono 1, CELULAR...: como las variables de la plantilla.
    columna = columna_de_variable(rows[0].keys(), "Celular")
    if columna is not None:
        return columna

    # Mostrar columnas disponibles para ayudar al usuario
    cols_disponibles = ", ".join(rows[0].keys())
    raise SmsServiceError(
        f"No se identificó una columna de teléfono. Columnas disponibles: {cols_disponibles}. "
        "Use un alias como 'celular', 'telefono', 'movil' o 'phone'."
    )


def texto_variables_faltantes(faltantes: List[str], columnas) -> str:
    """'{{Valor oferta}} (¿quisiste decir {{Valor Oferta Esp}}?)…' para la pantalla."""
    columnas = [str(c) for c in columnas]
    partes = []
    for var in faltantes:
        sugeridas = parecidas(columnas, var)
        partes.append("{{" + var + "}}" + (
            " (¿quisiste decir " + " o ".join("{{" + c + "}}" for c in sugeridas) + "?)" if sugeridas else ""))
    return (f"Variables de la plantilla que no están en la base: {'; '.join(partes)}. "
            f"Columnas de la base: {', '.join(columnas[:40])}{'…' if len(columnas) > 40 else ''}.")


def preparar_sms(rows: List[Dict], plantilla: str) -> Tuple[List[Dict], Dict]:
    """
    Prepara los mensajes: valida números, detecta columnas, reemplaza variables.
    Retorna lista de mensajes preparados y diccionario con detalles.
    """
    if not plantilla or not plantilla.strip():
        raise SmsServiceError("La plantilla del SMS es obligatoria.")
    
    phone_column = detectar_columna_telefono(rows)
    variables = extraer_variables(plantilla)
    
    if not variables:
        raise SmsServiceError(
            "La plantilla no contiene variables ({{Nombre Cliente}}, {{Valor Oferta Esp 2}}, etc.). "
            "Agregue al menos una variable para personalizar los mensajes."
        )
    
    missing, empty_variables = validar_variables(rows, variables)
    
    if missing:
        raise SmsServiceError(texto_variables_faltantes(missing, rows[0].keys()))
    columnas = resolver_variables(rows[0].keys(), variables)

    # Exclusiones del equipo de SMS (#38): bancos NO y filas sin el dato
    # de una variable que usa la plantilla (oferta, fecha de pago, porcentaje).
    # Con la columna encontrada: {{oferta}} también activa la regla de Valor Oferta Esp.
    from services.sms_exclusiones import aplicar_exclusiones
    total_filas = len(rows)
    rows, excluidos = aplicar_exclusiones(rows, list(columnas.values()))
    if excluidos:
        logger.info(f"🚫 Excluidos por reglas SMS: {excluidos}")

    seen = set()
    prepared = []
    invalid_numbers = 0
    for row in rows:
            phone = limpiar_numero(row.get(phone_column))
            if not phone:
                invalid_numbers += 1
                continue
            # Eliminar duplicados dentro del mismo lote
            if phone in seen:
                continue
            seen.add(phone)
            
            prepared.append({
                "phone": phone,
                "text": construir_mensaje(row, plantilla, variables, columnas),
                "row": row
            })
        
    return prepared, {
            "phone_column": phone_column,
            "invalid_numbers": invalid_numbers,
            "duplicates": len(rows) - invalid_numbers - len(prepared),
            "empty_variables": empty_variables,
            "total_validos": len(prepared),
            "total_filas": total_filas,
            "excluidos_reglas": excluidos,
        }


def preview_sms(rows: List[Dict], plantilla: str, limit: int = 3) -> Dict:
    """Genera una vista previa sin enviar."""
    try:
        prepared, details = preparar_sms(rows, plantilla)
        
        preview_items = []
        for item in prepared[:limit]:
            preview_items.append({
                "telefono": item["phone"],
                "mensaje": item["text"],
                "longitud": len(item["text"])
            })
        
        return {
            "success": True,
            "total_validos": len(prepared),
            "preview": preview_items,
            "phone_column": details.get("phone_column"),
            "invalid_numbers": details.get("invalid_numbers", 0),
            "duplicates": details.get("duplicates", 0),
            "empty_variables": details.get("empty_variables", {}),
            "total_filas": len(rows)
        }
    except SmsServiceError as e:
        return {"success": False, "message": str(e)}


# ==================================================
# 📟 NÚMEROS DE CONTROL (issue #46)
# ==================================================

# Columnas que llevan el nombre del cliente (se cambian por el del control).
COLUMNAS_NOMBRE = ("nombre cliente", "nombre_cliente", "nombre", "name")


def numeros_control(config: Dict, config_completo: Optional[Dict] = None) -> List[Dict]:
    """
    Señuelos de SMS (Infobip y Raptor): personas del equipo que reciben una copia
    de cada envío para verlo como lo ve el cliente. Salen de la lista general
    "senuelos" de config.json (senuelos.py; config_completo=None la lee del
    archivo); si no hay, de infobip.numeros_control (config = sección infobip).
    Vacío = no se agrega ninguno. Sin repetir teléfono.
    """
    import senuelos
    general = senuelos.lista_general(config_completo)
    lista = senuelos.para_canal("sms", {"senuelos": general}) if general \
        else ((config or {}).get("numeros_control") or [])
    salida, vistos = [], set()
    for item in lista:
        if not isinstance(item, dict):
            continue
        telefono = limpiar_numero(item.get("telefono"))
        if telefono and telefono not in vistos:
            vistos.add(telefono)
            salida.append({"telefono": telefono, "nombre": str(item.get("nombre") or "").strip()})
    return salida


def mensajes_de_control(prepared: List[Dict], plantilla: str, config: Dict,
                        phone_column: Optional[str] = None) -> List[Dict]:
    """
    Un mensaje por número de control, armado con la fila del primer cliente
    (así llegan todas las variables) cambiando teléfono y nombre. Sin
    clientes no hay mensajes de control.
    """
    controles = numeros_control(config)
    if not prepared or not controles:
        return []
    variables = extraer_variables(plantilla)
    base = prepared[0]["row"]
    salida = []
    for control in controles:
        if any(item["phone"] == control["telefono"] for item in prepared):
            continue  # ya está en la base
        row = dict(base)
        for key in list(row):
            nombre_col = str(key).strip().lower()
            if phone_column and key == phone_column:
                row[key] = control["telefono"]
            elif nombre_col in COLUMNAS_NOMBRE and control["nombre"]:
                row[key] = control["nombre"]
        salida.append({
            "phone": control["telefono"],
            "text": construir_mensaje(row, plantilla, variables),
            "row": row,
            "control": True,
        })
    return salida


# ==================================================
# 📤 ENVÍO DE LOTES CON CALLBACKDATA Y ACORTAMIENTO
# ==================================================


def callback_data(fila: Dict, id_mensaje: str = "", id_campana: str = "", maximo: int = 4000) -> str:
    """
    callbackData de un SMS: JSON con todas las columnas de la fila como texto
    (son las columnas del reporte de Infobip) y los IDs del constructor primero
    (ids_en_callback). Infobip acepta hasta 4000 caracteres: si no cabe se
    quitan columnas desde el final, así el JSON queda siempre válido y los IDs
    (que van primero) no se pierden.
    """
    datos = {k: ("" if v is None else str(v).strip()) for k, v in fila.items()}
    datos = ids_en_callback(datos, id_mensaje, id_campana)
    texto = json.dumps(datos, ensure_ascii=False)
    claves = list(datos)
    while len(texto) > maximo and claves:
        datos.pop(claves.pop())
        texto = json.dumps(datos, ensure_ascii=False)
    return texto


def enviar_sms_desde_filas(
    rows: List[Dict],
    plantilla: str,
    config: Dict,
    client=None,
    campaign: str = "",
    usuario: str = "",
    query_sql: str = "",
    allow_resend: bool = False,
    id_mensaje: str = "",
    id_campana: str = "",
    progreso=None,
    flash: bool = False
) -> Dict:
    """
    Función principal (igual a Valoro): valida, arma los mensajes y los envía a
    Infobip por lotes con callbackData.
      - id_mensaje / id_campana (del constructor o la pantalla) van en el
        callbackData de cada SMS y el de campaña también en campaignReferenceId.
      - Solo los SMS de lotes que Infobip aceptó y que no rechazó van a SmsLog
        (si no, el siguiente turno los tomaría como "ya recibieron hoy").
      - Los rechazados por Infobip (sin saldo, número inválido…) no cuentan
        como enviados y su motivo sale en claro en "message".
      - progreso(texto): opcional, una línea para la consola antes de enviar.
    Reglas de Omnic: no envía en la copia de prueba, revisa la ventana de
    contacto (horario_contacto) justo antes de llamar a Infobip, y los números
    de control (infobip.numeros_control) reciben cada envío sin contar en los totales.
    flash=True: cada mensaje lleva "flash": true (SMS flash de Infobip; jtortiz 14/12/2026).
    """
    # En la copia de prueba no se envían SMS (#45): validar y vista previa sí.
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        raise SmsServiceError(
            "Copia de prueba (WOLKVOX_COPIA_PRUEBA=1): aquí no se envían SMS. "
            "Validar y vista previa sí funcionan."
        )

    api_key = (config.get("api_key") or "").strip()
    base_url = (config.get("base_url") or "").strip()
    sender_id = (config.get("sender_id") or "").strip()

    if not api_key or api_key.startswith("REEMPLAZAR_") or not base_url or not sender_id:
        raise SmsServiceError(
            "Configure infobip.api_key, infobip.base_url e infobip.sender_id en config.json antes de enviar."
        )

    prepared, details = preparar_sms(rows, plantilla)
    # Lista negra (si no se puede leer, cancela) y duplicados del día (también cancela).
    if client:
        phones = [item["phone"] for item in prepared]
        blocked = verificar_lista_negra(client, phones)
        duplicates = verificar_duplicados(client, phones)
        allowed = [item for item in prepared if item["phone"] not in blocked]
        if not allow_resend and duplicates:
            allowed = [item for item in allowed if item["phone"] not in duplicates]
        details.update({
            "excluidos_lista_negra": len(blocked),
            "duplicados_hoy": len(duplicates),
            "total_validos": len(allowed)
        })
        prepared = allowed
    if not prepared:
        raise SinDestinatariosSms("No hay destinatarios válidos después de aplicar las validaciones.")

    # Números de control (#46): solo si hay clientes, y sin contar en los totales.
    control = mensajes_de_control(prepared, plantilla, config, details.get("phone_column"))
    if control:
        logger.info(f"📟 {len(control)} número(s) de control agregados al envío")
        prepared = control + prepared

    batch_size = max(1, min(int(config.get("batch_size", BATCH_SIZE)), 500))
    id_mensaje = str(id_mensaje or "").strip()
    id_campana = str(id_campana or "").strip()
    messages = []
    for item in prepared:
        mensaje_infobip = {
            "from": sender_id,
            "destinations": [{"to": item["phone"]}],
            "text": item["text"],
            "callbackData": callback_data(item["row"], id_mensaje, id_campana),
        }
        if id_campana:
            mensaje_infobip["campaignReferenceId"] = id_campana
        if flash:
            mensaje_infobip["flash"] = True
        messages.append(mensaje_infobip)

    # Ventana de contacto (Ley 2300): se revisa justo antes de mandar a Infobip
    # (si el equipo se suspendió a mitad de un envío, al despertar no sale fuera de horario).
    from horario_contacto import motivo_fuera_de_horario
    aviso_horario = motivo_fuera_de_horario(datetime.now(COLOMBIA_TZ).replace(tzinfo=None))
    if aviso_horario:
        logger.warning(f"⛔ SMS de la campaña '{campaign}' no enviados: {aviso_horario}")
        raise marcar_claro(SmsServiceError(aviso_horario))

    lotes = [messages[i:i + batch_size] for i in range(0, len(messages), batch_size)]
    if progreso:
        progreso(f"{resumen_filtros_sms(len(rows), details)} · enviando {len(messages) - len(control)} SMS a Infobip"
                 + (f" en {len(lotes)} lotes" if len(lotes) > 1 else "")
                 + (f" (+{len(control)} de control)" if control else "") + "…")
    logger.info(f"📦 Total mensajes: {len(messages)}, Lotes: {len(lotes)}, Batch size: {batch_size}")

    sender = InfobipSenderV2(api_key, base_url)
    results = []
    max_workers = max(1, min(int(config.get("max_workers", MAX_WORKERS)), 5))
    lotes_aceptados = set()  # índices de los lotes que Infobip aceptó
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(sender.enviar_lote, lote): n for n, lote in enumerate(lotes)}
        for future in as_completed(futures):
            try:
                result = future.result()
                if result:
                    results.append({"success": True, "data": result})
                    lotes_aceptados.add(futures[future])
                else:
                    results.append({"success": False, "message": "Infobip no aceptó el lote."})
            except Exception as e:
                logger.error(f"❌ Lote no enviado: {e}")
                results.append({"success": False, "message": str(e)})

    successful = [r for r in results if r.get("success")]
    failed = [r for r in results if not r.get("success")]
    bulk_ids = []

    # SMS de los lotes aceptados (messages[i] es el de prepared[i]).
    en_lotes_aceptados = [item for n in sorted(lotes_aceptados)
                          for item in prepared[n * batch_size:(n + 1) * batch_size]]

    # message_id y bulk_id de cada SMS: con ellos el polling actualiza su estado.
    # El teléfono se compara por sus últimos 10 dígitos (Infobip puede devolverlo con 57).
    sin_asignar = {}
    for item in en_lotes_aceptados:
        sin_asignar.setdefault(telefono_10(item["phone"]), []).append(item)
    for r in successful:
        data = r.get("data", {})
        bulk_id = data.get("bulkId")
        if bulk_id:
            bulk_ids.append(bulk_id)
        for msg_resp in data.get("messages", []):
            candidatos = sin_asignar.get(telefono_10(msg_resp.get("to")), [])
            if candidatos:
                item = candidatos.pop(0)
                item["message_id"] = msg_resp.get("messageId") or ""
                item["bulk_id"] = bulk_id or ""
                estado = msg_resp.get("status") or {}
                if str(estado.get("groupName") or "").upper() == "REJECTED":
                    item["rechazado"] = estado.get("name") or estado.get("description") or "REJECTED"
    sin_id = sum(len(v) for v in sin_asignar.values())
    if sin_id:
        logger.warning(f"⚠️ {sin_id} SMS quedaron sin message_id (el polling los busca por lote y teléfono)")

    _guardar_bulkids_txt(bulk_ids, campaign, usuario, len(messages))

    errores = [r.get("message", "Error desconocido") for r in failed]

    # SmsLog: solo los que salieron (lotes aceptados, sin rechazo). Un error aquí
    # no deshace el envío, pero queda en el resultado: sin registro no hay seguimiento.
    salieron = [item for item in en_lotes_aceptados if not item.get("rechazado")]
    registro_smslog = {"total": len(salieron), "guardados": 0, "errores": []}
    if client and salieron:
        try:
            registro_smslog = guardar_sms_log(
                client, salieron,
                campaign=campaign,
                usuario=usuario,
                bulk_ids=bulk_ids,
                reenvios=set(),
                status="PENDIENTE",
                plantilla=plantilla,
                flash=flash
            )
        except Exception as e:
            logger.error(f"❌ Error guardando SmsLog: {e}")
            registro_smslog["errores"].append(str(e)[:300])
    if registro_smslog["errores"]:
        logger.error(f"❌ SmsLog: {registro_smslog['guardados']} de {registro_smslog['total']} SMS registrados. "
                     f"Errores: {registro_smslog['errores'][:3]}")

    # Totales solo de clientes (los números de control no cuentan).
    clientes = [item for item in prepared if not item.get("control")]
    rechazos = {}
    for item in en_lotes_aceptados:
        if item.get("rechazado") and not item.get("control"):
            rechazos[item["rechazado"]] = rechazos.get(item["rechazado"], 0) + 1
    enviados = sum(1 for item in salieron if not item.get("control"))
    fallidos = len(clientes) - enviados
    mensaje = resumen_envio_sms(len(clientes), enviados, errores, rechazos)
    if fallidos:
        logger.warning(f"⚠️ {mensaje}")

    return {
        "total_preparados": len(clientes),
        "lotes_enviados": len(successful),
        "lotes_fallidos": len(failed),
        "enviados": enviados,
        "fallidos": fallidos,
        "bulk_ids": bulk_ids,
        "errores": errores[:10],
        "details": details,
        "archivo_guardado": "bulk_ids_registrados.txt" if bulk_ids else None,
        "registro_smslog": registro_smslog,
        "rechazos": rechazos,
        "message": mensaje,
    }


def _guardar_bulkids_txt(bulk_ids: List[str], campaign: str, usuario: str, total: int) -> None:
    """Respaldo local de los bulkIds en bulk_ids_registrados.txt (como en Valoro).
    El registro que vale es SmsLog.bulk_id en BigQuery."""
    if not bulk_ids:
        return
    archivo = "bulk_ids_registrados.txt"
    fecha_actual = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        try:
            with open(archivo, "r", encoding="utf-8") as f:
                lineas = f.readlines()
        except FileNotFoundError:
            lineas = []
        for bulk_id in bulk_ids:
            if not any(f"BULK_ID: {bulk_id}" in linea for linea in lineas):
                lineas.append(f"BULK_ID: {bulk_id} | CAMPAÑA: {campaign} | USUARIO: {usuario} | "
                              f"TOTAL: {total} | FECHA_ENVIO: {fecha_actual} | ESTADO: PENDIENTE\n")
        with open(archivo, "w", encoding="utf-8") as f:
            f.writelines(lineas)
    except Exception as e:
        logger.error(f"⚠️ Error guardando bulkId en archivo: {e}")


def leer_bulkids_guardados():
    """
    Lee el archivo bulk_ids_registrados.txt y devuelve una lista
    con todos los bulkIds guardados.
    
    Returns:
        Lista de diccionarios con: bulk_id, campana, usuario, total, fecha_envio, estado
    """
    archivo = "bulk_ids_registrados.txt"
    
    try:
        with open(archivo, "r", encoding="utf-8") as f:
            lineas = f.readlines()
        
        bulkids = []
        for linea in lineas:
            linea = linea.strip()
            if not linea:
                continue
            
            # Parsear la línea: BULK_ID: xxx | CAMPAÑA: xxx | USUARIO: xxx | TOTAL: xxx | FECHA_ENVIO: xxx | ESTADO: xxx
            datos = {}
            partes = linea.split(" | ")
            for parte in partes:
                if ": " in parte:
                    clave, valor = parte.split(": ", 1)
                    datos[clave.strip()] = valor.strip()
            
            if "BULK_ID" in datos:
                bulkids.append({
                    "bulk_id": datos.get("BULK_ID", ""),
                    "campana": datos.get("CAMPAÑA", ""),
                    "usuario": datos.get("USUARIO", ""),
                    "total": int(datos.get("TOTAL", 0)),
                    "fecha_envio": datos.get("FECHA_ENVIO", ""),
                    "estado": datos.get("ESTADO", "PENDIENTE")
                })
        
        return bulkids
    except FileNotFoundError:
        print("📭 No hay archivo de bulkIds aún. Ejecuta un envío primero.")
        return []
    except Exception as e:
        print(f"⚠️ Error leyendo archivo: {e}")
        return []


def actualizar_estado_bulkid(bulk_id, nuevo_estado):
    """
    Actualiza el estado de un bulkId en el archivo .txt
    """
    archivo = "bulk_ids_registrados.txt"
    
    try:
        with open(archivo, "r", encoding="utf-8") as f:
            lineas = f.readlines()
        
        for i, linea in enumerate(lineas):
            if f"BULK_ID: {bulk_id}" in linea:
                # Reemplazar ESTADO
                if "| ESTADO:" in linea:
                    partes = linea.split("| ESTADO:")
                    nueva_linea = partes[0] + f"| ESTADO: {nuevo_estado}\n"
                    lineas[i] = nueva_linea
                else:
                    lineas[i] = linea.strip() + f" | ESTADO: {nuevo_estado}\n"
                break
        
        with open(archivo, "w", encoding="utf-8") as f:
            f.writelines(lineas)
            
    except Exception as e:
        print(f"⚠️ Error actualizando estado: {e}")


# ==================================================
# 🔥 NUEVO: GUARDAR SMS LOG CON MESSAGE_ID
# ==================================================

def guardar_sms_log(
    client, 
    mensajes: List[Dict], 
    *, 
    campaign: str, 
    usuario: str,
    bulk_ids: List[str], 
    reenvios: set, 
    status: str, 
    plantilla: str = "",
    flash: bool = False
) -> Dict:
    """
    Guarda los SMS en SmsLog (INSERT por query job, no streaming insert), en
    partes de SMS_LOG_FILAS_POR_INSERT filas. Si una parte falla sigue con
    las demás y lo devuelve: {"total", "guardados", "errores": [...]}.
    flash: columna flash de SmsLog (BOOL, desde el 21/12/2026; antes quedó NULL), para
    separar después los resultados de los SMS flash de los normales (COCOM y Raptor).
    """
    from google.cloud import bigquery

    now = datetime.now(timezone.utc).isoformat()
    bulk_id = bulk_ids[0] if bulk_ids else None

    if not mensajes or not client:
        return {"total": len(mensajes or []), "guardados": 0, "errores": []}
    if len(mensajes) > SMS_LOG_FILAS_POR_INSERT:
        resumen = {"total": len(mensajes), "guardados": 0, "errores": []}
        for i in range(0, len(mensajes), SMS_LOG_FILAS_POR_INSERT):
            parte = guardar_sms_log(client, mensajes[i:i + SMS_LOG_FILAS_POR_INSERT], campaign=campaign,
                                    usuario=usuario, bulk_ids=bulk_ids, reenvios=reenvios,
                                    status=status, plantilla=plantilla, flash=flash)
            resumen["guardados"] += parte["guardados"]
            resumen["errores"] += parte["errores"]
        return resumen

    insert_sql = f"""
        INSERT INTO `{SMS_LOG_TABLE}` (
            telefono, mensaje, plantilla, consulta_sql, fecha_envio,
            resultado, bulk_id, message_id, error, campana, usuario, es_reenvio,
            fecha_creacion, fecha_actualizacion, flash
        )
        VALUES
    """
    # Construir múltiples filas con parámetros indexados
    value_rows = []
    parameters = []
    for i, item in enumerate(mensajes):
        value_rows.append(
            f"(@telefono_{i}, @mensaje_{i}, @plantilla_{i}, @consulta_sql_{i}, @fecha_envio_{i}, "
            f"@resultado_{i}, @bulk_id_{i}, @message_id_{i}, @error_{i}, @campana_{i}, @usuario_{i}, @es_reenvio_{i}, "
            f"@fecha_creacion_{i}, @fecha_actualizacion_{i}, @flash_{i})"
        )
        parameters.extend([
            bigquery.ScalarQueryParameter(f"telefono_{i}", "STRING", item["phone"]),
            bigquery.ScalarQueryParameter(f"mensaje_{i}", "STRING", item["text"]),
            bigquery.ScalarQueryParameter(f"plantilla_{i}", "STRING", plantilla),
            bigquery.ScalarQueryParameter(f"consulta_sql_{i}", "STRING", ""),
            bigquery.ScalarQueryParameter(f"fecha_envio_{i}", "TIMESTAMP", now),
            bigquery.ScalarQueryParameter(f"resultado_{i}", "STRING", status),
            bigquery.ScalarQueryParameter(f"bulk_id_{i}", "STRING", item.get("bulk_id") or bulk_id),
            bigquery.ScalarQueryParameter(f"message_id_{i}", "STRING", item.get("message_id", "")),  # 🔥 NUEVO
            bigquery.ScalarQueryParameter(f"error_{i}", "STRING", ""),
            bigquery.ScalarQueryParameter(f"campana_{i}", "STRING", campaign or ""),
            bigquery.ScalarQueryParameter(f"usuario_{i}", "STRING", usuario or ""),
            bigquery.ScalarQueryParameter(f"es_reenvio_{i}", "BOOL", item["phone"] in reenvios),
            bigquery.ScalarQueryParameter(f"fecha_creacion_{i}", "TIMESTAMP", now),
            bigquery.ScalarQueryParameter(f"fecha_actualizacion_{i}", "TIMESTAMP", now),
            bigquery.ScalarQueryParameter(f"flash_{i}", "BOOL", bool(flash)),
        ])

    insert_sql += ", ".join(value_rows)
    job_config = bigquery.QueryJobConfig(query_parameters=parameters)

    try:
        client.query(insert_sql, job_config=job_config).result()
        logger.info(f"✅ {len(mensajes)} registros guardados en SmsLog (vía query job)")
        return {"total": len(mensajes), "guardados": len(mensajes), "errores": []}
    except Exception as e:
        logger.error(f"❌ Error guardando {len(mensajes)} SMS en SmsLog: {e}")
        return {"total": len(mensajes), "guardados": 0, "errores": [str(e)[:300]]}


# ==================================================
# 🔥 NUEVO: FUNCIONES DE POLLING Y ACTUALIZACIÓN DE ESTADOS
# ==================================================

def _fecha_para_bq(valor: Optional[str]) -> Optional[str]:
    """Infobip escribe la zona como +0000 y BigQuery solo acepta +00:00."""
    return re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", valor) if valor else None


def _normalizar_item_infobip(item: Dict) -> Dict:
    """Mismo formato para logs y reportes (v1 usa "to", v3 de logs usa "destination")."""
    return {
        "messageId": item.get("messageId"),
        "to": item.get("to") or item.get("destination") or "",
        "status": item.get("status") or {},
        "error": item.get("error") or {},
        "price": item.get("price") or {},
        "sentAt": item.get("sentAt"),
        "doneAt": item.get("doneAt"),
    }


LOGS_MAX_PAGINAS = 50


def siguiente_cursor(data: Dict) -> Optional[str]:
    """Cursor de la página siguiente de /sms/3/logs (useCursor=true), o None si no hay más."""
    cursor = (data or {}).get("cursor") or {}
    return cursor.get("nextCursor") if isinstance(cursor, dict) else None


def consultar_estados_infobip(bulk_id: str, api_key: str, base_url: str) -> List[Dict]:
    """
    Estado de cada SMS de un lote. Primero los logs (/sms/3/logs: se pueden
    consultar varias veces durante 48 horas); si no responden, los reportes
    (/sms/3/reports, que Infobip entrega una sola vez).
    """
    # Paginado con cursor: un lote de más de 1000 SMS trae varias páginas.
    resultados, cursor = [], None
    try:
        for _ in range(LOGS_MAX_PAGINAS):
            params = {"bulkId": bulk_id, "limit": 1000, "useCursor": "true"}
            if cursor:
                params["cursor"] = cursor
            response = requests.get(
                f"{base_url}/sms/3/logs",
                headers={"Authorization": f"App {api_key}", "Accept": "application/json"},
                params=params,
                timeout=30,
            )
            if response.status_code != 200:
                logger.warning(f"⚠️ Logs de Infobip {response.status_code} para {bulk_id}: {response.text[:200]}")
                break
            data = response.json()
            resultados.extend(data.get("results") or [])
            cursor = siguiente_cursor(data)
            if not cursor:
                break
    except Exception as e:
        logger.warning(f"⚠️ No se pudieron leer los logs de Infobip para {bulk_id}: {e}")
    if resultados:
        return [_normalizar_item_infobip(r) for r in resultados]
    return [_normalizar_item_infobip(r) for r in consultar_reporte_infobip(bulk_id, api_key, base_url)]


def consultar_estado_por_message_id(message_id: str, api_key: str, base_url: str) -> List[Dict]:
    """
    Estado de un SMS enviado solo: Infobip no le da bulkId, así que se busca
    en los logs por su messageId (lectura, se puede repetir durante 48 horas).
    """
    try:
        response = requests.get(
            f"{base_url}/sms/3/logs",
            headers={"Authorization": f"App {api_key}", "Accept": "application/json"},
            params={"messageId": message_id, "limit": 1},
            timeout=30,
        )
        if response.status_code == 200:
            return [_normalizar_item_infobip(r) for r in response.json().get("results", [])]
        logger.warning(f"⚠️ Logs de Infobip {response.status_code} para {message_id}: {response.text[:200]}")
    except Exception as e:
        logger.warning(f"⚠️ No se pudieron leer los logs de Infobip para {message_id}: {e}")
    return []


def consultar_reporte_infobip(bulk_id: str, api_key: str, base_url: str) -> List[Dict]:
    """
    🔥 NUEVO: Consulta TODOS los datos de un bulkId manejando la paginación.
    El endpoint /sms/2/reports solo devuelve 1000 registros por petición.
    
    Args:
        bulk_id: ID del lote
        api_key: API key de Infobip
        base_url: URL base de Infobip
    
    Returns:
        Lista con TODOS los resultados
    """
    todos_los_resultados = []
    offset = 0
    limite = 1000
    max_paginas = 50
    pagina = 0
    
    while pagina < max_paginas:
        url = f"{base_url}/sms/3/reports"  # 🔥 MODIFICADO: v3
        headers = {
            "Authorization": f"App {api_key}",
            "Accept": "application/json"
        }
        params = {
            "bulkId": bulk_id,
            "limit": limite,
            "offset": offset
        }
        
        try:
            response = requests.get(url, headers=headers, params=params, timeout=30)
            
            if response.status_code != 200:
                logger.error(f"❌ Error {response.status_code} consultando {bulk_id}: {response.text[:200]}")
                break
            
            data = response.json()
            resultados = data.get("results", [])
            
            if not resultados:
                break
            
            todos_los_resultados.extend(resultados)
            
            # Si obtuvimos menos del límite, ya no hay más
            if len(resultados) < limite:
                break
            
            offset += limite
            pagina += 1
            
        except Exception as e:
            logger.error(f"❌ Error en paginación de {bulk_id}: {e}")
            break
    
    logger.info(f"📊 {bulk_id}: {len(todos_los_resultados)} registros obtenidos")
    return todos_los_resultados


def actualizar_estados_pendientes(api_key: str, base_url: str, client=None):
    """
    🔥 NUEVO: Consulta el estado de mensajes PENDIENTES en BigQuery.
    Guarda los resultados en SmsDeliveryReports y actualiza SmsLog.
    
    Esta función debe ejecutarse periódicamente (cada 10 minutos).
    """
    from google.cloud import bigquery
    
    if client is None:
        logger.error("❌ Se requiere cliente de BigQuery")
        return {"success": False, "message": "Cliente de BigQuery requerido"}
    
    logger.info("🔄 Iniciando polling de estados pendientes...")
    
    # 1. Mensajes sin estado final en SmsLog (últimas 48h), con o sin message_id:
    #    los que no lo tienen se actualizan por lote y teléfono; los enviados
    #    solos no tienen lote y se buscan por message_id.
    query_pendientes = f"""
        SELECT DISTINCT message_id, telefono, bulk_id, campana, usuario
        FROM `{SMS_LOG_TABLE}`
        WHERE UPPER(resultado) IN ('PENDIENTE', 'ENVIADO', 'SIN_REPORTE', 'PENDING')
          AND (IFNULL(bulk_id, '') != '' OR IFNULL(message_id, '') != '')
          AND fecha_envio >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {POLLING_MAX_HOURS} HOUR)
        LIMIT {POLLING_BATCH_SIZE}
    """
    
    try:
        pendientes = list(client.query(query_pendientes).result())
    except Exception as e:
        logger.error(f"❌ Error consultando pendientes: {e}")
        return {"success": False, "message": str(e)}
    
    if not pendientes:
        logger.info("✅ No hay mensajes pendientes")
        return {"success": True, "actualizados": 0, "sin_cambios": 0}
    
    logger.info(f"📋 {len(pendientes)} mensajes pendientes encontrados")
    
    # 2. Agrupar por bulkId para optimizar consultas (sin lote: uno por uno)
    por_bulk = {}
    sin_lote = []
    for p in pendientes:
        if p.bulk_id:
            por_bulk.setdefault(p.bulk_id, []).append(p)
        else:
            sin_lote.append(p)
    
    total_actualizados = 0
    total_sin_cambios = 0
    total_errores = 0
    
    # 3. Consultar a Infobip cada bulkId y cada SMS sin lote
    consultas = list(por_bulk.items()) + [("", [p]) for p in sin_lote]
    for bulk_id, mensajes in consultas:
        if bulk_id:
            logger.info(f"🔍 Consultando bulkId: {bulk_id} ({len(mensajes)} mensajes)")
            todos_los_datos = consultar_estados_infobip(bulk_id, api_key, base_url)
        else:
            todos_los_datos = consultar_estado_por_message_id(mensajes[0].message_id, api_key, base_url)
        
        if not todos_los_datos:
            logger.warning(f"⚠️ Sin datos para {bulk_id or mensajes[0].message_id}")
            continue
        
        # 4. Guardar en SmsDeliveryReports
        registros = []
        for item in todos_los_datos:
            status = item.get("status", {})
            error = item.get("error", {})
            price = item.get("price", {})
            
            registros.append({
                "message_id": item.get("messageId"),
                "bulk_id": bulk_id,
                "telefono": item.get("to"),
                "estado": status.get("groupName", "PENDING"),
                "status_name": status.get("name", ""),
                "status_description": status.get("description", ""),
                "error_name": error.get("name", ""),
                "error_description": error.get("description", ""),
                "sent_at": _fecha_para_bq(item.get("sentAt")),
                "done_at": _fecha_para_bq(item.get("doneAt")),
                "precio": price.get("pricePerMessage", 0),
                "currency": price.get("currency", "COP"),
                "fecha_consulta": datetime.now(timezone.utc).isoformat(),
                "campana": mensajes[0].campana if mensajes else "",
                "usuario": mensajes[0].usuario if mensajes else "",
                "fecha_creacion": datetime.now(timezone.utc).isoformat(),
            })
        
        if registros:
            try:
                errors = client.insert_rows_json(SMS_DELIVERY_REPORTS_TABLE, registros)
                if errors:
                    logger.error(f"Error guardando reportes: {errors}")
                    total_errores += 1
                else:
                    logger.info(f"✅ {len(registros)} reportes guardados en SmsDeliveryReports")
            except Exception as e:
                logger.error(f"Error guardando reportes: {e}")
                total_errores += 1
        
        # 5. Actualizar estado en SmsLog
        actualizados = actualizar_estados_sms_log(client, todos_los_datos, bulk_id=bulk_id)
        total_actualizados += actualizados
        total_sin_cambios += len(todos_los_datos) - actualizados
    
    logger.info(f"✅ Polling completado: {total_actualizados} actualizados, {total_sin_cambios} sin cambios, {total_errores} errores")
    
    return {
        "success": True,
        "actualizados": total_actualizados,
        "sin_cambios": total_sin_cambios,
        "errores": total_errores,
        "bulkids_procesados": len(por_bulk),
        "sin_lote_procesados": len(sin_lote)
    }


def estado_sms_desde_infobip(item: Dict) -> Tuple[str, str]:
    """(resultado para SmsLog, error) según el groupName de Infobip."""
    grupo = (item.get("status") or {}).get("groupName", "PENDING")
    if grupo == "DELIVERED":
        return "ENTREGADO", ""
    if grupo in ("UNDELIVERABLE", "REJECTED", "EXPIRED"):
        return "FALLIDO", (item.get("error") or {}).get("description", "") or grupo
    if grupo in ("PENDING", "ACCEPTED"):
        return "PENDIENTE", ""
    return "SIN_REPORTE", ""


def actualizar_estados_sms_log(client, resultados: List[Dict], bulk_id: str = None) -> int:
    """
    Actualiza el estado en SmsLog con dos MERGE (no un UPDATE por mensaje):
    por message_id y, para las filas guardadas sin message_id, por lote y
    últimos 10 dígitos del teléfono (de paso les guarda el message_id).
    Devuelve cuántas filas cambiaron.
    """
    from google.cloud import bigquery

    if not resultados:
        return 0
    por_id, por_telefono = {}, {}
    for item in resultados:
        resultado, error = estado_sms_desde_infobip(item)
        fila = (item.get("messageId") or "", telefono_10(item.get("to")), resultado, error[:500])
        if fila[0]:
            por_id[fila[0]] = fila
        if fila[1]:
            por_telefono.setdefault(fila[1], fila)  # una fila por teléfono: MERGE no admite duplicados

    def struct_array(filas):
        return bigquery.ArrayQueryParameter("reportes", "STRUCT", [
            bigquery.StructQueryParameter(
                None,
                bigquery.ScalarQueryParameter("message_id", "STRING", f[0]),
                bigquery.ScalarQueryParameter("tel10", "STRING", f[1]),
                bigquery.ScalarQueryParameter("resultado", "STRING", f[2]),
                bigquery.ScalarQueryParameter("error", "STRING", f[3]),
            ) for f in filas])

    actualizados = 0
    consultas = [
        (f"""
            MERGE `{SMS_LOG_TABLE}` T
            USING UNNEST(@reportes) R
            ON T.message_id = R.message_id AND R.message_id != ''
            WHEN MATCHED AND T.resultado != R.resultado THEN UPDATE SET
              resultado = R.resultado, error = R.error, fecha_actualizacion = CURRENT_TIMESTAMP()
        """, list(por_id.values()), []),
    ]
    if bulk_id and por_telefono:
        consultas.append((f"""
            MERGE `{SMS_LOG_TABLE}` T
            USING UNNEST(@reportes) R
            ON T.bulk_id = @bulk_id AND IFNULL(T.message_id, '') = ''
               AND RIGHT(REGEXP_REPLACE(IFNULL(T.telefono, ''), r'\\D', ''), 10) = R.tel10
            WHEN MATCHED THEN UPDATE SET
              resultado = R.resultado, error = R.error, message_id = R.message_id,
              fecha_actualizacion = CURRENT_TIMESTAMP()
        """, list(por_telefono.values()), [bigquery.ScalarQueryParameter("bulk_id", "STRING", bulk_id)]))

    for sql, filas, extra in consultas:
        if not filas:
            continue
        try:
            job = client.query(sql, job_config=bigquery.QueryJobConfig(
                query_parameters=[struct_array(filas), *extra]))
            job.result()
            actualizados += job.num_dml_affected_rows or 0
        except Exception as e:
            logger.error(f"❌ Error actualizando estados en SmsLog: {e}")
    return actualizados


def guardar_programacion(
    query: str,
    plantilla: str,
    *,
    campaign: str = "",
    usuario: str = "",
    allow_resend: bool = False,
    total_dest: int = 0,
    tipo_programacion: str = "simple",
    fecha_programada: str = None,
    hora_inicio: str = None,
    fecha_fin: str = None,
    filas_excel: str = None,
    link_whatsapp: str = None,
    intervalo: Dict = None,
    proveedor: str = "cocom",
    flash: bool = False
) -> int:
    """intervalo: campos de programaciones_intervalo.leer_formulario (recurrente cada N minutos)."""

    try:

        fecha_prog = None

        if fecha_programada:
            fecha_prog = datetime.fromisoformat(
                fecha_programada
            )

        nueva_programacion = ProgramacionSms(
            tipo_programacion=tipo_programacion,
            consulta_sql=query,
            plantilla=plantilla,
            campana=campaign or "",
            usuario=usuario or "",
            estado="pendiente",
            total_destinatarios=total_dest,
            confirmar_reenvio=allow_resend,
            fecha_programada=fecha_prog,
            hora_inicio=hora_inicio,
            fecha_fin=fecha_fin,
            filas_excel=filas_excel,
            link_whatsapp=link_whatsapp,
            proveedor=proveedor or "cocom",
            flash=bool(flash),
            **(intervalo or {})
        )

        db.session.add(nueva_programacion)
        db.session.commit()

        logger.info(
            f"✅ Programación guardada en SQLite: "
            f"{nueva_programacion.id} "
            f"({tipo_programacion})"
        )

        return nueva_programacion.id

    except Exception as e:

        db.session.rollback()

        logger.exception(
            "❌ Error guardando programación en SQLite"
        )

        raise SmsServiceError(
            f"No se pudo guardar la programación: {e}"
        )


def verificar_lista_negra(client, phones: List[str]) -> Set[str]:
    """Verifica qué números están en la lista negra."""
    if not phones:
        return set()
    
    if not client:
        raise SmsServiceError("No hay conexión a BigQuery para validar lista negra.")
    
    try:
        from google.cloud import bigquery
        
        # Normalizar a 10 dígitos para comparar con la tabla
        phones_10 = set()
        for p in phones:
            cleaned = limpiar_numero(p)
            if not cleaned:
                continue
            # Convertir a formato 10 dígitos (sin 57)
            if cleaned.startswith("57") and len(cleaned) == 12:
                phones_10.add(cleaned[2:])
            elif len(cleaned) == 10:
                phones_10.add(cleaned)
        
        if not phones_10:
            return set()
        
        # Consultar la tabla
        query = f"""
            SELECT DISTINCT Telefono AS telefono
            FROM `{BLACKLIST_TABLE}`
            WHERE Telefono IN UNNEST(@telefonos)
        """
        job_config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ArrayQueryParameter("telefonos", "STRING", list(phones_10))
            ]
        )
        
        rows = client.query(query, job_config=job_config).result()
        blocked_10 = {str(row.telefono).strip() for row in rows}
        # Más los números que Omnic quita siempre (numeros_excluidos.py).
        import numeros_excluidos
        blocked_10 |= phones_10 & numeros_excluidos.telefonos()

        logger.info(f"📋 Lista negra: {len(blocked_10)} teléfonos de la consulta están en tutelas")
        
        # Encontrar qué teléfonos originales están bloqueados
        result = set()
        for p in phones:
            cleaned = limpiar_numero(p)
            if not cleaned:
                continue
            
            # Convertir a 10 dígitos para comparar
            if cleaned.startswith("57") and len(cleaned) == 12:
                phone_10 = cleaned[2:]
            else:
                phone_10 = cleaned
            
            if phone_10 in blocked_10:
                result.add(p)
        
        if result:
            logger.info(f"🚫 {len(result)} números en lista negra")
        else:
            logger.info(f"✅ Ningún número en lista negra")
        
        return result
    
    except SmsServiceError:
        raise
    except Exception as e:
        logger.error(f"Error al validar lista negra: {e}")
        raise SmsServiceError(f"Error al validar lista negra: {e}")


def verificar_duplicados(client, phones: List[str]) -> Set[str]:
    """Verifica qué números ya recibieron SMS hoy."""
    if not phones or not client:
        return set()
    
    try:
        from google.cloud import bigquery
        
        # Consultar envíos del día actual
        query = f"""
            SELECT DISTINCT telefono
            FROM `{SMS_LOG_TABLE}`
            WHERE DATE(fecha_envio, 'America/Bogota') = CURRENT_DATE('America/Bogota')
              AND telefono IN UNNEST(@telefonos)
        """
        job_config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ArrayQueryParameter("telefonos", "STRING", phones)
            ]
        )
        
        rows = client.query(query, job_config=job_config).result()
        duplicates = {row.telefono for row in rows}
        
        if duplicates:
            logger.info(f"🔄 {len(duplicates)} números ya recibieron SMS hoy")
        
        return duplicates
    
    except Exception as e:
        # Sin revisar duplicados no se envía: les llegaría dos veces el mismo día.
        logger.error(f"❌ No se pudieron revisar los duplicados del día en SmsLog: {e}")
        raise SmsServiceError(
            "No se pudo revisar quién ya recibió SMS hoy (SmsLog en BigQuery): no se envió nada. "
            "Intenta en unos minutos.") from e


def aplicar_validaciones(
    rows: List[Dict], 
    plantilla: str, 
    client, 
    allow_resend: bool = False
) -> Tuple[List[Dict], Dict]:
    """Aplica validaciones de lista negra y duplicados."""
    prepared, details = preparar_sms(rows, plantilla)
    
    if not prepared:
        return [], details
    
    phones = [item["phone"] for item in prepared]
    
    blocked = verificar_lista_negra(client, phones)
    duplicates = verificar_duplicados(client, phones)
    
    # Excluir números bloqueados
    allowed = [item for item in prepared if item["phone"] not in blocked]
    
    # Excluir duplicados (a menos que se permita reenvío)
    if not allow_resend and duplicates:
        allowed = [item for item in allowed if item["phone"] not in duplicates]
    
    details.update({
        "total_consulta": len(rows),
        "excluidos_lista_negra": len(blocked),
        "telefonos_lista_negra": sorted(blocked),
        "duplicados_hoy": len(duplicates),
        "telefonos_duplicados": sorted(duplicates),
        "total_validos": len(allowed)
    })
    
    return allowed, details


def obtener_lista_negra(client) -> List[Dict]:
    """Obtiene la lista negra desde Tablas_Reporteria.Telefonos_Tutela."""
    query = f"""
        SELECT 
            Telefono AS telefono,
            Motivo AS motivo,
            Fecha AS fecha_creacion
        FROM `{BLACKLIST_TABLE}`
        ORDER BY Fecha DESC
        LIMIT 500
    """
    try:
        df = client.query(query).to_dataframe()
        return df.to_dict('records') if not df.empty else []
    except Exception as e:
        logger.error(f"Error obteniendo lista negra: {e}")
        return []


# ==================================================
#  MENSAJES AUTOMÁTICOS POR OPERACIÓN
# ==================================================

MENSAJE_OPERACION_TABLE = "capable-arbor-209819.Temporal.Mensaje_Operacion"

def obtener_mensaje_por_operacion(client, id_campana: str, operador: str, intensidad: str) -> Optional[Dict]:
    """Busca un mensaje en Mensaje_Operacion por campaña, operador e intensidad."""
    if not client:
        return None
    try:
        query = f"""
            SELECT id_mensaje, mensaje, intensidad
            FROM `{MENSAJE_OPERACION_TABLE}`
            WHERE id_campana = '{id_campana}'
              AND LOWER(operador) = LOWER('{operador}')
              AND LOWER(intensidad) = LOWER('{intensidad}')
            LIMIT 1
        """
        df = client.query(query).to_dataframe()
        if not df.empty:
            return df.iloc[0].to_dict()
        return None
    except Exception as e:
        logger.warning(f"Error buscando mensaje de operación: {e}")
        return None

def aplicar_mensaje_operacion(rows: List[Dict], client, col_campana: str = "Id Campaña", 
                               col_operador: str = "operador", col_intensidad: str = "intensidad") -> List[Dict]:
    """
    Hace JOIN entre los datos de la consulta y Mensaje_Operacion.
    Agrega el campo 'mensaje_auto' a cada fila con la plantilla correspondiente.
    """
    if not client or not rows:
        return rows
    
    try:
        # Obtener todos los mensajes de operación
        query = f"SELECT * FROM `{MENSAJE_OPERACION_TABLE}`"
        df_mensajes = client.query(query).to_dataframe()
        
        if df_mensajes.empty:
            return rows
        
        for row in rows:
            id_campana = str(row.get(col_campana, "")).strip()
            operador = str(row.get(col_operador, "")).strip()
            intensidad = str(row.get(col_intensidad, "")).strip()
            
            match = df_mensajes[
                (df_mensajes["id_campana"] == id_campana) &
                (df_mensajes["operador"].str.lower() == operador.lower()) &
                (df_mensajes["intensidad"].str.lower() == intensidad.lower())
            ]
            
            if not match.empty:
                best = match.iloc[0]
                row["mensaje_auto"] = best["mensaje"]
                row["id_mensaje_auto"] = best["id_mensaje"]
            else:
                row["mensaje_auto"] = None
                row["id_mensaje_auto"] = None
        
        return rows
    except Exception as e:
        logger.warning(f"Error aplicando mensaje de operación: {e}")
        return rows
