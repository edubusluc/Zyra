# Modelo de datos (para asistentes)

Solo lo necesario para entender el dominio y no romper datos. Para los campos completos, lee el
`<app>/models.py` correspondiente. Índice general: `ZYRA_CONTEXT.md`. Verificado contra `main` el 11/11/2026.

## Mapa de relaciones

```
User ─┬─< Membership >── Club ──1:1── SnpAccount
      │                   ├─< Team (is_own: uno por club) ─< Player ─< SnpScoreHistory
      └─< Player.user     ├─< Player (club + team propio)
                          ├─< Match >── Team local / Team visiting (nullable)
                          │     └─< Game (n_game 1..5, 4 FK a Player) ─< Result (uno por Game)
                          │     └─< Call (uno por Match) ─M2M─ Player
                          │            ├─< Penalty   >── Player   └─< ReportDelivery
                          ├─< Invitation, SnpTeamImport, PhotoCheck, BlockedEmail …
```

Todos los modelos de dominio heredan `core.public_id.PublicIdModel` (campo `public_id` = prefijo
de 3 letras + 12 aleatorios; tabla de prefijos en `Readme.md` § Identificadores públicos). El `pk`
entero sigue siendo la clave de los FK. Excepciones sin `public_id`: `backoffice.UserActivity`,
`RequestMetric`, `ScheduledJob`, `QueryLog`, `friends.FriendMatchPlayer`, `friends.Follow`, `friends.Notice` y los modelos de `performance`.

## Modelos por app

### core (`core/models.py`)

- **Club**: inquilino. `slug` único (autogenerado en `save()`), `suspended_at` (suspensión desde
  back-office, no borra nada), `onboarding_dismissed_at`, `season_prep` (JSON `{year, done, closed}` de «Prepara la temporada»), `call_list_public` (el capitán publica a los jugadores la lista de convocados al cerrar la convocatoria; por defecto no). `club.own_team` → `Team(is_own=True)`.
- **UserPreference** (`core/models.py`): `user` 1:1, `my_form_hidden` (el jugador ocultó la tarjeta «Mi forma»), `match_stage_view` (bool, por defecto sí: ficha del enfrentamiento con escudos 3D y tarjeta de fase; sin él, ficha clásica), `report_scope` por defecto del selector «Datos del informe» al crear partido (se edita en «Mi perfil»); `monthly_report` (bool, por defecto sí) y `monthly_scope` (`todos`/`competitivos`) para el informe mensual; `manager_tip_dismissed_at` (el capitán cerró el aviso «Añade un gestor» de la portada). `Membership.manager_welcome_pending`: bienvenida pendiente del gestor recién nombrado.
- **MonthlyReportDelivery** (`core/models.py`): una fila por cuenta y mes (`month` = día 1) reservada antes de enviar el informe mensual; su restricción única hace idempotente `send_monthly_reports`; `manual_sends`/`last_manual_at` anotan los reenvíos a mano (`--user`).
- **Membership**: `user`, `club`, `role` ∈ {`admin` (etiqueta «Capitán»), `manager` («Gestor», como mucho `MAX_MANAGERS`=2 por club), `member`}.
  Única por (`user`, `club`). `can_manage` = capitán o gestor. El valor guardado sigue siendo `admin` aunque la interfaz diga «Capitán».
- **Invitation**: `token` único, `email` (vacío = enlace), `reusable` (enlace compartido, varios
  usos), `use_count`, `expires_at` (24 h, `INVITATION_TTL`). `Invitation.objects.pending()`.
  `player` (FK a `Player`, `CASCADE`, nulo): invitación de una ficha copiada a otro equipo (30 días,
  `players/copy.py`); al aceptarla la ficha se enlaza a la cuenta.
- **AccountNoticeLog** (`backoffice/models.py`): registro de avisos de «email sin confirmar» y de cuentas eliminadas por ese motivo; guarda copia de usuario y email, `deadline_at`, `email_sent` y quién lo hizo (`performed_by`, `SET_NULL`).
- **PhotoCheck** (`approved`/`rejected`/`unchecked`), **PhotoRemoval**, **BlockedEmail** (`email`
  único, normalizado por `core/blocklist.py`): moderación. FKs con `SET_NULL` para conservar el registro.

### api (`api/models.py`)

- **DeviceToken** (`DVT`): `user` (`CASCADE`), `token_hash` (SHA-256 único; el token en claro no se guarda), `device_name`, `last_used_at`, `expires_at`, `revoked_at`, `app_version`, `app_build`, `os_version` (los anuncia la app en su User-Agent; `api/client_info.py`).
  `DeviceToken.objects.active()` = sin revocar y sin caducar. Lógica en `api/tokens.py`.
- **PushDevice** (sin `public_id`): `device_token` (1:1, `CASCADE`), `apns_token` (único, en minúsculas), `environment` (`production`/`sandbox`), `app_version`, `language` (`es`/`en`, del `Accept-Language` al registrarse). Se borra al revocar el token del dispositivo o eliminar la cuenta; el mismo token de APNs en otra cuenta pasa a esa cuenta, y se borra solo si Apple dice que ya no existe. Lógica en `api/push.py`.
- **MatchPushNotice** (sin `public_id`): aviso push «2 horas antes» ya enviado a una cuenta (`match`, `user`, `start_at`; único por los tres). Si cambia la hora del enfrentamiento se avisa de nuevo. Lógica en `api/push_reminders.py`.
- **AppleIdentity** (sin `public_id`): `user` (1:1, `CASCADE`), `subject` (`sub` de Apple, único), `client_id` (app o Services ID) y `refresh_token` (cifrado, para revocar el acceso al borrar la cuenta). Enlaza la cuenta con «Iniciar sesión con Apple». Lógica en `api/apple_accounts.py`, `api/access.py` y `api/apple_tokens.py`.
- **WebLoginTicket** (sin `public_id`, no sale en URLs): `device_token` (`CASCADE`), `ticket_hash` (SHA-256 único), `next_path`, `expires_at` (60 s), `used_at`, `session_key` (sesión web que creó, para cerrarla al revocar el dispositivo). Lógica en `api/web_session.py`.

### team (`team/models.py`)

- **Team**: `club`, `is_own` (máx. uno por club: `unique_own_team_per_club`), `in_group`,
  `gender` (`M`/`F`), `country`, `division` (`future`/`500`/`1000`/`grand_slam`), `location`, `photo`,
  `default_time` (hora habitual en casa, nula; solo el equipo propio). `Team.save()` propaga `gender` a sus jugadores. La unicidad de nombre por división NO está en BD:
  la hace `team/forms.py` `Teamform.clean`.

### players (`players/models.py`)

#### Player

- `club` y `team` (siempre el equipo propio; `save()` lo asigna si falta y copia `gender`).
- `user` (enlace a la cuenta, `SET_NULL`); única por (`club`, `user`) cuando no es nulo.
- `past_user` (`SET_NULL`, `related_name="past_players"`): la cuenta que fue esta ficha. Se rellena en
  `core.services.remove_membership` (al salir del club o sacarlo el capitán; el «Desenlazar» manual no lo guarda) y se vacía al
  volver a enlazar esa cuenta (`save()`). Con ella «Mis estadísticas» (`spaces.my_players`) sigue mostrando la ficha.
- `left_on` (fecha): día de la baja (`in_team=False`) o de la salida del club; `save()` y `manage_roster` lo mantienen. Las
  convocatorias posteriores no cuentan en «te apuntas» (`calls_by_season`, `aligned_by_season`, `signup_by_player`).
- `emails_muted` (el capitán silencia los recordatorios del club a ese jugador), `in_team` (False = ya no está en la plantilla, se conserva para estadísticas), `snp_score`,
  `joined_season` (`AAAA-AAAA`, selector con las de `season_choices`; las convocatorias anteriores no cuentan en sus estadísticas, `joined_by`), `position`, `skillfull_hand` (sic).
- Mostrar siempre `full_name` / `short_name` (caja de título; mayúsculas solo en titulares por CSS); lo guardado no se toca.
- `copied_from` (FK a sí mismo, `SET_NULL`, `related_name="copies"`): ficha de la que se copió con
  «Copiar jugadores». Las fichas con la misma `user` comparten nombre, apellidos y foto (`SHARED_FIELDS`).
- Temporada: de septiembre a agosto (`SEASON_START_MONTH = 9`, `current_season()`).

#### SNP

- **SnpAccount**: 1:1 con `Club`; `username_encrypted` / `password_encrypted` (Fernet,
  `core/crypto.py`); estado de la última sincronización (`last_sync_*`).
- **SnpScoreHistory**: un punto por jugador y día (`unique_snp_score_per_player_day`).
- **SnpTeamImport**: búsqueda de «Completar equipo»; `status` ∈ running/ready/error/done/cancelled,
  `source` web/backoffice, listas JSON `to_add`, `existing`, `created_players` y, de los equipos del grupo, `teams_to_add`, `teams_existing`, `created_teams`.

- **SnpUpdateRequest**: «Pedir actualización a Zyra» (`club`, `requested_by`, `note` ≤200, `status` open/done, `created_at`, `done_at`, `done_by`). Restricción: solo una `open` por club.

### match (`match/models.py`)

- **Match**: `club`, `local`, `visiting` (FK a `Team`, nullable), `start_date`, `match_type`
  (`enfrentamiento`/`reto`/`playoff`/`liga`/`fase_final`/`amistoso`; los de cada competición en
  `core.competitions`), `round_number` (jornada de liga, opcional), `no_show` (`own`/`rival`: no presentado, acta cerrada sin partidos; `no_show_backup` guarda las parejas y resultados para devolverlos al quitarlo), `draft_mode` (True = acta abierta), `result`
  (`Victoria Local`/`Victoria Visitante`/`EMPATE`/`NONE`), `result_points` (`"7/5"`; formato
  antiguo `"7-5"`, ver `match.views.split_points`), `season` y `location` (rellenos en `save()` solo
  si están vacíos; `location` es copia, no enlace), `rival_name` (amistoso con rival escrito a mano:
  ese lado queda `NULL`), `report_scope` (`todos`/`competitivos`: partidos que alimentan el informe PDF). Usar `local_name`, `visiting_name`, `rival_label`, `own_is_local`, nunca `match.local.name` a pelo.
- **Game**: `match`, `n_game` 1..5 (único por match + `CheckConstraint`), `player_1/2_local`,
  `player_1/2_visiting` (`SET_NULL`), `removed_player_names` (JSON), `score` (3 en partidos 1–2,
  2 en 3–5, `match.lineup.game_points`; con parejas no presentadas los fija `match/pair_no_show.py` al cerrar),
  `winner` (`Local`/`Visitante`), `draft_mode`, `no_show` (`own`/`rival`/`both`: pareja no presentada, SNP;
  sin resultado ni jugadores).
  Solo se rellenan los jugadores del lado del equipo propio. `save()` llama a `clean()`.
- **Result**: uno por `Game` (`unique_result_per_game`; el FK se llama `results` pese a ello),
  sets `set1..3_local/visiting` (sets 2 y 3 nullable) y `retired` (finalizado por lesión, admite resultado incompleto) con `injured_side` (pareja lesionada; en SNP y LAPI se completa para la sana). `save()` valida con `match/scoring.py` y normaliza el set 3 no jugado.

### call, callLog, penalty

- **Call** (`call/models.py`): una por `Match` (`unique_together`), M2M `players`, `draft_mode`
  (True = abierta).
- **Availability** (`call/models.py`): respuesta de un jugador al enlace de disponibilidad, única por (`match`, `player`); `answer` yes/no/maybe, `comment` (≤200, solo con «Pendiente»; se borra al cerrar el acta). Cambiar fecha u hora del `Match` no la borra. El enlace usa `Match.availability_token` (impredecible; migración `match/0018` lo crea para los enfrentamientos abiertos).
- **PairingAnalysis** (`call/models.py`): una por `Call` cerrada; `payload` (JSON del motor `match/pairing/engine.py`: alineación recomendada, alternativas, niveles y avisos), `engine_version`, `rules_version` e `inputs_hash`. Se crea al cerrar la convocatoria (`match/pairing/store.py`: `refresh` en `close_call` y en la API), se rehace si cambian los convocados con la convocatoria cerrada y se borra al reabrirla; un fallo del cálculo nunca impide cerrar.
- **ReportDelivery**: cola de envío del PDF, única por (`call`, `email`); `status`
  pending/sent/failed, `attempts`, `next_attempt_at`.
- La app `callLog` ya no tiene modelos (`0002_delete_calllog` borró `CallLog`): solo la página de advertencias.
- **Penalty** (`penalty/models.py`): advertencia; `player`, `call`, `kind` (código del motivo: `no_show`, `late`, `late_drop`, `conduct`, `other`; se traduce al pintarlo con `display_reason`) y `reason` (detalle libre, obligatorio solo en `other`). Las anteriores al motivo quedaron como `other`; su texto automático «Advertencia en el partido…» se vació en la migración 0003.

### friends (`friends/models.py`)

Perfiles, seguidores y partidos entre cuentas, sin club. No importa `performance` ni tiene relación con una grabación (`friends/tests.py`), y la consola SQL no puede leer estas tablas.

- **FriendProfile** (`PRO`, 1:1 con la cuenta, solo desde que elige): `public`, `show_matches`, `show_balance`, `photo` (en `media/friends`, moderada con `PhotoCheck`) y el enlace para seguirle (`link_token`, `link_expires_at`).
- **Follow**: `follower` → `followed`, único; sin `accepted` es una solicitud. **Block** (`BLO`): `blocker` y `blocked`, vale en las dos direcciones. **Report** (`DEN`): denuncia con motivo cerrado, sin texto libre. Las tres se borran con cualquiera de las dos cuentas.
- **FriendMatch**: `creator` (`SET_NULL`: sin él, lo conservan quienes lo aceptaron), `played_on`, `start_time` y `place` (los escribe la persona, nunca salen de la grabación), `sets` (`[primera pareja, segunda pareja]`), `version` y `refused` (quienes dijeron «Yo no jugué»). `seen_by(user)` lo da desde su lado y con lo que aceptó, o None si no le cuenta.
- **FriendMatchPlayer**: puesto `slot` (1 quien lo apunta, 2 su pareja, 3 y 4 los rivales; único por partido) con cuenta (`user`, `SET_NULL`, una vez por partido) o nombre escrito. Con cuenta: `state` (`pending`, `accepted`, `disputed`), `asked_at`, `counted_on` y `counted_sets` (lo que le cuenta) y `proposed_sets`; sin cuenta puede llevar un enlace de un solo uso.
- **Notice**: aviso para `user` de lo que hizo `actor`, con el partido si lo hay. Se borra a los 90 días. Al eliminar una cuenta, `friends.services.leave_every_match` (señal) la saca de sus partidos.

### performance (`performance/models.py`)

Datos de salud: cuelgan de la cuenta, no del club, y la consola SQL no puede leer estas tablas (`backoffice.sql.HIDDEN_TABLES`). Sin `public_id`: en la URL va el identificador del ejercicio en Salud, siempre filtrado por cuenta.

- **Recording**: `user` (`CASCADE`), `workout_id` (UUID, único por cuenta), `source` (`zyra`/`apple`), `kind` (`pending`/`training`/`team_match`), `match` (`SET_NULL`; único por cuenta) con copia de fecha, rival y tipo que se actualiza justo antes de borrar el enfrentamiento (señal `keep_match_copy`), tiempos, calorías, pulso, `zones` y `thirds` (calculados de la curva), `set_marks`/`set_adjusted` y `friend_match` (`SET_NULL`; único por cuenta): el partido con el resultado y los nombres de un entrenamiento, si se escribieron (`Recording.training_data`).
- **PulseCurve** (1:1, `CASCADE`): la curva, aparte para no leerla en listas ni medias.
- **PerformanceSettings** (1:1 con la cuenta): `consent_at` (permiso), `max_pulse`, `save_pulse`, `auto_import`, `import_since`. **DiscardedWorkout**: ids borrados, para no reimportarlos.

### backoffice (`backoffice/models.py`)

`UserActivity` (1:1 user), `RequestMetric` (una fila por minuto), `ScheduledJob` (estado de cada
proceso de `backoffice/jobs.py`, `running_since`, `heartbeat_at`), `JobRun` (salida y estado de cada
ejecución), `SavedQuery`, `QueryLog`, `ImportJob` (permite deshacer importaciones), `SchedulerState` (último paso del lanzador),
`AuditLog` (quién del personal hizo qué; se escribe con `backoffice.audit.audit()`), `DailyActivity` (usuario, día y plataforma `web`/`app`/`unknown`,
fuente de DAU/WAU/MAU), `LoginStat` (contador diario de inicios de sesión por método, plataforma y resultado, sin usuario; `backoffice/logins.py`), `MaintenanceWindow` (periodo de mantenimiento: inicio, fin opcional, mensaje, quién lo activó/terminó; `backoffice/maintenance.py`), `EmailEventStat` (contador diario de eventos de Brevo: entregado, rebotes, bloqueado, spam, baja; webhook en `backoffice/brevo.py`, sin direcciones), `PrivacyStat` (contador mensual de cuentas borradas y descargas de datos por plataforma, sin usuario; `backoffice/privacy.py`), `RouteStat` (peticiones por endpoint, día y plataforma con histograma de tiempos, `backoffice/routestats.py`), `SignupInfo` (método y plataforma de alta de cada cuenta, `backoffice/signup.py`), `DailyMetric` (resumen diario, con DAU/WAU/MAU por plataforma y solapamiento), `ErrorEvent` (500 y peticiones de más de 3 s), `HealthSample` (muestra cada 5 min de la web `/healthz/`, la base de datos, el disco, la memoria y la carga; los campos no medidos quedan nulos; `backoffice/serverhealth.py`, se purga a los 90 días),
`ClubCrm`/`ClubNote`/`FollowUpTask` (seguimiento comercial de clubes), `EmailLog` (cada correo, vía
`LoggingEmailBackend`) y `AlertState` (para avisar una sola vez).

## Trampas de `related_name`

Nombres que confunden al leer consultas (los tres primeros ya se aclararon en 2026-10) [V]:

| Relación | Acceso inverso real |
|---|---|
| `Player.team` | `team.team_players` (jugadores del equipo; antes `team.team`) |
| `Call.match` | `match.match` (convocatorias del partido) |
| `Call.players` | `player.calls` (convocatorias del jugador; antes `player.players`) |
| `Penalty.player` / `Penalty.call` | `player.penalties` (antes `player.player`) / `call.call` |
| `Game.player_1_local` … | `player.player_1_local`, etc. |
| `Result.game` | `game.results` (aunque solo hay uno) |

Renombrarlos exige migración y tocar vistas, estadísticas, plantillas y `populate_db.py`.

## Borrados en cascada (qué se pierde)

- Cerrar un **Club** (`core.services.archive_club`, `Club.archived_at`) no borra nada del historial; borrarlo del todo
  (`core.services.delete_club`, solo personal) borra equipos, jugadores, partidos, convocatorias,
  advertencias, cuenta SNP, invitaciones y membresías; las cuentas de usuario se conservan. [V]
- Borrar **Player**: los `Game` se conservan (`SET_NULL` + señal `keep_name_in_games` en
  `match/models.py`); se pierden sus `Penalty`, `SnpScoreHistory` y su presencia en convocatorias. [V]
- **Team** está protegido: `Match.local`, `Match.visiting` y `Player.team` son `PROTECT`, así que un equipo con
  partidos o jugadores no se puede borrar (ni desde el admin, que no ofrece borrar equipos, jugadores ni
  enfrentamientos). `delete_club` borra antes los enfrentamientos y jugadores del club. No hay vista de borrado de
  equipos en `team/views.py`. `club` es obligatorio en `Team`, `Player` y `Match`. [V]
- Borrar **Match** borra `Game`, `Result`, `Call`, `Penalty`, `ReportDelivery`. Solo se
  permite con el acta abierta (`match.views.delete_match`), que deja una fila `match.delete` en el
  `AuditLog` (quién, cuándo, club, fecha, temporada, nº de partidos). [V]
- **Advertencias**: `create_penalty` no duplica una advertencia idéntica (mismo motivo y detalle) en la misma convocatoria. [V]

## Migraciones y vuelta atrás

- Las migraciones de datos (15 con `RunPython.noop` como reversa) **no se deshacen**: la vuelta atrás real es la copia de
  seguridad de justo antes del despliegue (`docs/despliegue.md`, «Volver atrás»), no `migrate <app> <anterior>`.
- El índice único del email (`core/migrations/0019_unique_user_email.py`) solo existe como SQL (`LOWER(email)` con
  `WHERE email <> ''`, válido en SQLite y PostgreSQL): una base creada sin migraciones (por ejemplo con `syncdb` o
  desde los modelos) no lo tiene. Las migraciones que hacen obligatorio un campo (`club`) se niegan a seguir si hay filas sin
  valor y dicen cuántas; hay que corregirlas a mano y repetir el despliegue.

## Al modificar datos

- Cambio de modelo → `makemigrations` y subir la migración en el mismo PR (CI lo comprueba).
- Datos existentes: hay comandos de relleno de migraciones pasadas (`assign_public_ids`,
  `fill_match_locations`, `fix_duplicate_games` con `--dry-run`). Solo
  `assign_public_ids` se documenta como repetible sin riesgo (`Readme.md`); lee los demás antes de reutilizarlos.
- `bulk_create` asigna `public_id` gracias a `PublicIdQuerySet`; `QuerySet.update()` no ejecuta
  `save()` (ni `clean()`, ni el relleno de `season`/`location`, ni la propagación de `gender`).
- `populate_db.py` crea filas con `public_id` explícitos: si cambias un modelo, revisa ese script.
