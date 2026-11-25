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
