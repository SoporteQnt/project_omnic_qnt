# Propuesta de flujos de contacto — versión unida (A + A2)

Unión de las dos propuestas de la noche del 16 al 17/12/2026:
`flujos_por_operacion_VENTANA_A.md` (rama `brayan/propuesta-flujos-A`) y
`flujos_por_operacion_VENTANA_A2.md` (rama `brayan/propuesta-flujos-A2`). Las cifras salen de esos dos
documentos; las consultas SQL están en sus anexos. Nada se cargó, envió ni programó.

**Fuera de esta propuesta:** MANTENIMIENTO-QNT y MANTENIMIENTO_DIGITAL (regla del 16/12: en Mantenimiento solo
se suben MANTENIMIENTO-ESP-QNT y MANTENIMIENTO-QNT-MORAS-ALTAS). Sus 307 clientes no entran a ningún flujo.

Los diagramas están en Mermaid: se ven en GitHub y en VS Code (vista previa de Markdown).

---

## 1. Qué se tomó de cada propuesta y por qué

| Tema | A dijo | A2 dijo | Se queda | Por qué |
|---|---|---|---|---|
| Segmentos | Propios (plan de pagos en MAN: dormidos, muy viejos) | Los de Terminator (oficiales del Ciclo) | **A2** | Son los que ya usa Omnic (`terminator.sql_clientes`); no hay que crear clasificación nueva. De A se toma el dato: los dormidos de MAN dieron 0 acuerdos y 0 pagos en 2 meses → van a perdidos, no a predictivo directo. |
| Hora de inicio | 7:30 | 7:00 | **7:00** (sábado 8:00) | Las dos coinciden en que la primera hora es la mejor; 7:00 es el inicio legal. |
| Máquinas | Al día siguiente 7:30 | Por debajo a las 17:00 | **A: día siguiente 7:00** | A mide por cada 1.000 marcaciones: 13–25 contactos a las 7 a. m. contra 2–3 a las 5 p. m., y 37–60 % de máquinas de 4 a 6 p. m. A2 mide por llamada que llega al asesor, con muy poco volumen a las 18 h (su supuesto S4). |
| 2.ª ola 17:00 | No | Sí | **Prueba chica** | Solo a «No contestó», con 2–3 líneas, y se mide contra control antes de ampliarla. |
| Tipo de SMS | Siempre la línea (601) 918 31 31 | WhatsApp en MAN y JUD, línea en EXT | **A2** | Medido por operación: MAN WhatsApp 150 vs línea 7; JUD 216 vs 0; AVALOGIC/QNT_COBRO línea 126–162 vs WhatsApp 4–65. Todos los textos llevan además la línea (de A: 15–46 % de los recuperados entraron por inbound). |
| Recaudo | Recordatorio barato, asesor solo si no paga | SMS con link de pago D-3 y D | **A2 + A** | El link de pago es lo que más paga (JUD 55 de 59, $298 M; AVALOGIC 99 de 157). De A: **todo acuerdo nuevo de un caído entra a Recaudo** (hoy 25–34 % rehace acuerdo y solo 2–4 % paga). |
| Cierre en MAN | — | El asesor manda el link de la landing en la llamada | **A2** | 432 de 488 acuerdos de MAN son por landing. |
| Cierre en JUD | Voluntad → asesor manual con oferta en ≤ 48 h | Caídos y venta 100 % manual con asesor jurídico | **A2** (con ≤ 24 h) | El predictivo de JUD firma 0,5–0,8 % de los contactados; el outbound manual contacta 19,6 %. |
| Renuentes | 7 días sin llamar, luego SMS con oferta + doble vía | Nunca predictivo: SMS semanal + IVR audio | **Unión** | 7 días de descanso (A) y después el ciclo semanal sin predictivo (A2). |
| Perdidos HIS / no localizados | Receta Perdidos 1 vez por semana | IVR audio informativo (MAN/JUD) o IVR mudo de barrido (EXT) | **A2** | El audio lo escucha 12–15 % en MAN/JUD; en EXT el audio es el más bajo (7,6–8,3 %), por eso allí va el mudo. |
| QNT_COBRO | Bienvenida manual a todo acuerdo nuevo | Igual que AVALOGIC | **A** | Solo el 12 % de sus acuerdos paga (AVALOGIC 23 %). |
| CyC | Voluntad a asesor de QNT; no subir volumen; sin sábado | Solo localizados ≤ 1 mes; renuentes solo IVR | **Unión** | Las dos ven lo mismo: contacta igual, no firma (2,4 acuerdos por 100 contactos, ~$0 en pagos). |
| Sábado | Ola de sábado en AVALOGIC y QNT_COBRO | — | **A** | En esas dos cuentas el sábado contacta 35 % mejor. PERSONA_JURIDICA sin sábado (cae a la mitad). |
| PERSONA_JURIDICA | Email + búsqueda manual de teléfono, 7–11 h | Lo mismo + IVR audio | **Unión** | Las dos coinciden. |
| Grupo de control | 10 %; 20 % en perdidos | 10 % si ≥ 1.000; 0 % (pre/post) si es más chico | **Unión** | 10 % en segmentos ≥ 1.000, **20 %** en perdidos/no localizados (tasas bajas), pre/post en los chicos. |

---

## 2. Mapa general (igual para las tres operaciones)

```mermaid
flowchart TD
    U[Cliente del intradía] --> F{Fuera?<br/>paz y salvo, pagado,<br/>pagó este mes, filtro de cartera,<br/>tutela / lista negra}
    F -- Sí --> X[No se contacta<br/>motivo guardado]
    F -- No --> S{Segmento Terminator}
    S --> R[RECAUDO / AL DÍA<br/>SMS link de pago]
    S --> C[CAÍDOS<br/>re-acuerdo]
    S --> V[VENTA<br/>contacto del mes sin acuerdo]
    S --> K[CALENTAR<br/>renuentes]
    S --> L[LOCALIZADO<br/>sin contacto del mes]
    S --> P[PERDIDOS REC / ANT<br/>receta Perdidos]
    S --> H[PERDIDOS HIS / NO LOC<br/>barato + barrido]
    C -- firmó --> R
    V -- firmó --> R
    L -- firmó --> R
    P -- firmó --> R
    R -- no pagó D+1 --> C
    L -- renuente --> K
    V -- renuente --> K
    P -- contactado --> V
    H -- contactado --> V
```

**Reglas comunes de los pasos de voz:**

```mermaid
flowchart LR
    A[Paso de voz] --> B{Caja EstaQ}
    B -- Contestó --> T[Tipificación del asesor<br/>tabla 7]
    B -- No contestó --> N[Tel. 2/3 a las 14:30<br/>+ SMS al final del día]
    B -- Máquina --> M[Predictivo por debajo<br/>día siguiente 7:00, 1 línea]
    B -- Número malo --> Z[Teléfono 2/3;<br/>sin más → SMS o<br/>dejar de marcar: sin teléfono útil]
    B -- IVR: escuchó --> PU[Puente al predictivo<br/>cada 3 min]
```

- Ventana Ley 2300: L–V 07–19, sábado 08–15, nunca domingos ni festivos. Filtro de cartera, tutelas, lista negra
  y `telefonos_estado` en cada carga, sin excepción.
- Tamaños: predictivo 1.500–3.000 (más chico → se junta con otro segmento de la misma operación o va a manual),
  SMS ≤ 30.000, IVR audio ≤ 10.000, doble vía ≤ 1.500.
- Predictivo: 7 líneas, 4 vueltas, remarcado cada 5 min (`revision_predictivos.py`).
- Código de cada paso: `OPERACION-OBJETIVO-SEGMENTO-CANAL-PASO` (canales nuevos: `WA` WhatsApp, `MANU` manual).

---

## 3. Resumen por operación

| Operación | Segmento | Clientes hoy | Flujo corto | Canales |
|---|---|---|---|---|
| Todas | RECAUDO (cuota ≤ 7 d) | MAN 34 · JUD 14 · EXT 23 | SMS link D-3 → doble vía D-1 → asesor manual día D → SMS «hoy vence» → D+1 a CAÍDOS | SMS · IVR2V · MANU |
| Todas | AL DÍA | MAN 24 · JUD 7 · EXT 33 | Solo SMS link 3 días antes de cada cuota | SMS |
| MAN | CAÍDOS REC/ANT | 190 / 271 | Predictivo 7:00 → SMS WhatsApp → predictivo tel. 2/3 14:30 → máquinas día sig. → manual | PRED · WA · PRED · MANU |
| MAN | VENTA | 119 | SMS landing 8:00 → manual con landing asistido → predictivo prueba 17:00 | SMS · MANU · PRED |
| MAN | CALENTAR | 345 | 7 días sin llamar → SMS WhatsApp semanal + IVR audio | WA · IVR |
| MAN | LOCALIZADO | 1.503 | Predictivo 7:00 → tel. 2/3 14:30 → SMS WhatsApp 18:00 → máquinas día sig. | PRED · WA |
| MAN | PERDIDOS REC / ANT | 788 / 1.319 | Receta Perdidos 7:00, máquinas día sig., SMS WhatsApp | MUDO · PRED · WA |
| MAN | PERDIDOS HIS / NO LOC | 2.608 / 122 | IVR audio mar/jue (1 asesor, 2 WhatsApp) + SMS WhatsApp + barrido mudo | IVR · WA · MUDO |
| JUD | CAÍDOS / VENTA | 119 / 226 | Asesor jurídico manual 7:00 → SMS WhatsApp → 2.º intento manual 16:30 | MANU · WA · MANU |
| JUD | CALENTAR | 359 | 7 días sin llamar → SMS WhatsApp con oferta + IVR audio, semanal | WA · IVR |
| JUD | LOCALIZADO | 2.864 | Predictivo 7:00 que encuentra y agenda → asesor jurídico ≤ 24 h | PRED · MANU · WA |
| JUD | PERDIDOS REC / ANT | 1.748 / 3.205 | Receta Perdidos 7:00; voluntad → asesor jurídico | MUDO · PRED · WA |
| JUD | PERDIDOS HIS / NO LOC | 6.575 / 5.800 | IVR audio (escucha 14 %) + WhatsApp + barrido mudo | IVR · WA · MUDO |
| EXT | CAÍDOS / VENTA | 479 / 294 | Asesor del satélite 8:00 → SMS línea → predictivo | MANU · SMS · PRED |
| EXT | CALENTAR | 792 | 7 días sin llamar → SMS línea semanal + IVR (CyC solo IVR) | SMS · IVR |
| EXT | LOCALIZADO | 6.599 | Predictivo 8:00 por cuenta → IVR mudo tel. 2/3 13–15 h → SMS línea 18:00; sábado ola extra | PRED · MUDO · SMS |
| EXT | PERDIDOS REC / ANT | 7.260 / 5.893 | Receta Perdidos por cuenta | MUDO · PRED · SMS |
| EXT | PERDIDOS HIS / NO LOC | 10.663 / 23.583 | IVR mudo de barrido por cuenta + SMS línea cada 15 días | MUDO · SMS |

### Diferencias por cuenta

| Operación | Cuenta | Qué la hace distinta | Cambio en el flujo |
|---|---|---|---|
| MAN | MANTENIMIENTO-ESP-QNT (5.006) | Mora mediana 0; cierra por landing (284 de 308) | **Flujo general** |
| MAN | MORAS-ALTAS (3.556) | Mora mediana 49 d; contacto→acuerdo 4,4 % (ESP 6,5 %); su inbound cierra 67 % | SMS WhatsApp **con la oferta del mes** en caídos y localizados sin acuerdo, para que vuelva el cliente |
| JUD | QNT_JUD (19.286) | Saldo mediano $25 M; contesta pero no firma en el predictivo | **Flujo general** (cierre manual jurídico) |
| JUD | QNT_PERSONA_JURIDICA (1.743) | Empresas; 68 % nunca localizadas; contacto 1,4 % | Email + búsqueda manual del teléfono (RUES / web) + IVR audio; voz solo 7–11 h; **sin sábado** |
| EXT | AVALOGIC (17.416) | La que mejor convierte (10,4 acuerdos por 100 contactos, 23 % pagan) | **Flujo general** + ola de sábado 8:00 |
| EXT | QNT_COBRO (20.875) | Cierra parecido, pero solo paga el 12 % de sus acuerdos | **Bienvenida manual** al día siguiente de todo acuerdo nuevo + llamada D+1 si no paga la cuota inicial; ola de sábado; arranca 7:00 |
| EXT | CyC (17.368) | Contacta igual, no firma (2,4 por 100), ~$0 en pagos, no responde SMS | Predictivo **solo a localizados ≤ 1 mes**; voluntad → asesor de QNT; renuentes solo IVR; sin sábado; **no subir volumen** hasta revisar oferta y guion con el líder |

---

## 4. MANTENIMIENTO (ESP-QNT y MORAS-ALTAS)

```mermaid
flowchart TD
    subgraph RECAUDO["RECAUDO 34 · AL DÍA 24"]
        R1[1 · SMS link de pago<br/>D-3 8:00] --> R2[2 · Doble vía<br/>D-1 9:00]
        R2 --> R3[3 · Asesor manual + link<br/>día D 7–10 h]
        R3 --> R4[4 · SMS «hoy vence»<br/>día D 16:00]
    end
    R4 -- no pagó D+1 --> C1
    subgraph CAIDOS["CAÍDOS REC 190 · ANT 271"]
        C1[1 · Predictivo 7:00<br/>tel. del acuerdo, 2 líneas] -- no contestó --> C2[2 · SMS WhatsApp 10:30<br/>MORAS-ALTAS con oferta]
        C2 --> C3[3 · Predictivo tel. 2/3<br/>14:30]
        C1 -- máquina --> C4[4 · Por debajo<br/>día sig. 7:00]
        C3 --> C5[5 · Manual<br/>cuota ≥ $500 mil]
    end
    C1 -- acuerdo --> R1
    subgraph LOC["LOCALIZADO 1.503"]
        L1[1 · Predictivo 7:00<br/>tel. del titular] -- malo --> L2[2 · Predictivo tel. 2/3<br/>14:30]
        L1 -- no contestó --> L3[3 · Prueba 17:00<br/>2–3 líneas]
        L2 --> L4[4 · SMS WhatsApp<br/>18:00]
        L3 --> L4
        L1 -- máquina --> L5[5 · Por debajo<br/>día sig. 7:00]
    end
    subgraph PERD["PERDIDOS REC 788 · ANT 1.319"]
        P1[1 · IVR mudo 7:00] -- contestó --> P3[3 · Predictivo puente]
        P1 -- no contestó / malo --> P2[2 · IVR mudo tel. 2/3<br/>14:30]
        P2 -- contestó --> P3
        P1 -- máquina --> P4[4 · Por debajo<br/>día sig. 7:00]
        P3 -- no habló --> P5[5 · SMS WhatsApp]
    end
    subgraph HIS["HIS 2.608 · NO LOC 122"]
        H1[1 · IVR audio mar/jue 10:00<br/>1 asesor · 2 WhatsApp] --> H2[2 · SMS WhatsApp 16:00]
        H2 --> H3[3 · IVR mudo barrido<br/>lunes 7:00]
        H3 -- contestó --> P3
    end
```

### Pasos

| Segmento | Paso | Código | Canal | Hora | Teléfono | Base | Ramas |
|---|---|---|---|---|---|---|---|
| RECAUDO / AL DÍA | 1 | MANT-RECA-CUO-SMS-1 | SMS link de pago | D-3, 8:00 | del acuerdo | 58 | pagó → fuera; AL DÍA termina aquí |
| | 2 | MANT-RECA-CUO-IVR2V-2 | Doble vía | D-1, 9:00 | del acuerdo | 34 | Marcó 1 → asesor · escuchó → puente · resto → 3 |
| | 3 | MANT-RECA-CUO-MANU-3 | Manual con link | día D, 7–10 h | del acuerdo → último contacto | ≤ 34 | tipificación |
| | 4 | MANT-RECA-CUO-SMS-4 | SMS «hoy vence» | día D, 16:00 | del acuerdo | no han pagado | D+1 sin pago → CAÍDOS |
| CAÍDOS | 1 | MANT-CAID-REC-PRED-1 | Predictivo (2 líneas) | 7:00 | del acuerdo | 461 | Habló → tipificación · no contestó → 2 · máquina → 4 · malo → 3 |
| | 2 | MANT-CAID-REC-WA-2 | SMS WhatsApp | 10:30 | celular | ramas de 1 | escribió → asesor WhatsApp |
| | 3 | MANT-CAID-REC-PRED-3 | Predictivo | 14:30 | tel. 2/3 | ramas de 1 | Habló → tipificación · resto → 5 |
| | 4 | MANT-CAID-REC-PRED-4 | Por debajo (1 línea) | día sig. 7:00 | mismo de 1 | máquinas | Habló → tipificación · resto → 5 |
| | 5 | MANT-CAID-REC-MANU-5 | Manual | día sig. 9:00 | el que contestó alguna vez | cuota ≥ $500 mil | sin contacto 5 días hábiles → solo SMS semanal |
| VENTA | 1 | MANT-VENT-LOC-SMS-1 | SMS landing | 8:00 | último contacto | 119 | aceptó → RECAUDO |
| | 2 | MANT-VENT-LOC-MANU-2 | Manual (landing asistido) | 9–12 h | último contacto | 119 | tipificación |
| | 3 | MANT-VENT-LOC-PRED-3 | Predictivo prueba | 17:00 | último contacto | no contactados | mañana paso 2 (SMS cada 3 días) |
| CALENTAR | 1 | — | Descanso | 7 días | — | 345 | — |
| | 2 | MANT-CAL-LOC-WA-2 | SMS WhatsApp | lunes 9:00 semanal | celular | 345 | escribió → asesor WhatsApp |
| | 3 | MANT-CAL-LOC-IVR-3 | IVR audio (1 WhatsApp, 2 asesor) | jueves 10:00 | mejor | 345 | marcó → manual · 30 días sin respuesta → dejar de marcar hasta el mes siguiente |
| LOCALIZADO | 1 | MANT-CONT-LOC-PRED-1 | Predictivo | 7:00 | donde contestó el titular | 1.503 | Habló → tipificación · no contestó → 3 · máquina → 5 · malo → 2 |
| | 2 | MANT-CONT-LOC-PRED-2 | Predictivo (2 líneas) | 14:30 | tel. 2/3 | malos | → 4 |
| | 3 | MANT-CONT-LOC-PRED-3 | Prueba 17:00 (2–3 líneas) | 17:00 | mismo | no contestó | → 4 |
| | 4 | MANT-CONT-LOC-WA-4 | SMS WhatsApp | 18:00 (sáb 14:00) | celular | no contactados | mañana paso 1 |
| | 5 | MANT-CONT-LOC-PRED-5 | Por debajo | día sig. 7:00 | mismo | máquinas | → paso 1 |
| PERDIDOS REC/ANT | 1–5 | MANT-PERD-REC-* / -ANT-* | Receta Perdidos | 7:00 / 14:30 / puente / día sig. 7:00 / SMS WA | mejor → 2/3 | 2.107 (un IVR mudo) | ver diagrama |
| HIS / NO LOC | 1 | MANT-PERD-HIS-IVR-1 | IVR audio | mar/jue 10:00 | mejor | 2.730 | marcó 1 → cola · 2 → WhatsApp · escuchó → 2 · malo → siguiente teléfono |
| | 2 | MANT-PERD-HIS-WA-2 | SMS WhatsApp | mismo día 16:00 | celular | escucharon / no contestaron | próxima semana |
| | 3 | MANT-PERD-HIS-MUDO-3 | IVR mudo barrido | lunes 7:00 | siguiente sin probar | 2.730 | contestó → puente · sin números → dejar de marcar |

**MORAS-ALTAS:** mismos pasos; en CAÍDOS-2 y LOCALIZADO-4 el SMS lleva `{{VALOR_OFERTA}}`.

### Textos (borrador; jurídico aprueba)

| Código | Texto |
|---|---|
| MANT-RECA-CUO-SMS-1 | QNT: {{NOMBRE}}, tu cuota de ${{VALOR_CUOTA}} vence el {{FECHA_CUOTA}}. Págala aquí y mantén tu acuerdo al día: {{LINK_PAGO}} |
| MANT-RECA-CUO-IVR2V-2 | «Hola, te habla QNT. Te recordamos que la cuota de tu acuerdo vence mañana. Si necesitas ayuda para pagar, marca 1 y te atiende un asesor.» |
| MANT-RECA-CUO-SMS-4 | QNT: {{NOMBRE}}, hoy vence tu cuota de ${{VALOR_CUOTA}}. Paga aquí: {{LINK_PAGO}} Ayuda: (601) 918 31 31 |
| MANT-CAID-REC-WA-2 | QNT: {{NOMBRE}}, tu acuerdo quedó con una cuota pendiente. Escríbenos al WhatsApp {{WHATSAPP}} y armamos una fecha que sí puedas cumplir. |
| MANT-CAID (MORAS-ALTAS) | QNT: {{NOMBRE}}, este mes puedes retomar tu acuerdo desde ${{VALOR_OFERTA}}. Escríbenos al WhatsApp {{WHATSAPP}} y lo dejamos listo hoy. |
| MANT-VENT-LOC-SMS-1 | QNT: {{NOMBRE}}, aquí está la propuesta que hablamos para tu obligación con {{ENTIDAD}}. Revísala y acéptala en línea: {{LINK_LANDING}} |
| MANT-CAL-LOC-WA-2 | QNT: {{NOMBRE}}, cuando quieras revisar opciones para tu deuda con {{ENTIDAD}}, escríbenos al {{WHATSAPP}} o llama al (601) 918 31 31. |
| MANT-CONT-LOC-WA-4 / PERD-WA-5 | QNT: {{NOMBRE}}, intentamos comunicarnos contigo por tu obligación con {{ENTIDAD}}. Escríbenos al WhatsApp {{WHATSAPP}}. |
| MANT-PERD-HIS-IVR-1 | «Hola, te habla QNT por tu obligación con {{ENTIDAD}}. Queremos ayudarte a cerrarla. Marca 1 para hablar con un asesor o 2 para recibir un WhatsApp.» |

---

## 5. JURÍDICO (QNT_JUD y QNT_PERSONA_JURIDICA)

```mermaid
flowchart TD
    subgraph CV["CAÍDOS 119 · VENTA 226"]
        J1[1 · Asesor jurídico manual<br/>7–11 h, oferta licuadora] -- sin contacto --> J2[2 · SMS WhatsApp 11:30]
        J2 --> J3[3 · 2.º intento manual<br/>16:30, tel. 2/3]
    end
    subgraph LOCJ["LOCALIZADO 2.864"]
        L1[1 · Predictivo 7:00<br/>encuentra y agenda] -- voluntad / acuerdo --> MJ[Asesor jurídico ≤ 24 h]
        L1 -- malo --> L2[2 · Predictivo tel. 2/3 14:30]
        L1 -- no contestó --> L3[3 · Prueba 17:00]
        L2 --> L4[4 · SMS WhatsApp 18:00]
        L3 --> L4
        L1 -- máquina --> L5[5 · Por debajo día sig. 7:00]
    end
    subgraph PJ["PERDIDOS REC 1.748 · ANT 3.205"]
        P1[Receta Perdidos 7:00<br/>IVR mudo → puente] -- voluntad --> MJ
    end
    subgraph HJ["HIS 6.575 · NO LOC 5.800"]
        H1[IVR audio mar/jue 7:00<br/>2 campañas ≤ 10.000] --> H2[SMS WhatsApp 15:00]
        H2 --> H3[IVR mudo barrido lunes]
        H3 -- contestó --> P1
    end
    subgraph EMP["PERSONA_JURIDICA: no localizadas 1.189"]
        E1[Email a la empresa<br/>martes 9:00] --> E2[Búsqueda manual de teléfono<br/>RUES / web, 50 por día]
        E2 --> E3[IVR audio 7–11 h, sin sábado]
    end
    subgraph CJ["CALENTAR 359"]
        K1[7 días sin llamar] --> K2[SMS WhatsApp con oferta]
        K2 --> K3[IVR audio semanal]
    end
```

| Segmento | Paso | Código | Canal | Hora | Base | Ramas |
|---|---|---|---|---|---|---|
| RECAUDO / AL DÍA | 1–4 | JUR-RECA-CUO-* | Como MAN; el paso 3 lo hace el asesor jurídico que firmó el acuerdo | D-3 / D-1 / D / D | 21 | igual que MAN |
| CAÍDOS / VENTA | 1 | JUR-CAID-REC-MANU-1 / JUR-VENT-LOC-MANU-1 | Manual jurídico | 7–11 h | 345 (≈ 6 asesores-día) | tipificación |
| | 2 | JUR-CAID-REC-WA-2 | SMS WhatsApp | 11:30 | no contactados | escribió → asesor WhatsApp |
| | 3 | JUR-CAID-REC-MANU-3 | Manual, tel. 2/3 | 16:30–18:30 | no contactados | 5 días hábiles sin contacto → WhatsApp semanal |
| CALENTAR | 1–3 | JUR-CAL-LOC-* | Descanso 7 d → SMS WhatsApp con oferta → IVR audio | semanal | 359 | marcó / escribió → manual jurídico |
| LOCALIZADO | 1 | JUR-CONT-LOC-PRED-1 | Predictivo | 7:00 | 2.864 | voluntad / acuerdo → manual jurídico ≤ 24 h · no contestó → 3 · máquina → 5 · malo → 2 |
| | 2–5 | JUR-CONT-LOC-* | tel. 2/3 14:30 → prueba 17:00 → SMS WhatsApp 18:00 → por debajo día sig. 7:00 | | ramas | mañana paso 1 |
| PERDIDOS REC/ANT | 1–5 | JUR-PERD-REC-* / -ANT-* | Receta Perdidos (IVR mudo de 4.953) | 7:00 | 4.953 | voluntad → manual jurídico |
| HIS / NO LOC | 1 | JUR-PERD-HIS-IVR-1 / JUR-LOC-NOL-IVR-1 | IVR audio (1 asesor, 2 WhatsApp) | mar/jue 7:00 | 12.375 | escuchó → 2 · malo → siguiente teléfono |
| | 2 | JUR-PERD-HIS-WA-2 | SMS WhatsApp | 15:00 | escucharon / no contestaron | próxima semana |
| | 3 | JUR-LOC-NOL-MUDO-3 | IVR mudo barrido | lunes 7:00 | NO LOC con números sin probar | contestó → puente · sin números → dejar de marcar |
| PERSONA_JURIDICA | 1 | JPJ-LOC-NOL-EMAIL-1 | Email | martes 9:00 | 1.189 no localizadas | respondió → manual |
| | 2 | JPJ-LOC-NOL-MANU-2 | Búsqueda de teléfono | diario, 50 por día por saldo | 1.189 | teléfono nuevo → LOCALIZADO |
| | 3 | JPJ-PERD-HIS-IVR-3 | IVR audio, 7–11 h, sin sábado | semanal | perdidas | marcó 1 → asesor |

Textos (solo se dice «proceso jurídico» a quien tiene etapa judicial):

| Código | Texto |
|---|---|
| JUR-CAID-REC-WA-2 | QNT: {{NOMBRE}}, tu acuerdo con {{ENTIDAD}} quedó con una cuota pendiente. Escríbenos al WhatsApp {{WHATSAPP}} y lo retomamos antes de que avance tu proceso. |
| JUR-CAL-LOC-WA-2 | QNT: {{NOMBRE}}, tienes una propuesta para terminar tu proceso con descuento. Escríbenos al WhatsApp {{WHATSAPP}} o llama al (601) 918 31 31. |
| JUR-CONT-LOC-WA-4 | QNT: {{NOMBRE}}, tu obligación con {{ENTIDAD}} está en etapa jurídica. Este mes hay descuentos. Escríbenos al WhatsApp {{WHATSAPP}}. |
| JUR-PERD-HIS-IVR-1 | «Hola, te habla QNT, área jurídica, por tu obligación con {{ENTIDAD}}. Este mes tenemos descuentos para cerrarla. Marca 1 para hablar con un asesor o 2 para recibir un WhatsApp.» |
| JPJ-LOC-NOL-EMAIL-1 | Asunto: «{{RAZON_SOCIAL}}: propuesta de pago». Cuerpo corto con la línea y el link, sin saldo ni número de obligación. |

---

## 6. EXTERNOS (AVALOGIC, QNT_COBRO, CyC)

Todo va **una campaña por cuenta** (puente: CyC 181606, AVALOGIC 181559, QNT_COBRO 181527). SMS con la marca del
satélite como remitente (supuesto) y la línea; WhatsApp solo como opción dentro del texto.

```mermaid
flowchart TD
    subgraph CVE["CAÍDOS 479 · VENTA 294"]
        E1[1 · Asesor del satélite manual<br/>8–11 h] -- sin contacto --> E2[2 · SMS «llama a la línea»<br/>11:30]
        E2 --> E3[3 · Predictivo 2 líneas<br/>día sig. 7:00]
    end
    E1 -- acuerdo QNT_COBRO --> BV[Bienvenida manual día sig.<br/>+ llamada D+1 si no paga]
    subgraph LE["LOCALIZADO 6.599"]
        L1[1 · Predictivo 8:00 por cuenta<br/>QNT_COBRO 7:00, solo tel. bueno] -- malo --> L2[2 · IVR mudo tel. 2/3<br/>13–15 h]
        L2 -- contestó --> PU[Predictivo puente]
        L1 -- no contestó --> L3[3 · Prueba 17:00]
        L2 --> L4[4 · SMS línea 18:00]
        L3 --> L4
        L1 -- máquina --> L5[5 · Por debajo día sig. 7:00]
        L6[Sábado 8:00<br/>AVALOGIC y QNT_COBRO] --> L1
    end
    subgraph PE["PERDIDOS REC 7.260 · ANT 5.893"]
        P1[Receta Perdidos por cuenta<br/>IVR mudo ≤ 10.000] --> PU
        PU -- no habló --> P5[SMS línea]
    end
    subgraph HE["HIS 10.663 · NO LOC 23.583"]
        H1[IVR mudo barrido L–V 8:00<br/>base rota en 4 días] -- contestó --> PU
        H1 --> H2[SMS línea cada 15 días]
        H2 --> H3[Sin números:<br/>dejar de marcar]
    end
    subgraph CYC["CyC"]
        C1[Predictivo solo a localizados ≤ 1 mes] --> C2[Voluntad → asesor de QNT]
        C3[Renuentes y resto de localizados:<br/>solo IVR audio semanal]
    end
```

| Segmento | Paso | Código | Canal | Hora | Base | Ramas |
|---|---|---|---|---|---|---|
| RECAUDO / AL DÍA | 1–4 | `<CUENTA>`-RECA-CUO-* | Como MAN; paso 3 manual del satélite | D-3 / D-1 / D / D | 56 | igual que MAN |
| (QNT_COBRO) acuerdo nuevo | 0 | QNT_COBRO-RECA-NUEVO-MANU-0 | Bienvenida manual: fecha, valor, medio de pago | día sig. 8:00 | acuerdos nuevos | no pagó cuota inicial D+1 → llamada manual |
| CAÍDOS / VENTA | 1 | `<CUENTA>`-CAID-REC-MANU-1 | Manual del satélite | 8–11 h | 773 | tipificación |
| | 2 | `<CUENTA>`-CAID-REC-SMS-2 | SMS línea | 11:30 | no contactados | llamó → inbound (40–56 % firma) |
| | 3 | `<CUENTA>`-CAID-REC-PRED-3 | Predictivo 2 líneas | día sig. 7:00 | resto | 5 días hábiles → SMS semanal |
| CALENTAR | 1–3 | `<CUENTA>`-CAL-LOC-* | Descanso 7 d → SMS línea → IVR audio | semanal | 792 | CyC: solo IVR |
| LOCALIZADO | 1 | `<CUENTA>`-CONT-LOC-PRED-1 | Predictivo (tel. bueno) | 8:00 (QNT_COBRO 7:00; sáb 8:00 AVALOGIC y QNT_COBRO) | 3 × ~2.200 | no contestó → 3 · máquina → 5 · malo → 2 |
| | 2 | `<CUENTA>`-CONT-LOC-MUDO-2 | IVR mudo tel. 2/3 | 13–15 h | malos | contestó → puente |
| | 3–5 | `<CUENTA>`-CONT-LOC-* | Prueba 17:00 → SMS línea 18:00 → por debajo día sig. 7:00 | | ramas | mañana paso 1 |
| PERDIDOS REC/ANT | 1–5 | `<CUENTA>`-PERD-REC-* | Receta Perdidos | 8:00 | AVALOGIC 4.102 · CyC 4.086 · QNT_COBRO 4.965 | SMS línea a quien contestó IVR y no llegó al asesor |
| HIS / NO LOC | 1 | `<CUENTA>`-LOC-NOL-MUDO-1 | IVR mudo barrido | L–V 8:00 | ≤ 10.000 por campaña | contestó → puente · malo → siguiente número |
| | 2 | `<CUENTA>`-LOC-NOL-SMS-2 | SMS línea | viernes 10:00, cada 15 días | ≤ 30.000 | llamó → inbound |
| | 3 | — | Dejar de marcar | al acabar los números | — | vuelve con número nuevo |

Textos:

| Código | Texto |
|---|---|
| `<CUENTA>`-RECA-CUO-SMS-1 | {{OPERADOR_MARCA}}: {{NOMBRE}}, tu cuota de ${{VALOR_CUOTA}} vence el {{FECHA_CUOTA}}. Págala aquí: {{LINK_PAGO}} |
| `<CUENTA>`-CAID-REC-SMS-2 | {{OPERADOR_MARCA}}: {{NOMBRE}}, tu acuerdo con {{ENTIDAD}} tiene una cuota pendiente. Llama hoy al {{LINEA}} y lo retomamos. |
| `<CUENTA>`-CONT-LOC-SMS-4 | {{OPERADOR_MARCA}}: {{NOMBRE}}, tenemos una alternativa para tu obligación con {{ENTIDAD}}. Llama hoy al {{LINEA}} o escribe al {{WHATSAPP}}. |
| `<CUENTA>`-LOC-NOL-SMS-2 | {{OPERADOR_MARCA}}: {{NOMBRE}}, te buscamos por tu obligación con {{ENTIDAD}}. Paga ${{VALOR_OFERTA}} de ${{SALDO}} este mes. Llama al {{LINEA}}. |
| CYC-CAL (audio) | «Hola, te llamamos de {{OPERADOR_MARCA}} por tu obligación con {{ENTIDAD}}. Tenemos un descuento este mes. Marca 1 para hablar con un asesor.» |

---

## 7. Cada resultado y cada tipificación → siguiente paso

### Resultados del marcador (los 14 de `flujos_seguimiento.RESULTADOS`)

| Resultado EstaQ | Caja | En IVR | En predictivo |
|---|---|---|---|
| Efectiva Audio 1 | Contestó | Mudo → puente; audio → SMS de seguimiento esa tarde | — |
| Cola Opcion (Marco 1) | Contestó | Cola del asesor → tipificación | — |
| Predictivo - Contesto Agente | Contestó | Cola → tipificación | Manda la tipificación (abajo); **no cuenta como contacto** |
| Ingreso Cola | Contestó | Si cuelga en cola → predictivo día sig. 7:00 | Igual |
| Envia WhatsApp | Contestó | Asesor de WhatsApp el mismo día | — |
| Contestada sin Procesar | No contestó | Tel. 2/3 | Sigue en el paso (EstaQ remarca) |
| Marcado, no contestado | No contestó | Tel. 2/3 a las 14:30 | Tel. 2/3 14:30 o prueba 17:00 |
| Ocupado / Remarcar | No contestó | Sigue en el paso | Sigue en el paso |
| Maquina Contestadora | Máquina | Por debajo día sig. 7:00 | Por debajo día sig. 7:00 |
| Desconectado | Número malo | Tel. 2/3; sin más → SMS o dejar de marcar (sin teléfono útil) | Igual |
| No Marcado / Pendiente Tel. 2 / 3 | Sigue | Se queda en el paso | Se queda en el paso |

### Tipificaciones del asesor

| Tipificación | Siguiente paso |
|---|---|
| NO CONTESTA / NO CONTACTO · NO CONTESTA | Sigue el flujo del segmento (tel. 2/3, SMS del final del día) |
| EQUIVOCADO / NÚMERO ERRADO / NO PERTENECE / TERCERO NO RELACIONADO | Teléfono a «equivocado» en `telefonos_estado` (nunca más) → siguiente teléfono; sin más → dejar de marcar (sin teléfono útil) |
| BUZÓN DE VOZ | Máquina → por debajo día sig. 7:00; 3 seguidos en el mismo número → tel. 2 |
| LLAMADA MUDA / CUELGA LLAMADA / TELÉFONO APAGADO | Mismo número al día siguiente; 3 veces apagado → tel. 2 |
| FUERA DE SERVICIO / SERVICIO SUSPENDIDO / DAÑADO | Número malo → tel. 2/3 |
| BLOQUEADO | Número malo; si pidió no ser contactado → lista negra |
| ENVIADO · ENVÍO NOTIFICACIÓN | No repetir SMS en 3 días; sigue la voz del flujo |
| ENVIADO · OFERTA LANDING | Esperar 24 h; si no entra → manual con landing asistido |
| NO CONTACTO · ENVÍO WHATSAPP | Asesor de WhatsApp |
| CLIENTE EN REVISIÓN | Dejar de marcar hasta que el líder lo libere |
| MENSAJE CON TERCERO · RELACIONADO | Mismo número día sig. 7:00 + SMS al titular (WA en MAN/JUD, línea en EXT); el teléfono queda «tercero» |
| RENUENTE / NO INTERESADO | Sale del predictivo → CALENTAR (7 días de descanso) |
| EN NEGOCIACIÓN CON VOLUNTAD / INFORMACIÓN CARTERA | Manual ≤ 24 h con el mismo asesor: MAN landing asistido · JUD asesor jurídico · EXT asesor del satélite (CyC: asesor de QNT) |
| ACTUALIZACIÓN DE DATOS | Vuelve a su segmento con el teléfono nuevo como principal |
| TITULAR CUELGA | No re-llamar ese día; SMS esa tarde; mañana sigue el segmento |
| ACUERDO NUEVO / SEGUIMIENTO ACUERDO / CONFIRMA PAGO | → RECAUDO / AL DÍA (QNT_COBRO: además bienvenida manual) |
| ACUERDO INCUMPLIDO | → CAÍDOS |
| RENEGOCIACIÓN | Manual ≤ 24 h |
| ACUERDO CUMPLIDO / PAZ Y SALVO | Dejar de marcar (motivo guardado) |
| NUEVO PRODUCTO · TARJETA DE CRÉDITO | Dejar de marcar en cobranza; lo toma Comercial |
| VOLVER A LLAMAR · CALLBACK | Manual a la hora pedida |
| Cualquiera nueva | NO CONTACTADO → como NO CONTESTA · TERCERO → como MENSAJE CON TERCERO · CONTACTADO → manual ≤ 24 h, y se agrega aquí |

Fuera de flujo: paz y salvo en trámite, pagado completo, pagó este mes, filtro de cartera, tutela / lista negra,
sin teléfono útil tras barrido, y las cuentas MANTENIMIENTO-QNT y MANTENIMIENTO_DIGITAL.

---

## 8. Cómo medimos

| Segmento | KPI principal | Hoy | Meta 4 semanas | Control |
|---|---|---|---|---|
| RECAUDO / AL DÍA | % de cuotas pagadas a tiempo | 20–28 % pagan (MAN) | +10 pp | pre/post (chico); el SMS D0 llega a todos |
| CAÍDOS | re-acuerdo **y** primer pago en 30 días | 25–34 % acuerdo, 2–4 % pago | pago ≥ 10 % | pre/post |
| VENTA | acuerdo ÷ base | MAN 5,7 % · JUD 0,5–0,8 % · EXT 1,1–3,2 % | MAN > 10 % · JUD ≥ 5 % · EXT ≥ 4 % (CyC ≥ 2,5 %) | pre/post |
| LOCALIZADO | contacto ÷ base · acuerdo ÷ contacto | MAN 5,1 % · JUD 5,0 % · EXT 2,2 % | +30 % | 10 % |
| PERDIDOS REC/ANT | nuevo contacto ÷ base | 1,5–4,5 % | +50 % | **20 %** |
| HIS / NO LOC | nuevos localizados ÷ base; respuestas WhatsApp / llamadas a la línea | 0,4–1,5 % | ≥ 1 % | **20 %** |
| Prueba 17:00 | contactos por 1.000 marcaciones vs 7:00 | 2–3 vs 13–25 | se apaga si no pasa de 5 | — |
| Por cuenta | acuerdos al mes | AVALOGIC 44 · QNT_COBRO 37 · CyC 18 | +25 % | separado por cuenta |

El control se toma por `Contacto__c` (hash fijo, como `control_pct` de la ruedita). Gana el flujo si supera al
control con prueba de proporciones al 90 % en 4 semanas.

---

## 9. Supuestos que hay que validar

| # | Supuesto | Quién |
|---|---|---|
| S1 | Límites de frecuencia de la Ley 2300 por día y canal no verificados; los flujos usan hasta 3 intentos de voz + 1 SMS al día | **Jurídico** |
| S2 | En JUD el asesor jurídico manual cierra mejor que el predictivo (hipótesis, no medido directo) | Líder JUD |
| S3 | ~60 llamadas efectivas por asesor/día en manual (JUD necesita ≈ 6 asesores-día; EXT ≈ 13) | Líderes |
| S4 | CyC no firma por oferta o guion, no por contacto | Líder CyC |
| S5 | En Externos el remitente del SMS es la marca del satélite | Líderes de satélites |
| S6 | Textos con amenaza de embargo o con cédula no se replican; «proceso jurídico» solo a quien tiene etapa | **Jurídico** |
| S7 | Correo de las empresas (PERSONA_JURIDICA) en Salesforce, no verificado | Líder JUD |
| S8 | Plantillas de WhatsApp aprobadas para los textos WA | Líder WhatsApp |
| S9 | AYS tuvo contactos en diciembre pero no está en `OPERADORES_EXTERNOS`; si es satélite, toma el flujo de AVALOGIC | jcdelgadillo |

---

## 10. Qué falta en Omnic para montarlo

1. Recetas nuevas en `flujos_seguimiento.RECETAS` (hoy solo `perdidos`): `recaudo`, `caidos`, `venta`,
   `calentar`, `localizados`, `perdidos_his`.
2. Canales nuevos `WA` (WhatsApp) y `MANU` (manual: no carga, genera la lista del asesor y se mide por gestiones).
3. Ramas por **tipificación del asesor** (hoy solo por resultado de EstaQ); `tipificacion_marcador.py` ya la lee.
4. Horas en la ruedita: 07:00 y SMS 18:00 (sáb 14:00); máquinas al **día siguiente 7:00** en la receta Perdidos
   (hoy 17:00).
5. Pasos con fecha relativa a la cuota (D-3, D-1, D, D+1) para RECAUDO, con la fecha de `terminator`.
6. Filas propias en la ruedita: MORAS-ALTAS, PERSONA_JURIDICA, CyC, AVALOGIC, QNT_COBRO. **No** crear filas para
   MANTENIMIENTO-QNT ni MANTENIMIENTO_DIGITAL.
7. Consultas por segmento en `consultas/flujos/`: perdidos REC/ANT/HIS por último contacto y caídos REC/ANT.
8. «Dejar de marcar» con motivo guardado.
9. Paso nuevo QNT_COBRO-RECA-NUEVO-MANU-0 (bienvenida a acuerdo nuevo).
10. Activar (fase 2) sigue pendiente: hasta entonces se guardan y se miden, y cada paso se carga a mano por
    Marcador › Enviar.
