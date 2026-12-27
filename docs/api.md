# API de la app iOS (`/api/v1/`)

Contrato de la API que usa la app de Zyra. Es independiente de la web: no usa sesión ni cookies y cada petición
va autenticada con un **token de dispositivo**. El código está en `api/`; las reglas internas, en
[arquitectura](ai/architecture.md#api-de-la-app-ios-apiv1).

## Convenciones

- **Base**: `https://<SITE_URL>/api/v1/`. Usa siempre el dominio de `SITE_URL`: en otro la web redirige con un 301 y un `POST` se rompe.
  La barra final es opcional (`/auth/login` y `/auth/login/` valen).
- **Formato**: cuerpos y respuestas en JSON (`Content-Type: application/json`). Todas las respuestas llevan `Cache-Control: no-store`.
- **Autenticación**: `Authorization: Bearer zyra_…` en todo salvo en las rutas marcadas como públicas.
- **Idioma**: `Accept-Language: es` o `en` para el texto de `detail`. El cliente debe apoyarse en `error`, que es estable y no se traduce.
- **User-Agent**: la app envía `ZyraApp/<versión> (build <n>; iOS <x.y>; iPhone)`. El prefijo `ZyraApp/` es lo que la web usa para saber que es la app; el servidor lee además la versión, el build y la versión de iOS (sin modelo ni identificadores) y los guarda en el dispositivo (`DeviceToken`) solo cuando cambian, para las estadísticas del back-office. Los User-Agent antiguos (`ZyraApp/1.0`) siguen valiendo.
- **Errores**: siempre `{"error": "<código>", "detail": "<texto para personas>"}` con el estado HTTP que corresponda, también en 404 y 405.
- **Cuentas del personal de Zyra** (`is_staff`): su token dura 12 h y no se renueva, como su sesión web.

## Token de dispositivo

- Se obtiene con `/auth/login` o `/auth/apple` y se devuelve **una sola vez**: el servidor solo guarda su hash. Si se pierde, se inicia sesión de nuevo.
- Dura 90 días (`API_TOKEN_TTL_DAYS`) y se renueva con el uso. Una cuenta que no abra la app en ese tiempo tendrá que entrar otra vez.
- Se revoca con `/auth/logout` (solo ese dispositivo), al cambiar o restablecer la contraseña (todos los de la cuenta), con
  «Cerrar sesión en todos los dispositivos» de Mi perfil y al eliminar la cuenta. Un token caducado, revocado o inexistente da el mismo `401 unauthorized`.
- Guárdalo en el Llavero de iOS, no en `UserDefaults`.

## Endpoints

| Método y ruta | Público | Para qué |
|---|---|---|
| `GET /me` | no | Arranque de la app: cuenta, equipos con rol, temporada y capacidades. Con `ETag` (304 si no cambió) |
| `GET /me/profile` | no | «Mi perfil»: cuenta (con `uses_google`, `uses_apple` y `apple_available`), ficha por equipo, preferencias y capitanías con posibles sucesores |
| `GET /me/export` | no | «Descargar mis datos» (RGPD): cuenta, preferencias, equipos, fichas con histórico SNP, informes mensuales, dispositivos y Rendimiento (con la curva del pulso); sin contraseña ni tokens. 5 por hora |
| `PATCH /me/preferences` | no | Cambia preferencias (booleanos y `monthly_scope`/`report_scope`; este último solo el capitán) |
| `POST /me/email` | no | Cambia el email con la contraseña actual y envía la confirmación (409 `no_password` en cuentas de Google; 429 a las 5/h) |
| `POST /me/password` | no | Cambia o añade la contraseña (`new_password`, `current_password` si ya hay; 403 `wrong_password`, 400 `weak_password`); revoca los demás dispositivos y deja este |
| `POST /me/sessions/revoke-others` | no | Cierra la sesión en los demás dispositivos: `{"closed": n}` |
| `PATCH /teams/<id>/me/player` | no | La persona edita su ficha: `position`, `hand`, `photo` (base64) y `remove_photo`; mismas reglas y moderación de foto que la web. 404 sin ficha enlazada; 400 `validation_error` con `fields` |
| `GET /teams/<id>/roster` | no | Plantilla del equipo: `team` (con `max_roster`), `can_manage`, `in_team`, `can_copy` y `players` (nombre, foto, posición, mano, `role`, `linked`, `in_team`). Quien gestiona ve también las bajas |
| `GET`/`POST /teams/<id>/copy` | no | Copiar jugadores desde el equipo de otra competición (SNP ↔ LAPI; capitán o gestor en los dos). GET (`?from=`): `target`, `source`, `sources`, `in_team`, `max_roster` y `candidates` (`status`: `copy`, `invite`, `member`, `already`, `other_team`; `match`). POST `{from, players: [ids]}`: copia y devuelve `copied`, `invited`, `skipped`, `in_team` y `over_limit`; 404 sin otro equipo del que copiar |
| `GET /teams/<id>/members` | no | Miembros del equipo con `role` (`captain`, `manager`, `member`). Capitán y gestores ven además `email` y `player` (la ficha de jugador enlazada a la cuenta: `id` y `name`; `null` si no tiene). El capitán ve además las acciones posibles (`can_make_manager`, `can_remove_manager`, `can_transfer`, `can_remove`), `managers_full`, `invitations` (pendientes, con `url` y `share_text`) y `link` (enlace compartido vigente); el resto, solo usuario y rol |
| `POST /teams/<id>/invitations` | no | Invita por email (capitán): `{email}`; 400 `validation_error` (`fields.email`), 502 `email_failed`; devuelve `invitation` |
| `POST /teams/<id>/invitations/link` | no | Genera el enlace compartido (capitán); el anterior deja de valer (`replaced`) |
| `POST /teams/<id>/invitations/<id>/revoke` | no | Anula una invitación pendiente (capitán) |
| `POST /teams/<id>/members/<id>/manager` | no | `{enable}`: hace gestor o devuelve a miembro (capitán); 409 `cannot_change` (máximo dos gestores) |
| `POST /teams/<id>/members/<id>/transfer` | no | Traspasa la capitanía a ese miembro (capitán; el `id` es el de `members[]` o el de `captaincies[].successors` de `/me/profile`, el mismo); él queda como miembro; 409 `cannot_transfer` |
| `POST /teams/<id>/members/<id>/remove` | no | Da de baja a un miembro y le avisa por correo (capitán); 409 `cannot_remove` |
| `POST /teams/<id>/leave` | no | Abandona el equipo; el capitán con más miembros: 409 `cannot_leave`; el único miembro cierra el equipo con `{confirm_name}` (409 `confirm_name`) |
| `GET /legal` | no | Documentos legales: `privacy`, `terms` y `cookies` |
| `GET /legal/<slug>` | no | El documento en español como `title`, `updated` y `blocks` (`heading`, `paragraph`, `list`, con negrita y enlaces en Markdown) |
| `POST /teams/<id>/players` | no | Alta de jugador (gestores): `name`, `last_name`, `position`, `hand`, `joined_season`, `photo`. `check: true` solo valida; 409 `similar_players` si hay uno parecido, y se repite con `confirm_similar: true` |
| `PATCH /players/<id>` | no | Edita un jugador (gestores): nombre, posición, mano, temporada, `photo` y `remove_photo` |
| `POST /players/<id>/leave` | no | Baja de la plantilla (como la web: con cuenta enlazada solo el capitán; el capitán no se da de baja); 409 `cannot_leave`; devuelve `open_matches` y `roster_empty` |
| `POST /players/<id>/join` | no | Alta de un jugador de baja (si dejó una cuenta se le invita por email: `invited`); 409 `cannot_join` |
| `POST /players/<id>/delete` | no | Elimina un jugador sin cuenta que no ha jugado; 409 `cannot_delete` |
| `GET /me/watch/matches` | no | Rendimiento: próximos enfrentamientos para el reloj. Con `ETag` |
| `GET /me/recordings` | no | Rendimiento: grabaciones de la cuenta (`type`, `season`, `page`) |
| `PUT`/`GET`/`PATCH`/`DELETE /me/recordings/<uuid>` | no | Rendimiento: enviar, ver, completar y borrar una grabación |
| `GET`/`DELETE /me/performance` | no | Rendimiento: comparativa del menú de inicio (con `ETag`) y borrarlo todo |
| `DELETE /me/performance/pulse` | no | Rendimiento: borrar solo el pulso |
| `GET`/`PATCH /me/performance/settings` | no | Rendimiento: permiso, pulso máximo e importación automática |
| `GET /friends` | no | Amigos: portada (perfil, partidos por aceptar, balance, solicitudes y avisos sin leer) |
| `GET`/`PATCH /friends/profile` | no | Amigos: mi perfil (público o privado y qué enseña); `preview=1`, como lo ve otra persona |
| `GET /friends/people` | no | Amigos: buscador (`q`, solo equipo y amigos) y mis listas (`list`) |
| `GET /friends/people/<id>` (`/matches`, `/followers`, `/following`) | no | Amigos: perfil de una persona, los partidos que enseña y sus listas |
| `POST`/`DELETE /friends/people/<id>/follow` y `DELETE …/follower` | no | Amigos: seguir, dejar de seguir y quitar a un seguidor |
| `POST /friends/people/<id>/block` y `…/report`; `GET /friends/blocked`, `DELETE /friends/blocked/<id>` | no | Amigos: bloquear, denunciar y desbloquear |
| `GET /friends/follow-requests` y `POST /friends/follow-requests/<id>` | no | Amigos: quién quiere seguirme y responder |
| `POST /friends/link` y `GET`/`POST /friends/link/<token>` | no | Amigos: enlace o QR para que alguien me siga (24 horas) |
| `GET`/`POST /friends/notices` | no | Amigos: avisos y marcarlos como leídos |
| `GET`/`POST /friends/matches` | no | Amigos: mis partidos (o `list=requests`, por aceptar) y apuntar uno |
| `GET`/`PUT`/`DELETE /friends/matches/<id>` | no | Amigos: ver un partido, corregirlo y borrarlo o «Yo no jugué» |
| `POST /friends/matches/<id>/answer` y `…/players/<puesto>/proposal` | no | Amigos: aceptar, proponer otro resultado y resolver la propuesta |
| `POST /friends/matches/<id>/players/<puesto>/link` y `GET`/`POST /friends/invites/<token>` | no | Amigos: enlace de un solo uso para quien no tiene cuenta |
| `GET /me/stats` | no | «Yo» (Mis estadísticas): lo de la persona en todas sus fichas (o solo las de un equipo con `team`), con filtros `season` y `match_type`. Con `ETag` |
| `GET /teams/<id>/stats/team` | no | Estadísticas · Equipo del equipo `<id>` (cualquier miembro): balance, forma, puntos, sets, récords, plantilla, SNP y asistencia. Con `ETag` |
| `GET /teams/<id>/stats/players/<player_id>` | no | Ficha de un jugador de la plantilla (la de «Yo» si es el propio): cabecera, cifras, temporadas, sets, convocatorias, compañeros, frente a la plantilla, SNP y partidos. Filtros `season` y `match_type`. Con `ETag` |
| `GET /teams/<id>/stats/pairs` | no | Estadísticas · Parejas: todas las parejas que han jugado juntas (`rows`, ordenables con `sort`: `jugados`, `mejor`, `peor`, `nombre`) y las destacadas (`best`, `worst`). Filtros `season` y `match_type`. Con `ETag` |
| `GET /teams/<id>/stats/pairs/<p1_id>/<p2_id>` | no | Ficha de una pareja: cifras, forma, racha, temporadas, tendencia, sets, local y visitante y partidos. Filtros `season` y `match_type`. Con `ETag` |
| `GET /teams/<id>/stats/rivals` | no | Estadísticas · Rivales: balance contra cada rival (`rows`, ordenables con `sort`: `rival`, `pct`, `worst`, `balance`, `last`). Filtros `season` y `match_type`. Con `ETag` |
| `GET /teams/<id>/stats/rival?team=<id>` (o `?name=`) | no | Ficha de un rival: balance, historial y mejores y peores parejas contra él. Filtros `season` y `match_type`. Con `ETag` |
| `GET /home` | no | Datos del Inicio nativo: situación de la cuenta, equipos y rol en cada uno |
| `GET /matches/<id>` | no | Ficha de un enfrentamiento del equipo de la cuenta: estado, fases, convocados, parejas, respuesta del jugador y acción principal de quien gestiona |
| `GET /ping` | no | Comprueba que el token sirve, cuándo caduca y a qué equipo pertenece |
| `POST /auth/login` | sí | Usuario o email y contraseña → token |
| `POST /auth/register` | sí | Cuenta de jugador sin club (email y contraseña; el usuario es opcional) → token |
| `POST /auth/apple` | sí | `identity_token` de Apple → token, o `409 apple_no_account` con un `link_code` si no hay cuenta (desactivado hasta configurarlo) |
| `POST /auth/apple/create` | sí | `link_code` de un `409 apple_no_account` → crea la cuenta nueva y devuelve el token |
| `POST /auth/google` | sí | `id_token` de Google → token (desactivado hasta configurarlo) |
| `GET /club/options` | sí | Competiciones, divisiones, países y categorías del alta de club |
| `POST /club/register` | sí | Crea cuenta (o usa Google) y club en una llamada → token |
| `POST /club/snp-check`, `GET /club/snp-check/<id>` | sí | Comprueba la cuenta de SNP antes de crear el club |
| `POST /auth/logout` | no | Revoca el token usado |
| `POST /auth/web-session` | no | URL de un solo uso para abrir la web ya con la sesión iniciada |
| `POST /devices` | no | Registra o actualiza el token de APNs de este dispositivo |
| `DELETE /devices` | no | Retira el registro push |
| `GET /account/access` | no | Métodos de acceso de la cuenta (contraseña, Google, Apple, email confirmado) |
| `POST /account/apple` | no | Vincula el Apple ID a la cuenta con sesión (`identity_token` y `nonce`, o `link_code`) |
| `DELETE /account/apple` | no | Desvincula el Apple ID y revoca su acceso en Apple |
| `POST /account/delete` | no | Elimina la cuenta |

### `GET /me`

```json
{"state": "ok", "user": {"username": "capi", "display_name": "Ana", "email": "capi@example.com"}, "season": "2026-2027",
 "teams": [{"id": "CLB…", "name": "Club Norte", "role": "admin", "can_manage": true, "can_admin": true, "competition": "snp", "…": "…"}],
 "suspended_clubs": [], "capabilities": {"can_manage_any": true, "can_admin_any": true, "multi_team": false, "snp_in_app": true, "performance": false, "friends": false}, "has_player": true, "has_history": true}
```

`state`, `teams` (con los mismos campos que en `/home` más `can_admin`, verdadero para el capitán), `suspended_clubs`, `has_player` y `has_history` se calculan igual que en `/home`.
Es la única respuesta de la API que se puede guardar en el cliente: lleva `ETag` y `Cache-Control: private, no-cache`; con `If-None-Match` igual responde **304** sin cuerpo.
El resto de respuestas siguen con `Cache-Control: no-store`.

### Rendimiento (datos del reloj)
Son datos de salud y siempre de quien pregunta. Mientras `capabilities.performance` de `/me` sea falso, todo responde 403 `performance_off` salvo los `DELETE`. Funciona igual sin equipo.

**Permiso.** `PATCH /me/performance/settings` con `{"consent": true}` antes del primer envío (sin él, 403 `consent_required`). También `max_pulse` (120 a 230 o `null`; al cambiarlo se recalculan las zonas de todo) `auto_import` y `save_pulse` (`true` por defecto; en `false`, los envíos siguientes se guardan sin pulso). Retirar el permiso no borra: para eso están los `DELETE`. La respuesta añade `zone_limits` (`[70, 85]`, en % del pulso máximo) e `import_since`.

**Reloj.** `GET /me/watch/matches` devuelve hasta 10 `matches`: abiertos, de hoy en adelante, con la convocatoria cerrada y la persona convocada. Un suplente no los recibe. Cada uno: `id`, `date`, `time`, `start` (ISO con zona o `null`), `rival`, `team`, `kind_label`, `friendly`, `location`, `partner` y `recorded`.

**Enviar.** `PUT /me/recordings/<uuid>`, con el identificador del ejercicio en Salud:

```json
{"source": "zyra", "kind": "team_match", "match": "MAT…",
 "start": "2026-12-19T10:02:00+01:00", "end": "2026-12-19T11:40:00+01:00", "paused_seconds": 240,
 "calories": {"active": 612, "total": 748},
 "pulse": {"avg": 141, "max": 176, "min": 88, "every_seconds": 10, "curve": [92, 95, null, 101]},
 "set_marks": [0, 2010, 3980], "device": {"watch": "Watch7,1", "app": "2.0"}}
```

- `source`: `zyra` o `apple`. `kind`: `pending` (por defecto), `training` o `team_match` (con `match`). Las horas llevan zona. `calories`, `pulse`, `set_marks` y `device` son opcionales.
- `curve`: un valor cada `every_seconds` (5 a 60) desde el inicio, con las pausas; un hueco sin lectura es `null`, nunca 0. `set_marks`: segundo en el que empieza cada set, desde 0.
- 201 la primera vez y 200 al repetirlo. Repetir actualiza los datos del reloj y respeta lo que la persona decidió después.
- `match_problem`: `null`, `not_available` (no está convocada, es suplente o ya no existe) o `taken` (ya hay otra grabación). En los dos casos la grabación se guarda como pendiente.
- 410 `recording_discarded`: la persona la borró; no reintentes. `"restore": true` la recupera si ella lo pide.

**Ver.** `GET /me/recordings` da 20 por página con `pending`, `seasons` y, en cada una, `type` (`pending`, `training`, `friendly` o `competitive`), tiempos, `calories` (con `per_hour`), `pulse`, `effort` (% en `low`, `mid`, `high`), `match`, `result` (sets `[propios, rivales]`), `won`, `partner`, `game`, `rivals` y `friend_match`. Filtros: `type`, `season`, `day` (`2026-12-17`: lo grabado ese día, para proponerlo al apuntar un partido) y `friend_match` (la grabación de ese partido). Las pendientes añaden `suggested_matches` (los de ese día) y `expires`. El detalle añade `pulse.curve`, `effort_seconds`, `max_pulse`, `phases` (pulso de inicio, mitad y final), `sets` con `sets_origin` (`adjusted`, `marked`, `estimated` o `null`: enseña `phases`) y `average` (la media de los demás partidos de su lado).

**Completar.** `PATCH /me/recordings/<uuid>`: `kind` (`training`, o `team_match` con `match`); en un entrenamiento, `friend_match` (el `id` de un partido de Amigos que la persona ha aceptado; `null` lo separa; 409 `match_not_available` o `match_taken`) o `result` (hasta 3 sets terminados con las reglas del pádel; puede quedarse en uno o en 1-1), `partner` y `rivals` (lista de uno o dos nombres); en cualquiera, `set_starts` (`null` quita el ajuste). 409 `match_not_available` o `match_taken` (con `recording_id`; `"replace": true` deja la otra pendiente). 409 `match_shared`: en el partido hay más cuentas y se cambia en Amigos. Las pendientes se borran a los 30 días. 409 `duplicate_match` (con `match_id`): lo escrito parece un partido que ya tiene en Amigos; manda `{"kind": "training", "friend_match": "<match_id>", "same": true}` para unirla a él (antes hay que haberlo aceptado) o repite con `"confirm": true` si son dos.

**Comparar.** `GET /me/performance` (`season` opcional, `all` por defecto): `competitive` y `friendly` (amistosos y entrenamientos), `all`, `ready` (los dos lados llegan a `min_matches`), `last` (con `average`), `pending` y `settings`. Cada media: `matches`, `with_pulse`, `pulse_avg`, `pulse_max`, `effort`, `thirds`, `play_seconds`, `calories_active`, `calories_total`, `calories_per_hour`, `won` y `decided`.

**Borrar.** `DELETE /me/recordings/<uuid>` (también «No es de pádel»), `DELETE /me/performance/pulse` y `DELETE /me/performance`. Lo borrado no vuelve al reimportar. El partido de un entrenamiento se conserva en Amigos si está encendido.

### Amigos (perfiles y partidos compartidos)
Mientras `capabilities.friends` de `/me` sea falso, todo responde 403 `friends_off`. Funciona sin equipo. **Ninguna respuesta de Amigos lleva datos del reloj ni dice si alguien grabó un partido**: para enseñar «Tu reloj» en la ficha, la app pide `GET /me/recordings?friend_match=<id>`, que solo devuelve lo propio. La hora de un partido la escribe la persona; no la rellenes con la de la grabación.

**Entrar.** Hasta que la persona elige, `GET /friends` da `profile: null`, `name` y `requests_count`, y lo demás responde 409 `choose_visibility`. `PATCH /friends/profile` con `{"public": true|false}` crea el perfil (201); después cambia también `show_matches` y `show_balance`, que nacen apagados. Pasar a público acepta las solicitudes pendientes.

**Personas.** Cada una: `id`, `me` (soy yo: también salgo en las listas de los demás y ahí no hay botón de seguir), `name`, `photo` (dirección de la foto que ha puesto en Amigos o `null`), `has_profile`, `public`, `following` (`yes`, `requested` o `no`), `follows_you`, `friend` (se siguen los dos), `team` (equipo común o `null`) y `matches` (los aceptados por los dos). El `id` de un compañero que no ha entrado en Amigos es el de su membresía: sirve para apuntarle un partido, no para seguirle (409 `no_profile`). `GET /friends/people?q=` busca solo entre compañeros de equipo y amigos; sin `q`, `list` es `following`, `followers`, `friends` o `team`. Listas de 20 en 20 con `page`, `pages` y `total`.

**Perfil.** `GET /friends/people/<id>`: `person`, `counts`, `visible`, `shows_matches`, `balance` (`null` si no lo enseña) y `with_you` (`together` y `against`, con los partidos que habéis aceptado los dos). Un balance es `matches`, `ready`, `won`, `lost` y `form` (los últimos cinco, `true` si ganó); por debajo de 3 partidos con ganador, `ready` es falso y solo dice cuántos hay. Un perfil privado que no sigues da `visible: false`; sus partidos y listas, 404. En `/matches`, cada fila es `date`, `result`, `won`, `partner`, `rivals` e `id` (solo si lo juegas): sale el nombre de quien aceptó el partido y tiene un perfil que puedes ver; los demás, «Jugador». Solo aparecen partidos que ha aceptado otra cuenta. En las listas de otra persona, `hidden` cuenta los perfiles que no puedes ver.

**Seguir.** `POST …/follow` responde `following`: `yes` (público) o `requested` (privado). Pide el email confirmado (403 `email_unverified`). `POST /friends/link` da `token` y `expires` (24 horas; el anterior deja de valer); quien lo abre con `POST /friends/link/<token>` sigue al momento, aunque el perfil sea privado. Bloquear corta las dos direcciones: para el otro, `not_found`. `reason` de una denuncia: `identity`, `name`, `fake_matches`, `harassment` u `other`.

**Apuntar.** `POST /friends/matches` (y `PUT` para corregir, con el mismo cuerpo entero):

```json
{"date": "2026-12-17", "time": "20:00", "place": "Club Los Olivos", "result": [[6, 3], [6, 4]],
 "partner": {"id": "PRO…"}, "rivals": [{"id": "PRO…"}, {"name": "Dani Mora"}]}
```

- `rivals` son siempre dos; un hueco es `null`. `time`, `place` y `result` son opcionales. Día: de los últimos 30 (`invalid_day`).
- Por `id` solo compañeros de equipo y amigos (409 `cannot_add_player`), una vez cada uno (400 `repeated_player`).
- 409 `duplicate_match` (con `match_id`): ya tiene uno que parece el mismo (aunque los nombres estén escritos de otra forma); repite con `"confirm": true` si son dos.
- Al corregir el día o el resultado, los demás lo aceptan otra vez y mientras conservan lo anterior (`previous`). 409 `player_accepted` si se quita a quien ya aceptó.

**Un partido**, desde quien pregunta: `id`, `version`, `date`, `time`, `place`, `result` (`[propios, rivales]`), `won`, `pairs` (su pareja primero, él delante; cada puesto: `slot`, `id`, `name`, `photo`, `me`, `state` y `can_invite`), `noted_by`, `noted_at`, `state` (`author`, `pending`, `accepted` o `disputed`), `counts`, `previous`, `expires`, `proposed`, `proposals` (solo para quien lo apuntó) y `can_accept`, `can_propose`, `can_leave`, `can_edit` y `can_delete`. El `state` de un puesto es además `expired` o `null` (sin cuenta). 404 si no lo juegas.

**Responder.** `POST …/answer` con `{"version"}` acepta; con `result` propone otro, desde su lado (409 `same_result`), y no le cuenta mientras se resuelve. 409 `match_changed`: cambió después de verlo; vuelve a pedirlo. 409 `duplicate_match` (con `match_id`): ya tenía otro que parece el mismo. Pregunta y repite con `"same": true` (es el mismo) o `"confirm": true` (son dos). Con `same` se queda uno: este, si el otro lo había apuntado la cuenta, y su grabación pasa a él; el otro, si ya se lo había aceptado a alguien. La respuesta es el partido que se queda, que puede tener otro `id`. Quien lo apuntó resuelve en `…/players/<puesto>/proposal` con `{"accept", "result"}`, el `result` de `proposals`. Una petición caduca a los 30 días. `DELETE` es «Yo no jugué» o, para quien lo apuntó, «Borrar partido»: quien lo aceptó lo conserva.

**Sin cuenta.** `POST …/players/<puesto>/link` da un `token` de un solo uso (7 días). `GET /friends/invites/<token>` enseña quién lo apuntó, el día y el resultado, sin más nombres; `POST` con `{"version"}` ocupa el puesto y lo acepta (409 `already_in_match`, o `duplicate_match` como al responder). 410 `link_expired` si caducó.

**Avisos.** `kind`: `follow`, `follow_request`, `follow_accepted`, `match_added`, `match_changed`, `match_accepted`, `match_left`, `proposed`, `proposal_accepted` y `proposal_rejected`; `text` ya viene escrito. Salen también como notificación del iPhone, salvo `match_accepted`, `match_left` y `follow_accepted`. Nunca por correo.

### `GET /me/stats` y `GET /teams/<id>/stats/team`
Estadísticas de solo lectura para la app. No calculan nada propio: juntan lo que ya calculan las funciones de `data_analyse` (las mismas que la web), así que las cifras coinciden. Filtros por parámetro (la API no tiene sesión): `season` (`2025-2026` o `all`; sin ella, la temporada actual si hay partidos en ella y, si no, `all`) y `match_type` (`competitivo` por defecto, `todos`, `amistoso` o un tipo concreto); un valor desconocido responde 400 `invalid`. En Equipo, `lado` y `orden` ordenan la tabla de plantilla como en la web. Ambas llevan `ETag`.

- `/me/stats`: `state` (`ok` o `no_player` sin ficha enlazada), `filters`, `headline` (frase calculada en el servidor), `teams`, `single_player` (con una sola ficha, para abrirla directamente), `me` (cifras de todas las fichas), `players` (una fila por ficha), `team` (el filtro recibido) y `charts` (series por competición). Con `team=<id público del equipo>` (uno de `players`), `me` y `charts` cuentan solo las fichas de ese equipo y `players` sigue con todas; un equipo que no es suyo da 400 `invalid`.
- `/teams/<id>/stats/team`: `filters`, `has_matches` y, si hay partidos cerrados, `balance`, `finals` (elegibilidad a fases finales de la temporada en curso; `null` sin esa regla), `tiebreaks`, `pairs_chart`, `game_numbers`, `sets`, `set_rows`, `records`, `form`, `league`, `points`, `venue`, `walkovers`, `attendance`, `snp` y `roster` (`side`, `sort`, `has_snp`, `min_games`: partidos mínimos para encabezar el orden por %, `matches`: enfrentamientos con partidos jugados con la temporada y el tipo elegidos (el total para el % de partidos jugados de cada fila) y `rows[]` con `enough`). Un equipo ajeno responde 404.
- `/teams/<id>/stats/players/<player_id>`: `filters`, `hero` (nombre, papel, puesto, mano, pareja habitual, puntos y puesto SNP), `summary`, `form`, `league`, `finals`, `seasons`, `trend`, `snp_seasons`, `signup`, `lineup`, `game_numbers`, `set_rows`, `partners`, `squad` (comparación calculada por `_squad_compare`) y `games`. Sin `season` vale «todas». Un jugador de otro equipo da 404.
- `/teams/<id>/stats/pairs`: `filters`, `has_matches`, `sort`, `sorts` y, si hay partidos cerrados, `min_games`, `best`, `worst` y `rows` (cada fila: `p1`, `p2`, `played`, `wins`, `losses`, `pct`); la búsqueda por nombre la hace la app.
- `/teams/<id>/stats/pairs/<p1_id>/<p2_id>`: `filters`, `p1`, `p2`, `compact` (menos de `comparison.MIN_PAIR_SHEET_GAMES` partidos juntos), `min_trend_games`, `usual_number`, `summary`, `form`, `seasons`, `trend`, `set_rows`, `venue` y `games` (todos con temporada elegida; si no, los últimos 5). Sin `season` vale «todas». Dos jugadores iguales dan 400 y uno que no es del equipo, 404.
- `/teams/<id>/stats/rivals`: `filters`, `has_matches`, `sort`, `sorts` y, si hay partidos cerrados, `rows` (cada rival: `team_id` o `null` si es un nombre escrito a mano, `name`, `friendly_only`, `played`, `won`, `drawn`, `lost`, `pct`, `points_for`, `points_against`, `league_points`, `form` y `last`); la búsqueda por nombre la hace la app.
- `/teams/<id>/stats/rival`: `filters`, `team_id`, `name`, `min_games_pair` y `detail` (mismo balance que la lista más `history` e `pairs_best`/`pairs_worst`; `null` si no hay enfrentamientos con esos filtros). Sin `team` ni `name` da 400 y un equipo que no es del club, 404.

### `GET /ping`

```json
{"device": "DVTxxxxxxxxxxxx", "expires_at": "2027-02-16T21:10:00+00:00", "team": {"name": "Club A", "crest": null}, "has_history": true}
```

`team` es el equipo propio del primer club de la cuenta, o `null` si no está en ninguno. `has_history` es verdadero si la cuenta tiene fichas, actuales o de equipos anteriores (la app ofrece entonces «Mis estadísticas» a quien no tiene equipo). La app lo comprueba al volver a primer plano para saber si salió de su equipo (o entró en uno) desde la web.

### `GET /home`

Base del Inicio nativo. Las tarjetas (próximo enfrentamiento, pendientes, «Mi forma», avisos) se añadirán a esta respuesta en las siguientes fases.

```json
{
  "state": "ok",
  "user": {"username": "ana", "display_name": "Ana"},
  "season": "2026-2027",
  "teams": [{"id": "…", "name": "Club Norte", "crest": "/media/…", "competition": "snp", "competition_name": "SNP", "has_snp": true,
             "role": "admin", "role_label": "Capitán", "can_manage": true, "division": "500", "division_label": "500"}],
  "upcoming": [{"id": "MAT…", "team_id": "…", "competition": "snp", "competition_name": "SNP", "kind_label": "Jornada 6",
                "date": "2026-11-21", "days_left": 1, "time": "17:00", "location": "Pistas Norte", "maps_url": "https://www.google.com/maps/…",
                "neutral_venue": false, "local": {"name": "Club Norte", "is_own": true, "crest": "/media/…"}, "visiting": {"name": "Club Este", "is_own": false, "crest": null},
                "me": {"state": "called", "game": 2, "points": 3, "partner": "Laura Gil"}, "web_path": "/match/…"}],
  "suspended_clubs": [],
  "has_player": true,
  "has_history": true
}
```

- `state`: `ok` (tiene equipo), `no_team` (ninguno) o `suspended` (solo tiene clubes suspendidos; sus nombres van en `suspended_clubs`). No cuentan los clubes suspendidos ni los archivados.
- `teams` va en el orden de las competiciones (SNP, LAPI…). `role` es `admin` (capitán), `manager` (gestor) o `member` (jugador); `can_manage` es cierto para capitán y gestor. `crest` y `division_label` son `null` si no hay.
- `upcoming` es el carrusel «Próximo enfrentamiento»: los enfrentamientos abiertos de todos los equipos activos que caen en la semana natural del más cercano (como en la web), por fecha. `time`, `location` y `maps_url` son `null` si no hay (`neutral_venue` quita Local y Visitante). `crest` es el escudo de cada lado, `null` sin foto o con un rival escrito a mano; `local` y `visiting` tienen la misma forma en `/matches`, `/matches/calendar` y `/matches/<id>`. `web_path` es la ficha del enfrentamiento en la web (se abre con `/auth/web-session`).
- `pending` es el «Pendiente» de quien gestiona: `rows[]` son los enfrentamientos abiertos de los equipos que gestiona, vencidos (`overdue`) y los de los próximos 14 días, por fecha, salvo los que ya tienen las parejas alineadas y están por jugar («Parejas listas»: no hay tarea hasta su día) (`match_id`, `team_id`, `competition`, `competition_name`, `rival`, `date`, `status_label`, `action`: `create_call`, `close_call`, `create_games`, `enter_results` o `close_match`; `action_label` y `web_path`, que va directo al paso que toca); `far` cuenta los de más adelante, que no se listan; `page_size` (3) es el tamaño de página de la web.
- `todos[]` es «Tus pendientes» del jugador: `kind` (`link`, `photo`, `partner`, `availability`), `text` ya traducido, `team_id` y `web_path`. `pending_count` (filas de `pending` más `todos`) es el número de la campana.
- `my_form` es la tarjeta «Mi forma» (suma las fichas de la cuenta en todas sus competiciones, como la web): `null` si no hay ficha enlazada, `{"hidden": true}` si la ocultó, y si no `season`, `stats_path` (Mis estadísticas en la web), `empty`, `has_snp`, `wins`, `losses`, `by_competition[]` (solo con varias competiciones: `code`, `name`, `wins`, `losses`, `called`, `played`, `played_pct`), `last_games[]` (`won`, `code`, `rival`, `date` `yyyy-MM-dd` y `match_id`, el enfrentamiento para abrir su ficha; del más antiguo al más reciente), `run` (`kind` `V` o `D` y `count`; la racha se muestra con 2 o más), `called`, `played`, `played_pct` y `snp` (`score`, `delta` y `chart`: `path` es el trazado escalonado en % del lienzo con `y` hacia abajo, `points[]` con `x`, `y`, `score`, `date`, más `low`, `high` y `start`; `chart` es `null` sin histórico suficiente).
- `notices[]` son los avisos del Inicio, en el orden de la web: `email` (cuenta con contraseña y email sin confirmar; `email`), `copy_invitation` (invitación de una ficha: `token`, `club` con `name`, `competition` y `competition_name`, `invited_by`, `player_name` y `returning`, que es cierto si vuelve a un equipo que dejó), `manager_welcome` (gestor recién nombrado: `team_id`, `team_name`, `has_snp`) y `manager_tip` (capitán de un equipo sin gestor y con otros miembros con cuenta a quienes nombrar: `team_id`, `team_name`). `todos[]` de tipo `availability` trae además `match_id` y `answer` (`null` sin responder o `maybe`: quien responde «Pendiente» sigue viéndolo en «Tus pendientes» hasta que diga Sí o No).
- `POST /api/v1/account/resend-verification` reenvía el email de confirmación (`{"sent": bool}`; 429 con el límite por IP de la web, 502 `email_failed`).
- `POST /api/v1/copy-invitations/<token>` con `{"action": "accept" | "decline"}` acepta o rechaza la invitación de una ficha (`{"accepted": bool}`; 404 si ya no está pendiente para la cuenta; 409 `invitation_error` si no se puede aceptar).
- `POST /api/v1/home/dismiss` con `{"notice": "manager_welcome" | "manager_tip", "team_id"?}` cierra la bienvenida de gestor (con `team_id`) o el aviso «Añade un gestor» (`{"dismissed": true}`).
- `GET /api/v1/matches/<id>` devuelve la ficha del enfrentamiento: `match` (equipos, fecha, lugar, `status_label`, `countdown`, `web_path`), `outcome` (solo con el acta cerrada: `code` V/D/E, `own`, `rival`, `league_points`), `steps[]` (cuatro fases `done`/`cur`/`todo`), `me` (mismos estados que `upcoming[].me`), `can_manage`, `primary` (solo quien gestiona, `null` con las parejas listas y el enfrentamiento por jugar: `key`, `label`, `web_path`, `enabled`, `reason`; en `close_call` también `confirm`: el aviso previo de la web con `title`, `message`, `action`, `allow_short` y `check` (`name`, `label`, `hint`) si hay casilla), `call` (apuntados o convocados, mínimo y suplentes), `games[]` (parejas propias con `id`, `players[]` (`name`, `me`), `points`, `state`, `has_result`, `sets` como `[propios, rivales]` y `score` si hay resultado), `no_show_games[]` (partidos con alguna pareja no presentada, que no van en `games`: `n` y `side` `own`/`rival`/`both`), `no_show_note` (explicación de la regla que cambia el marcador, o cadena vacía), `no_show_rule` (qué caso es; ver `close-preview`), `answer` (`can_answer`, `value`, `comment`), `preview` (la «Previa» de la web: solo con el acta abierta y si ya se jugó contra ese rival, si no `null`; `won`, `drawn`, `lost`, `played`, `points_for`, `points_against`, `league_points` (solo con liga, si no `null`), `form[]` (V/E/D, los cinco últimos, del más antiguo al más reciente), `best_pair` (`name`, `wins`, `played` o `null`) y `recent[]` (los tres últimos, el más reciente primero: `match_id`, `date`, `date_label`, `own`, `other`, `outcome`)) y, para quien gestiona (con o sin convocatoria creada), `availability` (`open`, `counts` con `yes`/`no`/`maybe`/`none`, `groups[]` con `key`, `label` y `players[]` (`name`, `comment`, `called`), `pending` y `can_remind`, solo el capitán). Para quien gestiona, `actions[]` lista las acciones del menú «Acciones» (`key`, `label`, `group` call/pairs/report/match, `web_path`, `locked`, `reason` con el motivo si está bloqueada, `danger`); se bloquean con resultados guardados. 404 si no es de un equipo activo de la cuenta.
- `PATCH /api/v1/matches/<id>` `{"date"?, "time"?, "location"?}` (solo capitán y gestores, 404 si no): cambia la fecha (`AAAA-MM-DD`), la hora (`HH:MM`; `null` la borra) y el lugar del enfrentamiento con `MatchDateForm`, como la web; lo que no llega se conserva, un lugar vacío usa el del equipo local salvo en sede neutral (obligatorio). 409 `locked` con el acta cerrada; 400 `validation_error` con `fields` (`date`, `time`, `location`). Devuelve `{"date", "time", "location", "maps_url"}`.
- `GET /api/v1/matches/<id>/report.pdf` (solo capitán y gestores; 404 si no o si no hay convocatoria): el informe de la convocatoria como `application/pdf` (nombre en `Content-Disposition`); 429 `rate_limited` por encima de 30 al minuto, como la web.
- `GET /api/v1/matches/<id>/result.jpg` (solo capitán y gestores; 404 si no o si el acta sigue abierta): la imagen del resultado de la web (`match.result_image`) como `image/jpeg`, para compartirla; 429 `rate_limited` por encima de 30 al minuto.
- `GET /api/v1/matches/<id>/lineup.jpg` (capitán y gestores): imagen JPEG de la alineación (la misma de la web) para compartirla. 404 si el acta está cerrada o aún no hay parejas alineadas; 429 si se pide más de 30 veces por minuto.
- `GET /api/v1/matches` (todos los roles): lista de Partidos con las reglas de la web (`list_match`). Parámetros: `team` (id; 404 si no es de la cuenta), `season` (`AAAA-AAAA` o `all`; por defecto la actual, `all` al buscar o filtrar por rival), `match_type` (`competitivo` o un tipo), `rival` (nombre exacto), `q` (equipo o lugar), `all=1` (también los abiertos a más de 14 días; al buscar o filtrar por rival se ven siempre) y `page` (de 12 en 12). Responde `teams`, `seasons`, `season`, `rivals`, `match_types`, `match_type`, `summary` (`played`, `won`, `drawn`, `lost`, `pending`), `matches` (`id`, `team_id`, `competition_name`, `kind_label`, `date`, `time`, `location`, `local`/`visiting` (`name`, `is_own`, `crest`), `own_is_local`, `outcome` V/E/D, `own_points`/`rival_points`, `called`, `status_label`, `pending_close`, `has_lineup` (acta abierta con parejas alineadas), `can_manage`, `group`: `action`, `upcoming` o `played`; y, con el acta abierta, `me` (los mismos estados que `upcoming[].me`) y `answer` (`can_answer`, `value`; `null` sin ficha enlazada), que se cambia con `POST /matches/<id>/availability`), `hidden_far`, `page`, `pages` y `can_create`. Orden: acción, próximos, jugados. Igual que en la web, para un jugador lo pasado con el acta abierta va en `played`, sin `outcome` ni puntos y con `status_label` «Resultado pendiente»; `pending_close` solo es cierto para quien gestiona. Con las parejas alineadas y hasta el día del enfrentamiento, quien gestiona lee «Parejas listas» y no va en `action`.
- `GET /api/v1/matches/calendar` (todos los roles): enfrentamientos de un mes por día. `month` (`AAAA-MM`; por defecto el actual; uno no válido se ignora) y `team` (opcional). Responde `month`, `prev`, `next`, `is_current`, `today`, `teams` y `days` (solo los días con enfrentamientos: `date` y `matches`, con la misma forma que la lista, por hora).
- `GET /api/v1/matches/new` (capitán y gestores): sin `team`, `{"teams": […]}` con los equipos que la cuenta gestiona (mismo formato que en `/home`), para elegir en qué liga y equipo se crea; con `?team=<id>`, además `rules` (`match_types`, `default_type`, `has_rounds`, `neutral_types`, `league_points`, `final_types`, `finals_min_regular`), `rivals` (equipos del grupo: `id`, `name`, `location`, `crest`), `rival_suggestions`, `defaults` (`location`, `time`, `round_number`, `report_scope`), `report_scopes` y `other_competitions_available`. 404 si el equipo no existe, 403 si no se gestiona.
- `POST /api/v1/matches` (capitán y gestores): crea un enfrentamiento con las reglas de `MatchForm`. Cuerpo: `team`, `mode` (`competitivo`/`amistoso`), `match_type`, `own_side` (`local`/`visiting`), `rival` (id de un equipo del grupo) o `rival_name` (amistoso y sede neutral), `rival_link` (id del equipo parecido o `new`), `start_date`, `start_time`, `location`, `round_number`, `report_scope`, `report_other_competitions`. 201 `{"id"}`; 400 `invalid_match` con `fields` (por campo; `__all__` los generales) y, si el rival escrito se parece a uno existente, `rival_matches` y `rival_exact`.
- `GET /api/v1/matches/<id>/lineup` (solo capitán y gestores; 404 si no o sin convocatoria): `exists`, `locked` (motivo si no se puede alinear: acta cerrada o convocatoria sin cerrar; `null` si sí), `pairs` (parejas que hay que completar), `ordered` (SNP: el orden cuenta y la app ordena por la suma de puntos SNP), `points` (lo que vale cada partido, p. ej. 3, 3, 2, 2, 2), `players[]` (convocados: `id`, `name`, `snp`), `games[]` (parejas actuales en orden: `id`, `n`, `points`, `players` con dos ids o `null` si no se presenta, `has_result`) y `suggestions[]` (alineaciones A y B del recomendador del informe: `key`, `title`, `win`, `expected`, `explanation`, `pairs`; vacío si `locked`).
- `PUT /api/v1/matches/<id>/lineup` `{"pairs": [[id, id], …]}` (parejas en orden de juego): crea los partidos o reasigna las parejas del partido 1, 2… con las reglas de la web (`match.lineup`). 400 `invalid_field`; 409 `locked` y 409 `invalid_lineup` con el motivo (faltan parejas, jugador repetido o ajeno a la convocatoria, partido con resultado). Devuelve `{"created", "count"}`.
- `GET /api/v1/matches/<id>/results` (solo capitán y gestores, 404 si no): `open`, `games[]` (`id`, `n`, `points`, `no_show` `own`/`rival`/vacío, `players`, `state` `win`/`loss`/vacío y `result` con `sets` como `[propios, rivales]`, `retired` e `injured` `own`/`rival`, o `null`), `can_close`, `missing` (partidos sin resultado), `future` (la fecha aún no ha llegado), `pair_no_show` e `injury_completes` (lo que admite la competición).
- `PUT /api/v1/matches/<id>/games/<game_id>/result` `{"sets": [[propios, rivales], …] (1 a 3), "retired"?, "injured"?: "own" | "rival"}`: pone o cambia el resultado con las reglas de la web (`Result.clean`). 400 `validation_error` con `fields.sets`; 409 `locked` (acta cerrada) o `no_show` (la pareja no se presentó). `DELETE` en la misma ruta borra el resultado. Ambos devuelven el partido.
- `POST /api/v1/matches/<id>/games/<game_id>/no-show` `{"side": "own" | "rival"}`: marca la pareja que no se presentó (solo competiciones con `pair_no_show`). Devuelve el partido.
- `POST /api/v1/matches/<id>/close` `{"confirm_future"?, "resend_email"?}`: cierra el acta con `match.views.close_match_now` (los puntos y el resultado final los calcula el servidor). 409 `cannot_close` (faltan partidos o resultados, o ya cerrada) y 409 `future_date` (repetir con `confirm_future`). Devuelve `{"closed": true, "summary"}`.
- `GET /api/v1/matches/<id>/call` (solo capitán y gestores, 404 si no): jugadores seleccionables para crear o editar la convocatoria. `exists`, `closed`, `min` (mínimo de la competición), `locked` (motivo si no se puede cambiar: acta cerrada o resultados guardados; `null` si sí), `finals` (`minimum`, `label`; solo en Playoffs y Fase final de la LAPI) y `players[]` por puntos SNP de mayor a menor: `id`, `name`, `snp`, `played` y `season_total` (enfrentamientos cerrados de la temporada), `answer` (`yes`, `no`, `maybe` o `null`) con `comment`, `penalties[]`, `copy_pending`, `finals_short` con `finals_played` y `selected`. Sin convocatoria llegan marcados los «Sí» del enlace de disponibilidad.
- `PUT /api/v1/matches/<id>/call` `{"players": [id, …], "force_finals"?}`: crea la convocatoria o cambia sus jugadores con las reglas de la web (`selectable_players`, `_edit_call_problem`, regla de fases finales). 400 `invalid_field` con ids ajenos o desconocidos; 409 `invalid_call` con el motivo (vacía, por debajo del mínimo con la convocatoria cerrada o jugadores quitados que están en una pareja), `locked` y `finals_rule` (hace falta `force_finals`). Devuelve `{"created", "count"}`.
- `GET /api/v1/matches/<id>/availability-link` (solo capitán y gestores, 404 si no): `url`, `text` (el texto prefabricado de la web para pegar en el grupo), `whatsapp_url` y `open`.
- `GET /api/v1/availability/<token>` (con token de la app): a qué enfrentamiento lleva un enlace de disponibilidad de la web (`/match/disponibilidad/<token>/`), para abrirlo con la app. `{match, team, open}` con los identificadores públicos del enfrentamiento y del equipo. 404 `not_found` si el enlace no existe o el capitán lo sustituyó; 403 `suspended` (equipo suspendido) o `not_member` (la cuenta no es del equipo; no se devuelve ningún dato). Mismas reglas que la web.
- `POST /api/v1/matches/<id>/availability/remind` (solo el capitán; 403 `forbidden` a un gestor): envía el correo de recordatorio a quien no ha respondido y devuelve `{"sent": n}`. 409 `closed`, `nobody_pending`, `cooldown` (con `minutes`; uno por hora y enfrentamiento) o `daily_limit` (10 al día por equipo); 502 `email_failed` si no salió ningún correo.
- `POST /api/v1/matches/<id>/availability` con `{"answer": "yes" | "no" | "maybe", "comment"?}` responde si el jugador puede jugar (el comentario solo se guarda con `maybe`; 404 si el enfrentamiento no es de la cuenta o no tiene ficha allí; 409 `closed` con la convocatoria cerrada).
- **SNP en la app apagado** (interruptor «SNP en la app móvil» de Back-office › Servicios, `ServiceSwitch.SNP_APP`): `capabilities.snp_in_app` de `/me` es `false`, `club/options` da `snp_available` falso, `club/snp-check` responde `skipped`, y todas las rutas de SNP de la app (cuenta, `snp-import*`, `home/setup/snp-sync`, alta con `mode` `snp`) responden `403 snp_web_only` (borrar la cuenta SNP sigue permitido). La app oculta esas opciones y manda a la web; la web no cambia. En `GET /home`, `setup[].snp_sync` es `null` salvo si la última búsqueda falló: entonces sale con `state` `failed`, su `message` y `can_retry` falso, para que la app diga qué ha pasado y ofrezca «Revisar cuenta SNP».
- Cuenta SNP (`api/views_snp.py`, solo capitán): `GET`/`PUT`/`DELETE /api/v1/teams/<id>/snp-account`. `GET` y `PUT` devuelven `{"has_account", "username", "readable", "last_sync_at", "last_sync_ok"}` (la contraseña no sale nunca); `PUT` con `{"username", "password"?}` (sin cuenta la contraseña es obligatoria; vacía conserva la guardada; `400 validation_error` con `fields`; `changed` falso si no cambia nada; guardar datos nuevos pone `snp_import_failures` a 0 como la web). `DELETE` es idempotente (`{"deleted": true}`).
- «Completar equipo» revisable: `POST /api/v1/home/setup/snp-sync` con `{"team_id", "review": true}` no confirma sola la búsqueda y devuelve `{"started", "import_id"}`. `GET /api/v1/teams/<id>/snp-import` da `{"closed": null | "done" | "blocked" (por qué ya no se puede lanzar otra búsqueda: equipo ya completado esta temporada o demasiados fallos; lo mismo que rechaza `snp-sync` con 409 `closed`), "import": null | {"id", "status" ("running", "ready", "error", "done", "cancelled"), "progress", "stage", "message", "error_kind", "has_changes", "to_add" [{"index", "name", "category", "score", "doubtful"}], "existing" [{"name", "player", "score"}], "teams_to_add", "same_options" [{"id", "name"}]}}`. `POST …/snp-import/<import>/confirm` con `{"same"?: {"<index>": "<id de jugador>"}}` («¿Es el mismo jugador?») crea los jugadores y actualiza los puntos (`{"message", "created_players", "position_notice"}`; 409 `not_ready`). `POST …/cancel` la cancela (idempotente).
- Rivales (`api/views_rivals.py`): `GET /api/v1/teams/<id>/rivals?search=&group=` con `can_manage`, `only_group`, `count` y `rivals` (`id`, `name`, `location`, `division`, `division_label`, `in_group`, `photo`); como `list_team` de la web, `group=0` (ver también los de fuera del grupo) solo lo respetan capitán y gestores.; para capitán y gestores añade `options` (`genders`, `countries`, `divisions`, `defaults` del equipo propio) y, en cada rival, `gender` y `country`.
- Alta y edición de rivales (`api/views_rivals.py`, capitán y gestores, mismo formulario `Teamform` que la web): `POST /api/v1/teams/<id>/rivals` con `name`, `location`, `gender`, `country`, `division`, `in_group` (por defecto `true`: copia categoría, país y división del equipo propio) y `photo` (base64); `check: true` solo valida y devuelve `similar` y `exists`; `409 similar_teams` (se confirma con `confirm_similar: true`) y `409 team_exists` (homónimo dado de baja, con su `id`); `201` con el rival. La sede (`location`) de un rival puede ir vacía. `PUT /api/v1/teams/<id>/rivals/<rival>` con los mismos campos (los que falten conservan su valor); `moved` son los enfrentamientos abiertos cuya sede se actualiza; `404` si no es un rival de ese equipo.
- Equipo propio (`api/views_own_team.py`, capitán y gestores, como la web): `GET`/`PUT /api/v1/teams/<id>/own-team` con `name`, `gender`, `country`, `division`, `location`, `default_time` (HH:MM) y `photo` (en `GET`, la ruta de la foto o `null`; en `PUT`, la imagen en base64); los que falten conservan su valor; mismo formulario que la web (`Teamform`); `400 validation_error` con `fields`; `moved` es el número de enfrentamientos abiertos cuya sede se actualiza.
- Advertencias (`api/views_penalties.py`, capitán y gestores): `GET /api/v1/matches/<id>/penalties` da `{"kinds", "penalties", "players"}`; `POST` con `{"kind", "detail"?, "players": ["<id>"]}` (motivo obligatorio, «Otro» exige detalle, solo jugadores actuales; una idéntica no se duplica: `{"created", "skipped"}`); `DELETE …/penalties/<advertencia>` la retira. 404 si no hay convocatoria.
- Ficha de un jugador de un equipo anterior: `GET /api/v1/teams/<id>/stats/players/<player_id>` también sirve la ficha propia de un equipo en el que la cuenta ya no está (`hero.history` verdadero, `squad` nulo y `hero.club` con el nombre del equipo); la de cualquier otra persona sigue siendo 404.
- `GET /api/v1/matches/<id>/close-preview`: marcador con el que se cerraría el acta, sin cerrarla (`match.views.close_preview`, mismas reglas que `close_match_now`, incluida la SNP 20.2). Solo quien gestiona (404 si no); 409 `cannot_close` si el acta ya está cerrada. Devuelve `{"can_close", "reason", "outcome" ("V"/"D"/"E"), "own_points", "rival_points", "own_missing", "rival_missing", "tiebreak", "recipients", "note", "rule", "future"}`. `note` explica la regla de parejas no presentadas que cambia el marcador (cadena vacía si no aplica); `rule` dice cuál: `""`, `own_heavy`/`rival_heavy` (0-12 / 12-0 por dos parejas o más), `both_heavy`, `same_pair`, `each_one`, `own_one`, `rival_one`.
- `POST /api/v1/matches/<id>/close-call` cierra la convocatoria (solo quien gestiona; 404 si no) con las reglas de la web (`match.views.validate_call`, regla de fases finales y envío del informe). Cuerpo opcional `{"allow_short"?, "force_finals"?, "resend_report"?}` (booleanos). Devuelve `{"closed": true, "report": "sent" | "pending" | "no_email" | "failed" | "skipped"}`. 409 `short_call` (falta gente pero la competición deja cerrar: repetir con `allow_short`), 409 `finals_rule` (repetir con `force_finals`) y 409 `cannot_close` (sin apuntados, por debajo del mínimo sin opción, o ya cerrada).
- Acciones de la ficha dentro de la app, todas `POST` sin cuerpo salvo `no-show`, solo para quien gestiona (404 si no): `/matches/<id>/reopen-call` (reabre la convocatoria; 409 `cannot_reopen` con acta cerrada, ya abierta o con parejas), `/matches/<id>/reopen` (reabre el acta; 409 `cannot_reopen` si ya estaba abierta), `/matches/<id>/resend-report` (reenvía el informe: `{"report": "sent" | "pending" | "no_email" | "failed"}`; 409 `cannot_resend` si la convocatoria está abierta; 429 a partir de 10 por hora), `/matches/<id>/no-show` (cuerpo `{"side": "own" | "rival"}`; 409 `cannot_no_show`), `/matches/<id>/undo-no-show` (409 `cannot_undo`) y `/matches/<id>/delete` (403 `forbidden` si ya tuvo el acta cerrada y no es el capitán; 409 `cannot_delete` con el acta cerrada; queda en la auditoría). Las acciones de la ficha incluyen `reopen_match` y `undo_no_show`.
- `POST /api/v1/home/my-form` con `{"hide": true | false}` oculta o vuelve a mostrar «Mi forma» (la misma preferencia que la web) y devuelve `{"hidden": …}`.
- `snp_welcome` es `null` o la bienvenida pendiente de quien dio de alta un equipo con SNP (`team_id`, `team_name`, `import_id`, `state` y `progress`). `state` es `loading` mientras se trae el equipo (`progress` 0-100); una búsqueda colgada se da por perdida (10 minutos en marcha, 30 en cola) y deja de salir. Pasa a ser `pick` cuando ya está cargado y el capitán aún no ha elegido quién es (`progress` `null`): la app muestra entonces «¿Quién eres?» en cualquier pantalla. Solo el capitán, solo la búsqueda del alta (`auto_confirm`) y hasta 30 días después; desaparece al enlazar la ficha.
- `setup[]` es la configuración del capitán o gestor, un bloque por equipo con algo que hacer (vacío si no hay nada): `team_id`, `team_name`, `competition`, `is_captain`, `snp_account_path` y, con las mismas condiciones que la portada web, `onboarding` («Primeros pasos», solo capitán: `done`, `total`, `percent` y `steps[]` con `key`, `title`, `help`, `action`, `path`, `done`, `alt_action` y `alt_path`), `season_prep` («Prepara la temporada», julio-octubre: `label`, `done`, `total`, `percent`, `is_captain` y `steps[]` con `key` `roster`, `snp` o `rivals`, `done`, `skipped`, `manual`, `captain_only`, `action`, `path`; el de SNP añade `has_account`, `sync` y `request_open`/`request_date`), `club_details` (solo capitán y mientras el equipo no tenga sede: `location`, `default_time` «HH:MM» o `null`), `snp_missing` (el capitán no ha registrado su cuenta SNP) y `snp_sync` («Sincronizar datos»: `state` `idle`, `running`, `ready` o `failed`, `message`, `can_retry`, `blocked`, `service_off`, `same_account`, `attempted_at` (fecha y hora ISO del último intento, `null` si no hubo), `progress` (0-100 de la búsqueda en curso; `null` si `state` no es `running`), `wait_label` (fecha y hora a partir de la que se puede reintentar, «20/11/2026 18:30»), `team_fix_path`). Los `path` son rutas web con `?en=<competición>` para abrirlas en la app.
- `POST /api/v1/home/setup/onboarding/dismiss` con `{"team_id"}` cierra «Primeros pasos» (solo capitán). `POST /api/v1/home/setup/season-prep` con `{"team_id", "action": "mark" | "close", "key"?}` marca `roster`, `rivals` (capitán o gestor) o `snp_skipped` (solo capitán), o la oculta con `close` (solo capitán). `POST /api/v1/home/setup/snp-sync` con `{"team_id"}` lanza «Completar equipo» como la web (`{"started": bool}`; 409 `no_account`, `closed`, `same_account`; 429 `wait` o `rate_limited`; 503 `service_off`). `POST /api/v1/home/setup/club-details` con `{"team_id", "location", "default_time"?}` guarda la sede (obligatoria) y la hora habitual del equipo propio (solo capitán; `400 validation_error` con `fields`; `{"ok": true}`). `POST /api/v1/home/setup/snp-request` con `{"team_id", "note"?}` pide la actualización a Zyra (`{"created": bool}`). 403 si el rol no basta y 404 si el equipo no es de la cuenta.
- `upcoming[].me` es el estado de la cuenta en la convocatoria: `null` si no aplica (capitán o gestor sin ficha enlazada); `{"state": …}` con `unlinked` (sin ficha enlazada), `no_call` (aún no hay convocatoria), `applied_open` (en la convocatoria abierta; lleva `answer` con lo que respondió el propio jugador: `yes`, `no`, `maybe` o vacío), `called` (convocado: `game`, `points` en juego y `partner`), `called_no_pair` (parejas aún sin alinear), `called_sub` (parejas alineadas y sin partido: suplente) (convocado, parejas sin decidir), `not_called` o `not_called_open` (también lleva `answer`).
- `display_name` es el nombre de pila o, si no hay, el usuario. `has_player`: tiene ficha enlazada en un equipo activo. `has_history`: como en `/ping`.

### `POST /auth/login`

Cuerpo: `{"login": "usuario o email", "password": "…", "device_name": "iPhone de Ana"}` (`device_name` opcional, hasta 100 caracteres).

Respuesta **201**:

```json
{"token": "zyra_…", "device": "DVTxxxxxxxxxxxx", "expires_at": "…", "user": {"username": "ana", "email": "ana@example.com"}, "team": {"name": "Club Norte", "crest": "/media/…"}}
```

`team` es el equipo propio del primer club de la cuenta (`null` si no tiene club); `crest` es la ruta o URL del escudo (`null` si no hay). Lo devuelven igual `/auth/apple`, `/auth/google` y `/club/register`.

- `401 invalid_credentials`: mismo mensaje para cuenta inexistente, contraseña mala o cuenta desactivada.
- `429 login_locked`: el freno de contraseñas es el mismo que el de la web (5 fallos por IP y usuario, 30 por cuenta, 15 min); `Retry-After` indica los segundos. Los fallos en la web y en la app se suman.

### `POST /auth/register`

Crea una cuenta sin club: la de un jugador que espera la invitación de su capitán. Cuerpo: `{"email": "ana@example.com", "password": "…", "username": "ana", "device_name": "iPhone de Ana"}`. `username` y `device_name` son opcionales.

Sin `username` (o vacío) el servidor genera uno libre a partir del email (la parte anterior a la `@`, con un número si ya existe). La app no lo pide: se cambia en el perfil y el acceso acepta usuario o email. Con `username` se usa tal cual, con las reglas de la web.

Respuesta **201** igual que `/auth/login`, con `team` a `null`; se envía el correo de confirmación.

- `400 validation_error` con `fields` (`account.email`, `account.password`, `account.username`) si algún dato no cumple las reglas de la web.
- `429 rate_limited`: mismo límite de altas por hora que la web.

### `POST /auth/apple`

Cuerpo: `{"identity_token": "<jwt>", "nonce": "<valor en claro>", "first_name"?, "last_name"?, "device_name"?}`. Respuesta **201** igual que el login.

- **Desactivado por defecto**: sin `APPLE_CLIENT_IDS` responde `404 not_found`.
- El `identity_token` lo genera iOS (no el servidor). `nonce` es el valor aleatorio **en claro**; a Apple se le pasa su SHA-256 en hexadecimal.
- Cuenta: la ya enlazada a esa identidad de Apple; si no, la que tenga el mismo email **solo si** Apple lo verificó y la cuenta lo tenía verificado; si no hay ninguna, **no se crea nada**: `409 apple_no_account` con `{"link_code", "needs_name"}`. El `link_code` es un código firmado de 10 minutos con la identidad ya verificada (y el token de revocación, si llegó `authorization_code`); `needs_name` es true si Apple no dio nombre. Con él la app pregunta «¿Ya tienes cuenta?»: «Sí» → inicia sesión (`/auth/login` o Google) y llama a `POST /account/apple` con `{"link_code"}` (mismas reglas que vincular, incluido el email confirmado); «No» → `POST /auth/apple/create`. Solo vale una vez: la identidad queda enlazada.
- `401 invalid_apple_token`: firma, app, caducidad o nonce incorrectos, o token ya usado (cada token vale una vez).
- `403 apple_email_unverified`, `403 email_blocked`.
- `409 apple_account_unconfirmed`: existe una cuenta con ese email sin confirmar; no se enlaza ni se crea nada.
- `503 apple_unavailable`: el servidor no pudo obtener las claves de Apple; reintenta.
- Apple da nombre y email solo la primera vez que una persona autoriza la app: envía `first_name` y `last_name` en esa primera llamada.
- `authorization_code` (opcional): el código de un solo uso que da Apple junto al token (`credential.authorizationCode` en iOS). Con la clave `.p8` de «Sign in with Apple» configurada (`APPLE_SIGNIN_*`), el servidor lo canjea por un `refresh_token`, que guarda cifrado para **revocar** el acceso de Apple al borrar la cuenta. Si falla, no impide entrar. `/account/apple` (vincular) lo acepta igual.

### `POST /auth/apple/create`

Cuerpo: `{"link_code", "first_name"?, "last_name"?, "device_name"?}`. Crea la cuenta nueva sin contraseña (como Google) con el email verificado por Apple y responde **201** como el login. El nombre sale del `link_code` (el que dio Apple) o del cuerpo; sin ninguno, `400 name_required` (la app pregunta «¿Cómo te llamas?» y repite con el nombre).

- `401 invalid_link_code`: código manipulado o caducado (10 min); la app vuelve a la hoja de Apple.
- `403 email_blocked`; `409 apple_already_linked` (código ya usado) y `409 apple_account_exists` (entretanto alguien registró ese email); `429 rate_limited` (mismo límite de altas que `/auth/register`); `404` sin `APPLE_CLIENT_IDS`.

### `POST /auth/google`

Cuerpo: `{"id_token": "<jwt>", "nonce": "<valor en claro>", "device_name"?}`. Respuesta **201** igual que el login.

- **Desactivado por defecto**: sin `GOOGLE_IOS_CLIENT_IDS` (ID de cliente OAuth de tipo iOS, separados por comas) responde `404 not_found`. Es independiente del `GOOGLE_CLIENT_ID` del botón de la web.
- La app obtiene el `id_token` con el flujo OAuth nativo (`ASWebAuthenticationSession`, PKCE, `scope=openid email profile`) y envía a Google el `nonce` en claro; Google lo devuelve tal cual dentro del token. El nombre sale del propio token.
- Cuenta: la ya enlazada a esa identidad de Google (la misma de la web, `allauth`); si no, la que tenga el mismo email (Google lo verificó), igual que en la web: si la cuenta no tenía ese email verificado, se anula su contraseña y se borran sus otros emails y conexiones; si no existe, se crea sin contraseña.
- `401 invalid_google_token`: firma, app, caducidad o nonce incorrectos, o token ya usado (cada token vale una vez).
- `403 google_email_unverified`, `403 email_blocked`.
- `503 google_unavailable`: el servidor no pudo obtener las claves de Google; reintenta.

### `GET /club/options`

Datos del formulario de alta: `competitions` (cada una con `code`, `name`, `full_name`, `color`, `snp` —si admite conectar la cuenta de SNP—, `divisions` y `countries` como `{code, label}`), `genders`, `google` (si se puede continuar con Google), `snp_available` y `taken`: con el token de la cuenta (opcional; sin él o inválido, `[]`) las competiciones donde ya tiene equipo, `[{competition, club, role}]` con `role` `admin`, `manager` o `member`, para no ofrecerlas al crear otro equipo.

### `POST /club/register`

Alta de club desde la app, con las mismas reglas que la web. Cuerpo:

```json
{
  "team": {"name": "", "location": "", "competition": "snp", "gender": "M", "country": "ES", "division": "500",
           "default_time": "20:30", "crest": "<imagen en base64, opcional>"},
  "captain": {"mode": "manual", "name": "", "last_name": ""},
  "account": {"username": "", "email": "", "password": ""},
  "device_name": "iPhone"
}
```

- `team.location` (sede) y `account.username` son opcionales: sin sede el equipo queda sin ella (la web sigue pidiéndola) y sin usuario el servidor genera uno libre a partir del email.
- `captain.mode` es `manual` (con `name` y `last_name`) o `snp` (con `snp_username` y `snp_password`; solo en competiciones con SNP: en las demás se ignora).
- En lugar de `account`, `"google": {"id_token", "nonce"}` usa la cuenta de Google (nueva o ya existente) sin contraseña.
- `team.crest`: imagen en base64 (hasta ~2,2 MB); se reduce y valida igual que en la web.
- Con éxito, 201 como el login, más `club` (`name`, `competition`) y, con SNP, `next_path`: la página web donde se elige qué jugador es el capitán (se abre con `/auth/web-session`); si SNP está apagado, `snp_unavailable: true`.
- `400 validation_error` con `fields`: errores por campo con clave `seccion.campo` (`team.name`, `captain.snp_username`, `account.email`, `account.password`, `team.crest`…), cada uno una lista de textos.
- `409 space_taken`: la cuenta ya tiene equipo en esa competición (como capitán, gestor o jugador); `detail` nombra el club y el papel y `taken` trae `{competition, club, role}`. `403 email_blocked`. `429 rate_limited`: 5 altas por hora y por IP (el mismo límite que la web). Errores de Google como en `/auth/google`.

### `POST /club/snp-check` y `GET /club/snp-check/<id>`

Comprueba el usuario y la contraseña de SNP **antes** de crear el club, como el alta web. Es una ayuda, no una barrera: `club/register` y `club/create` no la exigen. `POST` con `{"username", "password"}` responde `{"status", "id"}` (`pending`, `ok` o `rejected`) o `{"status": "skipped"}` si la lectura de SNP está apagada; `400 invalid_field` si falta un dato y `429 rate_limited` (6 cada 10 minutos por IP, compartido con la web). Mientras sea `pending`, `GET /club/snp-check/<id>` responde `{"status"}`: `pending`, `ok`, `rejected` o `down` (SNP no responde, o nadie la ha atendido en 90 s). Pregunta cada 3 s: las llamadas sin token tienen límite por minuto. Las credenciales se guardan cifradas solo mientras esperan.

### `GET /invitations/<token>` y `POST /invitations/<token>/accept`

Con token. `<token>` es el de la invitación del enlace web `/core/invite/<token>/` (también vale `/invite/<token>/`) (la app acepta el enlace entero o solo el código).

- `GET`: 200 `{"club": {"name", "competition", "crest", "captains": [..]}, "can_join": bool, "message": "…"}`. `can_join` es falso (con `message`) si la cuenta ya está en ese equipo o ya tiene sitio en esa competición. `404 not_found` si el código no existe; `410 invitation_invalid` si ya se usó, caducó o el club está suspendido.
- `POST`: une a la cuenta al equipo con las mismas reglas que la web y manda el correo de bienvenida. 201 `{"club", "team", "next_path"}`; `next_path` es la página web donde se elige qué jugador eres (se abre con `/auth/web-session`). `409 invitation_error` si no se puede (ya usada, ya es miembro, ya tiene equipo en la competición).

### `GET /.well-known/apple-app-site-association`

Fuera de `/api/v1/`. Para los enlaces universales: responde 404 hasta definir `APPLE_APP_LINK_IDS` (`TEAMID.bundle.id`, separados por comas); con ello sirve el JSON que Apple pide, con las rutas `/core/invite/*` (la de la web), `/invite/*` y `/match/disponibilidad/*` (enlaces de disponibilidad). Hace falta además la capacidad Associated Domains en la app (cuenta de pago de Apple).

### `POST /auth/logout`

Respuesta 200: `{"revoked": true}`. Revoca también el registro push y las sesiones web que ese dispositivo abrió con `/auth/web-session`. El siguiente uso del token da 401.

### `POST /auth/web-session`

Cuerpo opcional: `{"next": "/ruta/", "browser": true}` (`next`: ruta relativa de la web, por defecto `/`; no puede ser otro dominio, `//` ni la propia API → `400 invalid_next`; `browser`: la app abrirá la URL en Safari, no en un navegador propio, y el ticket se canjea con cualquier User-Agent).

Respuesta **201**: `{"url": "https://…/app/session/<ticket>/", "expires_at": "…"}`.

- La app debe abrir esa URL **de inmediato** en su navegador interno con el User-Agent `ZyraApp/<versión>` (la web oculta cabecera y menú con ese User-Agent).
- El ticket dura 60 s y vale una sola vez. Sin `browser` solo se canjea con ese User-Agent, así que un navegador o una vista previa de enlaces no lo gasta; con `browser` vale con cualquier User-Agent (la app lo abre en Safari justo al pedirlo y la web se ve con su cabecera y menú normales).
- Cerrar sesión en la app cierra también esa sesión web. Límite: 10 tickets por minuto y token.

### `POST /devices` y `DELETE /devices`

`POST` cuerpo: `{"apns_token": "<hex>", "environment": "production" | "sandbox", "app_version": "1.0.0"}` (`environment` por defecto `production`; `app_version` opcional). El idioma de los avisos (`es` o `en`) sale del `Accept-Language` de la petición.

- Respuesta `{"registered": true, "environment": "production"}`: **201** la primera vez y **200** al repetirlo o si APNs cambia el token (idempotente).
- Si ese token de APNs estaba en otra cuenta del mismo teléfono, pasa a esta.
- `DELETE` responde `{"registered": false}` aunque no hubiera registro.
- Aviso de **alineación** (`api/push_lineup.py`, al guardar las parejas con `PUT /matches/<id>/lineup` o desde la web): título «Ya estás alineado» y cuerpo «Partido SNP: juegas la Pareja 2 con Marta López. Sábado 20 de diciembre a las 18:00 en Pistas Norte VS Club Sur» (LAPI: «juegas el Partido 3 con…»). Si cambia el compañero o el número, o entra en la alineación, solo a ese jugador: «Tu alineación ha cambiado» y «ahora juegas la Pareja 1 con…»; quien pasa a suplente recibe «ya no juegas, pasas a suplente». Guardar sin cambios no envía nada. `collapse-id` por enfrentamiento.
- Aviso **2 horas antes** del enfrentamiento (`send_match_reminders`, cada 5 minutos, con `APNS_KEY_PATH` (o `APNS_KEY_BASE64`), `APNS_KEY_ID`, `APNS_TEAM_ID` y `APNS_TOPIC`): título «¿Estás preparado?» y cuerpo «Partido SNP: juegas a las 18:00 en Pistas Norte VS Club Sur · Pareja 2» (en LAPI, «Partido LAPI: … · Partido 2»; sin sede o sin número esa parte no sale). Lo reciben los convocados con la convocatoria cerrada que juegan (con su pareja, o sin parejas aún); los suplentes no. Una vez por cuenta y hora de inicio: si cambia la hora se avisa de nuevo. `collapse-id` por enfrentamiento y caducidad en el inicio. Apple devuelve token inexistente (410 `Unregistered`, `BadDeviceToken`): se borra el registro.

### `GET /account/access`, `POST /account/apple` y `DELETE /account/apple`

`GET` devuelve `{"password", "google", "apple", "email_verified", "apple_available"}` (booleanos); la app pinta «Cómo entras» con ello. `POST` recibe `{"identity_token", "nonce"}` como `/auth/apple` y enlaza ese Apple ID a la cuenta **sin mirar el email de Apple** (la sesión es la prueba). `DELETE` lo quita y revoca antes el acceso en Apple (si guardamos su token; si Apple falla se anota y se desvincula igual). Ambos devuelven los mismos booleanos.

- `403 email_unconfirmed`: el email de la cuenta no está confirmado; no se vincula ni desvincula (la app ofrece reenviar el enlace con `POST /account/resend-verification`).
- `409 apple_already_linked`: ese Apple ID es de otra cuenta, o la cuenta ya tiene otro.
- `409 last_access_method`: Apple es la única forma de entrar (sin contraseña ni Google); hay que añadir contraseña antes.
- `401 invalid_apple_token`, `503 apple_unavailable` y `404` sin `APPLE_CLIENT_IDS`, igual que `/auth/apple`. `404` al desvincular sin Apple vinculado.

### `POST /account/delete`

Cuerpo: `{"confirm": "<contraseña>", "delete_player": false}`. `confirm` es la contraseña o, en las cuentas sin contraseña (Apple/Google), el nombre de usuario. `delete_player: true` elimina también su ficha de jugador; si no, la ficha queda en el club sin cuenta ni foto.

Respuesta 200: `{"deleted": true}`. Revoca todos los dispositivos y borra la cuenta en una sola transacción, con las mismas reglas que la web.

- `409 account_blocked`: el capitán debe traspasar antes la capitanía (o, si es el único miembro, abandonar el club); el personal de Zyra no puede. `detail` trae el motivo para mostrarlo.
- `403 confirmation_failed`: contraseña (o usuario) incorrectos.
- `429 rate_limited`: 5 intentos por hora y usuario.
- **Revocación de Apple**: al borrar una cuenta con Apple vinculado, el servidor revoca en Apple el `refresh_token` guardado (requisito de la App Store). Necesita `APPLE_SIGNIN_KEY_*` y que la app haya mandado `authorization_code` al entrar o vincular; las cuentas anteriores a este cambio no tienen token y no se pueden revocar. Un fallo de Apple se anota y no impide el borrado.

## Códigos de error

| HTTP | `error` | Cuándo |
|---|---|---|
| 400 | `invalid_json` | El cuerpo no es un objeto JSON |
| 400 | `invalid_field` | Falta un campo, no es texto, es muy largo o no cumple el formato; `detail` nombra el campo |
| 400 | `validation_error` | Errores del formulario de alta; `fields` los da por campo |
| 400 | `invalid_next` | Destino de `web-session` no válido |
| 401 | `unauthorized` | Sin token, caducado, revocado o inexistente (`WWW-Authenticate: Bearer`) |
| 401 | `invalid_credentials` | Login fallido |
| 401 | `invalid_link_code` | Código de «Continuar con Apple» manipulado o caducado |
| 401 | `invalid_apple_token` | Token de Apple no válido, repetido o de una cuenta desactivada |
| 401 | `invalid_google_token` | Token de Google no válido, repetido o de una cuenta desactivada |
| 403 | `confirmation_failed` | Confirmación de borrado incorrecta |
| 403 | `apple_email_unverified`, `google_email_unverified`, `email_blocked` | Ver `/auth/apple` y `/auth/google` |
| 404 | `not_found` | Ruta desconocida, o Apple o Google sin configurar |
| 405 | `method_not_allowed` | Método no permitido (`Allow` lo indica) |
| 403 | `performance_off`, `friends_off` | Rendimiento o Amigos apagados por el personal |
| 410 | `link_expired` | Enlace de Amigos caducado |
| 410 | `invitation_invalid` | Invitación usada, caducada o club suspendido |
| 409 | `invitation_error` | La invitación no se puede aceptar |
| 409 | `account_blocked`, `apple_account_unconfirmed`, `apple_no_account`, `apple_account_exists`, `space_taken` | Ver cada endpoint |
| 429 | `rate_limited` | Demasiadas peticiones (`Retry-After` en segundos) |
| 429 | `login_locked` | Frenos de login |
| 503 | `apple_unavailable`, `google_unavailable` | Sin respuesta de Apple o de Google |
| 503 | `maintenance` | Servidor en modo mantenimiento: solo el personal del back-office puede usar la API. Cuerpo `{"error": "maintenance", "detail": <mensaje del personal>, "ends_at": <ISO 8601 o null>}` y `Retry-After`. Siguen abiertos `/auth/login`, `/auth/google` y `/auth/apple`; cualquier otra petición de una cuenta que no es del personal (o sin token) recibe este 503 |

## Límites

Por minuto y proceso del servidor (se ajustan por entorno): **120 por token** (`API_RATE_LIMIT_PER_MINUTE`), **30 por IP** en rutas públicas
(`API_PUBLIC_LIMIT_PER_MINUTE`) y **30 por IP con tokens inválidos** (`API_AUTH_FAILURES_PER_MINUTE`). Al pasarse: `429 rate_limited` con `Retry-After`.
La web no se ve afectada: `/api/` está fuera del freno general por IP.

## Iniciar sesión con Apple desde la app (Swift)

```swift
import AuthenticationServices
import CryptoKit

let rawNonce = UUID().uuidString + UUID().uuidString          // aleatorio, en claro
let hashed = SHA256.hash(data: Data(rawNonce.utf8)).map { String(format: "%02x", $0) }.joined()

let request = ASAuthorizationAppleIDProvider().createRequest()
request.requestedScopes = [.fullName, .email]
request.nonce = hashed                                          // a Apple, el SHA-256

// En el delegado, al recibir el ASAuthorizationAppleIDCredential `credential`:
let identityToken = String(data: credential.identityToken!, encoding: .utf8)!
// POST /api/v1/auth/apple con:
// {"identity_token": identityToken, "nonce": rawNonce,
//  "first_name": credential.fullName?.givenName, "last_name": credential.fullName?.familyName}
```

## Probar en local desde el móvil (túnel)

La app exige `https://` y un iPhone no alcanza el `127.0.0.1` del Mac, así que se expone el servidor local con un túnel (ngrok o cloudflared) y se arranca con:

```
SITE_URL= DJANGO_DEBUG=True DJANGO_BEHIND_PROXY=True \
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1,<dominio-del-túnel> \
DJANGO_CSRF_TRUSTED_ORIGINS=https://<dominio-del-túnel> \
python manage.py runserver 8000
```

- `SITE_URL=` vacío: si el `.env` lo tiene definido, Django redirige con un 301 a ese dominio y el móvil no puede seguirlo.
- `DJANGO_BEHIND_PROXY=True`: Django usa `X-Forwarded-Proto` y `web-session` devuelve una URL `https://` (con `http://` iOS la bloquea en el navegador interno).

## Lista de validación (probar la app contra el servidor)

Prueba en un entorno desplegado desde `zyra-ios`, no en producción. Sustituye `$H` por el dominio de `SITE_URL`.

1. **Login** `curl -X POST $H/api/v1/auth/login -H 'Content-Type: application/json' -d '{"login":"…","password":"…","device_name":"Pruebas"}'` → 201 con `token`. Guarda `zyra_…`.
2. **Ping** con `-H "Authorization: Bearer zyra_…"` → 200; sin cabecera → 401 `unauthorized`.
3. **Login fallido**: contraseña mala → 401 `invalid_credentials`; a los 5 fallos seguidos → 429 `login_locked`.
4. **Ruta inexistente** `GET /api/v1/nada` → 404 JSON (no HTML); `GET /api/v1/auth/login` → 405 con `Allow`.
5. **Push**: `POST /devices` con un `apns_token` de 64 hex → 201; repetir → 200; `DELETE /devices` → 200.
6. **Puente a la web**: `POST /auth/web-session` → `url`; abrirla **con User-Agent `ZyraApp/1.0`** → entra ya autenticado y sin cabecera ni menú; abrirla otra vez → no sirve; a los 60 s → no sirve.
7. **Logout**: `POST /auth/logout` → 200; repetir el `ping` → 401; la sesión web abierta en 6 queda cerrada.
8. **Cambio de contraseña**: con dos dispositivos, cambia la contraseña en la web → ambos tokens dan 401.
9. **Apple** (con `APPLE_CLIENT_IDS` configurado): desde la app, primer acceso → 201 y cuenta nueva; segundo acceso (otro token de Apple) → 201 en la misma cuenta; repetir el mismo token → 401.
10. **Borrar cuenta**: con una cuenta de prueba que no sea capitán → `POST /account/delete` con la contraseña → 200 y el token deja de servir; con un capitán → 409 con el motivo; con contraseña mala → 403.
11. **Web intacta**: iniciar sesión, cambiar la contraseña y eliminar la cuenta en la web siguen funcionando igual.
