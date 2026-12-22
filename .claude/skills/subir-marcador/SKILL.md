---
name: subir-marcador
description: Sube una campaña de Doble vía o Predictivo a EstaQ desde esta sesión de Claude Code, usando las mismas rutas de Omnic que Marcador › Enviar (/api/ivr/validar y /api/ivr/cargar), con todas las reglas (filtro de cartera, tutelas, excluir cargados, horario). Úsalo cuando el usuario pida «sube un doble vía», «carga un predictivo», «manda esta base al marcador» o similar. Invocar con /subir-marcador
---

# Subir Doble vía o Predictivo al Marcador (EstaQ) desde Claude

Haces lo mismo que una persona en **Marcador › Enviar** (`/ivr/campanas`), pero llamando a la app que ya
está corriendo. **Nunca** cargues directo a EstaQ (`services/estaq_api.py`, `EstaqClient`) ni importes
`app.py` (arranca el scheduler con las programaciones reales): siempre por HTTP a la app, así se aplican
filtro de cartera, tutelas/lista negra, excluir cargados, filtro de skill, señuelos, logs y bitácora.

Antes de empezar lee `docs/marcador.md` (Enviar, Una campaña por operación, Predictivos) y, para copiar
exactamente los campos que manda el formulario, la función de carga en `templates/ivr/form.html`
(cómo arma `campos`, `mapeo`, `tipo_marcado`, `excluir_duplicados`, `alcance_duplicados`, `skill`).

## 1. Pedir lo que falte (todo junto, una sola pregunta)

| Dato | Doble vía (`doble_via`) | Predictivo (`predictivo`) |
|---|---|---|
| Base | consulta SELECT/WITH (de `/bases` o del usuario) o Excel | igual |
| Nombre | prefijo «IVR DOBLE VIA …» (la app agrega « - DD MES») | prefijo «PREDICTIVO …» |
| Skill / ColaDestino | obligatoria (a dónde pasa quien marca 1) | obligatoria |
| Audios | `AudioInicial` + `AudioIVR` (.wav, ruta en disco) | ninguno |
| Día inicio / final, hora inicio | obligatorios; hora final la pone la app (19:00) | igual |
| Excluir ya cargados hoy | sí por defecto; alcance `general` / `predictivo` / `ivr` / `campanas:<ids>` | ojo: positivos de un audio → alcance `predictivo`, no `general` |
| Excluir acuerdo del mes | opcional (apagado) | opcional |
| ¿Una campaña por operación? | `/api/ivr/cargar-por-operacion` (la base trae `Operado_Por__c`; `skills` JSON por grupo) | igual |

Predictivo: siempre **4 vueltas, remarcado cada 5 min** y los estados de `revision_predictivos.py`
(la app los pone con el tipo; no los cambies). Si falta la base, usa la skill `/bases` primero.

## 2. Sesión con la app

- App en `http://localhost:5000` (la de producción con scheduler es la de jcdelgadillo; en este PC
  confirma con el usuario a qué puerto apuntar). En copia de prueba (`WOLKVOX_COPIA_PRUEBA=1`) EstaQ está
  bloqueado: dilo y para.
- Las rutas son solo Admin: inicia sesión con `requests.Session()` haciendo POST a `/login`
  (`usuario`, `clave`) leyendo las credenciales de las variables `OMNIC_USUARIO` / `OMNIC_CLAVE`.
  Si no existen, pide al usuario que las defina él en su terminal. **Nunca** escribas, imprimas ni
  guardes la clave, ni la pongas en el script ni en logs.
- El script va en el scratchpad, no en el repo.

## 3. Validar (no carga nada)

POST `/api/ivr/validar` con `query` (o `archivo`), `skill`, `excluir_duplicados`, el alcance y
`excluir_acuerdos`. Muestra al usuario: total base, quitados por filtro de cartera, tutelas/lista negra,
ya cargados hoy, fuera de la skill, acuerdo del mes y **registros válidos**. Si sale 0 o algo raro, para.

## 4. Confirmar SIEMPRE antes de cargar

Cada registro de EstaQ es una llamada real. Resume en un bloque: tipo, nombre, skill, fechas/hora,
audios, alcance, válidos y cuántas campañas se crean. Pregunta en un párrafo aparte:
«¿Subo la campaña <nombre> (<tipo>, skill <X>, <N> registros) a EstaQ?». Sin un «sí» explícito, no cargues.

## 5. Cargar

POST `/api/ivr/cargar` (multipart) con lo mismo de la validación + `tipo_marcado`, `campos` (JSON,
igual que el formulario), `mapeo` (JSON) y los .wav en `AudioInicial` / `AudioIVR` (solo doble vía).
Para cargar a una campaña que ya existe: `campana_existente=<ID>` (sin tipo ni audios).
- `campos` probado el 16/12/2026 (#183325 predictivo, #183326 doble vía, creadas y borradas):
  `Nombre`, `DiaInicio`, `DiaFinal` (AAAA-MM-DD), `HoraInicio` (HH:MM), `Factor` (líneas, "1"),
  `TiempoDial` "25", `ColaDestino` (skill), `NroPasadas`, `TiempoRemarcar`, `EstadoRemarcar1..6`
  ("on" o ""). Predictivo: `NroPasadas` "4", `TiempoRemarcar` "5", "on" en 1, 3, 4 y 5.
- `mapeo` = {"Telefono 1": "<columna>", "Nombre del Cliente": "<columna>", "Telefono 2": …}; la
  validación devuelve `telefono_col` y `columnas`. Teléfonos del intradía: `Telefono_1`, `Telefono_2`, `Telefono_3`.
- Borrar una campaña: POST `/api/ivr/estaq/campanas/<id>/accion` JSON {"accion": "borrar", "confirmar_id": "<id>"}.
- Las credenciales pueden venir de `~/.omnic_credenciales` (`usuario=` / `clave=`), que el usuario
  llena él mismo; bórralo al terminar.
- **Una sola llamada.** Nunca reintentes el POST: si falla o se corta, consulta el resultado
  (Marcador › Campañas EstaQ / En vivo o el historial de cargues) antes de hacer nada más.
- Si la app responde que está fuera del horario de contacto (Ley 2300), no lo fuerces.

## 6. Reportar

ID(s) EstaQ creados, nombre, registros cargados, señuelos, y el enlace a revisar en Marcador › En vivo.
Recuerda que en En vivo aparece la alerta si un predictivo no quedó con 4 vueltas / 5 min.
