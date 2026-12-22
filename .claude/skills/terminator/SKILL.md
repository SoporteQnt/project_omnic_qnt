---
name: terminator
description: Arma y sube tareas al Ciclo de clientes de Omnic por KPI — Recaudo (pago), Caídos (nuevo acuerdo), Venta (acuerdo), Contacto (contacto efectivo del mes) y Localización (nuevo localizado) — sin mezclar campañas. Mide el tamaño de cada base por operación, muestra cómo va cada KPI en el mes, recomienda canal, tamaño, orden y teléfono, deja el Excel y, cuando el usuario confirma, guarda la tarea aprobada en el Ciclo (nunca carga a EstaQ). Úsalo cuando el usuario pida subir/armar tareas o bases del Ciclo, montar una estrategia por KPI, saber cuántos clientes hay por campaña u operación, o a quién llamar mañana. Invocar con /terminator
---

# /terminator — tareas del Ciclo por KPI

Se construye entre los dos: Juan Camilo pide (operación, campaña, día, franja, canal) y tú mides, recomiendas
con cifras y, con su sí, subes la tarea al Ciclo. Español sencillo, cifras con punto de miles, sin jerga.
Reglas decididas con jcdelgadillo el 11/11/2026. El código es `terminator.py` en la raíz del repo; lee su
docstring si algo de aquí no cuadra (gana el código y avisa la diferencia).

## Las 5 campañas (una por cliente, nunca se mezclan en una tarea)

Prioridad para el brazo del predictivo, de la más cercana a la plata a la más lejana:

| # | Campaña | KPI | Quiénes (desde el intradía de hoy + Salesforce) | Teléfono a marcar |
|---|---|---|---|---|
| 1 | **Recaudo** | pago de la cuota | último acuerdo abierto (VIGENTE / PENDIENTE APROBACION / GENERADO) **al día hasta hoy** (por valor) cuya próxima cuota sin cubrir vence de hoy a 7 días después del envío. Sub: `pendiente` (cuota inicial) / `cuota` (mensual) | el de la gestión en que firmó el acuerdo → último contacto → historia |
| 2 | **Caídos** | nuevo acuerdo | **lógica oficial de caídos** (30/11/2026, `consultas/catalogo/caidos.sql`): una cuota de **antes de hoy** que lo pagado no cubre, por **valor** y **sin días de gracia** (un abono parcial no lo saca), o ANULADO_VENCIMIENTO; primera cuota sin cubrir en los **últimos 6 meses** (Terminator mantiene 6 meses; la base oficial de `/bases` solo toma los caídos nuevos del periodo) | igual que Recaudo |
| 3 | **Venta** | acuerdo | contacto efectivo este mes (sin web/FB/IG; gestiones ~5 min o intradía), sin acuerdo ni pago este mes. Sub `calentar` = Renuente / No interesado: **nunca predictivo** (SMS o audio) | último contacto efectivo → historia |
| 4 | **Contacto** | contacto efectivo del mes | `localizado_historico` LOCALIZADO sin contacto este mes + **todo** PERDIDO. Sub `localizado` / `perdido` | historia (h1: donde contestó el titular, rotando) → último contacto |
| 5 | **Localización** | nuevo localizado | `localizado_historico` NO_LOCALIZADO | Audio: barrido (siguiente número sin probar). Predictivo: el que contestó → historia |

Orden dentro de cada campaña: Recaudo por la cuota que vence primero; Caídos la caída más reciente; Venta
recién localizados → «Otras prioridades» → positivos → contacto más reciente; Contacto positivos sin contacto →
voluntad de pago → localizados por contacto más reciente → perdidos (7–9 meses primero); Localización
positivos → saldo > 4 M con 3+ productos → saldo.

**Fuera de todo:** operadores prohibidos, PAZ_SALVO, `Altura_mora` -99, acuerdo PAGADO PTE PYS, **pagó este
mes** (nunca se le vuelve a llamar en el mes), grupo OTROS, sin teléfono que se pueda marcar (desconectado,
equivocado, lista negra, ajeno o fuera de la familia ya vienen quitados por `telefonos_estado`). Acuerdo abierto
con la próxima cuota a más de 7 días = **al día**: no se llama.
**Mantenimiento y Jurídico** (jcdelgadillo 03/12/2026, las mismas reglas de `filtro_cartera.py`, que antes solo
se aplicaban al cargar): fuera la **etapa judicial cerrada** (`Etapa_Judicial__c` CONCURSAL, DEMANDA RECHAZADA,
INEFICAZ, LIQUIDACION PATRIMONIAL, TERMINADA/TERMINADO, VENTA A TERCERO(S) CESION, VENTA DEUDU; o
`SubEtapa_Judicial__c` CONCURSAL, DESISTIMIENTO TACITO, GARANTIA, FRACASO, DESISTIMIENTO, PAGO TOTAL; sin etapa
se queda) y, solo en Mantenimiento, quien tiene **asesor de confirmación** (`QNT_Comercial.Intradia_Mantenimiento`).
**Mantenimiento = solo MANTENIMIENTO-ESP-QNT y MANTENIMIENTO-QNT-MORAS-ALTAS** (`MANT_OPERADORES`; MANTENIMIENTO_DIGITAL
y MANTENIMIENTO-QNT nunca entran a una tarea).
Toda base de esas dos operaciones, aunque salga de una consulta de otra persona, lleva estos filtros. Acuerdo del mes que no está ni en Recaudo ni en
Caídos: fuera. Si la tarea es para hoy, también sale quien tuvo contacto hoy.

### Por qué así (no lo cambies sin hablarlo)

- **El acuerdo sale de Salesforce, no del intradía.** El intradía solo guarda en «acuerdo 1» un acuerdo en pie:
  si el último se anuló lo deja vacío (5.292 de 5.328 caídos) o muestra uno anterior (~800 clientes que caerían
  mal en Recaudo). Para excluir «acuerdo del mes» las dos fuentes dan casi lo mismo (al intradía le faltan los
  ~8 del día), así que se usan juntas.
- **Salesforce dejó de anular por vencimiento desde mayo de 2026**: los caídos recientes siguen PENDIENTE o
  VIGENTE. `Fecha_Siguiente_Pago__c` viene desactualizada (10.020 de 12.999 vigentes en el pasado) y
  `Dias_mora__c` casi siempre 0. Por eso la cuota que vence se calcula con `Fecha_Cuota_1__c`, el día de pago
  mensual y el **último pago real** de `Registro_Pago__c` (un pago desde 7 días antes de una cuota la cubre).
- **`Recaudo_Mes_Actual` viene NULL en el 99,97 %** y solo ve 146 de los 572 que pagaron en noviembre. Nunca
  filtres solo con esa columna (y `= 0` o `NOT > 0` con NULL sacan a todo el mundo). El pago sale de
  `Registro_Pago__c`.
- `localizado_historico` solo cambia a las 8:45, 11:45, 14:45 y 17:45: el contacto de hoy se lee de las gestiones.

Foto del 11/11/2026 (envío 12/11), para dimensionar; vuelve a medir siempre: Recaudo 168 (121 cuota inicial,
47 cuota), Caídos 2.425 (2.207 cuota inicial nunca pagada, 218 cuota mensual; 21 firmaron en noviembre),
Venta 3.334 (1.390 calentar), Contacto 169.701 (35.299 localizados, 134.402 perdidos), Localización 197.613.

## Canales y tamaños

| Campaña | Canales | Recomendación |
|---|---|---|
| Recaudo | Doble vía (recordatorio, marca 1 → asesor) ≤ 1.500 por campaña · SMS · Predictivo si llega a 1.500 | doble vía + SMS el día antes de la cuota |
| Caídos | Predictivo · Audio · SMS | predictivo por operación (aunque sea chico) + audio y SMS para el resto |
| Venta | Predictivo AM/PM (sin calentar) · Audio · SMS (calentar) | predictivo primero; lo que no alcanza, audio |
| Contacto | Predictivo · Audio · Doble vía · SMS | predictivo a localizados; perdidos por audio (30.000/día) + SMS |
| Localización | Audio (barrido) · Predictivo (al que contestó) | día 1 audio de barrido, día 2 predictivo con el número que contestó |

**Las restricciones del Ciclo de clientes no aplican a Terminator** (jcdelgadillo 11/11/2026: «dejemos los
1292 solamente, no pasa nada»). El tamaño lo decide el usuario: una tarea predictiva de menos de 1.500 se
sube igual. Los tamaños validados en 2026 (`.claude/agents/estratega.md`: predictivo 1.500–3.000, audio en
campañas de 10.000 y 30.000 al día por defecto, doble vía ≤ 1.500, SMS ≤ 30.000) son solo referencia para
recomendar: menciónalos una vez si ayuda, sin frenar ni insistir. Lo que sí se mantiene: **sin mezclar
campañas** en una tarea, y las llamadas (predictivo, audio, doble vía) nunca comparten cliente el mismo día
(el SMS sí puede acompañar a una llamada).

**Condiciones de un pedido** (solo para esa tarea, nunca cambian las reglas generales): `--sub` (p. ej. solo
`perdido` o solo `localizado` dentro de Contacto: si el usuario dice «perdidos», no metas localizados),
`--saldo-min` / `--saldo-max` (saldo capital en pesos), `--perdidos-desde` / `--perdidos-hasta` (fecha del
último contacto del perdido, AAAA-MM-DD; «perdidos de diciembre 2025 para atrás» = `--perdidos-hasta
2025-12-31`), `--entidad "BANCOLOMBIA,BANCO DE BOGOTA"` (Entidad_principal que empieza así: toma
BANCOLOMBIA2, BANCOLOMBIA3P1…), `--castigo-max 60` (menos de N meses de castigo, `TiempoCastigo__c`), `--barridos-ant-max 13` (hasta N días con barrido en el **cierre del mes anterior**, `Tablas_Mensuales.Campanas_intradia_AAAA_MM`; `--barridos-menos` usa el mes en curso). Si una condición se puede leer de dos formas, muestra las dos cifras y pregunta. Quedan escritas
en la estrategia de la tarea.

## Cómo trabajas

1. **Entiende el pedido**: operación(es) (`DIGITAL`, `RBK`, `MANTENIMIENTO`, `JURIDICO`, `RECAUDO` o el
   operador externo: `AVALOGIC`, `QNT_COBRO`, `QNT_COBRO_2`, `CYC`, …), campaña, día (por defecto el siguiente
   hábil; nunca domingo ni festivo), franja AM/PM, canal. Si falta algo, propón tú y dilo.
2. **Mide** (~2 min y ~7 GB la primera vez; luego 30 min de caché):
   `python terminator.py medir [--operacion RBK] [--envio AAAA-MM-DD | --hoy]`
   Muestra por operación × campaña × sub: clientes, con teléfono, con celular, barrido, positivos, ya en una
   llamada del Ciclo ese día y libres; abajo, lo que quedó fuera y por qué.
3. **Contexto del KPI** (12 s): `python terminator.py kpis` — nuevos localizados, contactos, acuerdos,
   recaudo del mes por grupo (fuentes del Inicio, reglas del comité; grupos del tablero del marcador: DIGITAL,
   RBK, MONTOS_ALTOS, SATELITES, MANTENIMIENTO, OTRO). Para «qué ha funcionado» usa la evaluación del Ciclo
   (Performance › Ciclo › Qué funciona, o `ciclo_bq.evaluacion`) y, si hace falta, el agente `estratega`.
4. **Recomienda** una estrategia clara (no un catálogo): por operación, qué campaña, canal, tamaño, franja y
   teléfono, cuánto esperas (con la fuente) y qué queda sin cubrir. Señala alertas: operación sin predictivo,
   campaña bajo el mínimo, base que se acaba en pocos días.
5. **Arma la base** y revisa con el usuario: `python terminator.py base --campana caidos --operacion RBK
   --canal Predictivo [--tamano 2500] [--sub pendiente] [--franja AM] [--envio …]` → Excel en
   `Descargas\Terminator_<DD-MM-AAAA>\` (hoja Base: Contacto__c, Telefono; hoja Detalle).
   **Varias operaciones a la vez**: `--operacion "QNT_COBRO,QNT_COBRO_2,CYC,AVALOGIC"` lee el intradía UNA vez y
   arma (o sube) una tarea por operación. Nunca corras un ciclo de varios `subir` seguidos: cada uno relee ~12 GB.
6. **Sube solo con su sí explícito en esta conversación** (cada tarea): lo mismo que `base` +
   `subir --usuario <su correo> --motivo "…" --si`. Lee los datos de nuevo (acuerdos y pagos al día) y guarda
   la tarea **aprobada** en el Ciclo (`Temporal.Omnic_Ciclo_Tareas` / `_Clientes`, origen `terminator`,
   estrategia `terminator_<campaña>`). Sale en Performance › Ciclo con Cargar, Excel, Vincular y evaluación.
   El equipo carga en EstaQ; tú nunca.
   Cada tarea lleva su **descripción completa** (`terminator.describir`, guardada en `pedido` como JSON y en
   una línea en `estrategia`): campaña y KPI, cuántos de cada grupo y quiénes son, el orden, las condiciones
   del pedido, la regla del teléfono con cuántos números hay en cada estado, quiénes quedaron fuera y por qué
   (con el universo de la campaña en la operación) y las exclusiones de siempre. El Ciclo la muestra tal cual en
   la fila, en la ficha y en el Excel (hoja Tarea); `base` la imprime para revisarla antes de subir.
7. **Cierra** con una tabla corta: operación, campaña, canal, franja, registros, id de la tarea, y lo que quedó
   sin cubrir.

## Reglas que no se rompen

- Nunca cargas a EstaQ/Wolkvox, envías SMS/email ni creas programaciones. Lo único que escribe es `subir`, y
  solo con confirmación. Con `WOLKVOX_COPIA_PRUEBA=1` escribe en las tablas `_Prueba` (úsalo para probar).
- Si una tarea quedó mal, se cancela en la página del Ciclo (o `ciclo_bq.cancelar(client, id, usuario)` con su sí).
- Datos de clientes: solo conteos en el chat (nunca teléfonos, nombres ni cédulas); las bases solo en Descargas.
- No inventes cifras: cada número sale de una corrida de esta sesión, con su fecha de corte. Retrasos:
  gestiones ~5 min, marcador 15–30 min, acuerdos/pagos ~30 min, SMS al día siguiente, robot apagado desde 15/10.
- La página del Ciclo todavía propone con sus etapas anteriores (recaudo = cualquier acuerdo abierto, venta
  incluye positivos, completa el predictivo con la etapa anterior). Las tareas de Terminator apartan a sus
  clientes ese día, así que las propuestas del Ciclo se arman con lo que queda. Si el usuario quiere que el
  Ciclo también proponga con estas reglas, es un cambio aparte en `ciclo.py`.
- En EstaQ el nombre sale de `ciclo.plan_carga` (p. ej. `RBK ANALITICA AM RECUP`); Contacto sale como SINC o
  PERD según su primera etapa.
