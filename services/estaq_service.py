"""
Cliente para EstaQ (estaqueue.udpsa.com).

Formularios web (sesión con usuario y clave; EstaQ deja UNA sesión por usuario: SESION_UNICA):
  - Login.php            -> LoginAction.php
  - Campanna_Nueva.php   -> crea la campaña (multipart, con audios)
  - Campanna_SubirCSV.php-> carga de registros (CSV + mapeo de columnas)
  - Campanna_Listado.php -> listado completo (progreso, destino y los enlaces de las acciones)
  - Campanna_Listado.php?aumFactor= / disFactor= / CEstado=&Pausa= / usuBorrar=
                         -> subir/bajar líneas, pausar/reanudar y borrar (enlaces del listado)
  - Campanna_Listado.php?camBorrar= -> "Borrar base": borra los teléfonos y deja la campaña

API oficial (services/estaq_api.py, token, sin sesión; desde el 04/12/2026): cuando está
configurada, listado_campanas (ID y nombre: buscar el ID de la campaña creada y no repetir nombre),
total_registros y registros_campana la usan primero; si la API falla vuelven a la página.

Credenciales en config.json, sección "estaq":
  {"base_url": "...", "usuario": "...", "clave": "...", "codigo_2fa": "",
   "api": {"base_url": "...", "cliente": "...", "token": "..."}}
"""
import codecs
import html
import io
import json
import logging
import math
import os
import re
import threading
from datetime import datetime

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from revision_predictivos import (ESTADOS_SI as _ESTADOS_PREDICTIVO, REMARCAR_MINUTOS as _REMARCAR_MIN_PREDICTIVO,
                                  VUELTAS as _VUELTAS_PREDICTIVO)

# EstaQ deja una sesión por usuario y Omnic entra siempre con el mismo (estaq.usuario): dos
# logins a la vez se cortan entre sí ("Remote end closed connection", 23/10/2026). Todo lo que
# entra a EstaQ desde Omnic (cargas, programaciones, En vivo, avisos y bitácora de Analítica)
# toma este candado; las revisiones automáticas lo intentan sin esperar y se saltan el turno.
SESION_UNICA = threading.Lock()

logger = logging.getLogger(__name__)

CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config.json")

# Valores por defecto del formulario "Nueva campaña" para una campaña IVR de audio.
CAMPOS_CAMPANA_DEFAULT = {
    "Nombre": "",
    "Tipo": "Audio",
    "DiaInicio": "",
    "DiaFinal": "",
    "HoraInicio": "",
    "HoraFinal": "",
    "Factor": "1",
    "NroPasadas": "1",
    # Checkboxes "Estados a remarcar": solo se envían los marcados (valor "on").
    **{f"EstadoRemarcar{i}": "" for i in range(1, 7)},
    "TiempoRemarcar": "1",
    "TiempoDial": "25",
    "URL_Adminfo": "https://bpm.qnt.com.co/Web/Management/GetInfoContact.aspx?id=",
    "VersionAdminfo": "",
    "AsignadaXAgente": "",
    "TipoMarcador": "Automatico",
    "SubTipo": "AMBAS",
    "RespConsecutivo": "",
    "ModoAvanceRegistro": "CALIFICAR_ANTES",
    "DetectaBuzon": "SI",
    "Siguiente": "",
    "Guion": "",
    "CodGuion": "0",
    "MensajeSaludo": "",
    "Prompt": "",
    "TipoBot": "cobranza",
    "TipoVoz": "Masculino",
    "Area": "0",
    "ExtensionDestino": "",
    "ColaDestino": "",
    "WPDesde": "",
    "WPDestino": "",
    **{f"NameResp{c}": "" for c in "0123456789A"},
    "Envio": "Guardar",
}

CHECKBOXES_CAMPANA = {f"EstadoRemarcar{i}" for i in range(1, 7)}

# EstaQ guarda solo los primeros 45 caracteres del nombre de la campaña.
MAX_NOMBRE_CAMPANA = 45

CAMPOS_AUDIO = ["AudioInicial", "AudioInicial2", "AudioInicial3", "AudioIVR",
                "AudioPregunta", "AudioInvalido", "AudioFinal"]

# Destinos válidos de cada columna del CSV (valores del <select> de Campanna_SubirCSV.php).
# La columna 1 del CSV siempre es el ID (código único numérico).
DESTINOS_CSV = ["Telefono 1", "Nombre del Cliente", "Telefono 2", "Telefono 3", "Telefono 4",
                "Agente", "Direccion", "Ciudad", "Adminfo",
                *[f"Info {i}" for i in range(1, 11)]]
MAX_COLUMNAS_CSV = 19  # campo0..campo18

# El Contacto__c siempre viaja en "Info 1": los positivos del IVR se sacan de
# SalesForce.Campanas_Marcador cruzando cm.Info1 = Contacto__c.
DESTINO_CONTACTO = "Info 1"
COLUMNA_CONTACTO = "Contacto__c"

# Valores fijos para todas las campañas IVR (no se editan en la pantalla).
CAMPOS_FIJOS_IVR = {
    "URL_Adminfo": "https://bpm.qnt.com.co/Web/Management/GetInfoContact.aspx?id=",
    "TipoMarcador": "Automatico",
    "SubTipo": "AMBAS",
    "DetectaBuzon": "SI",
    "ModoAvanceRegistro": "CALIFICAR_ANTES",
    "HoraFinal": "19:00",
    "Area": "0",
}

# Nombre de la campaña: el campo arranca con el prefijo del tipo y la app agrega
# " - DD MES" (día de inicio). Sugerencias solo para el tipo Audio.
PREFIJO_NOMBRE = {"audio": "IVR", "doble_via": "IVR DOBLE VIA", "triple_via": "IVR TRIPLE VIA",
                  "predictivo": "PREDICTIVO"}
SUGERENCIAS_NOMBRE_AUDIO = [
    "LOCALIZACION RBK", "LOCALIZACION JUD", "LOCALIZACION RECAUDO", "LOCALIZACION DIGITAL",
    "LOCALIZACION SATELITES 1", "LOCALIZACION SATELITES 2", "LOCALIZACION SATELITES 3",
    "RBK - ANALITICA AM", "RBK2 - ANALITICA AM", "JUD - ANALITICA AM", "COBRO - ANALITICA AM",
    "RECAUDO - ANALITICA AM", "DIGITAL - ANALITICA AM", "DIGITAL 2 - ANALITICA AM",
    "MANTO - ANALITICA AM", "AVALOGIC - ANALITICA AM", "MORACERO", "VICBRA BARRIDO 0",
    "VICBRA ILOCALIZADOS BANCOLOMBIA",
]
MESES_ABREV = ["ENE", "FEB", "MAR", "ABR", "MAY", "JUN", "JUL", "AGO", "SEP", "OCT", "NOV", "DIC"]

# Tipos de marcado de la pantalla IVR.
#   tipo_estaq: valor del <select name="Tipo"> de EstaQ.
#   audios / campos: obligatorios para ese tipo.
#   remarcar: EstadoRemarcar marcados por defecto ("Marcado no contestado" siempre se remarca);
#             vacío = el tipo no remarca estados y no se envía ninguno.
#   nombres: cómo se llama un campo en los mensajes de ese tipo (si no, NOMBRES_CAMPOS).
# En EstaQ "Cola con Opcion" (ColaOpcion) muestra la cola destino y el WhatsApp:
# doble vía usa solo la cola; triple vía, cola + celular y plantilla de WhatsApp.
# Predictivo no lleva audio: quien contesta pasa directo a un asesor de la skill
# (la cola destino de la campaña). La skill queda en la campaña de EstaQ, así que
# todo lo que se cargue después a esa campaña va a la misma skill.
TIPOS_MARCADO = {
    "audio": {
        "etiqueta": "Audio",
        "tipo_estaq": "Audio",
        "audios": ["AudioInicial"],
        "campos": [],
        "remarcar": [],
    },
    "doble_via": {
        "etiqueta": "Doble vía (marca 1 para un asesor)",
        "tipo_estaq": "ColaOpcion",
        "audios": ["AudioInicial", "AudioIVR"],
        "campos": ["ColaDestino"],
        "remarcar": [1, 2, 4, 5],
    },
    "triple_via": {
        "etiqueta": "Triple vía (asesor o WhatsApp)",
        "tipo_estaq": "ColaOpcion",
        "audios": ["AudioInicial", "AudioIVR"],
        "campos": ["ColaDestino", "WPDesde", "WPDestino"],
        "remarcar": [1, 2, 4, 5],
    },
    # Todo predictivo va con 4 vueltas, remarcado cada 5 min y remarca Máquina contestadora, Ocupado,
    # Ingreso cola y Contesta sin procesar (bcrodriguez 01/12/2026; En vivo alerta si uno no va así:
    # revision_predictivos.py). pasadas / remarcar_min: lo que el formulario pone al elegir el tipo.
    "predictivo": {
        "etiqueta": "Predictivo (directo a la skill, sin audio)",
        "tipo_estaq": "Predictivo",
        "audios": [],
        "campos": ["ColaDestino"],
        "remarcar": list(_ESTADOS_PREDICTIVO),
        "pasadas": _VUELTAS_PREDICTIVO,
        "remarcar_min": _REMARCAR_MIN_PREDICTIVO,
        "nombres": {"ColaDestino": "la skill"},
    },
}

# Obligatorios para cualquier tipo de marcado.
CAMPOS_OBLIGATORIOS_IVR = ["Nombre", "DiaInicio", "DiaFinal", "HoraInicio"]

NOMBRES_CAMPOS = {
    "Nombre": "el nombre",
    "DiaInicio": "el día de inicio",
    "DiaFinal": "el día final",
    "HoraInicio": "la hora de inicio",
    "AudioInicial": "el audio a reproducir",
    "AudioIVR": "el audio IVR (marca 1...)",
    "ColaDestino": "la cola destino",
    "WPDesde": "el celular de WhatsApp",
    "WPDestino": "la plantilla de WhatsApp",
}


class EstaqError(Exception):
    pass


def preparar_campos_tipo(tipo_marcado: str, campos: dict, audios: dict) -> dict:
    """
    Aplica el tipo de marcado: pone el Tipo de EstaQ y los campos fijos, y
    revisa que estén los audios y campos obligatorios de ese tipo.
    Los campos de cola/WhatsApp que el tipo no usa se envían vacíos.
    """
    tipo = TIPOS_MARCADO.get(tipo_marcado)
    if not tipo:
        raise EstaqError(f"Tipo de marcado no válido: {tipo_marcado!r}.")
    datos = {**campos, **CAMPOS_FIJOS_IVR, "Tipo": tipo["tipo_estaq"]}
    for campo in ("ColaDestino", "WPDesde", "WPDestino"):
        if campo not in tipo["campos"]:
            datos[campo] = ""
    if not tipo["remarcar"]:
        # Audio no remarca estados: los EstadoRemarcar no se envían.
        for campo in CHECKBOXES_CAMPANA:
            datos[campo] = ""
    faltan = [c for c in CAMPOS_OBLIGATORIOS_IVR if not str(datos.get(c) or "").strip()]
    faltan += [c for c in tipo["audios"] if not audios.get(c)]
    faltan += [c for c in tipo["campos"] if not str(datos.get(c) or "").strip()]
    if faltan:
        nombres = {**NOMBRES_CAMPOS, **tipo.get("nombres", {})}
        raise EstaqError(f"{tipo['etiqueta']}: falta {', '.join(nombres.get(c, c) for c in faltan)}.")
    return datos


def get_estaq_config() -> dict:
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
            cfg = json.load(fh).get("estaq", {}) or {}
    except Exception:
        cfg = {}
    return {
        "base_url": (cfg.get("base_url") or "https://estaqueue.udpsa.com").rstrip("/"),
        "usuario": os.environ.get("ESTAQ_USER") or cfg.get("usuario", ""),
        "clave": os.environ.get("ESTAQ_PASS") or cfg.get("clave", ""),
        "codigo_2fa": os.environ.get("ESTAQ_2FA") or cfg.get("codigo_2fa", ""),
    }


def armar_nombre_campana(nombre_usuario: str, fecha, existentes=()) -> str:
    """
    Nombre final de la campaña: mayúsculas, sin espacios dobles y con " - DD MES"
    al final (fecha = día de inicio, date o "AAAA-MM-DD"). Si el usuario ya puso
    esa fecha no se repite. Si el nombre ya está en `existentes` (nombres de
    EstaQ), agrega " 2", " 3"... antes de la fecha.
    """
    if isinstance(fecha, str):
        fecha = datetime.strptime(fecha[:10], "%Y-%m-%d").date()
    sufijo = f" - {fecha.day:02d} {MESES_ABREV[fecha.month - 1]}"
    base = normalizar_nombre(nombre_usuario)
    if not base:
        raise EstaqError("El nombre de la campaña es obligatorio.")
    # Quitar la fecha si el usuario ya la escribió (con o sin espacios alrededor del guion).
    base = re.sub(r"\s*-\s*%02d\s+%s$" % (fecha.day, MESES_ABREV[fecha.month - 1]), "", base).strip()
    usados = {normalizar_nombre(n) for n in existentes}
    nombre, n = f"{base}{sufijo}", 2
    while nombre in usados:
        nombre, n = f"{base} {n}{sufijo}", n + 1
    if len(nombre) > MAX_NOMBRE_CAMPANA:
        raise EstaqError(f"El nombre '{nombre}' tiene {len(nombre)} caracteres: "
                         f"EstaQ guarda máximo {MAX_NOMBRE_CAMPANA}. Acórtalo.")
    return nombre


def normalizar_nombre(nombre: str) -> str:
    """Nombre de campaña para comparar: sin espacios repetidos ni a los lados, en mayúsculas."""
    return re.sub(r"\s+", " ", nombre or "").strip().upper()


def _texto_plano(fragmento: str) -> str:
    sin_tags = re.sub(r"<[^>]+>", " ", fragmento)
    return re.sub(r"\s+", " ", html.unescape(sin_tags)).strip()


def _opciones_select(pagina: str, nombre: str) -> list:
    """[(valor, etiqueta)] de un <select name=nombre>, sin la opción vacía."""
    m = re.search(r"<select[^>]*name=['\"]?%s['\"]?[^>]*>(.*?)</select>" % re.escape(nombre), pagina, re.S | re.I)
    if not m:
        return []
    opciones = re.findall(r"<option[^>]*value=['\"]?([^'\">]*)['\"]?[^>]*>(.*?)</option>", m.group(1), re.S | re.I)
    return [(v.strip(), _texto_plano(t)) for v, t in opciones if v.strip()]


# EstaQ declara UTF-8 pero parte de sus textos ("En ejecución") viene en cp1252:
# los bytes que no son UTF-8 válido se leen como cp1252.
codecs.register_error("estaq_cp1252", lambda e: (e.object[e.start:e.end].decode("cp1252", errors="replace"), e.end))


def decodificar_pagina(contenido: bytes) -> str:
    return contenido.decode("utf-8", errors="estaq_cp1252")


# Filtro "Estado" del listado de EstaQ (valor del <select name="EstadoFiltro">).
ESTADOS_LISTADO = {"0": "Programada", "1": "Terminada", "2": "Pausada", "3": "En ejecución",
                   "4": "Terminada por fecha"}
# Columna del listado -> clave, por el comienzo del encabezado (sin tildes, minúsculas).
COLUMNAS_LISTADO = {"tipo": "tipo", "nombre": "nombre", "vigencia": "vigencia", "lineas": "lineas",
                    "estado": "estado", "reintentos": "reintentos", "area": "area", "destino": "destino",
                    "clase": "clase", "progreso": "progreso", "motor": "motor", "acciones": "acciones"}


def _sin_tildes(texto: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", texto or "") if unicodedata.category(c) != "Mn")


def _entero(texto):
    m = re.search(r"\d+", (texto or "").replace(".", "").replace(",", ""))
    return int(m.group(0)) if m else None


def leer_resumen_marcacion(pagina: str) -> dict:
    """
    «Resumen de la marcación» de la ventana Ver Teléfonos de EstaQ (jtortiz 18/11/2026: el En vivo
    debe mostrar lo mismo que ve la operación en EstaQ). Es el estado ACTUAL de cada registro:
      total, procesado, contestado, no_contestado, no_marcado (enteros) y contactabilidad
      (contestado ÷ procesado, fracción 0–1, como la calcula EstaQ);
      estados: [{estado, total, grupo}] del «Desglose por estado», grupo = contestado |
      no_contestado | no_marcado según la columna en que EstaQ pone su porcentaje;
      tiempo_hablado: promedio en segundos (o None).
    Sin el resumen (campaña sin datos, sesión caída) devuelve {}.
    """
    kpis = {}
    for etiqueta, valor in re.findall(r"<div[^>]*class=['\"]kpi-label['\"][^>]*>([^<]*)</div>\s*"
                                      r"<div[^>]*class=['\"]kpi-value['\"][^>]*>([^<]*)</div>", pagina, re.I):
        kpis[_sin_tildes(_texto_plano(etiqueta)).lower()] = _texto_plano(valor)
    if "total registros" not in kpis:
        return {}
    def num(clave):
        return _entero(kpis.get(clave)) or 0
    salida = {"total": num("total registros"), "procesado": num("procesado"), "contestado": num("contestado"),
              "no_contestado": num("no contestado"), "no_marcado": num("no marcado")}
    # Exacta con los conteos (la página la redondea); sin procesados, la que muestre EstaQ.
    m = re.search(r"([\d.,]+)\s*%", kpis.get("contactabilidad") or "")
    salida["contactabilidad"] = (salida["contestado"] / salida["procesado"] if salida["procesado"] else
                                 float(m.group(1).replace(",", ".")) / 100 if m else None)
    estados = []
    tabla = re.search(r"<table[^>]*sortable_example2[^>]*>(.*?)</table>", pagina, re.S | re.I)
    for fila in re.findall(r"<tr[^>]*>(.*?)(?=<tr|$)", tabla.group(1) if tabla else "", re.S | re.I):
        celdas = [_texto_plano(c) for c in re.split(r"<td[^>]*>", fila, flags=re.I)[1:]]
        if len(celdas) < 2 or not celdas[0] or celdas[0].upper() == "TOTAL" or _entero(celdas[1]) is None:
            continue
        # Columnas: Estado, Total, Porcentaje, % de lo Marcado, % Contestado, % No Contestado
        grupo = ("no_marcado" if len(celdas) < 4 or not celdas[3] else
                 "contestado" if len(celdas) > 4 and celdas[4] else "no_contestado")
        estados.append({"estado": celdas[0], "total": _entero(celdas[1]), "grupo": grupo})
    salida["estados"] = estados
    m = re.search(r"Tiempo Hablado Promedio\s*([\d.,]+)", _texto_plano(pagina))
    salida["tiempo_hablado"] = float(m.group(1).replace(",", ".")) if m else None
    return salida


def _valor_input(pagina: str, nombre: str):
    """value del <input name=nombre> de la página, o None."""
    m = re.search(r"<input[^>]*\bname=['\"]%s['\"][^>]*>" % re.escape(nombre), pagina, re.I)
    v = re.search(r"\bvalue=['\"]([^'\"]*)['\"]", m.group(0)) if m else None
    return html.unescape(v.group(1)).strip() if v else None


def leer_configuracion_campana(pagina: str) -> dict:
    """
    Configuración guardada de una campaña, de su página de edición de EstaQ
    (Campanna_Nueva.php?usuEdit=ID, la del lápiz del listado):
      tipo (valor del <select name="Tipo">: EstaQ pone el de la campaña de primero, sin «selected»),
      nro_pasadas (las vueltas que le QUEDAN: EstaQ lo baja con cada pasada; el total configurado es
      el segundo número de «reintentos» del listado), tiempo_remarcar (minutos del remarcado
      inmediato), tiempo_dial, factor (líneas) y remarcar: números de EstadoRemarcar marcados
      (1 Máquina contestadora, 2 Desconectado, 3 Ocupado, 4 Ingreso cola, 5 Contesta sin procesar,
      6 Efectiva primer T2S).
    Lanza EstaqError si la página no es el formulario (sesión caída o campaña inexistente).
    """
    if not re.search(r"name=['\"]NroPasadas['\"]", pagina or ""):
        raise EstaqError("EstaQ no devolvió el formulario de la campaña.")
    tipo = re.search(r"<select[^>]*name=['\"]Tipo['\"][^>]*>(.*?)</select>", pagina, re.S | re.I)
    opciones = re.findall(r"<option([^>]*)>", tipo.group(1), re.I) if tipo else []
    valores = [(re.search(r"value=['\"]([^'\"]*)['\"]", o, re.I), bool(re.search(r"\bselected\b", o, re.I)))
               for o in opciones]
    valores = [(v.group(1), sel) for v, sel in valores if v]
    elegido = next((v for v, sel in valores if sel), valores[0][0] if valores else "")
    remarcar = [i for i in range(1, 7)
                if re.search(r"<input[^>]*name=['\"]EstadoRemarcar%d['\"][^>]*\bchecked\b" % i, pagina, re.I)]
    return {"tipo": elegido,
            "nombre": _valor_input(pagina, "Nombre") or "",
            "nro_pasadas": _entero(_valor_input(pagina, "NroPasadas")),
            "tiempo_remarcar": _entero(_valor_input(pagina, "TiempoRemarcar")),
            "tiempo_dial": _entero(_valor_input(pagina, "TiempoDial")),
            "factor": _entero(_valor_input(pagina, "Factor")),
            "remarcar": remarcar}


# ─── Editar fechas y horario de una campaña (jtortiz 07/12/2026) ─────────────────────────────
# Se reenvía el formulario de edición (Campanna_Nueva.php?usuEdit=ID, multipart, oculto Codigo=ID)
# tal como lo mandaría el navegador sin tocar nada más: EstaQ pone el valor actual de cada <select>
# como PRIMERA opción y sin «selected» (revisado en #181559: ColaDestino 9075 de primera, Tipo,
# TipoMarcador, Area, DetectaBuzon…), los checkbox/radio van solo si están marcados, los <textarea>
# con su texto y los audios como archivo vacío (igual que «Guardar» sin elegir audio). Solo cambian
# DiaInicio, DiaFinal, HoraInicio y HoraFinal. Después se vuelve a leer y se compara campo por campo.
CAMPOS_FECHAS = ("DiaInicio", "DiaFinal", "HoraInicio", "HoraFinal")
# WPDestino lo llena el JavaScript de la página según WPDesde: con WhatsApp configurado, reenviar el
# formulario lo dejaría vacío. Esas campañas se editan en EstaQ.
SIN_WHATSAPP = ("", "0")


def _attr(etiqueta: str, nombre: str):
    m = re.search(r"\b%s\s*=\s*(['\"])(.*?)\1" % nombre, etiqueta, re.S | re.I)
    return html.unescape(m.group(2)) if m else None


def leer_formulario_edicion(pagina: str) -> dict:
    """
    Lo que enviaría el navegador al pulsar «Guardar» en el formulario de edición sin cambiar nada:
    {"campos": [(nombre, valor), ...] en orden, "archivos": [nombres de los input file],
     "codigo": el ID (oculto Codigo), "valores": {nombre: valor} (el último si se repite)}.
    Lanza EstaqError si no es el formulario.
    """
    form = re.search(r"<form[^>]*action=['\"]Campanna_Nueva\.php['\"][^>]*>(.*?)</form>", pagina or "", re.S | re.I)
    if not form or not re.search(r"name=['\"]NroPasadas['\"]", form.group(1)):
        raise EstaqError("EstaQ no devolvió el formulario de edición de la campaña.")
    cuerpo = form.group(1)
    campos, archivos = [], []
    for m in re.finditer(r"<(input|select|textarea)\b([^>]*)>(?:(.*?)</\1>)?", cuerpo, re.S | re.I):
        etiqueta, attrs, interior = m.group(1).lower(), m.group(2), m.group(3) or ""
        nombre = _attr(attrs, "name")
        if not nombre or re.search(r"\bdisabled\b", attrs, re.I):
            continue
        if etiqueta == "input":
            tipo = (_attr(attrs, "type") or "text").lower()
            if tipo == "file":
                archivos.append(nombre)
            elif tipo in ("checkbox", "radio"):
                if re.search(r"\bchecked\b", attrs, re.I):
                    campos.append((nombre, _attr(attrs, "value") or "on"))
            elif tipo in ("button", "reset", "image"):
                continue
            else:   # text, hidden, date, time, number, submit…
                campos.append((nombre, _attr(attrs, "value") or ""))
        elif etiqueta == "select":
            opciones = re.findall(r"<option([^>]*)>(.*?)(?=<option|</select>|$)", interior, re.S | re.I)
            if not opciones:
                campos.append((nombre, ""))
                continue
            elegida = next((o for o in opciones if re.search(r"\bselected\b", o[0], re.I)), opciones[0])
            valor = _attr(elegida[0], "value")
            campos.append((nombre, valor if valor is not None else _texto_plano(re.sub(r"</option>.*", "", elegida[1], flags=re.S | re.I))))
        else:   # textarea
            campos.append((nombre, html.unescape(interior)))
    valores = dict(campos)
    return {"campos": campos, "archivos": archivos, "codigo": valores.get("Codigo", ""), "valores": valores}


def _hora_segundos(valor: str) -> str:
    """'09:30' / '09:30:00' → '09:30:00' (como lo trae el formulario)."""
    texto = str(valor or "").strip()
    if not re.fullmatch(r"\d{2}:\d{2}(:\d{2})?", texto):
        raise ValueError(f"Hora inválida: {valor!r} (usa HH:MM).")
    return texto if len(texto) == 8 else texto + ":00"


def campos_con_fechas(formulario: dict, dia_inicio, dia_final, hora_inicio, hora_final) -> list:
    """Los campos del formulario con las fechas/horas nuevas (el resto igual). ValueError si no sirven."""
    for dia in (dia_inicio, dia_final):
        try:
            datetime.strptime(str(dia), "%Y-%m-%d")
        except ValueError:
            raise ValueError(f"Fecha inválida: {dia!r} (usa AAAA-MM-DD).")
    if str(dia_final) < str(dia_inicio):
        raise ValueError("La fecha final es anterior a la inicial.")
    nuevos = {"DiaInicio": str(dia_inicio), "DiaFinal": str(dia_final),
              "HoraInicio": _hora_segundos(hora_inicio), "HoraFinal": _hora_segundos(hora_final)}
    if nuevos["HoraFinal"] <= nuevos["HoraInicio"]:
        raise ValueError("La hora final debe ser después de la hora de inicio.")
    faltan = [c for c in CAMPOS_FECHAS if c not in formulario["valores"]]
    if faltan:
        raise EstaqError(f"El formulario de EstaQ no trae {', '.join(faltan)}: no se edita.")
    return [(n, nuevos.get(n, v)) for n, v in formulario["campos"]]


def motivo_no_editar_fechas(formulario: dict, campana_id: str):
    """Por qué no se puede editar desde Omnic (o None)."""
    if re.sub(r"\D", "", str(formulario.get("codigo") or "")) != re.sub(r"\D", "", str(campana_id)):
        return f"EstaQ devolvió el formulario de otra campaña (#{formulario.get('codigo')}), no de la #{campana_id}."
    if str(formulario["valores"].get("WPDesde", "") or "").strip() not in SIN_WHATSAPP:
        return "La campaña tiene WhatsApp configurado (WPDesde/WPDestino): edítala en EstaQ para no perderlo."
    return None


def diferencias_formulario(antes: dict, despues: dict, ignorar=CAMPOS_FECHAS) -> list:
    """Campos (fuera de las fechas) que cambiaron entre dos lecturas del formulario."""
    nombres = sorted(set(antes["valores"]) | set(despues["valores"]))
    return [(n, antes["valores"].get(n), despues["valores"].get(n)) for n in nombres
            if n not in ignorar and antes["valores"].get(n) != despues["valores"].get(n)]


def _href(fragmento: str, patron: str):
    """Enlace (sin escapar) del fragmento que contiene `patron`, o None."""
    m = re.search(r"href=['\"]([^'\"]*%s[^'\"]*)['\"]" % patron, fragmento or "")
    return html.unescape(m.group(1)) if m else None


def leer_listado_campanas(pagina: str) -> list:
    """
    Campañas del listado de EstaQ (todas, de cualquier usuario), una por fila:
    id, tipo, modo, creador, nombre, inicio, fin, horario, lineas, estado,
    reintentos, destino, clase, progreso, motor y los enlaces de sus acciones
    ("subir", "bajar", "pausa" + "pausa_titulo", "borrar") tal como los trae EstaQ.
    """
    tabla = re.search(r"<table[^>]*>(.*?)</table>", pagina, re.S | re.I)
    if not tabla:
        return []
    encabezados = [_sin_tildes(_texto_plano(th)).lower()
                   for th in re.findall(r"<th[^>]*>(.*?)</th>", tabla.group(1), re.S | re.I)]
    columnas = {}
    for i, enc in enumerate(encabezados):
        for inicio, clave in COLUMNAS_LISTADO.items():
            if enc.startswith(inicio) and clave not in columnas:
                columnas[clave] = i
    campanas = []
    for fila in re.findall(r"<tr[^>]*>(.*?)</tr>", tabla.group(1), re.S | re.I):
        tds = re.findall(r"<td[^>]*>(.*?)</td>", fila, re.S | re.I)
        if len(tds) < len(columnas):  # encabezado o fila de totales
            continue
        celda = lambda clave: tds[columnas[clave]] if clave in columnas else ""
        tipo_html = celda("tipo")
        id_campana = re.search(r"#(\d+)", _texto_plano(tipo_html))
        if not id_campana:
            continue
        negritas = re.findall(r"<div[^>]*fw-bold[^>]*>(.*?)</div>", tipo_html, re.S | re.I)
        modo = re.search(r"<div[^>]*text-muted[^>]*>(.*?)<span", tipo_html, re.S | re.I)
        creador = re.search(r"fa-user-circle[^>]*></i>\s*<span[^>]*>(.*?)</span>", tipo_html, re.S | re.I)
        vigencia = _texto_plano(celda("vigencia"))
        fechas = re.findall(r"\d{4}-\d{2}-\d{2}", vigencia)
        horario = re.search(r"\d{2}:\d{2}(?::\d{2})?\s*-\s*\d{2}:\d{2}(?::\d{2})?", vigencia)
        lineas_html = celda("lineas")
        estado_html = celda("estado")
        duracion = re.search(r"<small[^>]*>(.*?)</small>", estado_html, re.S | re.I)
        estado = _texto_plano(re.sub(r"<small.*?</small>|<a\b.*?</a>", " ", estado_html, flags=re.S | re.I))
        pausa = re.search(r"href=['\"]([^'\"]*CEstado=[^'\"]*)['\"][^>]*title=['\"]([^'\"]*)['\"]", estado_html)
        reintentos = re.search(r"(\d+)\s*/\s*(\d+)", _texto_plano(celda("reintentos")))
        destino_html = celda("destino")
        destino = re.search(r"<span[^>]*badge[^>]*>(.*?)</span>", destino_html, re.S | re.I)
        progreso = re.search(r"([\d.,]+)\s*/\s*([\d.,]+)", _texto_plano(celda("progreso")))
        motor = re.search(r"<div class='d-flex flex-wrap[^>]*>(.*?)</div>", celda("motor"), re.S | re.I)
        acciones_html = celda("acciones")
        campanas.append({
            "id": id_campana.group(1),
            "tipo": _texto_plano(negritas[0]) if negritas else "",
            "modo": _texto_plano(modo.group(1)) if modo else "",
            "creador": _texto_plano(creador.group(1)) if creador else "",
            "nombre": _texto_plano(celda("nombre")),
            "inicio": fechas[0] if fechas else "",
            "fin": fechas[1] if len(fechas) > 1 else (fechas[0] if fechas else ""),
            "horario": re.sub(r"\s+", " ", horario.group(0)) if horario else "",
            "lineas": _entero(_texto_plano(re.sub(r"<a\b.*?</a>", " ", lineas_html, flags=re.S | re.I))),
            "estado": estado,
            "duracion": _texto_plano(duracion.group(1)).strip("()") if duracion else "",
            "reintentos": [int(reintentos.group(1)), int(reintentos.group(2))] if reintentos else None,
            "destino": _texto_plano(destino.group(1)) if destino else _texto_plano(destino_html),
            "clase": _texto_plano(celda("clase")),
            "progreso": [_entero(progreso.group(1)), _entero(progreso.group(2))] if progreso else None,
            "motor": _texto_plano(motor.group(1)) if motor else "",
            "acciones": {
                "subir": _href(lineas_html, "aumFactor="),
                "bajar": _href(lineas_html, "disFactor="),
                "pausa": html.unescape(pausa.group(1)) if pausa else None,
                "pausa_titulo": pausa.group(2) if pausa else "",
                "borrar": _href(acciones_html, "usuBorrar="),
                # "Borrar base" está en la ventana de teléfonos de EstaQ (no en el listado).
                "borrar_base": f"Campanna_Listado.php?camBorrar={id_campana.group(1)}",
            },
        })
    return campanas


# Fin estimado de una campaña del listado. Mínimos para confiar en el ritmo:
# con menos marcados o minutos de llamadas, el ritmo de la primera media hora
# engaña (arranque, cambios de líneas).
FIN_MIN_MARCADOS = 30
FIN_MIN_MINUTOS = 10
HORA_FINAL_DEFECTO = "19:00"


def _minuto_del_dia(hhmm: str):
    m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::\d{2})?", (hhmm or "").strip())
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def estimar_fin(campana: dict, marcados: int, desde: str, ultima: str, ahora: datetime) -> dict:
    """
    Cuándo termina de marcar su base una campaña del listado, al ritmo de hoy.
      campana: fila de leer_listado_campanas (progreso, lineas, estado, horario, fin).
      marcados, desde, ultima: registros marcados hoy y la primera y última
        llamada de hoy (HH:MM) según BigQuery (llega ~30 min tarde: por eso el
        ritmo se mide entre la primera y la última llamada, no hasta ahora).
      ahora: hora de Colombia (naive o con zona).
    Faltan = total − marcados del progreso de EstaQ (en vivo). Ritmo = marcados
    ÷ minutos entre la primera y la última llamada, con las líneas que tuvo.
    Devuelve {"estado": completa | sin_progreso | sin_ritmo | pausada | hoy | no_alcanza,
    "faltan", "ritmo" (registros/min), "minutos", "hora" (HH:MM), "hora_final",
    "lineas_necesarias" (para terminar antes de la hora final; solo no_alcanza)}.
    Es la primera pasada por la base: los reintentos de no contestados van aparte.
    """
    progreso = campana.get("progreso")
    if not progreso or not progreso[1]:
        return {"estado": "sin_progreso"}
    hechos, total = progreso[0] or 0, progreso[1]
    faltan = max(0, total - hechos)
    horario = re.findall(r"\d{1,2}:\d{2}", campana.get("horario") or "")
    hora_final = horario[-1] if len(horario) >= 2 else HORA_FINAL_DEFECTO
    salida = {"faltan": faltan, "hora_final": hora_final}
    if not faltan:
        return {**salida, "estado": "completa"}
    ini, fin = _minuto_del_dia(desde), _minuto_del_dia(ultima)
    minutos_ritmo = (fin - ini) if ini is not None and fin is not None else 0
    if (marcados or 0) < FIN_MIN_MARCADOS or minutos_ritmo < FIN_MIN_MINUTOS:
        return {**salida, "estado": "sin_ritmo"}
    ritmo = marcados / minutos_ritmo
    minutos = faltan / ritmo
    salida.update(ritmo=round(ritmo, 1), minutos=round(minutos))
    if campana.get("estado") != "En ejecución":
        return {**salida, "estado": "pausada"}
    ahora_min = ahora.hour * 60 + ahora.minute
    llega = ahora_min + minutos
    salida["hora"] = f"{int(llega // 60) % 24:02d}:{int(llega % 60):02d}" if llega < 24 * 60 else ""
    restantes = _minuto_del_dia(hora_final) - ahora_min
    if restantes > 0 and minutos <= restantes:
        return {**salida, "estado": "hoy"}
    lineas = campana.get("lineas") or 0
    if lineas and restantes > 0:
        salida["lineas_necesarias"] = math.ceil(lineas * minutos / restantes)
    return {**salida, "estado": "no_alcanza"}


class EstaqClient:
    def __init__(self, config: dict = None):
        self.config = config or get_estaq_config()
        self.base = self.config["base_url"]
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "Mozilla/5.0"
        # EstaQ a veces cierra una conexión que la sesión iba a reutilizar ("Remote end
        # closed connection without response", 22/10/2026 leyendo el listado antes de
        # crear la campaña). Solo las lecturas (GET) se reintentan: un POST repetido
        # podría crear la campaña o cargar los registros dos veces. Las acciones del
        # listado también son GET y cambian algo: accion_campana usa una sesión sin reintentos.
        reintentos = Retry(total=3, connect=3, read=2, status=0, other=0, backoff_factor=1,
                           allowed_methods=frozenset({"GET"}), raise_on_status=False)
        self.session.mount("https://", HTTPAdapter(max_retries=reintentos))
        self.session.mount("http://", HTTPAdapter(max_retries=reintentos))
        self.logged_in = False

    def _url(self, pagina: str) -> str:
        return f"{self.base}/{pagina}"

    # ------------------------------------------------------------------ login
    def login(self):
        if not self.config["usuario"] or not self.config["clave"]:
            raise EstaqError("Faltan usuario/clave de EstaQ en config.json (sección 'estaq').")
        self.session.get(self._url("Login.php"), timeout=30)  # PHPSESSID inicial
        datos = {
            "username": self.config["usuario"],
            "psPassword": self.config["clave"],
            "2FA": self.config["codigo_2fa"],
            "psRefer": "",
        }
        r = self.session.post(self._url("LoginAction.php"), data=datos,
                              headers={"Referer": self._url("Login.php")}, timeout=30)
        if r.url.endswith("/Login.php") or 'type="password"' in r.text:
            raise EstaqError("Login en EstaQ fallido. Revisa usuario, clave o código 2FA.")
        self.logged_in = True
        logger.info("EstaQ: login OK como %s", self.config["usuario"])

    def _asegurar_login(self):
        if not self.logged_in:
            self.login()

    # ------------------------------------------------- listas del formulario
    def opciones_formulario(self) -> dict:
        """
        Opciones actuales de los <select> de Campanna_Nueva.php que usa el IVR:
        {"ColaDestino": [(valor, etiqueta), ...], "WPDesde": [...]}. Sin la opción vacía.
        ColaDestino es la cola de doble/triple vía y la skill del Predictivo.
        """
        self._asegurar_login()
        r = self.session.get(self._url("Campanna_Nueva.php"), timeout=60)
        return {nombre: _opciones_select(r.text, nombre) for nombre in ("ColaDestino", "WPDesde")}

    def plantillas_whatsapp(self, celular: str) -> list:
        """Plantillas de WhatsApp de un celular (lo mismo que pide la página al elegir el celular)."""
        self._asegurar_login()
        r = self.session.post(self._url("Campanna_Nueva.php"), data={"celularWP": str(celular)},
                              headers={"X-Requested-With": "XMLHttpRequest",
                                       "Referer": self._url("Campanna_Nueva.php")}, timeout=60)
        opciones = re.findall(r"<option[^>]*value=['\"]?([^'\">]*)['\"]?[^>]*>(.*?)</option>", r.text, re.S | re.I)
        return [(v.strip(), _texto_plano(t)) for v, t in opciones if v.strip()]

    # ------------------------------------------------------------ API oficial
    @staticmethod
    def _api():
        """El módulo de la API si está configurada (estaq → api), o None (entonces se usa la página)."""
        from services import estaq_api
        return estaq_api if estaq_api.configurada() else None

    # -------------------------------------------------------------- campañas
    def listado_campanas(self, desde: str = None, hasta: str = None) -> list:
        """
        [(id, nombre)] del listado de EstaQ. Por defecto EstaQ solo muestra las
        campañas de hoy: con desde/hasta (AAAA-MM-DD) se filtra por esas fechas.
        Con la API configurada se lee de Campanna_Listado (JSON, ~1 s); si falla, de la página.
        """
        api = self._api()
        if api:
            try:
                return [(c["id"], c["nombre"]) for c in api.listado(desde, hasta)]
            except api.EstaqApiError as exc:
                logger.warning("EstaQ: el listado por API falló (%s); se lee la página.", exc)
        self._asegurar_login()
        r = self.session.get(self._url("Campanna_Listado.php"), timeout=90)
        if desde:
            csrf = re.search(r"name=['\"]csrf_token['\"][^>]*value=['\"]([^'\"]+)", r.text)
            r = self.session.post(self._url("Campanna_Listado.php"), timeout=120,
                                  headers={"Referer": self._url("Campanna_Listado.php")},
                                  data={"csrf_token": csrf.group(1) if csrf else "", "Todos": "1",
                                        "FechaInicial": desde, "FechaFinal": hasta or desde,
                                        "EstadoFiltro": ""})
        campanas = []
        for fila in re.findall(r"<tr[^>]*>(.*?)</tr>", r.text, re.S | re.I):
            tds = re.findall(r"<td[^>]*>(.*?)</td>", fila, re.S | re.I)
            # Del texto visible: el HTML trae colores como "#333".
            id_campana = re.search(r"#(\d+)", _texto_plano(tds[0])) if tds else None
            if id_campana and len(tds) > 1:
                campanas.append((id_campana.group(1), _texto_plano(tds[1])))
        return campanas

    def buscar_campanas(self, nombre: str, desde: str = None, hasta: str = None) -> list:
        """IDs de las campañas llamadas `nombre` (sin importar mayúsculas ni espacios repetidos)."""
        buscado = normalizar_nombre(nombre)
        return [i for i, n in self.listado_campanas(desde, hasta) if normalizar_nombre(n) == buscado]

    def nombres_campanas(self, desde: str, hasta: str = None) -> set:
        """Nombres de las campañas de hoy y de las fechas dadas (para no repetir nombre)."""
        return ({n for _, n in self.listado_campanas()} |
                {n for _, n in self.listado_campanas(desde, hasta)})

    def crear_campana(self, campos: dict, audios: dict = None) -> str:
        """
        Crea la campaña y devuelve su ID.
        campos: valores del formulario (se completan con CAMPOS_CAMPANA_DEFAULT).
        audios: {"AudioInicial": (nombre_archivo, bytes), ...}
        """
        self._asegurar_login()
        datos = {**CAMPOS_CAMPANA_DEFAULT, **{k: v for k, v in campos.items() if v is not None}}
        nombre = re.sub(r"\s+", " ", datos.get("Nombre") or "").strip()
        datos["Nombre"] = nombre
        if not nombre:
            raise EstaqError("El nombre de la campaña es obligatorio.")
        if len(nombre) > MAX_NOMBRE_CAMPANA:
            raise EstaqError(f"El nombre tiene {len(nombre)} caracteres: EstaQ lo corta en {MAX_NOMBRE_CAMPANA}.")
        desde = datos.get("DiaInicio") or None
        hasta = datos.get("DiaFinal") or desde
        if desde and datos.get("HoraFinal"):
            # Nunca después del cierre del horario de contacto de su día (el sábado 15:00, o el
            # ajustado en Programaciones › Horarios): antes iba siempre a las 19:00.
            from horario_contacto import hora_final_campana
            datos["HoraFinal"] = hora_final_campana(desde, datos["HoraFinal"])
        if self.buscar_campanas(nombre) or (desde and self.buscar_campanas(nombre, desde, hasta)):
            raise EstaqError(f"Ya existe una campaña llamada '{nombre}' en EstaQ.")

        audios = audios or {}
        # Como en el formulario web, un checkbox sin marcar no se envía.
        partes = [(k, (None, "on" if k in CHECKBOXES_CAMPANA else str(v)))
                  for k, v in datos.items()
                  if k not in CHECKBOXES_CAMPANA or v]
        for campo in CAMPOS_AUDIO:
            if campo in audios and audios[campo]:
                nombre_archivo, contenido = audios[campo]
                partes.append((campo, (nombre_archivo, contenido, "audio/wav")))
            else:
                partes.append((campo, ("", b"", "application/octet-stream")))

        r = self.session.post(self._url("Campanna_Nueva.php"), files=partes,
                              headers={"Referer": self._url("Campanna_Nueva.php")}, timeout=180)
        if r.status_code != 200:
            raise EstaqError(f"EstaQ respondió {r.status_code} al crear la campaña.")

        ids = self.buscar_campanas(nombre, desde, hasta) if desde else self.buscar_campanas(nombre)
        if not ids:
            mensaje = self._mensaje_respuesta(r.text)
            raise EstaqError("EstaQ no devolvió error, pero la campaña no aparece en el listado"
                             + (f". Respuesta de EstaQ: {mensaje}" if mensaje else
                                ". Revisa en EstaQ antes de volver a intentar, puede haberse creado."))
        campana_id = max(ids, key=int)
        logger.info("EstaQ: campaña '%s' creada con ID %s", nombre, campana_id)
        return campana_id

    # --------------------------------------------------------------- cargue
    def subir_registros(self, campana_id: str, filas: list, destinos: list, separador: str = ";") -> dict:
        """
        Sube registros a una campaña.
        filas: lista de listas; la posición 0 es el ID numérico y las demás se
               asignan en orden a `destinos` (valores de DESTINOS_CSV).
        """
        self._asegurar_login()
        if not filas:
            raise EstaqError("No hay registros para cargar.")
        if len(destinos) + 1 > MAX_COLUMNAS_CSV:
            raise EstaqError(f"EstaQ admite máximo {MAX_COLUMNAS_CSV} columnas.")
        invalidos = [d for d in destinos if d not in DESTINOS_CSV]
        if invalidos:
            raise EstaqError(f"Destinos de columna no válidos: {invalidos}")

        def limpiar(valor):
            s = "" if valor is None else str(valor)
            return re.sub(r"[\r\n]+", " ", s).replace(separador, " ").strip()

        buffer = io.StringIO()
        for fila in filas:
            buffer.write(separador.join(limpiar(v) for v in fila) + "\n")
        contenido = buffer.getvalue().encode("utf-8")

        datos = {"MAX_FILE_SIZE": "20000000", "campanna": str(campana_id),
                 "separador": separador, "Envio": "SUBIR ARCHIVO"}
        # campo0 es la columna 2 del CSV (la columna 1 es el ID).
        for i in range(MAX_COLUMNAS_CSV):
            datos[f"campo{i}"] = destinos[i] if i < len(destinos) else "Seleccione"

        pagina = f"Campanna_SubirCSV.php?Campanna={campana_id}"
        r = self.session.post(self._url("Campanna_SubirCSV.php"), data=datos,
                              files={"userfile": (f"campana_{campana_id}.csv", contenido, "text/csv")},
                              headers={"Referer": self._url(pagina)}, timeout=300)
        if r.status_code != 200:
            raise EstaqError(f"EstaQ respondió {r.status_code} al subir el archivo.")
        mensaje = self._mensaje_respuesta(r.text)
        logger.info("EstaQ: cargue campaña %s, %s filas. Respuesta: %s", campana_id, len(filas), mensaje)
        return {"enviados": len(filas), "mensaje": mensaje}

    def total_registros(self, campana_id: str):
        """Total de registros que muestra el resumen de la campaña, o None si no se puede leer.
        Con la API configurada, el TotalBase de Solati_MarcadorEstado (0 si EstaQ no la encuentra)."""
        api = self._api()
        if api:
            try:
                estado = api.estado_campana(campana_id)
                return estado["total"] if estado else 0
            except api.EstaqApiError as exc:
                logger.warning("EstaQ: el total de la campaña #%s por API falló (%s); se lee la página.",
                               campana_id, exc)
        self._asegurar_login()
        r = self.session.get(self._url(f"Campanna_Telefonos_Modal.php?Modal=1&Campanna={campana_id}&Registro=1"),
                             timeout=60)
        m = re.search(r"Total registros\s*(\d[\d.,]*)", _texto_plano(r.text))
        return int(re.sub(r"\D", "", m.group(1))) if m else None

    def resumen_marcacion(self, campana_id: str) -> dict:
        """«Resumen de la marcación» de la ventana Ver Teléfonos (solo lectura, en vivo): ver
        leer_resumen_marcacion. Una página corta: no trae los registros."""
        self._asegurar_login()
        r = self.session.get(self._url(f"Campanna_Telefonos_Modal.php?Modal=1&Campanna={campana_id}&Registro=1"
                                       "&perPage=1&page=1"), timeout=60)
        return leer_resumen_marcacion(decodificar_pagina(r.content))

    def configuracion_campana(self, campana_id: str) -> dict:
        """Configuración guardada de la campaña (vueltas, remarcado, estados a remarcar...): ver
        leer_configuracion_campana. Solo abre el formulario de edición (GET); nunca lo envía."""
        cid = re.sub(r"\D", "", str(campana_id))
        self._asegurar_login()
        r = self.session.get(self._url(f"Campanna_Nueva.php?usuEdit={cid}"), timeout=60)
        if r.status_code != 200:
            raise EstaqError(f"EstaQ respondió {r.status_code} al abrir la campaña #{cid}.")
        return leer_configuracion_campana(decodificar_pagina(r.content))

    def formulario_edicion(self, campana_id: str) -> dict:
        """leer_formulario_edicion del lápiz de la campaña (solo GET)."""
        cid = re.sub(r"\D", "", str(campana_id))
        self._asegurar_login()
        r = self.session.get(self._url(f"Campanna_Nueva.php?usuEdit={cid}"), timeout=60)
        if r.status_code != 200:
            raise EstaqError(f"EstaQ respondió {r.status_code} al abrir la campaña #{cid}.")
        return leer_formulario_edicion(decodificar_pagina(r.content))

    def cambiar_fechas(self, campana_id: str, dia_inicio, dia_final, hora_inicio, hora_final) -> dict:
        """
        Cambia DiaInicio, DiaFinal, HoraInicio y HoraFinal de una campaña existente y nada más
        (ver leer_formulario_edicion). Vuelve a leer el formulario y compara: devuelve
        {"antes": {campo: valor}, "despues": {campo: valor}, "otros_cambios": [(campo, antes, después)]}.
        Lanza EstaqError si no se puede editar o si EstaQ no guardó las fechas; ValueError si los
        datos no sirven (antes de enviar nada).
        """
        cid = re.sub(r"\D", "", str(campana_id))
        antes = self.formulario_edicion(cid)
        motivo = motivo_no_editar_fechas(antes, cid)
        if motivo:
            raise EstaqError(motivo)
        campos = campos_con_fechas(antes, dia_inicio, dia_final, hora_inicio, hora_final)
        partes = [(n, (None, str(v))) for n, v in campos]
        partes += [(n, ("", b"", "application/octet-stream")) for n in antes["archivos"]]
        r = self.session.post(self._url("Campanna_Nueva.php"), files=partes,
                              headers={"Referer": self._url(f"Campanna_Nueva.php?usuEdit={cid}")}, timeout=120)
        if r.status_code != 200:
            raise EstaqError(f"EstaQ respondió {r.status_code} al guardar la campaña #{cid}.")
        despues = self.formulario_edicion(cid)
        esperado = dict(campos)
        no_quedo = [c for c in CAMPOS_FECHAS if despues["valores"].get(c) != esperado[c]]
        if no_quedo:
            mensaje = self._mensaje_respuesta(r.text)
            raise EstaqError(f"EstaQ no guardó {', '.join(no_quedo)} de la campaña #{cid}"
                             + (f": {mensaje}" if mensaje else "."))
        logger.info("EstaQ: campaña %s, fechas %s → %s", cid,
                    {c: antes["valores"].get(c) for c in CAMPOS_FECHAS}, {c: esperado[c] for c in CAMPOS_FECHAS})
        return {"antes": {c: antes["valores"].get(c) for c in CAMPOS_FECHAS},
                "despues": {c: despues["valores"].get(c) for c in CAMPOS_FECHAS},
                "otros_cambios": diferencias_formulario(antes, despues)}

    def registros_campana(self, campana_id: str, por_pagina: int = 1000) -> list:
        """
        Registros cargados en la campaña, de la ventana "Ver Teléfonos" de EstaQ (solo lectura):
        [{"CodCliente", "NombreCliente", "Teléfono", "Estado", "# Llamadas", "Agente",
        "Últ. Modific.", "Info 1", ...}]. Trae todos, también los que aún no se marcan
        (4.565 en ~9 s). El teléfono es el principal (Teléfono 1).
        Con la API configurada, de Solati_MarcadorEstadoTelefonos (mismas claves, 5.502 en ~5 s,
        estaq_api.registro_de_api); si falla, de la página.
        """
        api = self._api()
        if api:
            try:
                return api.telefonos(campana_id)
            except api.EstaqApiError as exc:
                logger.warning("EstaQ: los registros de la campaña #%s por API fallaron (%s); se lee la página.",
                               campana_id, exc)
        self._asegurar_login()
        registros, encabezados = [], None
        for pagina in range(1, 500):
            r = self.session.get(self._url(f"Campanna_Telefonos_Modal.php?Campanna={campana_id}&Registro=1&Modal=1"
                                           f"&perPage={por_pagina}&page={pagina}"), timeout=300)
            tabla = next((t for t in re.findall(r"<table[^>]*>(.*?)</table>", decodificar_pagina(r.content), re.S | re.I)
                          if "CodCliente" in t), None)
            if not tabla:
                break
            filas = re.findall(r"<tr[^>]*>(.*?)</tr>", tabla, re.S | re.I)
            encabezados = encabezados or [_texto_plano(x) for x in re.findall(r"<th[^>]*>(.*?)</th>", filas[0], re.S | re.I)]
            nuevas = [[_texto_plano(x) for x in re.findall(r"<td[^>]*>(.*?)</td>", f, re.S | re.I)] for f in filas[1:]]
            nuevas = [dict(zip(encabezados, f)) for f in nuevas if f]
            registros += nuevas
            if len(nuevas) < por_pagina:
                break
        return registros

    # ------------------------------------------- listado completo y acciones
    def campanas_detalle(self, desde: str = None, hasta: str = None, estado: str = "") -> list:
        """
        Todas las campañas del listado de EstaQ (de cualquier usuario) con su
        detalle (ver leer_listado_campanas). Sin fechas EstaQ muestra las de hoy
        y las vigentes; con desde/hasta (AAAA-MM-DD) filtra por esas fechas.
        estado: clave de ESTADOS_LISTADO o "" para todos.
        """
        self._asegurar_login()
        r = self.session.get(self._url("Campanna_Listado.php"), timeout=90)
        if desde or estado:
            csrf = re.search(r"name=['\"]csrf_token['\"][^>]*value=['\"]([^'\"]+)", r.text)
            hoy = datetime.now().strftime("%Y-%m-%d")
            r = self.session.post(self._url("Campanna_Listado.php"), timeout=120,
                                  headers={"Referer": self._url("Campanna_Listado.php")},
                                  data={"csrf_token": csrf.group(1) if csrf else "", "Todos": "1",
                                        "FechaInicial": desde or hoy, "FechaFinal": hasta or desde or hoy,
                                        "EstadoFiltro": estado or ""})
        if r.status_code != 200:
            raise EstaqError(f"EstaQ respondió {r.status_code} al leer el listado de campañas.")
        return leer_listado_campanas(decodificar_pagina(r.content))

    def accion_campana(self, campana: dict, accion: str, veces: int = 1) -> str:
        """
        Ejecuta una acción del listado sobre la campaña (un dict de campanas_detalle):
        "subir" / "bajar" líneas (veces = cuántas, cada clic de EstaQ mueve una),
        "pausa" (pausar o reanudar, según el estado), "borrar" (borra la campaña y
        todos sus teléfonos) o "borrar_base" (borra los teléfonos y deja la campaña).
        Usa los mismos enlaces de EstaQ. Devuelve el mensaje que muestre EstaQ.
        """
        enlace = (campana.get("acciones") or {}).get(accion)
        if accion not in ("subir", "bajar", "pausa", "borrar", "borrar_base") or not enlace:
            raise EstaqError(f"EstaQ no ofrece la acción '{accion}' para la campaña #{campana.get('id')}.")
        if not enlace.startswith("Campanna_Listado.php?"):
            raise EstaqError(f"Enlace inesperado de EstaQ para '{accion}': {enlace}")
        self._asegurar_login()
        veces = max(1, int(veces)) if accion in ("subir", "bajar") else 1
        mensaje = ""
        # Estos GET cambian algo (líneas, pausa, borrar): van sin los reintentos de la
        # sesión, para que un corte después de procesarse no los repita.
        sesion = requests.Session()
        sesion.headers.update(self.session.headers)
        sesion.cookies = self.session.cookies
        for _ in range(veces):
            r = sesion.get(self._url(enlace), headers={"Referer": self._url("Campanna_Listado.php")}, timeout=90)
            if r.status_code != 200:
                raise EstaqError(f"EstaQ respondió {r.status_code} a '{accion}' en la campaña #{campana.get('id')}.")
            mensaje = self._mensaje_respuesta(decodificar_pagina(r.content))
        logger.info("EstaQ: campaña %s, acción %s ×%s. Respuesta: %s", campana.get("id"), accion, veces, mensaje)
        return mensaje

    def borrar_base(self, campana_id: str) -> int:
        """Borra los teléfonos de la campaña ("Borrar base" de EstaQ) y devuelve cuántos
        registros le quedan (debería ser 0; None si EstaQ no lo muestra)."""
        cid = re.sub(r"\D", "", str(campana_id))
        self.accion_campana({"id": cid, "acciones": {"borrar_base": f"Campanna_Listado.php?camBorrar={cid}"}}, "borrar_base")
        quedan = self.total_registros(campana_id)
        if quedan:
            raise EstaqError(f"EstaQ no borró la base de la campaña #{campana_id}: aún tiene {quedan} registros.")
        return quedan

    @staticmethod
    def _mensaje_respuesta(texto: str) -> str:
        """Extrae alertas o mensajes visibles de la página devuelta por EstaQ."""
        alertas = re.findall(r"<div[^>]*class=['\"][^'\"]*alert[^'\"]*['\"][^>]*>(.*?)</div>", texto, re.S | re.I)
        alertas += re.findall(r"alert\(['\"](.*?)['\"]\)", texto)
        mensajes = [_texto_plano(a) for a in alertas if _texto_plano(a)]
        return " | ".join(mensajes)[:500]


def telefono_estaq(valor) -> str:
    """Solo dígitos y sin el indicativo 57 (EstaQ marca el número de 10 dígitos)."""
    t = re.sub(r"\D", "", "" if valor is None else str(valor))
    if t.startswith("57") and len(t) == 12:
        t = t[2:]
    return t


# Señuelos: personas del equipo que reciben la llamada de cada campaña nueva para
# oírla como el cliente. Van con este valor en Info 1 (en vez de un Contacto__c):
# no se cruzan con clientes en los positivos y los reportes pueden quitarlos.
CONTACTO_SENUELO = "SENUELO"


def senuelos_estaq(config: dict, operaciones=(), nombre_campana: str = "") -> list:
    """
    Señuelos de las campañas del Marcador: [{"telefono", "nombre", "contacto"}].
    Salen de la lista general "senuelos" de config.json (senuelos.py, la misma de
    SMS y email): los que tienen el canal estaq y, si traen "operaciones", solo
    cuando la campaña es de una de ellas (operaciones = las de los clientes de la
    base; si no vienen, las palabras de nombre_campana). "contacto" = su
    Contacto__c para Info 1 (vacío = CONTACTO_SENUELO).
    Si no hay, de las claves viejas: estaq.senuelos, si no infobip.numeros_control
    (en copias que vienen de Valoro, infobip.senuelos). Sin repetir teléfono y
    solo los de 10 dígitos (EstaQ marca sin el 57).
    """
    import senuelos
    config = config or {}
    if senuelos.hay_lista_general(config):
        lista = senuelos.para_canal("estaq", config, operaciones, nombre_campana)
    else:
        lista = ((config.get("estaq") or {}).get("senuelos")
                 or (config.get("infobip") or {}).get("numeros_control")
                 or (config.get("infobip") or {}).get("senuelos") or [])
    salida, vistos = [], set()
    for item in lista:
        if not isinstance(item, dict):
            continue
        telefono = telefono_estaq(item.get("telefono"))
        if len(telefono) == 10 and telefono not in vistos:
            vistos.add(telefono)
            salida.append({"telefono": telefono, "nombre": str(item.get("nombre") or "").strip() or "SEÑUELO",
                           "contacto": str(item.get("contacto") or "").strip()})
    return salida


def agregar_senuelos(filas: list, destinos: list, senuelos: list) -> tuple:
    """
    (filas, cuántos señuelos se agregaron): una fila al final por señuelo, con el
    consecutivo siguiente, su teléfono en "Telefono 1", su nombre en "Nombre del
    Cliente", su Contacto__c (o CONTACTO_SENUELO) en Info 1 y lo demás vacío. Sin registros no se
    agrega ninguno (como en SMS) y un teléfono que ya viene en la base no se repite.
    """
    if not filas or not senuelos or "Telefono 1" not in destinos:
        return filas, 0
    pos_tel = destinos.index("Telefono 1") + 1
    en_base = {str(f[pos_tel]) for f in filas}
    nuevas = []
    for s in senuelos:
        if s["telefono"] in en_base:
            continue
        fila = [str(len(filas) + len(nuevas) + 1)]
        for destino in destinos:
            fila.append(s["telefono"] if destino == "Telefono 1" else s["nombre"] if destino == "Nombre del Cliente"
                        else (s.get("contacto") or CONTACTO_SENUELO) if destino == DESTINO_CONTACTO else "")
        nuevas.append(fila)
    return filas + nuevas, len(nuevas)


def construir_filas_estaq(registros: list, mapeo: dict, exigir_contacto: bool = True) -> tuple:
    """
    Convierte filas de BigQuery (o de un Excel) al formato de cargue de EstaQ.
    mapeo: {"Telefono 1": "tel1", "Nombre del Cliente": "Name", ...} (destino -> columna de la base)
           "Info 1" siempre se llena con Contacto__c, aunque el mapeo diga otra cosa.
    exigir_contacto=False (bases de Excel): si no viene Contacto__c, "Info 1"
           queda como diga el mapeo y ese cargue no tendrá positivos.
    El código del cliente (columna 1) siempre es un consecutivo 1..N y los
    teléfonos van sin el indicativo 57.
    Devuelve (filas, destinos).
    """
    if not registros:
        raise EstaqError("No hay registros para cargar.")
    if COLUMNA_CONTACTO in registros[0]:
        mapeo = {**mapeo, DESTINO_CONTACTO: COLUMNA_CONTACTO}
    elif exigir_contacto:
        raise EstaqError(f"La consulta debe traer la columna {COLUMNA_CONTACTO}: "
                         f"sin ella no se pueden sacar los positivos del IVR.")
    destinos = [d for d in DESTINOS_CSV if mapeo.get(d)]
    if "Telefono 1" not in destinos:
        raise EstaqError("Debes asignar la columna de 'Telefono 1'.")

    filas = []
    for i, row in enumerate(registros, start=1):
        fila = [str(i)]
        for destino in destinos:
            valor = row.get(mapeo[destino])
            if destino.startswith("Telefono"):
                valor = telefono_estaq(valor)
            fila.append("" if valor is None or str(valor) in ("nan", "None", "NaT") else valor)
        filas.append(fila)
    return filas, destinos
