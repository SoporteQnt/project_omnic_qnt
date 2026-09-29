"""
Saludos del robot (issue #30). No importa Flask ni abre conexiones.

El flujo de Wolkvox 61174 dice "$va_pred_nombre_cliente, $saludo", donde un
nodo PHP arma $saludo reemplazando marcadores dentro de customer_last_name:
    {OFERTA} → opt12 (oferta en letras)
    {SALDO}  → opt11 (saldo capital en letras)

Wolkvox NO expande un $va_pred_... escrito dentro del texto (probado el
2026-09-29): por eso los datos van como marcadores.

Reglas de un cargue con saludo:
  - Todos los registros llevan el MISMO texto en customer_last_name (se
    quiere medir el efecto de cada mensaje).
  - Un registro sin el dato de un marcador que usa el saludo no se carga
    (el robot diría "tu oferta es de  pesos").
"""

import math
import re
from urllib.parse import quote

# Marcador → (columna de la fila de Cargue_Wolkvox, descripción).
# Las columnas son las de CAMPOS_CONSULTA_WOLKVOX (wolkvox_filtros.py), de
# donde salen opt12 y opt11.
MARCADORES = {
    "{OFERTA}": ("AcuVrTotalAcuerdo", "valor de la oferta (en letras)"),
    "{SALDO}": ("Saldo_Capital_cliente", "saldo capital (en letras)"),
}

# Probado en Wolkvox con 78 caracteres sin cortes. El límite real de Last
# Name no se conoce: se deja un tope razonable para un saludo hablado.
LARGO_MAXIMO = 250
LARGO_NOMBRE = 80

_PATRON_MARCADOR = re.compile(r"\{[^{}]*\}")
_PATRON_VARIABLE = re.compile(r"\$[A-Za-z_]")


def marcadores_usados(texto):
    """Marcadores conocidos presentes en el texto, en el orden de MARCADORES."""
    return [m for m in MARCADORES if m in (texto or "")]


def errores_saludo(nombre, texto):
    """Lista de errores (vacía si el saludo se puede guardar)."""
    errores = []
    nombre = " ".join(str(nombre or "").split())
    texto = str(texto or "").strip()
    if not nombre:
        errores.append("Escribe el nombre del saludo.")
    elif len(nombre) > LARGO_NOMBRE:
        errores.append(f"El nombre no puede pasar de {LARGO_NOMBRE} caracteres.")
    if not texto:
        errores.append("Escribe el texto del saludo.")
        return errores
    if len(texto) > LARGO_MAXIMO:
        errores.append(f"El texto tiene {len(texto)} caracteres; el máximo es {LARGO_MAXIMO}.")
    desconocidos = sorted({m for m in _PATRON_MARCADOR.findall(texto) if m not in MARCADORES})
    if desconocidos:
        errores.append(
            f"Marcadores que el flujo no conoce: {', '.join(desconocidos)}. "
            f"Solo se pueden usar {', '.join(MARCADORES)}."
        )
    if _PATRON_VARIABLE.search(texto):
        errores.append(
            "El texto trae una variable con $: Wolkvox la leería tal cual. "
            f"Usa los marcadores {', '.join(MARCADORES)}."
        )
    return errores


def normalizar(nombre, texto):
    """Nombre y texto como se guardan (espacios de más fuera)."""
    return " ".join(str(nombre or "").split()), " ".join(str(texto or "").split())


def _sin_dato(valor):
    """Vacío o cero: el robot no puede decir un monto con eso."""
    if valor is None:
        return True
    if isinstance(valor, float) and math.isnan(valor):
        return True
    s = str(valor).strip()
    if s.lower() in ("", "nan", "none", "nat", "<na>", "null"):
        return True
    try:
        return float(s.replace(",", "")) == 0
    except ValueError:
        return False


def filtrar_por_marcadores(filas, texto):
    """
    Deja solo las filas que tienen el dato de cada marcador que usa el texto.
    Devuelve (filas_validas, excluidas_por_marcador {marcador: cantidad}).
    Una fila sin varios datos cuenta en el primer marcador que le falta.
    """
    usados = marcadores_usados(texto)
    if not usados:
        return list(filas), {}
    validas, excluidas = [], {}
    for fila in filas:
        falta = next((m for m in usados if _sin_dato(fila.get(MARCADORES[m][0]))), None)
        if falta:
            excluidas[falta] = excluidas.get(falta, 0) + 1
        else:
            validas.append(fila)
    return validas, excluidas


def describir_excluidas(excluidas):
    """'3 sin valor de la oferta (en letras), 1 sin saldo capital (en letras)'."""
    return ", ".join(f"{n} sin {MARCADORES[m][1]}" for m, n in excluidas.items())


# ══════════════════════════════════════════════════════════════════════
# Pedido a Claude (claude.ai en otra pestaña, sin API)
# ══════════════════════════════════════════════════════════════════════

URL_CLAUDE_NUEVO = "https://claude.ai/new?q="


def prompt_para_claude(pedido):
    """Contexto fijo + pedido del usuario. No lleva datos de clientes."""
    marcadores = "\n".join(f"- {m}: {desc}" for m, (_, desc) in MARCADORES.items())
    return (
        "Necesito un saludo para un robot de voz (TTS) de cobranza de QNT en Colombia.\n\n"
        "Cómo se usa:\n"
        "- El robot dice primero el nombre del cliente y una coma, y después el saludo. "
        "Ejemplo: \"Julián, <saludo>\". No incluyas el nombre.\n"
        "- Después del saludo el robot escucha la respuesta y la clasifica en "
        "positiva / negativa / dudosa, así que el saludo debe terminar en una pregunta "
        "que se pueda responder con sí o no.\n"
        "- Se lee con voz sintética: frases cortas y claras, sin abreviaturas, "
        "sin emojis, sin comillas ni signos raros. Español de Colombia, tratando de usted "
        "o de tú según el tono pedido.\n"
        f"- Máximo {LARGO_MAXIMO} caracteres.\n"
        "- Para datos del cliente usa SOLO estos marcadores, escritos exactamente así "
        "(el robot los reemplaza por el valor en letras, sin la palabra pesos):\n"
        f"{marcadores}\n"
        "- No uses variables con $ ni otros marcadores.\n\n"
        f"Pedido: {str(pedido or '').strip()}\n\n"
        "Dame 3 opciones numeradas, cada una en una sola línea, y al final una línea "
        "sobre en qué se diferencia cada una."
    )


def url_claude(pedido):
    return URL_CLAUDE_NUEVO + quote(prompt_para_claude(pedido))
