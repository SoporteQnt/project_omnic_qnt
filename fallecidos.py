"""
Clientes fallecidos (bcrodriguez 04/12/2026): lista que Omnic quita SIEMPRE de toda base, como las tutelas y la
lista negra. Vive en BigQuery `Temporal.Omnic_Clientes_Fallecidos` (una fila por Contacto__c, compartida por
todas las copias de Omnic) y la leen:
  - filtro_cartera.py (motivo «fallecido»): todo cargue o envío (Marcador/EstaQ, Robot/Wolkvox, SMS, Email,
    campañas automáticas; consulta, Excel y programaciones);
  - consultas/catalogo/bases.py (/bases), terminator.py y ciclo.py al armar bases (filtro_cartera.sql_no_fallecido).

La lista sale del Excel del área «AAAAMMDD Fallecidos sin marcar en BPM (solo fallecidos).xlsx» (hoja «Clientes
sin marca», columna Contacto__c). Un archivo nuevo SOLO AGREGA los Contacto__c que no estaban: un fallecido no
deja de serlo, así que nunca se borra a nadie (quitar uno = a mano en BigQuery, con el área).

Uso (no hace falta detener Omnic; los cargues lo ven en ≤ 10 min, lo que dura el guardado del filtro de cartera):
  python fallecidos.py cargar "C:/Users/.../Downloads/20261204 Fallecidos sin marcar en BPM (solo fallecidos).xlsx"
  python fallecidos.py cargar <excel> --prueba      (solo cuenta, no escribe)
  python fallecidos.py contar
No escribe en la copia de prueba (WOLKVOX_COPIA_PRUEBA=1).
"""
import os
import re
import sys
from datetime import datetime, timezone

from filtro_cartera import P, TABLA_FALLECIDOS

HOJA = "Clientes sin marca"
# encabezado del Excel → columna de la tabla (las que no vengan quedan NULL)
COLUMNAS = {
    "Contacto__c": "Contacto__c",
    "Id_Cliente__c": "Id_Cliente__c",
    "Grupo": "Grupo",
    "Tipo de marca": "Tipo_marca",
    "Venta (fuente de la marca)": "Venta_fuente_marca",
    "Marca": "Marca",
    "Origen de la marca": "Origen_marca",
    "Estado de la marca": "Estado_marca_BPM",
    "Operadores hoy": "Operadores_hoy",
    "En base final FREE": "En_base_final_FREE",
}
CONTACTO = re.compile(r"^[0-9A-Za-z]{15}([0-9A-Za-z]{3})?$")   # Id de Salesforce (15 o 18)


def leer_excel(ruta: str) -> list:
    """Filas {columna de la tabla: texto} del Excel, una por Contacto__c (la primera si se repite)."""
    import openpyxl
    libro = openpyxl.load_workbook(ruta, read_only=True, data_only=True)
    hoja = libro[HOJA] if HOJA in libro.sheetnames else libro.worksheets[0]
    filas = hoja.iter_rows(values_only=True)
    encabezado = [str(h).strip() if h is not None else "" for h in next(filas)]
    if "Contacto__c" not in encabezado:
        raise ValueError(f"La hoja «{hoja.title}» no trae la columna Contacto__c (trae: {encabezado[:8]}…)")
    pos = {COLUMNAS[h]: i for i, h in enumerate(encabezado) if h in COLUMNAS}
    vistos, salida, malos = set(), [], []
    for n, fila in enumerate(filas, start=2):
        if not fila or all(v is None for v in fila):
            continue
        reg = {col: (str(fila[i]).strip() if i < len(fila) and fila[i] is not None else None) for col, i in pos.items()}
        cli = reg.get("Contacto__c") or ""
        if not CONTACTO.match(cli):
            malos.append(n)
            continue
        if cli not in vistos:
            vistos.add(cli)
            salida.append(reg)
    if malos:
        print(f"⚠️ {len(malos)} filas sin un Contacto__c válido (filas {malos[:10]}{'…' if len(malos) > 10 else ''}): no se suben")
    return salida


def esquema():
    from google.cloud import bigquery
    return ([bigquery.SchemaField("Contacto__c", "STRING", mode="REQUIRED")]
            + [bigquery.SchemaField(c, "STRING") for c in COLUMNAS.values() if c != "Contacto__c"]
            + [bigquery.SchemaField("Archivo", "STRING"), bigquery.SchemaField("Fecha_cargue", "TIMESTAMP")])


def ya_cargados(client) -> set:
    from google.api_core.exceptions import NotFound
    try:
        client.get_table(TABLA_FALLECIDOS)
    except NotFound:
        return set()
    return {r.cli for r in client.query(f"SELECT DISTINCT Contacto__c AS cli FROM `{TABLA_FALLECIDOS}`").result()}


def cargar(client, ruta: str, prueba: bool = False) -> dict:
    """Agrega a la tabla los Contacto__c del Excel que no estaban. Devuelve {leidos, ya_estaban, nuevos}."""
    from google.cloud import bigquery
    filas = leer_excel(ruta)
    antes = ya_cargados(client)
    nuevos = [f for f in filas if f["Contacto__c"] not in antes]
    r = {"leidos": len(filas), "ya_estaban": len(filas) - len(nuevos), "nuevos": len(nuevos)}
    if prueba or not nuevos:
        return r
    ahora = datetime.now(timezone.utc).isoformat()
    archivo = os.path.basename(ruta)
    for f in nuevos:
        f.update(Archivo=archivo, Fecha_cargue=ahora)
    cfg = bigquery.LoadJobConfig(schema=esquema(), write_disposition="WRITE_APPEND", create_disposition="CREATE_IF_NEEDED")
    client.load_table_from_json(nuevos, TABLA_FALLECIDOS, job_config=cfg).result()
    return r


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args or args[0] not in ("cargar", "contar") or (args[0] == "cargar" and len(args) < 2):
        sys.exit(__doc__)
    from conexion_bigquery import get_bigquery_client
    client = get_bigquery_client()
    if args[0] == "contar":
        print(f"{TABLA_FALLECIDOS}: {len(ya_cargados(client))} clientes fallecidos")
        return
    prueba = "--prueba" in sys.argv
    from modo_prueba import es_copia_prueba
    if es_copia_prueba() and not prueba:
        sys.exit("Copia de prueba (WOLKVOX_COPIA_PRUEBA=1): no se escribe en BigQuery. Use --prueba para solo contar.")
    r = cargar(client, args[1], prueba=prueba)
    print(f"Excel: {r['leidos']} clientes · ya estaban {r['ya_estaban']} · "
          + (f"se agregarían {r['nuevos']} (--prueba, no se escribió)" if prueba else f"agregados {r['nuevos']}"))
    print(f"{TABLA_FALLECIDOS}: {len(ya_cargados(client))} clientes fallecidos")


if __name__ == "__main__":
    main()
