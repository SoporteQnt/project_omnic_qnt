"""
Lectura y edición de flujos de Wolkvox Studio (.rbx / .sgp). No importa
Flask ni abre conexiones: trabaja sobre los archivos que se descargan e
importan desde la versión de escritorio de Wolkvox Manager.

Formato: secuencia de streams binarios de Delphi (firma 'TPF0'), uno por
nodo o enlace del diagrama. Entre streams van bytes que no se interpretan
(cabecera, int32 + nombre de clase del nodo, puntos de los enlaces) y se
conservan tal cual. Solo se re-serializan los streams, así que leer y
volver a escribir sin cambios produce exactamente los mismos bytes.

Los textos se guardan en cp1252, incluso los marcados como UTF-8 (tipo 20).

Uso por consola:
    python wolkvox_flujos.py resumen Downloads/voice-61171.rbx
"""

import base64
import re
import struct
import sys

FIRMA_STREAM = b"TPF0"

# Tipos de valor del stream Delphi (TValueType).
VA_NULL, VA_LIST, VA_INT8, VA_INT16, VA_INT32, VA_EXTENDED = 0, 1, 2, 3, 4, 5
VA_STRING, VA_IDENT, VA_FALSE, VA_TRUE, VA_BINARY, VA_SET = 6, 7, 8, 9, 10, 11
VA_LSTRING, VA_NIL, VA_COLLECTION, VA_SINGLE, VA_CURRENCY = 12, 13, 14, 15, 16
VA_DATE, VA_WSTRING, VA_INT64, VA_UTF8STRING = 17, 18, 19, 20

_SIN_DATOS = (VA_NULL, VA_FALSE, VA_TRUE, VA_NIL)
_TAMANO_FIJO = {VA_INT8: 1, VA_INT16: 2, VA_INT32: 4, VA_EXTENDED: 10,
                VA_SINGLE: 4, VA_CURRENCY: 8, VA_DATE: 8, VA_INT64: 8}
_CON_LARGO_INT32 = (VA_BINARY, VA_LSTRING, VA_UTF8STRING)
_TEXTO = (VA_STRING, VA_IDENT, VA_LSTRING, VA_UTF8STRING)

CODIFICACION = "cp1252"

# Credenciales que pueden venir en la URL de nodos REST: se ocultan al mostrar.
_PATRON_SECRETOS = re.compile(r"((?:token|key|password|pass|secret)=)[^&|\s\"']+", re.I)


# ══════════════════════════════════════════════════════════════════════
# Lectura / escritura del stream Delphi
# ══════════════════════════════════════════════════════════════════════

class _Lector:
    def __init__(self, datos, pos):
        self.d, self.p = datos, pos

    def byte(self):
        b = self.d[self.p]
        self.p += 1
        return b

    def bytes(self, n):
        v = self.d[self.p:self.p + n]
        self.p += n
        return v

    def shortstring(self):
        return self.bytes(self.byte())

    def valor(self):
        t = self.byte()
        if t in _SIN_DATOS:
            return (t, None)
        if t in _TAMANO_FIJO:
            return (t, self.bytes(_TAMANO_FIJO[t]))
        if t in (VA_STRING, VA_IDENT):
            return (t, self.shortstring())
        if t in _CON_LARGO_INT32:
            largo = struct.unpack("<i", self.bytes(4))[0]
            return (t, self.bytes(largo))
        if t == VA_WSTRING:
            largo = struct.unpack("<i", self.bytes(4))[0]
            return (t, self.bytes(largo * 2))
        if t == VA_LIST:
            items = []
            while self.d[self.p] != 0:
                items.append(self.valor())
            self.p += 1
            return (t, items)
        if t == VA_SET:
            elementos = []
            while True:
                s = self.shortstring()
                if not s:
                    break
                elementos.append(s)
            return (t, elementos)
        if t == VA_COLLECTION:
            items = []
            while self.d[self.p] != 0:
                orden = self.valor() if self.d[self.p] in (VA_INT8, VA_INT16, VA_INT32) else None
                items.append((orden, self.propiedades()))
            self.p += 1
            return (t, items)
        raise ValueError(f"Tipo de valor desconocido {t} en el byte {self.p - 1}")

    def propiedades(self):
        props = []
        while self.d[self.p] != 0:
            nombre = self.shortstring()
            props.append([nombre, self.valor()])
        self.p += 1
        return props

    def componente(self):
        prefijo = None
        if self.d[self.p] & 0xF0 == 0xF0:
            flags = self.byte()
            prefijo = (flags, self.valor() if flags & 2 else None)
        clase = self.shortstring()
        nombre = self.shortstring()
        props = self.propiedades()
        hijos = []
        while self.d[self.p] != 0:
            hijos.append(self.componente())
        self.p += 1
        return {"prefijo": prefijo, "clase": clase, "nombre": nombre,
                "props": props, "hijos": hijos}


def _shortstring(b):
    if len(b) > 255:
        raise ValueError("Un shortstring no puede pasar de 255 bytes")
    return bytes([len(b)]) + b


def _escribir_valor(valor):
    t, x = valor
    salida = bytes([t])
    if t in _SIN_DATOS:
        return salida
    if t in _TAMANO_FIJO:
        return salida + x
    if t in (VA_STRING, VA_IDENT):
        return salida + _shortstring(x)
    if t in _CON_LARGO_INT32:
        return salida + struct.pack("<i", len(x)) + x
    if t == VA_WSTRING:
        return salida + struct.pack("<i", len(x) // 2) + x
    if t == VA_LIST:
        return salida + b"".join(_escribir_valor(i) for i in x) + b"\x00"
    if t == VA_SET:
        return salida + b"".join(_shortstring(s) for s in x) + b"\x00"
    if t == VA_COLLECTION:
        cuerpo = b""
        for orden, props in x:
            if orden is not None:
                cuerpo += _escribir_valor(orden)
            cuerpo += _escribir_propiedades(props)
        return salida + cuerpo + b"\x00"
    raise ValueError(f"Tipo de valor desconocido {t}")


def _escribir_propiedades(props):
    return b"".join(_shortstring(n) + _escribir_valor(v) for n, v in props) + b"\x00"


def _escribir_componente(c):
    salida = b""
    if c["prefijo"] is not None:
        flags, valor = c["prefijo"]
        salida += bytes([flags]) + (_escribir_valor(valor) if valor is not None else b"")
    salida += _shortstring(c["clase"]) + _shortstring(c["nombre"])
    salida += _escribir_propiedades(c["props"])
    salida += b"".join(_escribir_componente(h) for h in c["hijos"]) + b"\x00"
    return salida


# ══════════════════════════════════════════════════════════════════════
# Flujo
# ══════════════════════════════════════════════════════════════════════

class Flujo:
    """
    Flujo de Studio como lista de segmentos: ('crudo', bytes) intercalados
    con ('stream', componente). Los componentes se pueden modificar en
    memoria y guardar con guardar().
    """

    def __init__(self, datos: bytes):
        self.segmentos = []
        pos = 0
        i = datos.find(FIRMA_STREAM)
        while i != -1:
            self.segmentos.append(("crudo", datos[pos:i + len(FIRMA_STREAM)]))
            lector = _Lector(datos, i + len(FIRMA_STREAM))
            self.segmentos.append(("stream", lector.componente()))
            pos = lector.p
            i = datos.find(FIRMA_STREAM, pos)
        self.segmentos.append(("crudo", datos[pos:]))

    @classmethod
    def abrir(cls, ruta):
        with open(ruta, "rb") as f:
            return cls(f.read())

    def a_bytes(self) -> bytes:
        return b"".join(s if tipo == "crudo" else _escribir_componente(s)
                        for tipo, s in self.segmentos)

    def guardar(self, ruta):
        with open(ruta, "wb") as f:
            f.write(self.a_bytes())

    def objetos(self):
        """
        Lista de (clase, componente) por cada nodo o enlace. La clase
        (TTTSboxNode, TGraphLink, ...) va antes de la firma como
        int32 L | clase (L-1 bytes) | \\0.
        """
        res = []
        for idx, (tipo, comp) in enumerate(self.segmentos):
            if tipo != "stream":
                continue
            previo = self.segmentos[idx - 1][1]
            fin = len(previo) - len(FIRMA_STREAM)
            clase = b"?"
            for largo in range(2, 80):
                ini = fin - largo
                if ini >= 4 and struct.unpack("<i", previo[ini - 4:ini])[0] == largo:
                    clase = previo[ini:fin - 1]
                    break
            res.append((clase.decode("latin-1", "replace"), comp))
        return res

    def nodo(self, id_nodo):
        """Componente del nodo o enlace con ese ID (propiedad 'ID')."""
        for _, comp in self.objetos():
            if texto(prop(comp, "ID")) == str(id_nodo):
                return comp
        raise KeyError(f"No hay nodo con ID {id_nodo}")

    def cambiar_tts(self, id_nodo, nuevo_texto):
        """
        Cambia lo que dice un nodo TTS, conservando voz y demás parámetros.
        G.Text es 'PLAY||<voz>|<texto>|<opcion>|' y G.Hint 'TTS - <texto> - PLAY'.
        """
        comp = self.nodo(id_nodo)
        partes = texto(prop(comp, "G.Text")).split("|")
        if len(partes) < 4 or partes[0] != "PLAY":
            raise ValueError(f"El nodo {id_nodo} no parece un TTS: {partes[:3]}")
        partes[3] = nuevo_texto
        poner_texto(comp, "G.Text", "|".join(partes))
        poner_texto(comp, "G.Hint", f"TTS - {nuevo_texto} - PLAY")

    def cambiar_a_php(self, id_nodo, codigo, icono=None):
        """
        Convierte un nodo genérico (TRectangularNode: funciones, multi_compute)
        en un nodo PHP (TurboSyntax), conservando posición y conexiones.
        Formato de Studio: G.Text = b64(código CRLF)|b64('php')|b64(código LF).
        icono: G.Background.Data de otro nodo PHP, para que se vea igual en Studio.
        """
        comp = self.nodo(id_nodo)
        if prop(comp, "G.Obj_name") is None:
            raise ValueError(f"El nodo {id_nodo} no es un nodo genérico con Obj_name")
        lf = codigo.replace("\r\n", "\n")
        crlf = lf.replace("\n", "\r\n")
        b64 = lambda s: base64.b64encode(s.encode("utf-8")).decode("ascii")
        poner_texto(comp, "G.Text", f"{b64(crlf)}|{b64('php')}|{b64(lf)}")
        poner_texto(comp, "G.Obj_name", "TSyntaxPHP")
        poner_texto(comp, "G.Hint", f"TurboSyntax  - php - \r\n{crlf}")
        if icono is not None:
            for par in comp["props"]:
                if par[0] == b"G.Background.Data":
                    par[1] = icono

    def icono_de(self, id_nodo):
        """G.Background.Data de un nodo, para copiarlo a otro."""
        return prop(self.nodo(id_nodo), "G.Background.Data")


# ══════════════════════════════════════════════════════════════════════
# Propiedades
# ══════════════════════════════════════════════════════════════════════

def prop(comp, nombre):
    """Valor (tipo, datos) de una propiedad, o None si el nodo no la tiene."""
    clave = nombre.encode()
    for n, v in comp["props"]:
        if n == clave:
            return v
    return None


def texto(valor) -> str:
    """Valor (tipo, datos) como str legible."""
    if valor is None:
        return ""
    t, x = valor
    if t in _TEXTO:
        return x.decode(CODIFICACION, "replace")
    if t == VA_WSTRING:
        return x.decode("utf-16-le", "replace")
    if t in (VA_INT8, VA_INT16, VA_INT32, VA_INT64):
        return str(int.from_bytes(x, "little", signed=True))
    if t == VA_SET:
        return "[" + ", ".join(s.decode("latin-1") for s in x) + "]"
    if t == VA_BINARY:
        return f"<binario {len(x)} bytes>"
    return repr(x)


def poner_texto(comp, nombre, nuevo):
    """
    Reemplaza el texto de una propiedad conservando su tipo. Un shortstring
    que ya no cabe (más de 255 bytes) pasa a string largo.
    """
    clave = nombre.encode()
    for par in comp["props"]:
        if par[0] == clave:
            t, _ = par[1]
            if t not in _TEXTO:
                raise ValueError(f"La propiedad {nombre} no es de texto (tipo {t})")
            datos = nuevo.encode(CODIFICACION)
            if t in (VA_STRING, VA_IDENT) and len(datos) > 255:
                t = VA_LSTRING
            par[1] = (t, datos)
            return
    raise KeyError(f"El nodo no tiene la propiedad {nombre}")


def ocultar_secretos(s: str) -> str:
    return _PATRON_SECRETOS.sub(r"\1***", s)


# ══════════════════════════════════════════════════════════════════════
# Resumen
# ══════════════════════════════════════════════════════════════════════

def resumen(flujo: Flujo) -> str:
    """Nodos y enlaces del flujo en texto, con tokens ocultos."""
    lineas = []
    for clase, comp in flujo.objetos():
        id_nodo = texto(prop(comp, "ID"))
        if clase == "TGraphLink":
            etiqueta = texto(prop(comp, "G.Text"))
            lineas.append(f"    {texto(prop(comp, 'G.Source'))} -> {texto(prop(comp, 'G.Target'))}"
                          + (f"  ({etiqueta})" if etiqueta else ""))
            continue
        # Hint es el resumen que muestra Studio; en nodos genéricos
        # (REST, funciones, INTENT) el detalle está en Text.
        detalle = texto(prop(comp, "G.Hint"))
        if clase in ("TRectangularNode", "TASROboxNode") or not detalle:
            detalle = texto(prop(comp, "G.Text"))
        detalle = ocultar_secretos(detalle).replace("\r\n", " ")
        tipo = clase[1:] if clase.startswith("T") else clase
        tipo = tipo.replace("boxNode", "").replace("Node", "")
        lineas.append(f"[{id_nodo}] {tipo}: {detalle}")
    return "\n".join(lineas)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "resumen":
        print("Uso: python wolkvox_flujos.py resumen <archivo.rbx>")
        sys.exit(1)
    print(resumen(Flujo.abrir(sys.argv[2])))
