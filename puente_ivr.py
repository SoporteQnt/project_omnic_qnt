"""
puente_ivr.py — Puente en vivo: positivos del IVR → campaña predeterminada de EstaQ (bcrodriguez 22/11/2026).

Los positivos del IVR llegan a BigQuery (SalesForce.Campanas_Marcador) unos 26–30 minutos después
de la llamada. El puente no espera: cada N minutos (3 por defecto) lee los registros de las
campañas IVR de origen directo de EstaQ con la sesión («Ver Teléfonos», EstaqClient.registros_campana),
toma los que quedaron en un estado positivo y los agrega con la API Solati_MarcadorAdd a una campaña
destino ya creada (normalmente un Predictivo con asesores), sin crear campañas nuevas.

Reglas:
  - Positivo = la columna «Estado» del registro está en la lista del puente (por defecto
    "Efectiva Audio 1" y "Cola Opcion (Marco 1)": escuchó el audio o marcó 1 y no lo tomó un
    asesor). Se compara sin tildes, sin mayúsculas y sin espacios dobles.
  - Un cliente (Info 1 = Contacto__c; sin él, el teléfono) va UNA vez por día y por puente.
  - Los señuelos (Info 1 = SENUELO) nunca pasan.
  - Campañas de origen: IDs fijos y/o las campañas de hoy cuyo nombre contiene un texto (para las
    programaciones que crean su campaña cada día con otro ID).
  - La campaña destino amanece pausada: después de enviarle registros, si está «Pausada» se
    reanuda con el enlace de EstaQ (estado_destino; bcrodriguez 23/11/2026).
  - Destino por operación (bcrodriguez 25/11/2026: «un IVR con clientes de diferentes
    operaciones; si es de Avalogic va para la campaña de Avalogic»): el puente puede tener rutas
    [{clave, campana}] donde clave es un operador (AVALOGIC, QNT_RBK_2…) o una operación de
    En vivo (MANTENIMIENTO, SATELITES…). Cada positivo va a la campaña de su operador; si no hay,
    a la de su operación; si tampoco, a la campaña destino general («los demás»); sin ninguna,
    no se envía (se cuenta como «sin campaña»). El operador sale del intradía (puente_ivr_web).

Fuente «consulta generadora» (jtortiz 30/11/2026: «que desde la misma consulta me traiga a las
personas que no se han marcado y se agreguen a la campaña… que vaya agregando los nuevos datos de
los terceros»): en vez de campañas IVR de origen, cada vuelta corre una consulta de BigQuery
(normalmente la misma con la que se cargó la campaña destino) con los filtros de Enviar (tutelas,
lista negra, teléfonos inválidos, duplicados) y agrega solo a quien todavía no está en la campaña
destino: ni en su «Ver Teléfonos» de EstaQ, ni en el cargue de Omnic, ni enviado antes por el puente.
BigQuery cobra por corrida, por eso esta fuente va cada 5 minutos o más.

Sin Flask, base de datos ni red: el job (puente_ivr_web.py) le pasa los registros ya leídos.
"""
import hashlib
import json
import re
import unicodedata
from datetime import date, datetime, time

# Escuchó el audio o marcó 1 sin que lo tomara un asesor: son los que el predictivo debe llamar.
# "Predictivo - Contesto Agente" / "Ingreso Cola" ya hablaron (o están hablando) con un asesor.
RESULTADOS_DEFECTO = ["Efectiva Audio 1", "Cola Opcion (Marco 1)"]
# Lo que se puede marcar en la pantalla (positivos IVR de dashboard_marcador).
RESULTADOS_OPCIONES = ["Efectiva Audio 1", "Cola Opcion (Marco 1)", "Envia WhatsApp", "Ingreso Cola",
                       "Predictivo - Contesto Agente", "Contestada sin Procesar"]
# "Contestada sin Procesar" contestó pero no marcó nada: solo es positivo en audio mudo (el audio
# no pide marcar), por eso no va por defecto.
CADA_MINUTOS_OPCIONES = (2, 3, 4, 5, 10, 15)
CADA_MINUTOS_DEFECTO = 3
MAX_POR_VUELTA_DEFECTO = 500
LOTE_API = 50          # registros por llamada a Solati_MarcadorAdd
SENUELO = "SENUELO"
# Operaciones de En vivo (= ivr_validacion.ORDEN_OPERACION, informe_marcador.operacion).
OPERACIONES = ["DIGITAL", "RBK", "JURIDICO", "RECAUDO", "MANTENIMIENTO", "SATELITES", "OTROS"]
LOS_DEMAS = "los demás"
MAX_RUTAS = 40

FUENTE_IVR = "ivr"            # positivos de campañas IVR de origen (EstaQ)
FUENTE_CONSULTA = "consulta"  # lo que trae una consulta de BigQuery y no está en la destino
FUENTES = (FUENTE_IVR, FUENTE_CONSULTA)
# Cada corrida de la consulta se cobra en BigQuery (la de terceros lee ~1 GB): no cada 2-3 min.
CADA_MINUTOS_CONSULTA_OPCIONES = (5, 10, 15, 20, 30, 60)
CADA_MINUTOS_CONSULTA_DEFECTO = 10
ESTADO_CONSULTA = "consulta"   # «estado» que queda en PuenteIvrEnviado para esta fuente
COLUMNAS_NOMBRE = ("Nombre del Cliente", "NombreCliente", "Nombre_Cliente", "Nombre", "Name")


def fuente_de(valor) -> str:
    return FUENTE_CONSULTA if str(valor or "").strip().lower() == FUENTE_CONSULTA else FUENTE_IVR


def cada_opciones(fuente) -> tuple:
    return CADA_MINUTOS_CONSULTA_OPCIONES if fuente_de(fuente) == FUENTE_CONSULTA else CADA_MINUTOS_OPCIONES


def normalizar(texto) -> str:
    """Sin tildes, minúsculas, sin espacios dobles: 'Cola Opción  (Marco 1)' = 'cola opcion (marco 1)'."""
    t = unicodedata.normalize("NFKD", str(texto or ""))
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", t).strip().lower()


def tel10(valor) -> str:
    """Últimos 10 dígitos si es un celular (3…) o fijo (60…); si no, ''."""
    d = re.sub(r"\D", "", str(valor or ""))[-10:]
    return d if re.fullmatch(r"3\d{9}|60\d{8}", d) else ""


def _campo(registro: dict, *nombres) -> str:
    """Primer campo con valor entre varios nombres posibles (EstaQ cambia tildes y espacios)."""
    por_norma = {normalizar(k): v for k, v in (registro or {}).items()}
    for n in nombres:
        v = por_norma.get(normalizar(n))
        if v not in (None, ""):
            return str(v).strip()
    return ""


def clave_cliente(contacto: str, telefono: str) -> str:
    """Clave para no repetir en el día: hash del Contacto__c (o del teléfono), nunca el dato."""
    base = f"c:{contacto}" if contacto else f"t:{telefono}"
    return hashlib.sha256(base.encode("utf-8")).hexdigest()[:32]


def es_positivo(estado, resultados) -> bool:
    lista = {normalizar(r) for r in (resultados or RESULTADOS_DEFECTO) if normalizar(r)}
    return normalizar(estado) in lista


def positivos_de_registros(registros, resultados, campana_id="") -> list:
    """
    [{contacto, telefono, nombre, estado, campana, clave}] de los registros de una campaña
    (EstaqClient.registros_campana) que están en un estado positivo. Sin teléfono marcable o
    señuelo = fuera. Un cliente repetido en la misma lista sale una vez.
    """
    salida, vistos = [], set()
    for r in registros or []:
        estado = _campo(r, "Estado")
        if not es_positivo(estado, resultados):
            continue
        contacto = _campo(r, "Info 1", "Info1")
        if contacto.upper() == SENUELO:
            continue
        telefono = tel10(_campo(r, "Teléfono", "Telefono", "Teléfono 1", "Telefono1"))
        if not telefono:
            continue
        clave = clave_cliente(contacto, telefono)
        if clave in vistos:
            continue
        vistos.add(clave)
        salida.append({"contacto": contacto, "telefono": telefono,
                       "nombre": _campo(r, "NombreCliente", "Nombre Cliente", "Nombre"),
                       "estado": estado, "campana": str(campana_id), "clave": clave})
    return salida


def en_destino(registros_estaq, cargados=()) -> dict:
    """
    Quiénes ya están en la campaña destino: {"contactos": set, "telefonos": set} con los registros de
    su «Ver Teléfonos» (EstaqClient.registros_campana) más lo que Omnic le cargó
    (cargados = [(contacto_id, telefono)] de IvrCargueRegistro).
    """
    contactos, telefonos = set(), set()
    for r in registros_estaq or []:
        c = _campo(r, "Info 1", "Info1")
        if c and c.upper() != SENUELO:
            contactos.add(c)
        t = tel10(_campo(r, "Teléfono", "Telefono", "Teléfono 1", "Telefono1"))
        if t:
            telefonos.add(t)
    for c, t in cargados or []:
        if str(c or "").strip():
            contactos.add(str(c).strip())
        if tel10(t):
            telefonos.add(tel10(t))
    return {"contactos": contactos, "telefonos": telefonos}


def nuevos_de_consulta(registros, telefono_col, destino) -> tuple:
    """
    Filas de la consulta (ya filtradas por ivr_validacion.filtrar_registros_ivr: tutelas, lista negra,
    inválidos, duplicados) que todavía no están en la campaña destino (en_destino), por Contacto__c
    o por teléfono. Devuelve ([{contacto, telefono, nombre, estado, campana, clave}], cuántos ya estaban).
    """
    contactos = (destino or {}).get("contactos") or set()
    telefonos = (destino or {}).get("telefonos") or set()
    salida, vistos, ya = [], set(), 0
    for r in registros or []:
        telefono = tel10(r.get(telefono_col))
        if not telefono:
            continue
        contacto = _campo(r, "Contacto__c")
        if contacto.upper() == SENUELO:
            continue
        if (contacto and contacto in contactos) or telefono in telefonos:
            ya += 1
            continue
        clave = clave_cliente(contacto, telefono)
        if clave in vistos:
            continue
        vistos.add(clave)
        salida.append({"contacto": contacto, "telefono": telefono, "nombre": _campo(r, *COLUMNAS_NOMBRE),
                       "estado": ESTADO_CONSULTA, "campana": ESTADO_CONSULTA, "clave": clave})
    return salida, ya


def quitar_enviados(positivos, enviados) -> tuple:
    """(nuevos, cuántos ya se habían enviado hoy). enviados: set de claves de hoy."""
    nuevos = [p for p in positivos if p["clave"] not in enviados]
    return nuevos, len(positivos) - len(nuevos)


def ids_de_texto(texto) -> list:
    """'181234, 181235 #181236' → ['181234', '181235', '181236'] (sin repetir, en orden)."""
    salida = []
    for x in re.findall(r"\d{3,}", str(texto or "")):
        if x not in salida:
            salida.append(x)
    return salida


def campanas_origen(ids_texto, nombre_contiene, listado_hoy, destino="") -> list:
    """
    IDs de las campañas de origen: los fijos más las campañas del listado de hoy
    ([(id, nombre)], EstaqClient.listado_campanas) cuyo nombre contiene el texto. Nunca una
    campaña destino (destino: un ID o la lista de todos los destinos del puente).
    """
    ids = ids_de_texto(ids_texto)
    texto = normalizar(nombre_contiene)
    if texto:
        for cid, nombre in listado_hoy or []:
            if texto in normalizar(nombre) and str(cid) not in ids:
                ids.append(str(cid))
    excluir = {str(d or "").strip() for d in ([destino] if isinstance(destino, str) else (destino or []))}
    return [i for i in ids if i not in excluir]


# ─── destino por operación ───────────────────────────────────────────────────

def clave_ruta(texto) -> str:
    """'  avalogic ' → 'AVALOGIC'; 'Mantenimiento' → 'MANTENIMIENTO' (como Operado_Por__c)."""
    return re.sub(r"\s+", " ", str(texto or "")).strip().upper()


def leer_rutas(valor) -> list:
    """
    [{"clave", "campana"}] desde lo guardado (JSON) o lo que manda el formulario (lista).
    Filas sin clave ni campaña se descartan; la campaña es el primer ID del texto.
    """
    if isinstance(valor, str):
        try:
            valor = json.loads(valor or "[]")
        except ValueError:
            valor = []
    rutas = []
    for r in valor if isinstance(valor, list) else []:
        if not isinstance(r, dict):
            continue
        clave = clave_ruta(r.get("clave"))
        campana = (ids_de_texto(r.get("campana")) or [""])[0]
        if clave or campana:
            rutas.append({"clave": clave, "campana": campana})
    return rutas


def destinos_del_puente(rutas, defecto) -> list:
    """Todas las campañas destino del puente (rutas + la general), sin repetir, en orden."""
    salida = []
    for c in [r.get("campana") for r in rutas or []] + [str(defecto or "").strip()]:
        if c and c not in salida:
            salida.append(c)
    return salida


def destino_de(operador, rutas, defecto, operacion_de) -> tuple:
    """
    (campaña, por qué) de un cliente según su operador (Operado_Por__c del intradía):
    la ruta de su operador; si no hay, la de su operación (operacion_de = informe_marcador.operacion);
    si tampoco, la campaña general (LOS_DEMAS). ("", "") = no tiene a dónde ir.
    Un cliente sin operador conocido solo va a la general.
    """
    por_clave = {r["clave"]: r["campana"] for r in rutas or [] if r.get("clave") and r.get("campana")}
    op = clave_ruta(operador)
    if op:
        if op in por_clave:
            return por_clave[op], op
        operacion = clave_ruta(operacion_de(op))
        if operacion in por_clave:
            return por_clave[operacion], operacion
    defecto = str(defecto or "").strip()
    return (defecto, LOS_DEMAS) if defecto else ("", "")


def repartir(positivos, operadores, rutas, defecto, operacion_de) -> tuple:
    """
    ([(positivo, campaña)] en el mismo orden, cuántos no tienen campaña). operadores =
    {Contacto__c: Operado_Por__c}. Sin rutas todos van a la general (como antes).
    """
    asignados, sin = [], 0
    for p in positivos:
        if rutas:
            campana, _ = destino_de(operadores.get(p.get("contacto")) or "", rutas, defecto, operacion_de)
        else:
            campana = str(defecto or "").strip()
        if campana:
            asignados.append((p, campana))
        else:
            sin += 1
    return asignados, sin


def contactos_de_registros(registros) -> list:
    """Contacto__c (Info 1) de los registros de una campaña, sin señuelos ni vacíos."""
    salida = set()
    for r in registros or []:
        c = _campo(r, "Info 1", "Info1")
        if c and c.upper() != SENUELO:
            salida.add(c)
    return sorted(salida)


def texto_rutas(rutas, defecto) -> str:
    """'AVALOGIC → 181240 · MANTENIMIENTO → 181234 · los demás → 181200'."""
    partes = [f"{r['clave']} → {r['campana']}" for r in rutas or [] if r.get("clave") and r.get("campana")]
    if str(defecto or "").strip():
        partes.append(f"{LOS_DEMAS} → {str(defecto).strip()}" if partes else f"campaña {str(defecto).strip()}")
    return " · ".join(partes)


def armar_data(positivos, consecutivo_inicial: int = 1, oblig: str = "OMNIC_PUENTE") -> list:
    """
    Registros para el campo "data" de Solati_MarcadorAdd (mismo formato que el nodo [66] de los
    flujos Wolkvox 61171/61174): id consecutivo, telefono1 de 10 dígitos, nombre = Contacto__c
    (el flujo pone ahí el id del cliente), consdirec = nombre del cliente.
    """
    data = []
    for i, p in enumerate(positivos):
        data.append({"id": str(consecutivo_inicial + i), "telefono1": p["telefono"],
                     "nombre": p["contacto"] or p["telefono"], "consdirec": p.get("nombre") or "",
                     "token_url_adminfo": p["contacto"] or "123", "oblig": oblig})
    return data


def lotes(lista, tamano: int = LOTE_API):
    for i in range(0, len(lista), tamano):
        yield lista[i:i + tamano]


def leer_hora(valor):
    """'07:00' → time(7, 0); vacío o inválido → None."""
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(valor or ""))
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return None
    return time(int(m.group(1)), int(m.group(2)))


def motivo_fuera_de_franja(ahora: datetime, hora_inicio, hora_fin):
    """Motivo para no correr por la franja propia del puente (además del horario de contacto)."""
    ini, fin = leer_hora(hora_inicio), leer_hora(hora_fin)
    h = ahora.time().replace(tzinfo=None, second=0, microsecond=0)
    if ini and h < ini:
        return f"El puente empieza a las {ini:%H:%M}."
    if fin and h >= fin:
        return f"El puente termina a las {fin:%H:%M}."
    return None


def estado_destino(campanas, destino) -> tuple:
    """
    Cómo está la campaña destino en el listado de EstaQ (EstaqClient.campanas_detalle):
      ("reanudar", campaña)  pausada (así amanece) y EstaQ ofrece su enlace para reanudarla;
      ("marcando", campaña)  en ejecución;
      ("otro", campaña)      Programada, Terminada, Terminada por fecha…: el puente no la toca;
      ("no_esta", None)      no aparece en el listado de hoy.
    """
    destino = str(destino or "").strip()
    campana = next((c for c in campanas or [] if str(c.get("id")) == destino), None)
    if campana is None:
        return "no_esta", None
    estado = normalizar(campana.get("estado"))
    acciones = campana.get("acciones") or {}
    if "pausad" in estado:
        # El enlace lleva el estado final (Pausa=N): con título «Pausar» no reanudaría.
        if acciones.get("pausa") and normalizar(acciones.get("pausa_titulo")) != "pausar":
            return "reanudar", campana
        return "otro", campana
    if "ejecucion" in estado:
        return "marcando", campana
    return "otro", campana


def respuesta_ok(status: int, texto: str) -> bool:
    """La API no documenta su respuesta: se toma como error un HTTP distinto de 2xx o un texto
    que diga error / token / denegado. El texto queda guardado para revisarlo."""
    if not 200 <= int(status or 0) < 300:
        return False
    t = normalizar(texto)
    return not any(p in t for p in ("error", "invalid", "token incorrecto", "denegado", "no autorizado", "unauthorized"))


def validar_puente(datos: dict) -> list:
    """Lista de problemas del formulario (vacía = bien)."""
    faltan = []
    fuente = fuente_de(datos.get("fuente"))
    if not str(datos.get("nombre") or "").strip():
        faltan.append("el nombre del puente")
    # La consulta generadora va siempre a UNA campaña destino; el destino por operación es de la fuente IVR.
    rutas = leer_rutas(datos.get("rutas") or []) if fuente == FUENTE_IVR else []
    if fuente == FUENTE_CONSULTA:
        if not ids_de_texto(datos.get("campana_destino")):
            faltan.append("la campaña destino (ID de EstaQ)")
        if not str(datos.get("consulta_sql") or "").strip():
            faltan.append("la consulta generadora")
    else:
        if not ids_de_texto(datos.get("campana_destino")) and not rutas:
            faltan.append("la campaña destino (ID de EstaQ) o al menos un destino por operación")
        vistas = set()
        for r in rutas:
            if not r["clave"] or not r["campana"]:
                faltan.append("la operación y la campaña (ID) en cada fila de «destino por operación»")
                break
            if r["clave"] in vistas:
                faltan.append(f"una sola campaña para {r['clave']} (está repetido)")
                break
            vistas.add(r["clave"])
        if len(rutas) > MAX_RUTAS:
            faltan.append(f"máximo {MAX_RUTAS} destinos por operación")
        if not ids_de_texto(datos.get("origen_ids")) and not str(datos.get("origen_nombre") or "").strip():
            faltan.append("las campañas de origen (IDs o texto del nombre)")
    try:
        cada = int(datos.get("cada_minutos") or 0)
    except (TypeError, ValueError):
        cada = 0
    if cada not in cada_opciones(fuente):
        faltan.append(f"cada cuántos minutos ({', '.join(map(str, cada_opciones(fuente)))})")
    if fuente == FUENTE_IVR and not [r for r in (datos.get("resultados") or []) if str(r).strip()]:
        faltan.append("al menos un resultado que cuente como positivo")
    destino = (ids_de_texto(datos.get("campana_destino")) or [""])[0]
    origen = set(ids_de_texto(datos.get("origen_ids")))
    if fuente == FUENTE_IVR and any(d in origen for d in destinos_del_puente(rutas, destino)):
        faltan.append("campañas destino distintas de las de origen")
    for campo, etiqueta in (("hora_inicio", "hora de inicio"), ("hora_fin", "hora de fin")):
        if str(datos.get(campo) or "").strip() and not leer_hora(datos.get(campo)):
            faltan.append(f"la {etiqueta} en formato HH:MM")
    return faltan


def _n(x) -> str:
    return f"{int(x or 0):,}".replace(",", ".")


def resumen_vuelta(origenes: int, leidos: int, positivos: int, ya: int, enviados: int, errores: int,
                   por_destino: dict = None, sin_campana: int = 0, antes: int = 0) -> str:
    """por_destino = {campaña: enviados} cuando el puente reparte por operación."""
    texto = (f"{origenes} campaña(s), {_n(leidos)} registros leídos, {_n(positivos)} positivos, "
             f"{_n(ya)} ya enviados hoy, " + (f"{_n(antes)} ya enviados otro día, " if antes else "") +
             f"{_n(enviados)} enviados")
    if por_destino and (len(por_destino) > 1 or sin_campana):
        texto += " (" + ", ".join(f"{_n(n)} a {c}" for c, n in por_destino.items()) + ")"
    texto += f", {_n(errores)} con error" if errores else ""
    return texto + (f", {_n(sin_campana)} sin campaña para su operación (no se envían)" if sin_campana else "")


def resumen_vuelta_consulta(filas: int, validos: int, en_campana: int, ya: int, enviados: int,
                            errores: int) -> str:
    texto = (f"consulta: {_n(filas)} filas, {_n(validos)} marcables, {_n(en_campana)} ya en la campaña, "
             f"{_n(ya)} ya enviados hoy, {_n(enviados)} nuevos enviados")
    return texto + (f", {_n(errores)} con error" if errores else "")
