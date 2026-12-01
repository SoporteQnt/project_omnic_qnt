---
name: bases
description: Convierte un pedido en español («dame los caídos de RBK de noviembre», «otras prioridades de DIGITAL») en una base de clientes desde BigQuery con el catálogo de definiciones aprobadas de consultas/catalogo/. Si el concepto ya está en el catálogo, corre directo; si no, pregunta todo junto, muestra los filtros sí/no, corre una vez y guarda la nueva definición. Úsalo siempre que el usuario pida una base, un listado o un Excel de clientes por concepto de negocio (caídos, otras prioridades, voluntad de pago, perdidos, localizados…), aunque no diga /bases. Invocar con /bases
---

# /bases — de pedido en español a base de clientes

Objetivo: **el menor tiempo posible**. Preguntar es barato; buscar de más, armar scripts nuevos o depurar en silencio es caro.
BigQuery responde en segundos: si algo tarda minutos, el problema es el proceso.

## Flujo

1. **Leer el pedido** y sacar: concepto (quiénes), operaciones, periodo, formato si pide otro.
2. **Buscar el concepto** en `consultas/catalogo/README.md` (tabla de entradas, columna palabras clave).
   - **Está en el catálogo** → paso 5 directo, sin preguntas ni aprobación. En la respuesta, una línea con la definición usada.
   - **No está, o el pedido cambia la definición** → paso 3.
3. **Preguntar todo junto** (un solo mensaje, con AskUserQuestion si son opciones cerradas): devolver la definición en una
   frase para que confirme o corrija, y cada duda que cambie quién entra (periodo, abonos parciales, ventana de gestiones,
   qué estado cuenta…). Nunca investigar tablas por mi cuenta para adivinar lo que él quiso decir.
4. **Mostrar los filtros como lista sí/no** (p. ej. «último acuerdo abierto: SÍ · pago en el mes: NO · operación = RBK»),
   las tablas fuente, y el `--conteo` (clientes y GB, segundos). Él aprueba una vez.
   Para probar el SQL nuevo antes de guardarlo: escribirlo como `consultas/catalogo/<clave>.sql` y correr `--conteo`.
5. **Correr una sola vez**, en primer plano:
   `python consultas/catalogo/bases.py <clave> --operaciones A,B --desde AAAA-MM-DD --hasta AAAA-MM-DD`
   Deja el Excel en Descargas (hoja Base: Consecutivo, Telefono, Contacto__c, Operador, Operacion; hoja Detalle).
   Responder con: total, por operación, cuántos salieron por cada exclusión, ruta del Excel, GB leídos.
6. **Guardar** (solo conceptos nuevos o definiciones cambiadas): `<clave>.sql` + línea en `CATALOGO` de `bases.py` + fila en
   el README con la fecha de la decisión. Avisar que hay que hacer commit para que lo vea bcrodriguez.

## Defaults aprobados (30/11/2026, no volver a preguntar)

- Exclusiones estándar (las pone `bases.py`): paz y salvo / PYS, mora −99, saldo 0, fuera del intradía, contactados hoy.
- Operación = 6 grupos: MANTENIMIENTO, RECAUDO, DIGITAL, RBK, JURIDICO, EXTERNOS.
- Teléfono = estrategia de Esteban. Formato = Excel en Descargas.
- Si pide otra cosa para un pedido puntual (con contactados hoy: `--con-contactados-hoy`; otro formato), se hace solo para ese pedido.

## Reglas

- Nada de cadenas de Python nuevas: si el concepto no cabe en `bases.py`, primero se habla con él.
- Si un número no cuadra con lo que él espera, decirlo en el momento con el SQL (`--sql`), no depurar en silencio.
- Errores de red (SSLError, timeout) al consultar: repetir una vez; si vuelve, avisar.
- Pagos siempre de `Registro_Pago__c`, nunca `Recaudo_Mes_Actual` (vacío 99,97 %). Acuerdos: `Temporal.Omnic_Acuerdos_Ultima`.
  `Fecha_Ultimo_contacto` del intradía es hora Colombia: `DATE(col)`.
- Solo lectura: nunca carga a EstaQ ni envía nada. Correos con las bases: solo borrador.
