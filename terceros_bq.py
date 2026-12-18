"""Repositorio de información de clientes pedida a terceros (jcdelgadillo 09/12/2026).

QNT pide a proveedores externos datos de sus clientes (laboral: empleador e ingreso; demográfico:
Registraduría, ADRES, EPS; inmuebles: matrículas y folios; contactos: celulares, fijos, correos y
direcciones) y no llevaba control: se repetían clientes. Aquí queda TODO lo pedido y recibido, en el
dataset `Terceros` de BigQuery.

Regla que no se rompe: **nada se borra ni se reemplaza**. Las tablas solo reciben filas nuevas
(append); nunca DELETE, TRUNCATE, WRITE_TRUNCATE ni expiración. Si un dato llega otra vez o se corrige,
entra como fila nueva con su `carga_id` y su fecha, y la anterior se queda.

Tablas (todas llevan `carga_id` + `cargado` para saber de qué corrida salió cada fila):
- Archivos     una fila por archivo original (Excel, PDF) con su huella sha256 y dónde está.
- Solicitudes  una fila por pedido a un proveedor (qué, cuándo, quién, a quién, cuántas cédulas).
- Consultas    una fila por pedido × cédula: el resultado (POSITIVO / NEGATIVO / FALLIDO / PENDIENTE).
               Es la tabla de control: aquí se ven los repetidos.
- Laboral, Demografico, Inmuebles, Contactos   el dato que trajo el proveedor, en formato largo.
- Crudo        cada fila de cada hoja de cada Excel tal como vino (JSON), para no perder nada aunque
               una columna no tenga dónde ir en las tablas limpias.

Puro: sin Flask ni red al importar; el cliente de BigQuery entra como parámetro.
CLI: `python terceros_bq.py crear` (crea el dataset y las tablas si faltan; no toca datos).
"""

from google.cloud import bigquery

PROYECTO = "capable-arbor-209819"
DATASET = "Terceros"
UBICACION = "US"

T = bigquery.SchemaField

# Columnas comunes de trazabilidad: de qué carga, archivo, hoja y fila salió cada dato.
_TRAZA = [
    T("carga_id", "STRING", "REQUIRED", description="Corrida que subió la fila (uuid)."),
    T("cargado", "TIMESTAMP", "REQUIRED", description="Cuándo se subió la fila."),
    T("archivo_id", "STRING", description="sha256 del archivo original (Terceros_Archivos)."),
    T("hoja", "STRING", description="Hoja del Excel de donde salió."),
    T("fila", "INT64", description="Fila de la hoja (1 = primera fila de datos)."),
]
# Llave del cliente en cada tabla de datos.
_CLIENTE = [
    T("solicitud_id", "STRING", "REQUIRED", description="Pedido al que pertenece (Terceros_Solicitudes)."),
    T("cedula", "STRING", "REQUIRED", description="Documento normalizado: solo dígitos, sin ceros a la izquierda."),
    T("tipo_documento", "STRING", description="CC, NIT, CE… como vino."),
    T("Contacto__c", "STRING", description="Cliente de Salesforce cruzado por la cédula (vacío si no se encontró)."),
    T("fecha_dato", "DATE", description="Fecha en que el proveedor entregó el dato (vigencia)."),
]

ESQUEMAS = {
    "Archivos": [
        T("archivo_id", "STRING", "REQUIRED", description="sha256 del contenido."),
        T("nombre", "STRING", "REQUIRED"),
        T("tipo", "STRING", description="EXCEL | PDF | OTRO."),
        T("tamano_bytes", "INT64"),
        T("origen", "STRING", description="DRIVE | CORREO."),
        T("ruta", "STRING", description="Carpeta de Drive o asunto del correo."),
        T("drive_id", "STRING", description="Id del archivo en Drive, si está allí."),
        T("correo_id", "STRING", description="Id del mensaje de Gmail, si vino por correo."),
        T("correo_fecha", "TIMESTAMP"),
        T("solicitud_id", "STRING", description="Pedido al que pertenece (puede ir vacío: p. ej. un folio)."),
        T("rol", "STRING", description="ENVIADO (base que se mandó) | RECIBIDO (respuesta) | FOLIO."),
        T("cedula", "STRING", description="Cliente del folio PDF (sale del nombre del archivo)."),
        T("matricula", "STRING", description="Matrícula del folio PDF, si el nombre la trae."),
        T("fecha_archivo", "DATE", description="Fecha de entrega (correo o carpeta de Drive)."),
        T("carga_id", "STRING", "REQUIRED"),
        T("cargado", "TIMESTAMP", "REQUIRED"),
    ],
    "Solicitudes": [
        T("solicitud_id", "STRING", "REQUIRED", description="Ej. COCOM-20260626-LABORAL, QNT1140-ENV-001."),
        T("proveedor", "STRING", "REQUIRED"),
        T("orden_proveedor", "STRING", description="Número de orden del proveedor, si lo hay (QNT-1140)."),
        T("tipo_dato", "STRING", "REQUIRED", description="LABORAL | DEMOGRAFICO | INMUEBLES | FOLIOS | LOCALIZACION."),
        T("descripcion", "STRING"),
        T("solicitado_por", "STRING", description="Correo de quien pidió."),
        T("fecha_solicitud", "DATE", description="Cuándo se mandó el pedido."),
        T("fecha_entrega", "DATE", description="Última entrega recibida."),
        T("cedulas_enviadas", "INT64", description="Vacío si no se tiene la base enviada."),
        T("cedulas_recibidas", "INT64"),
        T("positivas", "INT64"),
        T("estado", "STRING", description="ABIERTA (faltan entregas) | ENTREGADA | SIN_BASE_ENVIADA."),
        T("observacion", "STRING"),
        T("carga_id", "STRING", "REQUIRED"),
        T("cargado", "TIMESTAMP", "REQUIRED"),
    ],
    "Consultas": [
        *_CLIENTE,
        T("tipo_dato", "STRING", "REQUIRED"),
        T("nombre", "STRING", description="Nombre como lo trae el archivo (limpio)."),
        T("enviada", "BOOL", description="La cédula estaba en la base que se mandó (vacío si no se tiene)."),
        T("resultado", "STRING", "REQUIRED", description="POSITIVO | NEGATIVO | FALLIDO | PENDIENTE."),
        T("motivo", "STRING", description="Por qué fue negativo o fallido, como lo dice el proveedor."),
        *_TRAZA,
    ],
    "Laboral": [
        *_CLIENTE,
        T("estado", "STRING", description="ACTIVO | NO ACTIVO…"),
        T("empleador", "STRING"),
        T("nit_empleador", "STRING"),
        T("tipo_contrato", "STRING", description="Empleado | Independiente | Pensionado…"),
        T("ultimo_ingreso", "NUMERIC"),
        T("deducciones_ley", "NUMERIC"),
        T("deduccion_libranza", "NUMERIC"),
        T("otras_deducciones", "NUMERIC"),
        T("correo_empleador", "STRING", description="Contacto del EMPLEADOR (no del cliente)."),
        T("telefono_empleador", "STRING"),
        T("direccion_empleador", "STRING"),
        T("ciudad_empleador", "STRING"),
        *_TRAZA,
    ],
    "Demografico": [
        *_CLIENTE,
        T("nombre", "STRING"),
        T("estado_registraduria", "STRING", description="VIVO | FALLECIDO…"),
        T("estado_adres", "STRING", description="ACTIVO | RETIRADO | AFILIADO FALLECIDO…"),
        T("eps", "STRING"),
        T("regimen", "STRING"),
        T("tipo_afiliado", "STRING", description="COTIZANTE | BENEFICIARIO…"),
        T("fecha_fin_afiliacion", "DATE"),
        T("fecha_nacimiento", "DATE"),
        T("sexo", "STRING"),
        T("departamento", "STRING"),
        T("municipio", "STRING"),
        T("alerta", "STRING", description="Alerta del proveedor (fallecido, cédula no existe…)."),
        *_TRAZA,
    ],
    "Inmuebles": [
        *_CLIENTE,
        T("matricula", "STRING", "REQUIRED", description="Matrícula inmobiliaria completa (círculo-número)."),
        T("circulo", "STRING", description="Oficina de registro (parte antes del guion)."),
        T("direccion", "STRING"),
        T("departamento", "STRING"),
        T("ciudad", "STRING"),
        T("folio_archivo_id", "STRING", description="PDF del folio en Terceros_Archivos, si llegó."),
        *_TRAZA,
    ],
    "Contactos": [
        *_CLIENTE,
        T("tipo", "STRING", "REQUIRED", description="CELULAR | FIJO | CORREO | DIRECCION."),
        T("valor", "STRING", "REQUIRED", description="Como vino."),
        T("valor_normalizado", "STRING", description="Teléfono solo dígitos / correo en minúscula."),
        T("ciudad", "STRING"),
        T("fuentes", "STRING", description="Fuentes que da el proveedor (Sura, MV, Claro…)."),
        T("compartido_con", "STRING", description="Otras cédulas con el mismo dato, según el proveedor."),
        T("usar", "BOOL", description="El proveedor lo marca como usable."),
        *_TRAZA,
    ],
    "Crudo": [
        T("archivo_id", "STRING", "REQUIRED"),
        T("hoja", "STRING", "REQUIRED"),
        T("fila", "INT64", "REQUIRED"),
        T("datos", "JSON", "REQUIRED", description="La fila completa, columna: valor, tal como vino."),
        T("carga_id", "STRING", "REQUIRED"),
        T("cargado", "TIMESTAMP", "REQUIRED"),
    ],
}

DESCRIPCIONES = {
    "Archivos": "Archivos originales recibidos o enviados a proveedores (huella sha256 y ubicación).",
    "Solicitudes": "Un pedido de información de clientes a un proveedor externo.",
    "Consultas": "Control: una fila por pedido y cédula con su resultado. Aquí se ven los repetidos.",
    "Laboral": "Empleador, contrato e ingreso reportados por el proveedor.",
    "Demografico": "Registraduría, ADRES/EPS y datos personales reportados por el proveedor.",
    "Inmuebles": "Matrículas inmobiliarias (VUR) y su folio.",
    "Contactos": "Celulares, fijos, correos y direcciones de todas las fuentes, uno por fila.",
    "Crudo": "Cada fila de cada hoja de cada Excel tal como vino del proveedor (JSON).",
}

CLUSTER = {
    "Consultas": ["cedula", "solicitud_id"],
    "Laboral": ["cedula"],
    "Demografico": ["cedula"],
    "Inmuebles": ["cedula"],
    "Contactos": ["cedula", "tipo"],
    "Crudo": ["archivo_id"],
    "Archivos": ["solicitud_id"],
    "Solicitudes": ["proveedor"],
}

AVISO = ("Repositorio de terceros (terceros_bq.py). Solo se agregan filas: nunca borrar, truncar "
         "ni reemplazar; los datos deben quedar para siempre como control.")


def _sufijo() -> str:
    try:
        from modo_prueba import es_copia_prueba
        return "_Prueba" if es_copia_prueba() else ""
    except Exception:
        return ""


def tabla(nombre: str) -> str:
    """Archivos | Solicitudes | Consultas | … → nombre completo (con _Prueba en la copia de prueba)."""
    return f"{PROYECTO}.{DATASET}.Terceros_{nombre}{_sufijo()}"


def asegurar(client) -> list:
    """Crea el dataset y las tablas que falten. Nunca borra ni cambia columnas; solo agrega las nuevas."""
    ds = bigquery.Dataset(f"{PROYECTO}.{DATASET}")
    ds.location = UBICACION
    ds.description = ("Información de clientes pedida a proveedores externos (laboral, demográfico, "
                      "inmuebles, contactos). " + AVISO)
    client.create_dataset(ds, exists_ok=True)
    hechas = []
    for nombre, esquema in ESQUEMAS.items():
        obj = bigquery.Table(tabla(nombre), schema=esquema)
        obj.clustering_fields = CLUSTER.get(nombre)
        obj.description = f"{DESCRIPCIONES[nombre]} {AVISO}"
        actual = client.create_table(obj, exists_ok=True)
        faltan = [f for f in esquema if f.name not in {c.name for c in actual.schema}]
        if faltan:
            actual.schema = [*actual.schema, *faltan]
            client.update_table(actual, ["schema"])
        hechas.append((tabla(nombre), len(actual.schema), actual.num_rows))
    return hechas


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2 or sys.argv[1] != "crear":
        print("Uso: python terceros_bq.py crear")
        sys.exit(1)
    from conexion_bigquery import get_bigquery_client
    for nombre, columnas, filas in asegurar(get_bigquery_client()):
        print(f"[OK] {nombre}: {columnas} columnas, {filas} filas")
