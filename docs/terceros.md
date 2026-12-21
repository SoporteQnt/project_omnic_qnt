# Repositorio de información de terceros

jcdelgadillo, 09/12/2026. Código: `terceros_bq.py`. Dataset BigQuery `capable-arbor-209819.Terceros`.

## Para qué

QNT pide a proveedores externos datos de sus clientes y no llevaba control, así que se repetían
cédulas (ejemplo: 996 cédulas consultadas en dos pedidos laborales, 26/06 y 14/07; 190 salieron
positivas las dos veces). El repositorio guarda cada pedido, cada cédula consultada con su resultado y
el dato que trajo el proveedor, para saber siempre qué se pidió, cuándo y a quién.

## Regla que no se rompe

**Nada se borra ni se reemplaza** (decisión de jcdelgadillo, 09/12/2026). Solo se agregan filas:
nunca DELETE, TRUNCATE, `WRITE_TRUNCATE`, `CREATE OR REPLACE` ni expiración de tablas o particiones.
Si un dato llega otra vez o se corrige, entra como fila nueva con su `carga_id` / `cargado`, y la
anterior se queda. La vigencia de cada dato (cuánto tiempo no se vuelve a pedir) se decide después,
cuando todo esté cargado.

## Tablas (`Terceros.Terceros_<nombre>`, `_Prueba` en la copia de prueba)

| Tabla | Una fila por | Para qué |
|---|---|---|
| Archivos | archivo original (Excel, PDF) | huella sha256, Drive / correo de donde vino, pedido y rol (ENVIADO, RECIBIDO, FOLIO) |
| Solicitudes | pedido a un proveedor | proveedor, orden, tipo de dato, quién pidió, fechas, cédulas enviadas / recibidas / positivas, estado |
| Consultas | pedido × cédula | resultado POSITIVO / NEGATIVO / FALLIDO / PENDIENTE y motivo; **tabla de control de repetidos** |
| Laboral | dato laboral | empleador, NIT, tipo de contrato, estado, último ingreso, deducciones, libranza |
| Demografico | dato demográfico | Registraduría, ADRES, EPS, régimen, tipo afiliado, nacimiento, sexo, alerta |
| Inmuebles | matrícula | matrícula, círculo, dirección, ciudad, PDF del folio |
| Contactos | teléfono / correo / dirección | tipo, valor, valor normalizado, fuentes, compartido con otras cédulas, usar |
| Crudo | fila de cada hoja de cada Excel | la fila completa en JSON, tal como vino: nada se pierde aunque no tenga columna limpia |

Llave del cliente en todas: `cedula` (solo dígitos, sin ceros a la izquierda) + `Contacto__c` cruzado
desde Salesforce. Trazabilidad en todas: `carga_id`, `cargado`, `archivo_id`, `hoja`, `fila`.

`python terceros_bq.py crear` crea el dataset y las tablas si faltan (no toca datos; columnas nuevas
del esquema se agregan, nunca se quitan).

## Fuentes (inventario del 09/12/2026)

Por ahora solo estas (decisión de jcdelgadillo):

- Drive «Bases Terceros» (dueña ssvaldes@, id `1omwyoitG1dPyBcYhVvEAztY4NGCLLA3M`): Enviados
  (ENV-001…004), Recibidos (entregas de la orden QNT-1140) y FOLIOS (PDF por fecha; nombres
  `C_<ced>_M_<matrícula>.pdf`, `<ced>_<número>.pdf`, `CC <ced> FOLIO n.pdf`, más `repetido_…`,
  `C_SINCEDULA_…`, `null_…`).
- 4 correos de Cocomunicaciones Digital reenviados por jbernal@ el 09/12: empleador e ingresos 22/06,
  26/06 y 14/07 (este pedido por jdmedina@) y demográficos EPS 21/09. Solo traen la respuesta, no la
  base enviada (`cedulas_enviadas` vacío, estado `SIN_BASE_ENVIADA`).

| Pedido | Proveedor | Tipo | Consultadas | Positivas |
|---|---|---|---|---|
| 22/06 | Cocomunicaciones | Laboral | 10.747 | 4.541 |
| 26/06 | Cocomunicaciones | Laboral | 13.303 | 5.210 |
| 14/07 | Cocomunicaciones | Laboral | 14.133 | 3.527 |
| 21/09 | Cocomunicaciones | Demográfico | 1.500 | 1.463 |
| ENV-001 19/11 | QNT-1140 | Inmuebles | 5.000 | 1.131 con inmueble (276 sin entregar) |
| ENV-002 19/11 | QNT-1140 | Demográfico + localización Jurídico | 1.575 | 886 entregadas |
| ENV-003 19/11 | QNT-1140 | Folios | 207 | 207 |
| ENV-004 24/11 | QNT-1140 | Inmuebles | 2.355 | sin entrega al 09/12 |
| CONSOLIDADO-EMPLEADORES | Por confirmar | Laboral | 2.265 | 1.481 (1.209 con empleador; 272 independiente/pensionado) |

CONSOLIDADO-EMPLEADORES (correo de ccarreno@ reenviado por jbernal@ el 09/12/2026): empleadores «que alguna vez
llegaron», usados en SMS del 16, 19 y 30/03/2026. Solo 4 coinciden con los pedidos de junio/julio: viene de un
pedido anterior que no tenemos; proveedor y fecha por confirmar (estado `ORIGEN_POR_CONFIRMAR`, `fecha_dato` vacía).

Costos: fuera del ejercicio por ahora (jcdelgadillo 09/12/2026).

## Fases

1. Tablas (hecho 09/12/2026).
2. Cargar lo que existe + informe de control (hecho 09/12/2026): `terceros_carga.py simular|subir|informe`.
   - `subir` solo agrega; un archivo ya cargado (misma sha256 en Archivos) se salta, así que repetirlo no duplica.
   - Cruce cédula → `Contacto__c` con `SalesForce.Contact.ID_Cliente__c` (~4 GB; se guarda el del día en
     `datos/terceros/`). Huellas de los PDF en `datos/terceros/huellas.json` (Drive baja cada PDF para leerlo).
   - Adjuntos de los correos en `datos/terceros/correos/` (gitignored).
   - Reglas de lectura: en laboral la fila sin cédula es otro empleador del cliente de arriba; la hoja «VUR1
     entrega» de la 2.ª entrega de ENV-001 repite la 1.ª (solo se toman sus 125 matrículas extra); los datos de
     contacto de los Excel laborales son del EMPLEADOR (columnas `*_empleador`), no del cliente.
   - `terceros_informe.py`: Excel en Descargas (Resumen, Repetidos, Cruces, Pendientes, Calidad) y vistas
     `Terceros_V_Solicitudes` (última versión de cada pedido) y `Terceros_V_Cedulas` (cédula × grupo).
   - Primera carga 09/12/2026: 9 pedidos, 51.090 consultas, 44.523 cédulas (todas menos 1 con Contacto__c).
3. Revisión antes de cada pedido nuevo (quién ya tiene ese dato y desde cuándo) + registro del pedido.
4. Usar los datos: contactos en Ciclo / mensajería / marcador; inmuebles y empleador en Jurídico.
