"""
biblioteca_mensajes.py — biblioteca de mensajes SMS ya enviados (jcdelgadillo 18/12/2026), para el buscador de
SMS › Subir apoyo.

La parrilla de Omnic solo tiene lo que se subió desde el 17/12/2026; la historia real está en lo que salió por COCOM
y Raptor (`Mensajeria.Omnic_SMS`, desde el 13/08/2026), pero ahí cada texto ya viene con el nombre, el banco y el link
del cliente. Aquí se reconstruye la plantilla de cada ID de mensaje por mes: se comparan varios SMS del mismo ID y lo
que cambia de uno a otro se vuelve variable ([Nombre], [Banco], [Porcentaje], [link], [Valor], [dato]); el «QNT:» o
«COBRO DIRECTO:» del inicio pasa a [Operador] (en los apoyos se pone solo, según el operador de cada cliente).

Tabla `Mensajeria.Omnic_Mensajes_Biblioteca`: una fila por ID × día (Omnic_SMS está particionada por Done_At). La
primera vez se arma entera (~8 GB); después el job diario de Omnic (05:40, no en la copia de prueba) rehace solo los
últimos 3 días (~0,15 GB: CLAUDE.md, nada de más de 1 GB por reloj). El buscador junta los días por ID × mes × texto.
Las funciones de texto son puras y se prueban sin red.

CLI:  python biblioteca_mensajes.py            (rehace la tabla entera desde 2026-08-01)
      python biblioteca_mensajes.py 3          (solo los últimos 3 días)
"""
import difflib
import re
import unicodedata
from collections import Counter
from datetime import date, datetime, timedelta

P = "capable-arbor-209819"
TABLA = f"{P}.Mensajeria.Omnic_Mensajes_Biblioteca"
FUENTE = f"{P}.Mensajeria.Omnic_SMS"
DESDE = date(2026, 8, 1)
MUESTRAS = 8

ESQUEMA = (
    ("id_mensaje", "STRING"), ("dia", "DATE"), ("mes", "STRING"), ("texto", "STRING"), ("cta", "STRING"), ("familia", "STRING"),
    ("presentacion", "STRING"), ("campanas", "STRING"), ("enviados", "INTEGER"), ("primera", "DATE"),
    ("ultima", "DATE"), ("variables", "STRING"), ("calidad", "STRING"), ("actualizado", "TIMESTAMP"),
)

PRESENTACIONES = ("COBRO DIRECTO", "QNT")
_URL = re.compile(r"(https?://|www\.|\b[\w-]+\.(at|co|com|ly|me|link)/)", re.I)


def _sin_tilde(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t or "") if unicodedata.category(c) != "Mn")


def _clave(t: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", _sin_tilde(t).upper())


def _etiqueta(valor: str, banco: str, nombre: str) -> str:
    """Qué variable es lo que cambia entre SMS (valor = el texto de la primera muestra en ese hueco)."""
    v = valor.strip()
    if not v:
        return "[dato]"
    if _URL.search(v):
        return "[link]"
    if re.fullmatch(r"\d{1,2}\s?%[.,]?", v):
        return "[Porcentaje]"
    if re.fullmatch(r"\$?\s?[\d.,]{4,}[.,]?", v):
        return "[Valor]"
    if banco and _clave(v) and (_clave(v) in _clave(banco) or _clave(banco) in _clave(v)):
        return "[Banco]"
    if nombre and _clave(v) and _clave(v) == _clave(nombre):
        return "[Nombre]"
    if len(v.split()) == 1 and v[:1].isalpha() and v[:1].isupper():
        return "[Nombre]"
    return "[dato]"


def plantilla(muestras: list) -> tuple:
    """
    muestras = [{"texto", "banco", "nombre"}] del mismo ID y mes → (plantilla, calidad). Se usan las muestras parecidas a
    la primera (si alguien reusó el ID con otro texto, quedan fuera). calidad: «buena» (≥ 3 muestras), «una muestra»
    (no se puede comparar: se reemplazan banco, nombre y links conocidos) o «mezclada» (pocos parecidos).
    """
    # un apoyo puede mezclar QNT y COBRO DIRECTO al inicio (según el operador): se igualan antes de comparar
    muestras = [{**m, "texto": operador_al_inicio(m["texto"].strip())} for m in muestras if (m.get("texto") or "").strip()]
    if not muestras:
        return "", "vacía"
    base = muestras[0]
    pal0 = base["texto"].split()
    parecidas = [m for m in muestras[1:]
                 if difflib.SequenceMatcher(None, pal0, m["texto"].split(), autojunk=False).ratio() >= 0.6]
    cambia = [False] * len(pal0)
    for m in parecidas:
        sm = difflib.SequenceMatcher(None, pal0, m["texto"].split(), autojunk=False)
        for op, i1, i2, _, _ in sm.get_opcodes():
            if op != "equal":
                for i in range(i1, max(i2, i1 + 1)):
                    if i < len(cambia):
                        cambia[i] = True
    if not parecidas:   # una sola muestra: banco, nombre y links conocidos
        for i, w in enumerate(pal0):
            et = _etiqueta(w, base.get("banco", ""), base.get("nombre", ""))
            cambia[i] = et in ("[link]", "[Porcentaje]") or (et == "[Banco]" and base.get("banco")) or \
                (et == "[Nombre]" and base.get("nombre") and _clave(w) == _clave(base["nombre"]))
    salida, i = [], 0
    banco_pal = len((base.get("banco") or "").split()) or 1
    while i < len(pal0):
        if not cambia[i]:
            salida.append(pal0[i])
            i += 1
            continue
        j = i
        while j < len(pal0) and cambia[j]:
            j += 1
        hueco = pal0[i:j]
        # un hueco de varias palabras puede ser «Nombre, ... Banco»: se etiqueta palabra por palabra salvo el banco
        k = 0
        while k < len(hueco):
            trozo = " ".join(hueco[k:k + banco_pal])
            if base.get("banco") and _etiqueta(trozo, base["banco"], "") == "[Banco]" and banco_pal > 1:
                salida.append(_puntuar(trozo, "[Banco]"))
                k += banco_pal
                continue
            w = hueco[k]
            salida.append(_puntuar(w, _etiqueta(w.strip(",.;:!?¡¿"), base.get("banco", ""), base.get("nombre", ""))))
            k += 1
        i = j
    texto = " ".join(salida)
    texto = re.sub(r"(\[(\w+)\])(\s+\[\2\])+", r"\1", texto)   # [Banco] [Banco] → [Banco]
    texto = operador_al_inicio(texto)
    calidad = "buena" if len(parecidas) >= 2 else ("una muestra" if not parecidas else "pocas muestras")
    if len(muestras) >= 3 and len(parecidas) < (len(muestras) - 1) / 2:
        calidad = "mezclada"
    return texto, calidad


def _puntuar(original: str, etiqueta: str) -> str:
    """Conserva la puntuación pegada a la palabra: «Cindy,» → «[Nombre],»."""
    if etiqueta == "[link]":
        return etiqueta
    m = re.match(r"^([¡¿\"'(]*)(.*?)([,.;:!?\"')]*)$", original)
    return f"{m.group(1)}{etiqueta}{m.group(3)}" if m else etiqueta


def operador_al_inicio(texto: str) -> str:
    """«QNT: …» o «COBRO DIRECTO: …» → «[Operador]: …»."""
    for p in PRESENTACIONES:
        if re.match(re.escape(p) + r"\s*:", _sin_tilde(texto).upper()):
            return "[Operador]" + texto[len(p):]
    return texto


def presentacion_de(texto_original: str) -> str:
    for p in PRESENTACIONES:
        if _sin_tilde(texto_original or "").upper().startswith(p + ":"):
            return p
    return ""


def cta_de_id(id_mensaje: str) -> str:
    import parrilla_omnic as po
    return po.cta_de_id(id_mensaje)


# ══════════════════════════════════════════════════════════════════════
# BIGQUERY
# ══════════════════════════════════════════════════════════════════════

def _sql_muestras() -> str:
    return f"""
WITH s AS (
  SELECT UPPER(TRIM(Id_Mensaje_)) AS id, FORMAT_DATE('%Y-%m', Done_At) AS mes, Done_At, Text, Nombre_Banco,
         Contacto__c, Communication_Name, Segmento
  FROM `{FUENTE}`
  WHERE Done_At >= @desde AND IFNULL(Id_Mensaje_, '') != '' AND IFNULL(Text, '') != ''
)
SELECT id, Done_At AS dia, mes, COUNT(*) AS enviados, MIN(Done_At) AS primera, MAX(Done_At) AS ultima,
       STRING_AGG(DISTINCT REGEXP_REPLACE(Communication_Name, r'\\s*\\d{{2}}-\\d{{2}}-\\d{{4}}.*$', ''), ' · ' LIMIT 4) AS campanas,
       APPROX_TOP_COUNT(Segmento, 1)[OFFSET(0)].value AS segmento,
       ARRAY_AGG(STRUCT(Text AS texto, Nombre_Banco AS banco, Contacto__c AS cli)
                 ORDER BY FARM_FINGERPRINT(CONCAT(IFNULL(Contacto__c, ''), Text)) LIMIT {MUESTRAS}) AS muestras
FROM s GROUP BY id, Done_At, mes"""


def _familia(segmento: str) -> str:
    import apoyos_comercial as ac
    return ac.segmento_de(segmento) if segmento else ""


def reconstruir(client, desde: date = DESDE, completa: bool = True) -> int:
    """
    Lee los SMS desde `desde` y arma la plantilla de cada ID × día. completa = rehace la tabla; si no, borra solo los
    días desde `desde` (filas que arma este mismo módulo) y los vuelve a escribir. Devuelve las filas escritas.
    """
    from google.cloud import bigquery
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter("desde", "DATE", desde)])
    grupos = [dict(r) for r in client.query(_sql_muestras(), job_config=cfg).result(timeout=900)]
    clis = sorted({m["cli"] for g in grupos for m in g["muestras"] if m.get("cli")})
    nombres = {}
    if clis:
        q = f"""SELECT Contacto__c, ANY_VALUE(Name) AS n FROM `{P}.Campanas.Campanas_intradia`
                WHERE Contacto__c IN UNNEST(@c) GROUP BY 1"""
        c2 = bigquery.QueryJobConfig(query_parameters=[bigquery.ArrayQueryParameter("c", "STRING", clis)])
        nombres = {r.Contacto__c: (r.n or "").split()[0] if r.n else "" for r in client.query(q, job_config=c2).result()}
    ahora = datetime.utcnow().isoformat()
    filas = []
    for g in grupos:
        muestras = [{"texto": m["texto"], "banco": m.get("banco") or "", "nombre": nombres.get(m.get("cli"), "")}
                    for m in g["muestras"]]
        texto, calidad = plantilla(muestras)
        if not texto:
            continue
        variables = sorted(set(re.findall(r"\[(\w+)\]", texto)))
        filas.append({"id_mensaje": g["id"], "dia": g["dia"].isoformat(), "mes": g["mes"], "texto": texto, "cta": cta_de_id(g["id"]),
                      "familia": _familia(g.get("segmento")), "presentacion": presentacion_de(muestras[0]["texto"]),
                      "campanas": g.get("campanas") or "", "enviados": g["enviados"],
                      "primera": g["primera"].isoformat(), "ultima": g["ultima"].isoformat(),
                      "variables": ", ".join(variables), "calidad": calidad, "actualizado": ahora})
    schema = [bigquery.SchemaField(n, t) for n, t in ESQUEMA]
    if not completa:
        client.query(f"DELETE FROM `{TABLA}` WHERE dia >= @desde", job_config=cfg).result(timeout=300)
    job = client.load_table_from_json(filas, TABLA, job_config=bigquery.LoadJobConfig(
        schema=schema, write_disposition="WRITE_TRUNCATE" if completa else "WRITE_APPEND",
        source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON))
    job.result(timeout=600)
    return len(filas)


def buscar(client, palabras: list, limite: int = 40) -> list:
    """Plantillas de la biblioteca con TODAS las palabras (sin tildes ni mayúsculas), la más reciente primero."""
    from google.cloud import bigquery
    norm = "UPPER(REGEXP_REPLACE(NORMALIZE(IFNULL(texto, ''), NFD), r'\\pM', ''))"
    cond = " AND ".join(f"STRPOS({norm}, @p{i}) > 0" for i in range(len(palabras))) or "TRUE"
    sql = f"""
WITH m AS (
  SELECT id_mensaje, mes, texto, ANY_VALUE(cta) AS cta, ANY_VALUE(familia) AS familia,
         ANY_VALUE(presentacion) AS presentacion, STRING_AGG(DISTINCT campanas, ' · ' LIMIT 3) AS campanas,
         SUM(enviados) AS enviados, MIN(primera) AS primera, MAX(ultima) AS ultima
  FROM `{TABLA}` WHERE calidad != 'mezclada' AND {cond}
  GROUP BY id_mensaje, mes, texto
)
SELECT * FROM m QUALIFY ROW_NUMBER() OVER (PARTITION BY texto ORDER BY ultima DESC, enviados DESC) = 1
ORDER BY ultima DESC, enviados DESC LIMIT {int(limite)}"""
    params = [bigquery.ScalarQueryParameter(f"p{i}", "STRING", p) for i, p in enumerate(palabras)]
    try:
        return [dict(r) for r in client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params)).result(timeout=60)]
    except Exception as exc:
        if "Not found" in str(exc):
            return []
        raise



def actualizar_diario():
    """Job de Omnic (05:40): rehace los últimos 3 días. No corre en la copia de prueba (no escribe BigQuery)."""
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return
    from conexion_bigquery import get_bigquery_client
    try:
        n = reconstruir(get_bigquery_client(), date.today() - timedelta(days=3), completa=False)
        import logging
        logging.getLogger(__name__).info(f"[BIBLIOTECA SMS] {n} plantillas de los últimos 3 días")
    except Exception:
        import logging
        logging.getLogger(__name__).exception("[BIBLIOTECA SMS] no se pudo actualizar")

if __name__ == "__main__":
    import sys
    import time
    sys.stdout.reconfigure(encoding="utf-8")
    from conexion_bigquery import get_bigquery_client
    t = time.time()
    if len(sys.argv) > 1:
        n = reconstruir(get_bigquery_client(), date.today() - timedelta(days=int(sys.argv[1])), completa=False)
    else:
        n = reconstruir(get_bigquery_client())
    print(f"Biblioteca de mensajes: {n} plantillas (ID × día) en {TABLA} ({time.time() - t:.0f} s)")
