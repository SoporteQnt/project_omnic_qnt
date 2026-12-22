# Los 5 teléfonos del intradía (jcdelgadillo, desde 23/11/2026)

Proyecto para decidir qué 5 teléfonos de cada cliente muestra `Campanas.Campanas_intradia`
(`Telefono_1..3`, `Tel_Prioridad_4/5`). Todo lo de aquí es lectura de BigQuery; no se cambió ninguna tabla.

## Punto de partida: cómo se arman hoy (23/11/2026)

Las corre `it@qnt.com.co` como consultas programadas (no Omnic). Hora Colombia.

| Paso | Tabla | Cuándo | Qué hace |
|---|---|---|---|
| 1 | `Motor_Localizacion.Telefonos_Familia_2` | Se rehace sábados 16:00; UPDATE diario 20:00 (solo pone prioridad 0 si Salesforce la puso en 0 o si entró a tutela) | `SalesForce.ContactLocation__c` + 4 respaldos; depura, solo celular 30x–35x y fijo 60x; días con contacto del titular (toda la historia desde 2019), último contacto, barridos, prioridad, lista negra |
| 2 | `Motor_Localizacion.Telefonos_orden_2` | Lun–vie 18:20 | Orden: 1 días con contacto (histórico), 2 último contacto (dentro del indicador de perdido), 3 prioridad Salesforce, 4 celular, 5 menos barridos, 6 más nuevo, 7 clics SMS, 8 equivocados. Quita prioridad < 1 y tutelas |
| 3 | `Motor_Localizacion.Telefonos_top3` | Lun–vie 18:30 | Puestos 1–3 → `Telefono_1..3` |
| 4 | `Campanas.Campanas_intradia` | Cada hora a los :45 | Lee top3. `Tel_Prioridad_4/5` = último celular con prioridad 4 / 5 de `MySql.qnt_Ubicaciones`, sin filtros |

Fallas encontradas:
- `NUMERO_EQUIVOCADOS` = 0 en los 6,8 M teléfonos: busca `'Equivocado'` en `Operacion_Analitica.GestionesTitular`, que solo tiene gestiones del titular.
- El criterio 1 suma días de contacto de toda la historia: 67 % de los Telefono_1 equivocados quedaron de primeros por un contacto viejo.
- Datos de contacto semanales (sábado); top3 no corre sábados ni festivos.
- Tablas congeladas en la cadena: `Temporal.Telefonos_orden_temporal` (25/08/2026, `Antiguedad_telefono`), `Tablas_Reporteria.Contacto_Prioridad` (2024, `Prioritario`).

Peso (527.678 clientes, contra `Omnic_Telefonos_Estado` del 23/11): Telefono_1 equivocado 84.071 (16 %), no marcable 89.514 (17 %; en LOCALIZADOS 22 %); 153.410 clientes (29 %) tienen un teléfono marcable mejor que el Telefono_1.
Gestiones de llamada a teléfonos ya equivocados antes del día: 38 % abr, 43 % jun, 36 % oct, 28 % nov (contacto ahí ~3 % vs ~18 % en teléfonos con contacto previo). La caída abr→oct (60,8 k → 39,9 k contactos) es de volumen (gestiones a teléfonos buenos 260 k → 172 k), no de calidad del teléfono.

## Plan

1. **Fase 1 — Dudar de todo:** la vida de un teléfono desde que entra a la base hasta que queda como contacto / equivocado / etc.
2. **Fase 2 — Mejorar el modelo de teléfono de Omnic** (`modelo_telefono.py`, `telefonos_estado.py`) con lo de la fase 1; debe ganar al modelo actual, a la regla de estados y al top3 del intradía.
3. **Fase 3 — Los 5 teléfonos:** inventario de quién usa cada columna, significado de cada puesto, reglas fijas, simulación oct–nov, piloto con control.
4. **Fase 4 — Documento de paso a producción:** quién lo corre (Omnic publica tabla vs `it@` cambia su cadena), cambios, horario, validaciones, monitoreo, vuelta atrás, aviso.

## Fase 1 — Resultados

Ventana: llamadas del 03 al 21/11/2026 salvo que se diga otra cosa. ✅ confirmado · ❌ falso · ⚠️ a medias · ⏳ pendiente.

### A. De dónde sale el número
- ✅ **A1 La familia tiene todos los números del CRM.** De 1,99 M teléfonos de `qnt_Ubicaciones` de los clientes del intradía solo 3.103 no están en la familia (46 registrados desde octubre). La familia tiene 4,2 M (incluye los respaldos viejos).
- ⚠️ **A2 Qué es la prioridad 0–5.**
  - La ponen procesos automáticos, no los asesores: entre 74 y 99 % de las últimas modificaciones de cada prioridad las hicieron 3 usuarios y casi nunca hay `User_RBK__c`. La regla exacta no está en los datos: hay que preguntarla al equipo de datos.
  - 0 = desactivado (619 k, todos modificados después de creados). 1,9 = solo celulares (199 k). 2 = el valor por defecto (6,7 M). 4 y 5 (715 k y 833 k) tienen más números dados por el cliente (15 % y 24 %), pero la mayoría siguen siendo de buró o banco.
  - `ContactLocation__c` guarda versiones (37 M filas para 9,4 M números, desde 06/2019): se puede saber qué prioridad tenía un número en cualquier fecha.
  - **Con la prioridad de hoy hay fuga de información:** números que pasaron de 1–3 a 4/5 después de la gestión dieron 25–27 % de contacto. La sube el proceso porque hubo contacto.
  - **Con la prioridad que tenía antes del día (sin fuga), 4 y 5 siguen siendo una señal fuerte:** gestiones sep–nov con prioridad 4 antes → 17 % de contacto (37,9 % si la conservó, 11,4 % si después bajó); prioridad 5 antes → 21 % (41,6 % / 13,1 %); prioridad 1–3 antes → ~3,1 %.
  - `modelo_telefono.py` no usa la prioridad; `telefonos_estado` solo para desempatar. En la fase 2 hay que probarla en el momento (versión anterior al día), nunca la de hoy.
- ⚠️ **A3 Números fuera de la familia (inbound, WhatsApp, landing; pagos no traen teléfono).** Clientes del intradía, desde 01/2025:
  - Inbound: 14.790 pares cliente × número; 2.727 no están en la familia (2.528 clientes), y 356 de esos son de la familia de otro cliente. WhatsApp: 157 de 73.402. Landing: 14 de 8.213.
  - Los de fuera de la familia nunca se marcan: el asesor escoge el número de la lista de Salesforce, y en las gestiones de llamada sep–nov no aparece ninguno de fuera (< 300).
  - Dentro de la familia, que el número haya llamado al inbound no dice nada más (1,63 % sin contacto previo, igual que un número cualquiera): el inbound identifica al cliente por ese mismo número. WhatsApp o landing desde el número sí ayuda: 2,93 % sin contacto previo (1,8×); con inbound y WhatsApp/landing, 4,44 %.
  - Oportunidad pequeña: unos 2.500 clientes con un número desde el que llamaron y que nunca se les marca.
- ⚠️ **A4 Teléfonos compartidos entre clientes.** En la familia, 521.159 de 5,72 M teléfonos (9 %) están en 2 o más clientes y 38.697 en 5 o más. En el intradía el Telefono_1 es compartido para 40.570 clientes (7,7 %; con 5+ solo 650) y 153.307 de los T1–T3. Gestiones de llamada sep–nov:

  | Número | Historia | Gestiones | Contacto | Equivocado |
  |---|---|--:|--:|--:|
  | Solo de este cliente | Este cliente contestó antes | 472.090 | 8,39 % | 5,6 % |
  | Solo de este cliente | Nadie contestó | 308.182 | 1,82 % | 14,7 % |
  | En 2 clientes | Este cliente contestó antes | 43.023 | 7,82 % | 6,0 % |
  | En 2 clientes | **Otro cliente contestó como titular** («ajeno») | 2.948 | 1,97 % | 17,9 % |
  | En 2 clientes | Nadie contestó | 25.936 | 1,70 % | 16,3 % |

  - Compartido no es malo en sí: si este cliente ya contestó ahí, rinde igual que uno propio (7,8 % vs 8,4 %).
  - «Ajeno» (otro cliente fue titular ahí) da lo mismo que cualquier número de la familia que nunca contestó (1,97 % vs 1,7–1,8 %), con algo más de equivocado. Los datos no muestran que sea peor; sacarlo (regla del 09/11) se justifica más por no llamar a un deudor por la deuda de otro (habeas data) que por el contacto. Son pocos (2.948 gestiones en tres meses).
  - Los de 5+ clientes casi no se gestionan (< 500): parecen conmutadores, oficinas o datos de relleno; revisar en la fase 2.

### B. El marcador
- ❌ **B1 «Con dos teléfonos en el registro no se sabe cuál contestó»** (supuesto de `modelo_telefono.py`). El nombre del audio (`PREDICTIVO-<cliente>-<tel>-<fecha>-<ext>-<epoch>.<seq>.WAV`) trae el número que sonó: en 56.845 llamadas transferidas de registros con 2 teléfonos, 30.095 fueron del Telefono1, 21.662 del Telefono2 y 5.237 de otro. En registros de un teléfono coincide en 132.359 de 137.321. Esas llamadas se pueden usar para entrenar. (Solo vale para llamadas transferidas, que son las que tienen audio.)
- ⚠️ **B2 ¿Acierta el marcador con su resultado?** Solo las transferidas tienen grabación, así que se midió con la marcación siguiente del mismo número: registros predictivos de un teléfono, sep–21/11/2026, historia desde 12/2024, contacto = gestión «CLIENTE CONTACTADO» de llamada ese día en ese número.

  | Resultado anterior | Marcaciones | Contesta | Buzón | No contesta | Desconectado | Contacto |
  |---|--:|--:|--:|--:|--:|--:|
  | Contesta | 459.735 | 49,6 % | 21,6 % | 25,9 % | 1,2 % | 3,45 % |
  | Contestada sin procesar | 65.665 | 43,2 % | 22,5 % | 26,2 % | 1,3 % | 2,81 % |
  | Buzón | 531.553 | 20,8 % | 52,8 % | 23,7 % | 1,7 % | 1,28 % |
  | No contesta | 667.860 | 18,3 % | 17,5 % | 58,9 % | 4,3 % | 1,18 % |
  | Desconectado | 62.510 | 10,3 % | 12,3 % | 49,6 % | 27,3 % | 0,48 % |
  | Primera vez | 38.546 | 28,6 % | 23,2 % | 42,9 % | 4,2 % | 0,17 % |

  - «Desconectado» es ruidoso: la vez siguiente solo el 27 % vuelve a salir desconectado y el 72 % timbra, cae a buzón o contesta. Aun así el contacto queda en un tercio (0,48 %). En la mezcla con IVR, 76 % de los desconectados tenían antes un contestó o buzón (28 % en los 30 días previos).
  - ✅ «Contestada sin procesar» se porta casi como «contesta» (2,81 % vs 3,45 %): bien que cuente como contestó.
  - ❌ «Buzón es mejor que no contesta» (orden 4 vs 6 en `telefonos_estado`): dan casi lo mismo (1,28 % vs 1,18 %).
  - ⚠️ «Sin probar» va antes que «no contesta» en `telefonos_estado`, pero un número marcado por primera vez da 0,17 %. Ojo: pueden ser sobre todo clientes nuevos (satélites, bases nuevas); hay que separarlo en la fase 2.
  - Con las transcripciones (solo transferidas ≥ 30 s): ~2 % son máquina u operador (ver C2).

### C. El asesor
- ✅ **C1 El teléfono de la gestión es el que sonó.** Llamada transferida (hora = epoch del audio) cruzada con la primera gestión del cliente entre −2 y +40 min: igual al del audio en 90.524 de 97.872 (92 %) en registros de un teléfono y 39.615 de 40.692 (97 %) en los de dos; contactos con teléfono distinto solo 165. Mediana 51–55 s entre la llamada y la gestión.
- ❌ **C2 «Transferida al asesor = contestó una persona».** De 194.166 transferidas: 113.886 (59 %) quedaron «NO CONTESTA», 55.602 (29 %) sin gestión, 8.591 equivocado, 5.245 cliente contactado (2,7 %), 3.308 tercero. Lo que se oye en las «NO CONTESTA» transcritas (22.853; solo hay transcripción con ≥ 30 s): casi nada 10.497 (aló, aló… «finalizo por falta de comunicación»: contestó alguien y el audio no pasó), otro 9.153 (conmutadores, ruido, Whisper inventando), conversación de cobranza 2.341 (~10 %), no es el titular 509, máquina 353. `telefonos_estado` y el modelo cuentan toda transferida como «contesta» (estado 3).
- ⚠️ **C3 Llamadas sin gestión:** 29 % de las transferidas. De las 8.499 transcritas, 1.003 (12 %) son conversación de cobranza: contactos que nunca quedaron registrados.
- ⚠️ **C4 Tipificación:** de las 2.217 «EQUIVOCADO» transcritas, en 917 la persona dice que no es el titular; 191 parecen conversación de cobranza. De las «CLIENTE CONTACTADO», 24 de 2.545 dicen que no es el titular.
- ⚠️ **C5 Contacto por WhatsApp o landing cuenta como contacto del teléfono:** 17.553 de 277.186 teléfonos con contacto (24 meses) lo tienen solo por WhatsApp o landing, nunca por llamada.
- Asistentes que filtran llamadas («soy una asistente de IA que graba esta llamada…»): < 1 % de lo transcrito (sesgado: solo llamadas ≥ 30 s).

### D. Cómo queda marcado
Gestiones de llamada (`MARCADOR AUTOMATICO`, `LLAMADA OUTBOUND`) sep–nov, historia del número antes del día. Referencia: número nunca gestionado 3,9 %; con contacto y sin equivocado 12,0–12,6 %; gestionado sin contacto ni tercero 1,8 %.
- ⚠️ **D1 Un equivocado no siempre basta.**
  - Equivocado y nunca contacto: 0,4–1,7 % → bien excluido.
  - Equivocado seguido de contacto: 8–12,7 % → bien que se marque (la regla ya lo hace).
  - **Contacto del titular y después 1–2 equivocados (sin contacto después): 4,1–7,5 %, más que un número nuevo (3,9 %).** Hoy `telefonos_estado` los deja como «equivocado» y no se marcan. Con 3 o más equivocados baja a 2,6–3,3 %.
  - Se gastaron 126 k gestiones en «3+ equivocados con contacto antes» (~2,8 %): son los Telefono_1 que gana el contacto viejo.
- ❌ **D4 «Tercero» es el segundo mejor estado.** Un número con solo terceros da 2,5 % de contacto, menos que uno nunca gestionado (3,9 %). Con contacto y luego tercero: 7,0 %.
- ❌ **D2 Desconectado: 3 seguidos y 6 meses de vigencia** (`DESCONECTADO_SEGUIDOS`, `VENCE_DESCONECTADO_MESES`). Mismo universo que B2. Referencia: número nunca desconectado 1,43 % de contacto por marcación.

  | Desconectados seguidos antes | Hace cuánto el último | Marcaciones | Contesta | Desconectado otra vez | Contacto |
  |---|---|--:|--:|--:|--:|
  | 0 (nunca) | — | 703.880 | 29,4 % | 2,1 % | 1,43 % |
  | 0 (hubo, luego vivo) | < 1 m / 1–6 m / > 6 m | 150.833 / 420.543 / 488.088 | 21–30 % | 1,8–7,6 % | 1,75 / 1,93 / 2,39 % |
  | 1 | < 1 m | 34.745 | 12,8 % | 25,2 % | 0,79 % |
  | 1 | > 1 m | 9.554 | 9–10 % | 14–16 % | 0,04–0,08 % |
  | 2 | < 1 m | 7.954 | 6,8 % | 39,1 % | 0,14 % |
  | 2 | > 1 m | 2.370 | 8–9 % | 17–20 % | 0,0–0,06 % |
  | 3+ | < 1 m / 1–6 m / > 6 m | 6.352 / 1.097 / 453 | 4–7 % | 22–47 % | 0,13 / 0,09 / 0,0 % |

  - Con 2 seguidos el contacto ya es una décima parte (0,14 %). La regla de 3 deja marcar esos números.
  - Un solo desconectado reciente deja la mitad (0,79 %). Si el último resultado es un desconectado de hace más de un mes, ~0,05 %.
  - La vigencia de 6 meses no se sostiene: pasados 6 meses siguen sin contacto (0 de 453 y 0 de 607; con la tasa normal se esperarían ~6 y ~9). Solo vuelve a valer si el número sale vivo después (1,75–2,39 %).
  - El desconectado que después contestó o cayó a buzón está bien que se vuelva a marcar.
  - Costo: cada lectura del marcador desde 12/2024 son ~12 GB (con la columna `audio`, más). Leer una sola vez y agregar todo en la misma consulta.
- ❌ **D3 «Un contacto viejo ya no vale: el número se reasigna».** Gestiones de llamada sep–nov en números con contacto previo del titular y sin equivocado posterior (historia desde 06/2024). Referencia: nunca contacto 2,46 % de contacto y 9,7 % de equivocado.

  | Último contacto del titular | Gestiones | Contacto (1 / 2–3 / 4+ contactos antes) | Equivocado |
  |---|--:|--:|--:|
  | < 1 mes | 146.137 | 10,8 / 12,8 / 17,0 % | 2,9–6,9 % |
  | 1–3 meses | 86.664 | 6,2 / 6,4 / 7,8 % | 3,0–5,1 % |
  | 3–6 meses | 53.717 | 4,9 / 6,2 / 7,4 % | 3,1–5,3 % |
  | 6–12 meses | 23.874 | 4,5 / 5,8 / 7,6 % | 2,8–4,5 % |
  | 12–24 meses | 12.263 | 4,7 / 6,2 / 9,7 % | 3,2–5,5 % |
  | > 24 meses | 3.946 | 4,4 / 6,6 % | 3,6–3,7 % |

  - El equivocado casi no sube con el tiempo (3–5,5 %): no hay señal fuerte de reasignación por antigüedad. Un número con contacto de hace 2 años sigue rindiendo casi el doble que uno sin contacto.
  - Lo que cae con el tiempo es el contacto (de 11–17 % a 4–8 %): es el cliente que se enfría, no el número que cambia de dueño.
  - La reasignación se ve en los equivocados que llegan después del contacto (D1). El problema del Telefono_1 no es que el contacto sea viejo, sino que se ignoran los equivocados posteriores.
  - Más contactos antes = mejor número (4+ siempre arriba).
- ⚠️ **D5 Cuánto tarda cada dato en llegar** (corridas de las últimas 24 h al 23/11/2026 12:58, hora Colombia):

  | Fuente | Cada cuánto llega | Atraso medido |
  |---|---|---|
  | `MySql.qnt_GestionOportunidad` | MERGE cada 15 min, todo el día | 12 min |
  | `SalesForce.Campanas_Marcador` | Cada 15 min desde las 08:05 (DELETE + carga) | ~10 min |
  | `MySql.qnt_Ubicaciones` | Cada ~30 min | 40 min |
  | `SalesForce.Gestion_Oportunidad__c`, `ContactLocation__c` | Cada hora a los :15 desde las 04:15 (`it@`) | ~1 h |
  | `QNT_Comercial.inbound_qnt` | Durante el día | ~30 min |
  | `Temporal.Omnic_Telefonos_Estado` / `_Cliente` (Omnic) | 1 vez al día, 05:30 | Lo del día entra al otro día |
  | `Motor_Localizacion.Telefonos_Familia_2` | Se rehace el sábado | Hasta 7 días |
  | `Motor_Localizacion.Telefonos_top3` | Lun–vie 18:30 | Hasta 3 días (lunes festivo) |
  | `Campanas.Campanas_intradia` | Cada hora a los :45 | Lo que traiga el top3 |

  - Las fuentes llegan frescas (10–60 min). El cuello de botella es la cadena del intradía: familia semanal → top3 lunes a viernes. Hoy lunes el intradía usa números escogidos con contactos de hasta la semana pasada.
  - Calcular desde MySql y el marcador (no desde la familia) permite un cálculo diario antes de las 06:00, también sábados, y si sirve un repaso al mediodía para la base de la tarde.

## Cierre de la fase 1 (23/11/2026)

Unos 125 GB leídos en total. Ninguna tabla cambiada.

**Se confirma (se puede construir encima):**
- El teléfono de la gestión es el que sonó (C1): la historia por número se puede armar con las gestiones.
- La familia tiene todos los números del CRM (A1).
- «Contestada sin procesar» vale como «contesta» (B2).

**Reglas que cambian en la fase 2 (`telefonos_estado.py`, `modelo_telefono.py`):**

| # | Hoy | Debe ser | Por qué |
|---|---|---|---|
| 1 | Equivocado sin contacto posterior = no marcar | Nunca contacto + ≥ 1 equivocado = no marcar. **Contacto antes + 1–2 equivocados = marcable con puntaje bajo.** 3+ equivocados = no marcar | D1: 4,1–7,5 % vs 3,9 % de un número nuevo; con 3+, 2,6–3,3 % |
| 2 | Desconectado = 3 seguidos, vence a los 6 meses | **2 seguidos = no marcar. No vence**; solo vuelve si después contesta o cae a buzón. Un desconectado como último resultado de hace > 1 mes = al final | D2: 2 seguidos 0,14 %; pasados 6 meses 0 de 1.060 |
| 3 | Transferida al asesor = «contesta» (estado 3) | Separar la transferida con gestión de contacto de la transferida «NO CONTESTA» o sin gestión: la segunda es señal débil | C2: 59 % de las transferidas quedan «NO CONTESTA» y 29 % sin gestión |
| 4 | Tercero = 2.º mejor estado | Solo tercero: debajo de un número sin probar. Contacto y luego tercero: se mantiene arriba | D4: 2,5 % vs 3,9 %; contacto + tercero 7,0 % |
| 5 | Buzón (4) por encima de no contesta (6) | Mismo nivel | B2: 1,28 % vs 1,18 % |
| 6 | Sin probar (5) por encima de no contesta | No darlo por bueno: separar por tipo de cliente (nuevo vs de siempre) antes de ordenar | B2: primera marcación 0,17 % (posible efecto de clientes nuevos) |
| 7 | Contacto: el más reciente gana | Recencia y número de contactos como variables; sin fecha de vencimiento | D3: con 2 años sigue ~2× un número sin contacto; 4+ contactos siempre arriba |
| 8 | Prioridad solo para desempatar; el modelo no la usa | **Prioridad 4/5 en el momento** (versión de `ContactLocation__c` anterior al día) como variable | A2: 17–21 % vs ~3 %. Nunca la de hoy (fuga) |
| 9 | Registros de 2 teléfonos fuera del entrenamiento | Usar el número del audio en las transferidas | B1: 21.662 transferidas fueron al Telefono2 |
| 10 | Contacto por WhatsApp o landing = contacto del número | Variable aparte («el cliente usa este número»), no contacto por llamada | C5: 6 % de los números «con contacto»; WhatsApp/landing sin contacto previo 2,93 % (1,8×) |
| 11 | Ajeno = no marcar | Se mantiene, por habeas data (no por contacto). Revisar números en 5+ clientes | A4: ajeno 1,97 % ≈ número sin contacto |
| 12 | Solo números de la familia | Agregar los números desde los que el cliente llamó al inbound | A3: ~2.500 clientes; oportunidad pequeña |
| 13 | Cadena semanal + lun–vie | Cálculo diario antes de las 06:00, también sábados | D5 |

**Fuera del alcance del teléfono, para operaciones (con Comercial y EstaQ):**
- 59 % de las llamadas que pasan a un asesor quedan «NO CONTESTA»: en las grabaciones casi siempre es «aló, aló…» sin respuesta (audio que no pasa, contestadoras, asistentes que filtran). Es un problema de telefonía o de la detección de máquinas del marcador.
- 29 % de las transferidas no tienen gestión, y en las transcritas el 12 % era una conversación de cobranza: contactos que nunca se registraron.
- Tipificación: de las «EQUIVOCADO» transcritas, en 191 de 2.217 hubo conversación de cobranza; varias «NO CONTESTA» son conversaciones.

**Límites de lo medido:** solo hay grabación de las llamadas transferidas, y transcripción solo de las ≥ 30 s de 4–5 skills desde octubre; el contacto se midió con gestiones de asesor; las comparaciones son por historia del número, no experimentos (sesgo de selección posible, sobre todo en 6 y 12).

## Fase 2 — Resultados (23/11/2026, rama `jc/telefonos-v2`)

`modelo_telefono_v2.py` (CLI `estimar` / `entrenar` / `evaluar --datos`): no toca producción, guarda en `modelos/modelo_telefono_v2.json`.
Datos: registros predictivos de un teléfono del 13/10 al 21/11/2026, muestra 30 % por cliente-día (272.427 filas, 1,51 % de contacto con el titular ese día en ese número); prueba fuera de tiempo 15–21/11 (41.543 filas). Una lectura de 20,3 GB.

Variables nuevas (fase 1): contacto por WhatsApp/landing aparte, transferida sin contacto, equivocados después del último contacto, desconectados seguidos, prioridad en el momento (versión de `ContactLocation__c` anterior al día), días con contacto, transferidas de registros de 2 teléfonos en la historia.

| Ordenamiento (semana de prueba) | AUC | Lift decil 1 | Contactos en el 30 % de arriba |
|---|--:|--:|--:|
| Modelo v2 (logística) | 0,867 | 5,51 | 86,1 % |
| Modelo v1 en uso (coeficientes del 22/11) | 0,865 | 5,50 | 85,8 % |
| Modelo v1 reentrenado los mismos días | 0,865 | 5,50 | 86,3 % |
| Modelo v2 (árboles) | 0,864 | 5,39 | 85,4 % |
| Top3 del intradía (réplica de `Telefonos_orden_2`) | 0,839 | 4,64 | 80,5 % |
| Regla nueva (fase 1) | 0,828 | 4,37 | 81,2 % |
| Regla de hoy (`telefonos_estado`) | 0,791 | 5,15 | 79,3 % |

- El modelo v2 casi no gana al v1 (+0,002; el umbral era +0,005): v1 ya aprendía de los conteos lo que encontró la fase 1. Pesos más grandes de v2: prioridad 0 (−2,7), contacto reciente (+2,2), sin versión en Salesforce antes del día (−2,1), contacto digital reciente (+1,3), celular (+1,3).
- **La ganancia está en las exclusiones**, que van antes del modelo (el modelo solo ordena lo que la regla deja marcar). En los 40 días:

  | Grupo | Filas | Contactos | Tasa |
  |---|--:|--:|--:|
  | Hoy excluido: contacto antes + 1–2 equivocados después (la regla nueva lo deja) | 42.334 | 563 (13,7 % de todos) | 1,33 % |
  | Excluido en las dos: equivocado sin contacto nunca | 15.229 | 43 | 0,28 % |
  | Excluido en las dos: contacto + 3+ equivocados | 3.890 | 28 | 0,72 % |
  | Hoy excluido: 3+ desconectados seguidos (< 6 meses) | 359 | 1 | 0,28 % |
  | Nuevo: 2 desconectados seguidos | 894 | 1 | 0,11 % |
  | Prioridad 0 en el momento (desactivado) | 2.036 | — | 0,05 % |
  | Sin versión en Salesforce antes del día | 19.858 | — | 0,02 % |
  | Marcable en las dos | 209.709 | 3.474 | 1,66 % |

  Semana de prueba: la regla nueva vuelve a dejar 5.730 marcaciones con 82 contactos (1,43 %) y saca 521 más con 0 contactos.
- El top3 del intradía ordena mejor que la regla de hoy entre los números que se marcaron (0,839 vs 0,791): días con contacto + recencia + prioridad sirven; su problema es que no excluye equivocados (fase 1) y que va atrasado.
- Límite: el AUC es entre números que alguien marcó (Omnic, Comercial u otros); los excluidos por una regla tienen tasa medida solo porque otros los cargaron.

**Recomendación para la fase 4:** cambiar las reglas de exclusión de `telefonos_estado` (equivocados después del último contacto: excluir con 3+, no con 1; desconectado con 2 seguidos y sin vencimiento; prioridad 0 actual = excluir) y conservar el modelo v1, o pasar a v2 solo si se agregan sus columnas a `Omnic_Telefonos_Estado` (empatan).

## Fase 3 — 1. Quién usa los 5 teléfonos (24/11/2026)

Fuentes: el código de Omnic y `region-us.INFORMATION_SCHEMA.JOBS_BY_PROJECT` de los últimos 30 días (consultas sin error que nombran `Telefono_1/2/3` o `Tel_Prioridad_4/5` y algún intradía; 22 GB, una lectura). No se cambió nada.

**Punto único de cambio.** `Motor_Localizacion.Telefonos_top3` alimenta `Telefono_1/2/3` y `Analisis_IVR_1/2/3` del intradía y también `Tablas_Reporteria.Intensidad_Telefonos_Persona` (`intensidad_Telefono_1/2/3` se calcula sobre el número de cada puesto). Si se cambia el top3 en su origen, intensidad y análisis IVR siguen al número nuevo sin tocar nada más. `Tel_Prioridad_4/5` sale aparte (último celular con `Ubi_Prioridad` 4/5 de `MySql.qnt_Ubicaciones`) y no tiene intensidad.

| Grupo | Quién / tabla | Qué puestos usa | Para qué |
|---|---|---|---|
| Copias por operación (it@, cada hora :30) | `QNT_Comercial.Intradia_Satelites`, `_QNT_RBK`, `_QNT_RECAUDO`, `_QNT_JUD`, `_Mantenimiento`, `_Digital` | los 5 + intensidad 1–3 | intradía de cada operación (líderes, satélites) |
| Tablas derivadas (it@) | `Digital.Dashboard_Digital_Whapp/Landing/Puntajes`, `Resultados_Interacciones`, `Control_Canales`, `Sin_Tipificacion`, `Tablas_Mensuales.Interacciones_2026`, `QNT_Comercial.Informe_Ventas`, `ExcepcionesRechazadas_4Meses`, `TarjetaCredito.preventa_tarjeta_credito`, `Operacion_Analitica.Demografico_Toma`, `Programa_Rebancarizacion` | casi siempre solo T1 | **T1 como llave** para cruzar WhatsApp/landing/ventas con el cliente |
| Indicadores por puesto (it@) | `Tablas_Reporteria.seguimiento_contacto_telefonos` (contacto en T1/T2/T3), `Cumplimiento_Cuotas` (T1–3), `Temporal.Intensidad_Telefonos_Operador` | T1–3 + intensidad | **miden por puesto**: su serie cambia de sentido el día del cambio |
| Dataform (anbackup@) | `Operacion_Analitica.m_feature_store` (intensidad_1, Tel_Prioridad_4), `t_intradia_reg_diario` (T1), `t_intradia_cliente_dia_black/_digital_especial` (intensidad_1) | T1, P4, intensidad | segmentación (Black) y registro diario |
| Omnic | Ciclo y Terminator (`t1–t5` solo como respaldo de `h1–h3` de `telefonos_estado` y solo si no está en NO_MARCAR); `sms_raptor`/`cargue_sms_raptor` (primer no nulo T1→P5 para unir SMS con cliente); `acuerdos` (T1–3); `modelo_contacto` (T1 de respaldo); `Temporal.Contacto_Foto_Diaria` (T1–2); `contacto`, `dashboard_marcador`, `dashboard_email`, `licuadora`, `estrategias` (mostrar/exportar) | los 5 | bases, cruces y reportes |
| Personas (consultas a mano) | jtortiz, ofgomez, bcrodriguez, daramirez, jatriana, emancilla, mapenagos, ssvaldes, scuervo, fjmoreno, ggonzalezh, vsmelendez… (~1.700 consultas al mes) | **casi todo T1**; T2/T3 pocas veces; P4/P5 casi nunca | bases para cargar al marcador y cruces puntuales |
| Looker | ajgomez, hesanchez, `consulta-google-bigquery` | T1 (T2 en Rebancarización) | tableros de acuerdos/gestión |

**No dependen de `Campanas_intradia` (quedan fuera):** `valoro.Intradia_Valoro`, `valoro.Intradia_Valoro_PostVenta` y `Tablas_Reporteria.Intradia_Prog_Rebancarizacion` arman sus propios 3 teléfonos: celulares de `qnt_Ubicaciones` **ordenados por el número como texto** (sin historia, sin prioridad), T1 con respaldo de leads. De ahí leen la app de Valoro (calopez: ~9.200 búsquedas al mes **por `Telefono_1`**, el número identifica al cliente), diagnosticofinanciero, maanzola, amcortes y dfmendez. Es otro frente, se anota para después.

**Qué implica para definir los puestos:**
1. **T1 es «el teléfono» para casi todos**: la mayoría de bases a mano y tablas derivadas solo leen T1. Tiene que ser el mejor número marcable hoy; lo que no quede en T1 casi no se usa fuera de Omnic y de las intradías por operación.
2. **T2/T3** los usan las intradías por operación, los cargues con tel2/tel3 (Marcador, Excel, estrategias) y los indicadores por puesto.
3. **P4/P5** casi solo los usan Omnic, las intradías por operación y `m_feature_store`. Se puede redefinir su significado con poco riesgo, pero conviene mantener el nombre de las columnas.
4. **Cuidar al cambiar:** (a) los cruces que usan T1 como llave (Digital, SMS Raptor) atribuyen distinto si T1 cambia más seguido; (b) los indicadores por puesto (`seguimiento_contacto_telefonos`, `Intensidad_Telefonos_Operador`) quiebran su serie; (c) hay que mantener nombres y tipos de las 5 columnas (`STRING`), porque las 6 copias por operación y Dataform las nombran una por una.

## Fase 3 — 2. Qué significa cada puesto (24/11/2026, propuesta)

**Datos de hoy** (`Omnic_Telefonos_Estado` del 24/11 × `Campanas_intradia`; marcable = fuera de NO_MARCAR y de tutelas; 0,7 GB):

| Marcables del cliente | Clientes | % |
|---|--:|--:|
| 0 | 4.998 | 0,9 % |
| 1 | 39.168 | 7,4 % |
| 2 | 60.571 | 11,5 % |
| 3 | 64.675 | 12,3 % |
| 4 | 57.840 | 11,0 % |
| 5 | 50.088 | 9,5 % |
| 6 o más | 250.339 | 47,4 % |

- El 68 % de los clientes tiene 4 o más números marcables: los 5 puestos se llenan para la mayoría. De los que tienen 4 o más, el 89 % tiene al menos un número **sin probar**.
- **P4/P5 hoy casi no aportan:** el 89 % de los P4 (82.014 de 92.306) y el 94 % de los P5 (129.273 de 137.782) ya están en T1–T3. Solo dan unos 19 mil números nuevos.
- Estado de cada puesto hoy: T1 no marcable 90.019 (17 %), T2 53.774, T3 32.072, P4 14.687, P5 4.369. Hay ~129 mil clientes con algún número en estado contacto, pero solo 98 mil lo tienen en T1.
- `m_feature_store` (Dataform) usa `COALESCE(Tel_Prioridad_4, Telefono_2)` como Tel_2 y `COALESCE(Tel_Prioridad_5, Telefono_3)` como Tel_3: hoy trata P4/P5 como mejores que T2/T3.

**Propuesta:**

| Puesto (columna, sin cambiar el nombre) | Qué es | Si no hay |
|---|---|---|
| `Telefono_1` | El mejor número marcable hoy (el mismo `h1` del Ciclo de Omnic) | vacío |
| `Telefono_2`, `Telefono_3` | El 2.º y el 3.º del mismo orden | vacío |
| `Tel_Prioridad_4` | El 4.º del mismo orden | vacío |
| `Tel_Prioridad_5` | **Explorar:** el mejor número marcable **sin probar** que no esté en los 4 anteriores (prioridad 4/5 de Salesforce primero, luego celular, luego el más nuevo) | el 5.º del orden |

Reglas fijas para los 5:
1. Solo números marcables: fuera de equivocado, desconectado y prioridad 0 (con las reglas nuevas de la fase 2), de tutela, de lista negra, de los números de otro cliente y de los que no tienen formato válido. Si un cliente no tiene números marcables, el puesto queda vacío; nunca se rellena con uno malo.
2. Nunca el mismo número en dos puestos.
3. Un solo orden, el mismo que usa Omnic: el intradía y el Ciclo dicen lo mismo. Cuál orden (modelo v1 o v2, y con qué peso pesa la prioridad 4/5) se decide en la simulación del punto 4.
4. Se calcula todos los días antes de las 06:00, sábado incluido (hoy el top3 corre lunes a viernes 18:20 sobre una familia semanal).
5. La intensidad y el análisis IVR siguen al número de cada puesto (se calculan sobre el top3).
6. Las columnas mantienen nombre y tipo.

Por qué un puesto para explorar: el modelo castiga «nunca intentado» (−1,6), así que un orden puro nunca muestra los números sin probar, nunca se marcan y nunca se aprende de ellos. La fase 1 mostró que un número nuevo de la familia da 3,9 % de contacto, igual o mejor que muchos números probados.

Efectos a avisar: `m_feature_store` debe pasar a `Telefono_2`/`Telefono_3` (con la propuesta, P4/P5 dejan de ser «mejores que T2/T3»); los ~5 mil clientes sin marcables salen de las bases que se arman con `Telefono_1`.

## Fase 3 — Integración con el «teléfono del contacto» (26/11/2026)

El 25/11, en otra sesión, Juan Camilo y Esteban definieron el **teléfono del contacto** (TC) para perdidos y localizados: el número del último contacto efectivo del cliente. La base final tiene 156.907 clientes y está en `Downloads\Base_telefono_contacto_v2_25-11-2026.xlsx`; la hoja Reglas lista las 12 decisiones. Reglas del número:
- se busca en toda la historia (`MySql.qnt_GestionOportunidad` + `SalesForce.Gestion_Oportunidad__c` vivo; el número sale de la gestión o de su ubicación);
- primero la llamada y, solo si no hay ninguna, el contacto digital;
- gana el contacto más reciente;
- el equivocado después del contacto sí entra (9A);
- si el número está bloqueado (tutela, lista negra, desconectado 3 seguidos, de otro cliente, fuera de la familia) se usa el siguiente número con contacto (10B).

Según Juan Camilo, es la base que mejor está rindiendo, así que **debe ser la prioridad para `Telefono_1`**.

Cruce con lo de hoy (0,5 GB):

| | Clientes | % |
|---|--:|--:|
| TC = `Telefono_1` del intradía | 136.648 | 87,1 % |
| TC = `h1` de Omnic (el que usa el Ciclo) | 88.541 | 56,4 % |

De los 68.366 en que TC ≠ `h1`, el estado del TC en `Omnic_Telefonos_Estado` es:
- **equivocado: 50.041**. Omnic lo excluye porque hubo un equivocado después del último contacto; la base de TC sí lo marca.
- contesta: 8.399.
- contacto: 3.463.
- no contesta o buzón: 5.974.

Además, el último contacto de **69.182 TC tiene más de 24 meses**, fuera de la ventana de `telefonos_estado` (`MESES_GESTIONES` = 24). Por eso Omnic los ve como «contesta» y no como contacto.

**Cómo encajan las dos metodologías:**
1. `Telefono_1` = el TC del día, si no está bloqueado. Si no hay TC (no localizados o sin número usable), `Telefono_1` = el 1.º del orden de Omnic.
2. `Telefono_2`, `Telefono_3`, `Tel_Prioridad_4` = los siguientes del orden de Omnic, sin repetir el TC. `Tel_Prioridad_5` = explorar.
3. Omnic tiene que ver la misma historia: `telefonos_estado` debe leer también `SalesForce.Gestion_Oportunidad__c` sin el límite de 24 meses y separar contacto por llamada de contacto digital (7C = la variable digital de la fase 2). Así `h1` y TC coinciden y el Ciclo marca lo mismo que el intradía.
4. El TC se calcula en BigQuery cada día dentro de `telefonos_estado` (columna nueva en `Omnic_Telefonos_Cliente`), no en Excel. Los filtros de la base (paz y salvo, contacto de noviembre, acuerdos, mora −99) son de la base, no del teléfono, y no entran al intradía.
5. **Decidido (26/11, Juan Camilo):** el equivocado después del contacto **no saca el número**, como la regla 9A del TC. Razones:
   - las tipificaciones tienen errores probados en la fase 1: 1.045 llamadas de cobranza sin gestión y ~10 % de las «NO CONTESTA» transferidas que eran conversaciones;
   - con contacto previo, el número sigue dando contacto (fase 1: 4,1–7,5 %);
   - las pruebas con la base TC funcionaron.

   Queda así en `telefonos_estado`: «equivocado» solo para el número que **nunca** tuvo contacto (0,28 % de contacto); con contacto previo es marcable sin importar cuántos equivocados tenga después. El número de equivocados queda como variable del modelo para ordenar `Telefono_2`–`Tel_Prioridad_4`, pero no saca el TC de `Telefono_1`. Esto reemplaza la regla 1 del cierre de la fase 1 y la exclusión con 3+ de la fase 2.

## Fase 3 — 4. Simulación (26/11/2026)

Script: `consultas/telefonos_intradia_simulacion.py`. Lee 9,8 GB y escribe la tabla de prueba `Temporal.Omnic_Telefonos_Intradia_Prueba`, que vence en 30 días: una fila por cliente del intradía con los 5 nuevos (`n1`–`n5`) y los 5 de hoy (`a1`–`a5`). Reglas aplicadas:
- `n1` = TC (voz primero, el más reciente que no esté bloqueado); si no hay TC, el 1.º del modelo v1;
- `n2`–`n4` = los siguientes del modelo v1;
- `n5` = explorar;
- bloqueo = tutela, lista negra, ajeno, fuera de familia sin contacto, 2+ desconectados seguidos, prioridad 0, equivocado sin ningún contacto.

| | Hoy | Nuevo |
|---|--:|--:|
| Clientes con `Telefono_1` | 504.824 | 502.262 |
| `Telefono_1` = teléfono del contacto | — | 280.399 (9.135 digitales) |
| `Telefono_1` que hoy Omnic no marcaría | 88.974 | 54.157 (54.144 son equivocados con contacto previo, que ahora sí se marcan) |
| `Telefono_1` en estado contacto | 97.496 | 100.922 |
| `Telefono_1` celular | 491.828 | 482.722 |
| `Telefono_2` / `Telefono_3` llenos | 474.736 / 423.271 | 465.251 / 406.961 |
| `Tel_Prioridad_4` / `_5` llenos | 89.980 / 137.324 | 343.580 / 285.740 (263.647 para explorar) |

- `Telefono_1` cambia en 175.215 clientes (35 %). 53.459 son números que hoy no están en ninguno de los 5 puestos. Por estado del cliente, sigue igual en el 80 % de los PERDIDO, el 82 % de los LOCALIZADO y el 38 % de los NO_LOCALIZADO.
- `Telefono_1` vacío: 2.691 NO_LOCALIZADO, 533 PERDIDO y 62 LOCALIZADO, frente a 724 en total hoy.
- Contactos esperados según el modelo v1, si se marcara cada puesto una vez:
  - T1: 3.276 → 3.336 (+2 %);
  - T2: 1.134 → 1.448 (+28 %);
  - T3: 657 → 564;
  - T1 a T3: 5.067 → 5.348 (+6 %).

  **El modelo v1 castiga el equivocado**, así que subestima el TC, que en la práctica es la base que mejor rinde. La prueba real es el piloto.
- P4 y P5 ahora tienen números distintos de T1 a T3 (antes el 89–94 % estaban repetidos). Su contacto esperado es bajo por diseño: P4 es el 4.º y P5 explora números sin probar, que el modelo no sabe valorar.
- Hay unos 9 mil `Telefono_1` celulares menos: hay que avisar a las bases de SMS que toman `Telefono_1`.

### Clientes con `Telefono_1` vacío (26/11/2026)

En la simulación quedan 3.286 clientes con `Telefono_1` vacío: 2.691 NO_LOCALIZADO, 533 PERDIDO y 62 LOCALIZADO. Se buscó el mejor número que tiene cada uno (0,9 GB):

| Mejor número disponible | Clientes | Hoy ya era su `Telefono_1` | Contacto medido (fase 2) |
|---|--:|--:|--:|
| Equivocado sin ningún contacto | 1.985 | 1.985 | 0,28 % |
| 2+ desconectados seguidos | 457 | 457 | 0,11 % |
| Prioridad 0 en Salesforce | 363 | 66 | 0,05 % |
| De otro cliente o fuera de su familia sin contacto | 137 | 59 | — (habeas data) |
| Solo tutela | 108 | 0 | — (prohibido) |
| Ningún número | 236 | 0 | — |

- Otras fuentes casi no ayudan: solo 7 clientes tienen un número desde el que llamaron (inbound) y 29 un número en `qnt_Ubicaciones` que no está en el estado.
- **Propuesta:** rellenar `Telefono_1` con el mejor número no prohibido, en este orden: equivocado sin contacto → desconectado → prioridad 0. Así se llenan 2.805 clientes. Tutela, lista negra y números de otro cliente nunca se usan: 481 quedan vacíos y van a Localización (buscar números nuevos).
- Esos números se marcan con una columna nueva al final del intradía (`Telefono_1_relleno` = TRUE). No se usan para SMS, WhatsApp ni correo, porque probablemente le llegan a un tercero y le contarían la deuda a otra persona. En llamada sí se pueden usar, porque el asesor valida la identidad antes de hablar.
- Impacto en contacto: casi nulo (unos 6 contactos por barrido completo). Lo que se gana es no perder a esos clientes de las bases que se arman con `Telefono_1`.

#### Zoom: 595 localizados y perdidos sin `Telefono_1`

Detalle en `Downloads\Loc_perdidos_sin_telefono1_26-11-2026.xlsx`. Motivo, según el número de su contacto más reciente:

| Motivo | Localizados | Perdidos | Qué hacer |
|---|--:|--:|---|
| El número del contacto quedó en **prioridad 0** en Salesforce | 22 | 229 | **Recuperar**: 241 de 251 pasaron a prioridad 0 *después* del contacto (115 por el mismo usuario, que parece un proceso automático). Es otra tipificación, como el equivocado. |
| El número del contacto tiene 2+ desconectados seguidos | 5 | 130 | Relleno marcado (solo llamada) o Localización |
| El número está en lista negra / es de otro cliente / tiene tutela | 16 | 92 | Localización (no se puede usar) |
| Contacto registrado sin número | 18 | 36 | Localización (falta el dato) |
| Marcado localizado/perdido sin contacto efectivo en gestiones | 1 | 46 | Localización (falta el dato) |

- 51 de los 595 son operador PAZ_SALVO: no se llaman.
- Último contacto: 2022–2023 en 147 clientes, 2024 en 152, 2025 en 134 y 2026 en 102.
- **Ajuste a la regla:** la prioridad 0 deja de bloquear un número que tuvo contacto (igual que el equivocado). La base TC del 25/11 tampoco la bloqueaba. Ya está en `consultas/telefonos_intradia_simulacion.py`; falta volver a correr la simulación. Con esto `Telefono_1` vacío baja de 595 a ~345 en localizados y perdidos.

### Simulación con el ajuste de prioridad 0 y el relleno (26/11/2026, 9,8 GB)

La prioridad 0 ya no bloquea un número que tuvo contacto. Quien no tiene ningún marcable lleva en `n1` el relleno, marcado con `n1_relleno` / `n1_relleno_motivo` (solo llamada), en este orden: equivocado sin contacto → desconectado → prioridad 0.

| | Hoy | Nuevo |
|---|--:|--:|
| `Telefono_1` lleno | 504.824 | 505.067 |
| `Telefono_1` vacío | 724 | **481** (tutela, lista negra, de otro cliente o sin ningún número → Localización) |
| `Telefono_1` = teléfono del contacto | — | 285.681 (+5.282 con el ajuste de prioridad 0) |
| `Telefono_1` de relleno | — | 2.529 (1.869 equivocados sin contacto, 497 desconectados, 163 prioridad 0) |
| Localizados y perdidos sin `Telefono_1` | 221 | 75 (+244 con relleno) |
| Contactos esperados T1 (modelo v1) | 3.276 | 3.372 (+2,9 %) |
| Contactos esperados T1 a T3 | 5.067 | 5.426 (+7,1 %) |

`Telefono_1` cambia en 176.878 clientes (35 %); 59.409 son números que hoy no están en ninguno de los 5 puestos. Los 12 clientes que solo tienen contacto por formulario web/FB/IG no se rellenaron con ese número (pendiente de decidir).

## Consultas programadas a ajustar (26/11/2026, para la fase 4)

Horas de Colombia, según los trabajos de BigQuery de noviembre.

| # | Consulta (dueño) | Cuándo corre hoy | Qué hace | Ajuste |
|---|---|---|---|---|
| 1 | `Motor_Localizacion.Telefonos_Familia_2` (it@) | Se crea completa los sábados a las 16:00; se actualiza todos los días a las 20:00 (solo prioridad 0) | Base madre | Que la base completa se rehaga **todos los días**, para que los números nuevos lleguen al día siguiente |
| 2 | `Motor_Localizacion.Telefonos_orden_2` (it@) | Lunes a viernes 18:20 | Ordena los números | Reemplazar el orden por las reglas nuevas, o retirarla si la 3 lee la tabla nueva |
| 3 | `Motor_Localizacion.Telefonos_top3` (it@) | Lunes a viernes 18:30 | Elige T1–T3 y `Analisis_IVR_1–3` | **El cambio central:** T1 = teléfono del contacto, T2–T3 = orden del modelo, relleno marcado. Diario, sábado incluido, antes de las 06:00. Mismas columnas. |
| 4 | `Campanas.Campanas_intradia` (it@) | Cada hora :45 | Arma el intradía | `Tel_Prioridad_4/5` deja de salir de `qnt_Ubicaciones` y sale de la misma tabla nueva (P4 = primer contacto, P5 = más contactos; corregido 26/11); agregar `Telefono_1_relleno` al final |
| 5 | `Tablas_Reporteria.Intensidad_Telefonos_Persona` e `Int_Telefono_Contact` (it@) | Diario 06:00 | Intensidad por puesto | Sin cambio de SQL; la 3 debe terminar antes de las 06:00 |
| 6 | `Motor_Localizacion.Telefono_trans` (it@) | Diario 12:39 | `Todos_telefonos` | Opcional: ordenarlo con el orden nuevo (sale de `Telefonos_orden_2`) |
| 7 | `QNT_Comercial.Intradia_*` (6 tablas, it@) | Cada hora :30 | Copias por operación | Sin cambio obligatorio; agregar `Telefono_1_relleno` si las operaciones arman SMS desde ahí |
| 8 | `Operacion_Analitica.m_feature_store` (Dataform, anbackup@) | Diario | Segmentación (Black) | Sin cambio de SQL (corregido 26/11: con P4/P5 por definición el `COALESCE` tiene sentido); avisar que P4/P5 ahora vienen llenos en ~286 mil clientes |
| 9 | `Tablas_Reporteria.seguimiento_contacto_telefonos`, `Temporal.Intensidad_Telefonos_Operador` (it@) | Diario | Indicadores por puesto | Sin cambio; avisar que la serie se quiebra el día del ajuste |
| 10 | `telefonos_estado.py` (Omnic) | Diario 05:30 | Estado de cada número y orden del Ciclo | Historia completa de Salesforce sin el límite de 24 meses, reglas nuevas, columna con el teléfono del contacto |

- Hallazgo: `Antiguedad_telefono` del intradía sale de `Temporal.Telefonos_orden_temporal`, que no se actualiza desde el 25/08/2026.
- No se tocan: el MERGE horario de `qnt_Ubicaciones`, ni las intradías de Valoro y Rebancarización (otro frente).
- Decisión para la fase 4: dónde vive el cálculo nuevo. Recomendado: una consulta programada en BigQuery (no depende de que el PC de Omnic esté prendido), con los coeficientes del modelo escritos en el SQL y actualizados cuando el reentreno semanal gane.

## Corrección: qué deben ser `Tel_Prioridad_4` y `Tel_Prioridad_5` (26/11/2026)

Definición de negocio que le explicaron a Juan Camilo:
- **P4 = el teléfono del primer contacto** con el cliente;
- **P5 = el teléfono con el que más contactos se han tenido.**

Se validó contra toda la historia de contactos efectivos (MySql + Salesforce, sin web/FB/IG; 8,6 GB + 8,6 GB):

| Validación | P4 | P5 |
|---|--:|--:|
| Clientes con contacto con número | 289.260 | 289.260 |
| … que tienen el puesto lleno | 76.487 | 110.596 |
| … con contacto y el puesto vacío | **212.775** | **178.666** |
| Puesto lleno en clientes **sin ningún contacto** | 13.479 | 26.720 |
| Casos donde primero, último y de más contactos son números distintos | 14.799 | 3.737 |
| … el puesto es el del primer contacto | 4.567 (31 %) | 421 (11 %) |
| … el puesto es el de más contactos | 5.032 (34 %) | 1.481 (40 %) |
| … el puesto es el del último contacto | 4.952 (33 %) | 1.155 (31 %) |
| … el puesto no es ninguno de los tres | 4.855 (33 %) | 875 (23 %) |

**Conclusión: hoy no están así.**
- P4 cae igual de seguido en el primero, el último y el de más contactos, y en un tercio de los casos en ninguno: no sigue la definición.
- P5 se inclina un poco al de más contactos (40 %), pero no es la regla.
- Hoy salen del campo de prioridad 4/5 de Salesforce: el último celular con esa prioridad en `qnt_Ubicaciones`, sin fijos. Ese campo casi no se llena (falta en el 74 % y el 62 % de los clientes con contacto) y a veces está en clientes sin contacto.

**Ajuste propuesto (reemplaza P4 = 4.º del orden y P5 = explorar):** calcular la definición desde la historia de contactos, en la misma consulta del teléfono del contacto:
- P4 = número del contacto efectivo más antiguo;
- P5 = número con más días con contacto (desempate: más gestiones, luego el más reciente);
- con los mismos bloqueos que `Telefono_1` (tutela, lista negra, de otro cliente, desconectado 2+). Si el número está bloqueado, el siguiente en ese criterio.

Así se llenan para todos los clientes con contacto (~289 mil) y quedan vacíos para quien nunca tuvo contacto. Esto también explica `m_feature_store`, que los prefiere sobre T2/T3: con la definición correcta, ese `COALESCE` tiene sentido y no hay que cambiarlo.

### Simulación con P4 y P5 por definición (26/11/2026, 9,6 GB)

`consultas/telefonos_intradia_simulacion.py`:
- P4 = número del primer contacto efectivo;
- P5 = número con más días con contacto;
- voz antes que digital, mismos bloqueos que el TC (si está bloqueado, el siguiente en su criterio);
- se permite que repitan `Telefono_1`.

| | Hoy | Nuevo |
|---|--:|--:|
| P4 lleno | 89.966 | 285.684 (todos los clientes con contacto usable) |
| P5 lleno | 137.316 | 285.684 |
| P4 / P5 en clientes NO_LOCALIZADO | 10.771 / 162 | 18 / 18 |
| P4 = `Telefono_1` | — | 225.896 (79 %) |
| P5 = `Telefono_1` | — | 256.884 (90 %) |
| T1, P4 y P5 el mismo número (un solo número con contacto, o el último es también el primero y el de más contactos) | — | 224.590 |
| P4 trae un número que no está en T1–T3 | — | 17.139 |
| P5 trae un número que no está en T1–T3 | — | 6.013 |
| P4 / P5 iguales al de hoy | — | 39.082 / 67.369 |

`Telefono_1`, `Telefono_2`, `Telefono_3`, el relleno y los vacíos no cambian frente a la corrida anterior (481 vacíos). El puesto de exploración desaparece.

## Simulación sin Omnic, con el relleno aparte (26/11/2026, 19,7 GB)

Juan Camilo: el proceso de teléfonos no puede depender de Omnic en ningún escenario. `consultas/telefonos_intradia_sin_omnic.py` → `Temporal.Omnic_Telefonos_Intradia_SinOmnic`: solo tablas de BigQuery que la cadena de it@ ya puede leer (gestiones MySql + Salesforce, `Campanas_Marcador`, `Telefonos_Familia_2`, `Telefonos_Tutela`, `Telefonos_orden_2`). Orden de T2/T3 (y T1 sin contacto) = `orden_final` de `Telefonos_orden_2` con los bloqueos nuevos. Relleno en columna aparte (`telefono_relleno`), `Telefono_1` queda vacío.

| | Con Omnic | Sin Omnic |
|---|--:|--:|
| T1 = teléfono del contacto | 285.684 | 286.325 (igual en 285.019) |
| P4 / P5 llenos | 285.684 | 286.325 (iguales en 99,7 %) |
| T1 por orden | 216.854 | 214.993 |
| Relleno (aparte) | 2.529 | 3.666 (3.393 no localizados) |
| Sin ningún número | 481 | 513 |
| T2 / T3 iguales a la versión con Omnic | — | 46 % / 42 % |

Medición con el modelo (solo para comparar; favorece a su propio orden): contactos esperados T1–T3 hoy 5.066, con Omnic 5.422, sin Omnic 4.927. Localizados y perdidos con teléfono del contacto: igual con y sin Omnic. La diferencia está en el T1 de los no localizados (444 → 276; hoy 301) y en T2/T3 (orden del modelo vs orden de `Telefonos_orden_2`). Fase 2 con llamadas reales: modelo 0,865 de AUC vs orden del top3 0,839.
Más relleno sin Omnic porque los equivocados se leen de toda la historia (Omnic: 24 meses).

### Sin Omnic con el modelo de coeficientes fijos (26/11/2026, 20,1 GB)

`python consultas/telefonos_intradia_sin_omnic.py --modelo --correr` → `Temporal.Omnic_Telefonos_Intradia_SinOmnic_Modelo`. Las variables del modelo (conteos, recencias, último resultado, celular) se calculan en la misma consulta desde gestiones (24 meses) y marcador (desde 12/2024), como se entrenó; los coeficientes van escritos como números en el SQL.

| Contactos esperados (medición con el modelo) | Hoy | Con Omnic | Sin Omnic, orden actual | **Sin Omnic, modelo fijo** |
|---|--:|--:|--:|--:|
| T1 | 3.276 | 3.367 | 3.177 | **3.337** |
| T2 | 1.134 | 1.479 | 1.174 | **1.438** |
| T3 | 657 | 575 | 576 | **546** |
| T1–T3 | 5.066 | 5.422 | 4.927 | **5.320 (+5,0 % vs hoy)** |

Frente a la versión con Omnic: T1 igual en 93 %, T2 en 85 %, T3 en 83 %; teléfono del contacto, P4 y P5 iguales; relleno 3.665, sin ningún número 513. Recomendado para la fase 4.

### Decisión: el relleno vuelve al `Telefono_1` (26/11/2026)

Juan Camilo: `Telefono_1` no puede quedar vacío; es el que usa la operación en la mayoría de bases y un vacío deja al cliente fuera de todas. Queda:
- `Telefono_1` = teléfono del contacto → mejor nota del modelo → relleno (equivocado sin contacto → desconectado → prioridad 0).
- Columna nueva `Telefono_1_relleno` (BOOL) al final del intradía: TRUE cuando el `Telefono_1` es relleno. Las bases de mensajes (SMS, WhatsApp, correo) deben excluir `Telefono_1_relleno = TRUE`.
- Con los clientes del 26/11 (versión sin Omnic, modelo fijo): `Telefono_1` vacío 513 (hoy 724), relleno 3.665 (3.393 no localizados). Los 513 solo tienen números con tutela, lista negra o de otro cliente, o ninguno: no se pueden llenar.

## Fase 4a — `top3_actualizada`: solo `Telefono_1` = teléfono del contacto (15/12/2026)

Juan Camilo: el teléfono del contacto (TC) es lo que más ha funcionado, así que el `Telefono_1` del intradía debe tomar ese número. Se decidió el cambio mínimo, sin el resto de la fase 4, con el nombre **`top3_actualizada`** (16/12/2026: no llamarla «Esteban»):
- **Solo cambia `Motor_Localizacion.Telefonos_top3`** (consulta programada «Telefonos_top3» de it@, todos los días 23:30 UTC = 18:30 Colombia; transferConfig 6126908f-0000-23a0-a0a9-582429b44c80, verificado 16/12). El intradía no se toca: lee top3 con `SELECT *` y la tabla conserva las mismas columnas.
- `Telefono_1` = TC: número del último contacto efectivo en toda la historia (MySql + Salesforce), **celular antes que fijo** (16/12/2026, Juan Camilo: el fijo solo si el cliente nunca contestó en un celular; con la regla pura 6.764 `Telefono_1` del intradía eran fijos del contacto y 6.415 de esos clientes tenían celular en T2/T3), luego voz antes que digital, sin formularios web/FB/IG; si está en tutela, lista negra o tiene 2+ desconectados seguidos, el siguiente con contacto. Fuera de la preferencia por celular, es la regla de `telefonos_intradia_sin_omnic.py`, igual en 99,6 % a la que usan Infobip y `/bases`. Sin TC = el primer celular del orden de hoy de `Telefonos_orden_2` (16/12/2026, Juan Camilo; antes el orden 1, que en 8.897 clientes del intradía era un fijo) y el fijo solo si no hay ningún celular.
- `Telefono_2` y `Telefono_3` = el orden de hoy de `Telefonos_orden_2`, sin repetir el `Telefono_1`. P4/P5, el relleno y la columna `Telefono_1_relleno` quedan para después.
- No depende de Omnic: solo lee tablas que la cadena de it@ ya usa. Lee 19,8 GB y tarda unos 18 s, una vez al día.

Archivos: `consultas/telefonos_top3_actualizada.py` (`--prueba` crea `Temporal.Omnic_Telefonos_top3_Actualizada`, que vence en 30 días; `--resumen` compara; `--sql` escribe el archivo para IT), `consultas/telefonos_top3_actualizada.sql` (lo que pega IT, solo ASCII: dentro de los textos las tildes van como `\u00d1`), `consultas/telefonos_top3_respaldo_20261215.sql` (la consulta de hoy, para volver atrás).

Prueba del 16/12 con celular primero, con y sin contacto (top3 de hoy contra el nuevo):

| | Toda la base (1.221.862) | Clientes del intradía (470.970) |
|---|--:|--:|
| `Telefono_1` = TC | 365.662 (26.333 por contacto digital) | 279.837 |
| `Telefono_1` cambia | 61.829 | 48.550 (perdidos 33.572, localizados 8.418, no localizados 6.560) |
| Número que hoy no está en T1–T3 | 16.820 | — |
| `Telefono_1` fijo | — | 3.138 (hoy 12.595): 1.830 TC de clientes que nunca contestaron en celular + 1.308 sin ningún celular marcable |
| `Telefono_1` vacío | — (235 clientes nuevos en top3: solo tienen TC) | 563 (hoy 699): sin ningún número usable (tutela, lista negra o ninguno) |
| `Telefono_2` / `Telefono_3` iguales a hoy | 1.160.033 / 1.197.297 | — |
| Números repetidos entre T1–T3 | 0 | — |

Vacíos (16/12/2026, decidido dejarlos vacíos): de los 563, 275 no tienen ningún teléfono en la base madre (en `qnt_Ubicaciones` solo correos o números falsos), 132 solo tienen números en tutela y 156 solo tienen números con prioridad 0 (93 nunca gestionados, 39 equivocados); en los últimos 30 días se marcó a 30. Llenarlos con prioridad 0 se descartó: el número lo anuló alguien y las bases de SMS lo tomarían como bueno.

Por operación (intradía 16/12, llamadas de 30 días de `Campanas_Marcador`, puede tener repetidos): MANTENIMIENTO es la más marcada (37,4 por cliente) y la que más cambia (`Telefono_1` distinto en el 24 %); EXTERNOS 15,5, JURIDICO 13,4, RBK 10,5, RECAUDO 7,8, DIGITAL 6,4, OTROS 0,7. Después del cambio, medir primero el contacto de MANTENIMIENTO antes y después.

Antes de las 18:30 hay que avisar a quienes leen los puestos que la serie de `Intensidad_Telefonos_Persona` / `seguimiento_contacto_telefonos` se quiebra el día del cambio. Validación después del cambio: correr `--prueba` y `--resumen` el mismo día; el `Telefono_1` de top3 debe ser igual al de la prueba (salvo los contactos que entren entre las dos corridas).

**En producción desde el 16/12/2026.** Erick (emancilla@) cambió la consulta programada «Telefonos_top3» (texto idéntico a `consultas/telefonos_top3_actualizada.sql`) y la corrió a mano a las 09:06 (19,8 GB, sin error). Validación: top3 = prueba de las 09:17 en 99,99 % (101 distintos por gestiones y marcador cargados a las 09:15); el intradía de las 09:45 trae `Telefono_1..3` iguales a top3 en los 470.970 clientes: celular 467.277, fijo 3.130, vacío 563, sin formatos raros ni repetidos. Hallazgo aparte: `MySql.qnt_Ubicaciones` no se actualiza desde el 06/12/2026 01:11 (caída de BigQuery). Siguiente: medir el contacto por operación antes y después, empezando por MANTENIMIENTO.
