"""
Carga de la base SMS desde Excel (issue #39), como el Excel de Wolkvox.

Sin Flask ni base de datos: el cliente de BigQuery llega como parámetro,
para poder probarlo con objetos falsos.

Pasos:
  1. Lee el Excel: la primera hoja que tenga Celular o Id Cliente, con el
     encabezado en la fila que los nombra (puede haber un título arriba).
     Las columnas se reconocen por el nombre de la variable de carga (mapa
     del issue #37) o un alias, sin importar mayúsculas, tildes, espacios,
     puntos o guiones bajos (services/sms_variables.py). Las columnas que
     no son del mapa se conservan con su nombre (se pueden usar en la
     plantilla, escritas como sea: {{saldo_capital}} = «Saldo Capital»).
  2. Si la fila trae Id Cliente, lo que falte sale de Campanas_intradia
     (lo que trae el Excel tiene prioridad).
  3. Calcula las columnas derivadas: Valor a pagar 2, Valor Oferta Esp 2,
     Porcentaje 2, Link (según Id Mensaje) y Nombre Banco sin las marcas
     internas de Entidad_principal. Si el Excel ya trae las «2», se les da
     el mismo formato (1250000 → 1.250.000; 0,4 → 40%). Las fechas quedan
     dd/mm/aaaa aunque vengan como número de Excel o 2026-11-30.
  4. Devuelve las filas como texto, listas para preparar_sms, con
     Contacto__c (= Id Cliente) para el filtro de cartera.

Las validaciones (lista negra, duplicados) las hace el flujo normal de SMS.
"""

import logging
import math
import re
from datetime import date, datetime, time, timedelta
from numbers import Number

import pandas as pd

from services.sms_variables import (
    ALIAS as ALIAS_EXCEL, VARIABLES_CARGA, clave, columna_de_variable, mapa_columnas, variable_de_columna,
)

logger = logging.getLogger(__name__)

TABLA_INTRADIA = "capable-arbor-209819.Campanas.Campanas_intradia"

# Filas de arriba donde se busca el encabezado (títulos o notas antes de la tabla).
FILAS_BUSCAR_ENCABEZADO = 15

# Variable → columnas de Campanas_intradia que la completan (la primera con valor).
COMPLETAR_DESDE_INTRADIA = {
    "Celular": ("Telefono_1", "Telefono_2", "Telefono_3"),
    "Nombre Cliente": ("Name",),
    "Valor a pagar": ("Saldo_Total_cliente",),
    "Segmento": ("Operado_Por__c",),
    "Nombre Banco": ("Entidad_principal",),
    "Canal Ley": ("CANAL_LEY",),
    "Ley Contacto": ("LEY_CONTACTO",),
}

# Link según lo que contenga el Id Mensaje. WS (WhatsApp) cambia cada día:
# va en la columna Link WhatsApp del Excel; basta escribirlo en una fila y
# se usa para todos los WS de la base.
LINK_POR_ID_MENSAJE = (
    ("PBX", "https://qnt.com.co/wp-content/llamar.html"),
    ("PAG", "https://qnt.com.co/pagos-qnt/"),
    ("LAND", "https://portalclientes.qnt.com.co/inicio"),
)

_VACIOS = ("", "nan", "none", "null", "nat", "<na>")


# ══════════════════════════════════════════════════════════════════════
# HELPERS
# ══════════════════════════════════════════════════════════════════════

def _vacio(valor) -> bool:
    if valor is None:
        return True
    if isinstance(valor, float) and math.isnan(valor):
        return True
    try:
        if pd.isna(valor):
            return True
    except (TypeError, ValueError):
        pass
    return str(valor).strip().lower() in _VACIOS


def _numero(valor):
    """Número de una celda: 1250000, '1.250.000', '$ 1,250,000.50', '0,4'. None si no es número."""
    if _vacio(valor):
        return None
    if isinstance(valor, Number) and not isinstance(valor, bool):
        return float(valor)
    texto = re.sub(r"[^\d,.\-]", "", str(valor))
    if not re.search(r"\d", texto):
        return None
    if "," in texto and "." in texto:
        # El último separador es el decimal.
        if texto.rfind(",") > texto.rfind("."):
            texto = texto.replace(".", "").replace(",", ".")
        else:
            texto = texto.replace(",", "")
    elif texto.count(".") > 1 or texto.count(",") > 1:
        texto = texto.replace(".", "").replace(",", "")
    elif "," in texto or "." in texto:
        sep = "," if "," in texto else "."
        decimales = texto.split(sep)[1]
        # 1.250 / 1,250 → miles; 0,4 / 12.5 → decimal.
        texto = texto.replace(sep, "") if len(decimales) == 3 else texto.replace(sep, ".")
    try:
        return float(texto)
    except ValueError:
        return None


def formato_miles(valor) -> str:
    """1250000 → '1.250.000' (pesos, sin decimales). Vacío si no es número."""
    numero = _numero(valor)
    if numero is None:
        return ""
    return f"{round(numero):,}".replace(",", ".")


def formato_porcentaje(valor) -> str:
    """0,4 → '40%'; 40 → '40%'; 0,125 → '12,5%'; '1%' → '1%'. Vacío si no es número."""
    numero = _numero(valor)
    if numero is None:
        return ""
    # Escrito con % ya es el porcentaje ('1%' no es 100%).
    if abs(numero) <= 1 and "%" not in str(valor):
        numero *= 100
    numero = round(numero, 1)
    texto = str(int(numero)) if numero == int(numero) else str(numero).replace(".", ",")
    return f"{texto}%"


def nombre_banco(entidad) -> str:
    """Entidad_principal sin las marcas internas: 'BANCOLOMBIA3P1' → 'BANCOLOMBIA'."""
    if _vacio(entidad):
        return ""
    return re.split(r"\d", str(entidad).strip(), maxsplit=1)[0].strip()


def link_por_id_mensaje(id_mensaje) -> str:
    """Link fijo según el Id Mensaje (PBX, PAG, LAND). Vacío si no aplica."""
    texto = "" if _vacio(id_mensaje) else str(id_mensaje).upper()
    for marca, link in LINK_POR_ID_MENSAJE:
        if marca in texto:
            return link
    return ""


def aplicar_link_mensaje(filas, link) -> int:
    """
    Link del constructor de mensajes (como Valoro) en todas las filas: reemplaza el
    Link que traiga la consulta o el Excel, así {{Link}} no depende de la base.
    Sin link no cambia nada. Devuelve cuántas filas cambió.
    """
    link = (link or "").strip()
    if not link:
        return 0
    for fila in filas:
        columna = next((k for k in fila if str(k).strip().lower() == "link"), "Link")
        fila[columna] = link
    return len(filas)


def aplicar_link_whatsapp(filas, link, id_mensaje_pantalla="") -> int:
    """
    Link de WhatsApp (cambia cada día, se escribe con la campaña en pantalla)
    en las filas cuyo Id Mensaje contiene WS y no traen Link. Si la fila no
    trae Id Mensaje se usa el del mensaje elegido en pantalla. Modifica las
    filas y devuelve cuántas completó.
    """
    link = (link or "").strip()
    if not link or not filas:
        return 0
    # Las consultas pueden traer 'link' o 'id_mensaje' con otro formato.
    col_link = columna_de_variable(filas[0].keys(), "Link") or "Link"
    col_id = columna_de_variable(filas[0].keys(), "Id Mensaje") or "Id Mensaje"
    completadas = 0
    for fila in filas:
        id_mensaje = fila.get(col_id)
        if _vacio(id_mensaje):
            id_mensaje = id_mensaje_pantalla
        if "WS" in str(id_mensaje or "").upper() and _vacio(fila.get(col_link)):
            fila[col_link] = link
            completadas += 1
    return completadas


def completar_desde_pantalla(filas, link_whatsapp="", id_mensaje_pantalla="") -> dict:
    """
    Filas de un Excel (ya leídas con excel_a_filas_sms): lo elegido en
    pantalla completa lo que el Excel no trae. Id Mensaje = el del mensaje
    elegido (va en el callback y en Raptor: con él se miden los positivos)
    y Link según el Id Mensaje de la fila: WS → link de WhatsApp de pantalla
    (el de la columna Link WhatsApp del Excel ya quedó al subirlo y tiene
    prioridad), PBX/PAG/LAND → su link fijo. Antes, un Excel sin Id Mensaje
    con un mensaje PBX elegido en pantalla dejaba {{Link}} vacío y la regla
    «Sin link» quitaba a todos. Modifica las filas; devuelve los conteos.
    """
    id_pantalla = (id_mensaje_pantalla or "").strip()
    link_whatsapp = (link_whatsapp or "").strip()
    conteo = {"id_mensaje": 0, "link": 0}
    for fila in filas:
        if _vacio(fila.get("Id Mensaje")) and id_pantalla:
            fila["Id Mensaje"] = id_pantalla
            conteo["id_mensaje"] += 1
        if not _vacio(fila.get("Link")):
            continue
        id_mensaje = _texto(fila.get("Id Mensaje"))
        link = link_whatsapp if "WS" in id_mensaje.upper() else link_por_id_mensaje(id_mensaje)
        if link:
            fila["Link"] = link
            conteo["link"] += 1
    return conteo


def con_contacto(filas) -> list:
    """
    Contacto__c = Id Cliente en las filas que no lo traen: el filtro de
    cartera busca Contacto__c y el Excel lo renombra a Id Cliente (sin esto
    las bases SMS de Excel salían sin filtro). Sirve también para las
    programaciones guardadas antes de este cambio. Modifica y devuelve las filas.
    """
    for fila in filas or []:
        if "Contacto__c" not in fila and not _vacio(fila.get("Id Cliente")):
            fila["Contacto__c"] = fila["Id Cliente"]
    return filas


def _texto(valor) -> str:
    """Valor de celda como texto para el SMS."""
    if _vacio(valor):
        return ""
    if isinstance(valor, (datetime, pd.Timestamp)):
        return valor.strftime("%d/%m/%Y")
    if isinstance(valor, date):
        return valor.strftime("%d/%m/%Y")
    if isinstance(valor, time):
        return valor.strftime("%H:%M")
    if isinstance(valor, Number) and not isinstance(valor, bool):
        numero = float(valor)
        if numero.is_integer():
            return str(int(numero))
        return f"{numero:.10f}".rstrip("0").rstrip(".")
    texto = str(valor).strip()
    # '3001234567.0': un número que pasó por texto (si no, el celular queda con un 0 de más).
    # Solo un cero: '350.000' son miles y se queda igual.
    if re.fullmatch(r"\d+\.0", texto):
        return texto.split(".")[0]
    return texto


def _fecha_texto(valor) -> str:
    """
    Fecha como dd/mm/aaaa aunque llegue como número de Excel (46356),
    aaaammdd (20261130) o texto 2026-11-30[ 00:00:00]. Otro texto queda igual.
    """
    if isinstance(valor, Number) and not isinstance(valor, bool) and not _vacio(valor):
        numero = float(valor)
        if numero.is_integer() and 20000 <= numero <= 80000:   # 1954–2119 en días de Excel
            return (date(1899, 12, 30) + timedelta(days=int(numero))).strftime("%d/%m/%Y")
        valor = _texto(valor)
    texto = _texto(valor)
    m = (re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?", texto)
         or re.fullmatch(r"((?:19|20)\d{2})(\d{2})(\d{2})", texto))
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).strftime("%d/%m/%Y")
        except ValueError:
            pass
    return texto


def _es_fecha(columna) -> bool:
    return "fecha" in clave(columna)


# ══════════════════════════════════════════════════════════════════════
# LECTURA DEL EXCEL
# ══════════════════════════════════════════════════════════════════════

def _nombre_encabezado(valor, posicion) -> str:
    """Texto de una celda del encabezado; 'Columna N' si está vacía."""
    if _vacio(valor):
        return f"Columna {posicion + 1}"
    return " ".join(_texto(valor).split())


def _con_encabezado(crudo, fila_encabezado):
    """Tabla con el encabezado en esa fila; los nombres repetidos quedan 'X (2)'."""
    nombres, vistos = [], {}
    for i, valor in enumerate(crudo.iloc[fila_encabezado]):
        nombre = _nombre_encabezado(valor, i)
        vistos[nombre] = vistos.get(nombre, 0) + 1
        nombres.append(nombre if vistos[nombre] == 1 else f"{nombre} ({vistos[nombre]})")
    tabla = crudo.iloc[fila_encabezado + 1:].copy()
    tabla.columns = nombres
    return tabla.dropna(how="all")


def _es_columna_base(valor) -> bool:
    """La celda nombra Celular o Id Cliente (o un alias): ahí está el encabezado."""
    return not _vacio(valor) and variable_de_columna(_texto(valor)) in ("Celular", "Id Cliente")


def _tabla_del_excel(file):
    """
    (tabla, hoja) de la primera hoja con Celular o Id Cliente, con el
    encabezado en la fila que los nombra (entre las FILAS_BUSCAR_ENCABEZADO
    primeras). Si ninguna hoja los tiene, la primera con datos, con el
    encabezado en su primera fila (el error lo da leer_excel_sms).
    """
    try:
        hojas = pd.read_excel(file, sheet_name=None, header=None, dtype=object)
    except Exception as exc:
        raise ValueError(f"No se pudo leer el Excel: {exc}")
    primera = None
    for hoja, crudo in hojas.items():
        crudo = crudo.dropna(how="all").dropna(axis=1, how="all")
        if crudo.empty:
            continue
        for i in range(min(FILAS_BUSCAR_ENCABEZADO, len(crudo))):
            if any(_es_columna_base(v) for v in crudo.iloc[i]):
                return _con_encabezado(crudo, i), hoja
        if primera is None:
            primera = (_con_encabezado(crudo, 0), hoja)
    if primera is None:
        raise ValueError("El Excel no tiene filas.")
    return primera


def leer_excel_sms(file) -> tuple[list[dict], dict]:
    """
    Lee el Excel y renombra las columnas reconocidas al nombre de la
    variable de carga. Devuelve (filas, {variable: columna_del_excel}).
    """
    df, hoja = _tabla_del_excel(file)
    if df.empty:
        raise ValueError(f"La hoja «{hoja}» del Excel no tiene filas debajo del encabezado.")

    # Varias columnas de la misma variable (p. ej. 'Celular' y 'Telefono'):
    # se unen en orden; la primera con valor gana.
    por_variable, otras = {}, []
    for columna in df.columns:
        variable = variable_de_columna(columna)
        if variable:
            por_variable.setdefault(variable, []).append(columna)
        else:
            otras.append(columna)

    datos = {str(c): df[c] for c in otras if str(c) not in por_variable}
    reconocidas = {}
    for variable, columnas in por_variable.items():
        serie = df[columnas[0]]
        for columna in columnas[1:]:
            serie = serie.where(~serie.map(_vacio), df[columna])
        datos[variable] = serie
        reconocidas[variable] = ", ".join(str(c) for c in columnas)
    df = pd.DataFrame(datos)

    if "Celular" not in reconocidas and "Id Cliente" not in reconocidas:
        raise ValueError(
            "El Excel debe tener la columna 'Celular' o 'Id Cliente' (Contacto__c). "
            f"Columnas encontradas en la hoja «{hoja}»: {[str(c) for c in df.columns]}"
        )

    filas = [{str(k): v for k, v in fila.items()} for fila in df.to_dict("records")]
    logger.info(f"[SMS-EXCEL] Leídas {len(filas)} filas de la hoja '{hoja}' | reconocidas: {reconocidas}")
    return filas, reconocidas


# ══════════════════════════════════════════════════════════════════════
# INTRADÍA
# ══════════════════════════════════════════════════════════════════════

def consultar_intradia_sms(client, contactos) -> dict:
    """{Contacto__c: fila} de Campanas_intradia con las columnas del mapa."""
    from google.cloud import bigquery

    columnas = sorted({c for cols in COMPLETAR_DESDE_INTRADIA.values() for c in cols})
    query = f"""
        SELECT Contacto__c, {", ".join(columnas)}
        FROM `{TABLA_INTRADIA}`
        WHERE Contacto__c IN UNNEST(@contactos)
    """
    config = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ArrayQueryParameter("contactos", "STRING", sorted(contactos)),
    ])
    df = client.query(query, job_config=config).to_dataframe()
    return {str(f["Contacto__c"]).strip(): f for f in df.to_dict("records")}


# ══════════════════════════════════════════════════════════════════════
# ORQUESTADOR
# ══════════════════════════════════════════════════════════════════════

# Las «2» van con formato: calculadas desde la original o, si el Excel ya
# las trae como número (1250000, 0,4), con el mismo formato.
_CON_FORMATO = {
    "Valor a pagar 2": (formato_miles, "Valor a pagar"),
    "Valor Oferta Esp 2": (formato_miles, "Valor Oferta Esp"),
    "Porcentaje 2": (formato_porcentaje, "Porcentaje"),
}


def completar_filas_sms(filas, client) -> tuple[list[dict], dict]:
    """
    Completa desde el intradía, calcula las columnas derivadas y deja todo
    como texto. Devuelve (filas, resumen).
    """
    contactos = set()
    for fila in filas:
        contacto = _texto(fila.get("Id Cliente"))
        if contacto and any(_vacio(fila.get(v)) for v in COMPLETAR_DESDE_INTRADIA):
            contactos.add(contacto)

    intradia = {}
    if contactos:
        if client is None:
            raise ValueError("No hay conexión a BigQuery para completar desde el intradía.")
        try:
            intradia = consultar_intradia_sms(client, contactos)
        except Exception as exc:
            raise ValueError(f"Error consultando Campanas_intradia: {exc}")

    # Link WhatsApp: el primero que aparezca sirve para toda la base.
    link_ws_base = next((fila.get("Link WhatsApp") for fila in filas
                         if not _vacio(fila.get("Link WhatsApp"))), "")
    con_link_ws = 0

    completados = {v: 0 for v in COMPLETAR_DESDE_INTRADIA}
    salida = []
    for fila in filas:
        nueva = dict(fila)
        contacto = _texto(fila.get("Id Cliente"))
        nueva["Id Cliente"] = contacto
        fila_intradia = intradia.get(contacto, {})

        for variable, columnas in COMPLETAR_DESDE_INTRADIA.items():
            if not _vacio(nueva.get(variable)):
                continue
            valor = next((fila_intradia.get(c) for c in columnas
                          if not _vacio(fila_intradia.get(c))), None)
            if not _vacio(valor):
                nueva[variable] = valor
                completados[variable] += 1

        # Entidad_principal se conserva para las exclusiones de bancos (#38).
        if "Entidad_principal" not in nueva:
            nueva["Entidad_principal"] = nueva.get("Nombre Banco")
        nueva["Nombre Banco"] = nombre_banco(nueva.get("Nombre Banco"))

        for variable, (formato, original) in _CON_FORMATO.items():
            propio = nueva.get(variable)
            if _vacio(propio):
                nueva[variable] = formato(nueva.get(original))
            else:
                nueva[variable] = formato(propio) or propio
        if _vacio(nueva.get("Link")):
            nueva["Link"] = link_por_id_mensaje(nueva.get("Id Mensaje"))

        if _vacio(nueva.get("Link")) and "WS" in _texto(nueva.get("Id Mensaje")).upper():
            link_ws = nueva.get("Link WhatsApp")
            nueva["Link"] = link_ws_base if _vacio(link_ws) else link_ws
            con_link_ws += 0 if _vacio(nueva["Link"]) else 1

        for variable in VARIABLES_CARGA:
            nueva.setdefault(variable, "")
        texto = {k: (_fecha_texto(v) if _es_fecha(k) else _texto(v)) for k, v in nueva.items()}
        salida.append(con_contacto([texto])[0])

    resumen = {
        "total_filas": len(salida),
        "contactos_buscados": len(contactos),
        "no_encontrados_intradia": len(contactos) - len(intradia),
        "completados": {v: n for v, n in completados.items() if n},
        "sin_celular": sum(1 for f in salida if not f["Celular"]),
        "con_link_whatsapp": con_link_ws,
        "ws_sin_link": sum(1 for f in salida if "WS" in f["Id Mensaje"].upper() and not f["Link"]),
    }
    logger.info(f"[SMS-EXCEL] {resumen}")
    return salida, resumen


def excel_a_filas_sms(file, client) -> tuple[list[dict], dict]:
    """Lee el Excel y lo deja listo para preparar_sms. Devuelve (filas, resumen)."""
    filas, reconocidas = leer_excel_sms(file)
    filas, resumen = completar_filas_sms(filas, client)
    resumen["columnas_reconocidas"] = reconocidas
    if not any(f["Celular"] for f in filas):
        raise ValueError(
            f"Ninguna de las {len(filas)} filas tiene celular "
            "(ni en el Excel ni en Campanas_intradia)."
        )
    return filas, resumen


def info_para_pantalla(filas) -> dict:
    """
    Lo que SMS › Enviar necesita para ayudar a escribir la plantilla sin
    volver al servidor: cada columna con cuántas filas traen dato (botones
    para insertar la variable), {clave: columna} para revisar las variables
    mientras se escribe (las mismas reglas de sms_variables, alias incluidos),
    el primer cliente con celular para la vista previa del teléfono y los
    links fijos por Id Mensaje.
    """
    if not filas:
        return {"columnas_info": [], "claves": {}, "ejemplo": {}, "links_id_mensaje": []}
    columnas = list(filas[0].keys())
    return {
        "columnas_info": [{"nombre": c, "con_dato": sum(1 for f in filas if not _vacio(f.get(c)))}
                          for c in columnas],
        "claves": mapa_columnas(columnas),
        "ejemplo": next((f for f in filas if f.get("Celular")), filas[0]),
        "links_id_mensaje": [list(par) for par in LINK_POR_ID_MENSAJE],
    }


def plantilla_excel_sms() -> bytes:
    """Excel vacío con las columnas que se llenan a mano o desde el intradía."""
    import io

    columnas = [v for v in VARIABLES_CARGA if not v.endswith(" 2") or v == "Fecha de Pago 2"]
    salida = io.BytesIO()
    pd.DataFrame(columns=columnas).to_excel(salida, index=False, sheet_name="Base SMS")
    return salida.getvalue()
