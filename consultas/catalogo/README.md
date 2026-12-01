# Catálogo de bases (`/bases`)

Cada concepto que el negocio pide por nombre («caídos», «otras prioridades», …) tiene aquí UNA definición aprobada por
jcdelgadillo, en un `.sql` que devuelve una fila por `Contacto__c` con sus columnas de detalle y usa `@desde` / `@hasta`.
`bases.py` le agrega lo que es igual para toda base para llamar (aprobado 30/11/2026):

- **Exclusiones estándar:** paz y salvo (operador PAZ_SALVO o acuerdo PYS), `Altura_mora` −99, saldo 0, fuera del intradía,
  contacto efectivo hoy (gestiones o intradía; sin página web, Facebook ni Instagram).
- **Operación:** los 6 grupos (MANTENIMIENTO, RECAUDO, DIGITAL, RBK, JURIDICO, EXTERNOS; el resto es OTROS), regla de `ciclo._sql_grupo`.
- **Teléfono:** estrategia de Esteban (`consultas/telefonos_intradia_simulacion.py`): último contacto efectivo, llamada primero, sin bloqueados.
- **Formato:** Excel en Descargas, hoja **Base** (Consecutivo, Telefono, Contacto__c, Operador, Operacion) y hoja **Detalle**.

```bash
python consultas/catalogo/bases.py lista
python consultas/catalogo/bases.py caidos --operaciones RBK,DIGITAL,RECAUDO --desde 2026-11-01 --hasta 2026-11-28 --conteo
python consultas/catalogo/bases.py caidos --operaciones RBK,DIGITAL,RECAUDO --desde 2026-11-01 --hasta 2026-11-28
```

`--conteo` solo cuenta (segundos); sin él también busca el teléfono y deja el Excel (~30 s). Opciones: `--con-contactados-hoy`, `--sql`.

## Entradas

| Clave | Palabras clave | Definición | Parámetros | Decidido |
|---|---|---|---|---|
| `caidos` | caídos, acuerdos caídos, incumplidos | Último acuerdo abierto con una fecha de pago entre `@desde` y `@hasta` sin pagar completa. Sin días de gracia, por valor (pagado desde la firma vs. acordado acumulado), solo caídos **nuevos** del periodo. | `@desde` (1.º del mes), `@hasta` (ayer) | 30/11/2026 (152 en RBK/DIGITAL/RECAUDO, 01–28/11) |
| `otras_prioridades` | otras prioridades, OP | Mejor gestión del mes del intradía = «Otras prioridades», sin acuerdo ni pago en el mes. | `@desde` = 1.º del mes actual | 30/11/2026 (289 en RBK/DIGITAL/RECAUDO) |
| `vigentes` | vigentes, clientes vigentes, acuerdos vigentes | Último acuerdo abierto (VIGENTE, PENDIENTE APROBACION, GENERADO) cuya cuota inicial (`Fecha_Cuota_1__c`) es hoy o después, dentro de `@desde`..`@hasta`. **No quita a los contactados hoy** (muchos firmaron hoy). | `@desde` y `@hasta` = hoy (solo las cuotas que vencen hoy) | 30/11/2026 (243 en las 6 operaciones) |
| `localizados` | localizados, localizado, localizados con teléfono de contacto | Estado de contacto de **hoy** en el intradía = LOCALIZADO (`localizado_historico`: contacto efectivo en los últimos 6 meses), tenga o no contacto este mes; sin acuerdo firmado (no anulado) ni pago desde `@desde`; los acuerdos más viejos se quedan. Teléfono estándar (el del contacto o, si no, el del modelo). | `@desde` = 1.º del mes; el 1.º de un mes, usar el mes anterior (`--desde` 1.º del mes pasado) | 01/12/2026 bcrodriguez (2.355 de MANTENIMIENTO con `--desde 2026-11-01`; 2.628 solo con diciembre) |
| `renuentes` | renuentes, renuente, clientes renuentes | Mejor gestión del mes (cierre del intradía `Tablas_Mensuales.Campanas_intradia_AAAA_MM`, mes de `@desde`) con resultado RENUENTE; «No interesado» no cuenta. Salen los que después del mes firmaron acuerdo no anulado o pagaron. Operación de hoy. | `@desde`, `@hasta` = el mes (p. ej. 2026-08-01 a 2026-08-31) | 30/11/2026 (540 de RBK, agosto) |

## Cómo se agrega una entrada

1. Aclarar la definición con jcdelgadillo (todas las preguntas juntas) y mostrarle los filtros como lista sí/no.
2. Escribir `<clave>.sql`: un solo `SELECT` (puede tener `WITH`), una fila por `Contacto__c`, sin `DECLARE`, con `@desde` / `@hasta`;
   no repetir las exclusiones estándar.
3. Agregar la línea en `CATALOGO` de `bases.py` y la fila de esta tabla, con la fecha de la decisión.
4. Si una definición cambia, se cambia aquí con la fecha nueva (no se crea otra con el mismo nombre).
