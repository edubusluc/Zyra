# Reglas de negocio (para asistentes)

Reglas comprobadas en el código (y, donde se indica, cubiertas por tests). Prioriza las que, si se
rompen, causan errores funcionales o datos corruptos. Índice general: `ZYRA_CONTEXT.md`.
Verificado contra `main` el 11/11/2026. [V] comprobado · [I] inferido · [?] pendiente.
Comportamiento visible para el usuario, explicado en lenguaje llano: `docs/funcionalidades.md`.

## Aislamiento entre clubes

- [V] Cada consulta de dominio filtra por `request.club`. Patrones: `match.views.club_match`,
  `club_call`, `club_players` (ignora ids de otros clubes), `get_object_or_404(..., club=request.club)`
  en `players`, `team`, `call`, `callLog`, `penalty`. Un objeto ajeno devuelve 404, no 403.
  Tests: `core/tests_security.py`.
- [V] Clubes suspendidos: sus miembros no pueden usarlos (`CurrentClubMiddleware` los descarta;
  `no_club` lo explica). No se borra nada.
- [V] Miembro (`role=member`) = solo lectura. Toda escritura usa `club_admin_required` (403 con
  `core/templates/403.html`).
- [V] Back-office: no staff → 404 (`backoffice/decorators.py`). Consola SQL e importación: solo superusuario.

## Cuentas y clubes

- [V] Cada club es el espacio de una competición (`Club.competition`, SNP o LAPI, fija). Una cuenta tiene como mucho un
  espacio (no suspendido) por competición: `core.services.club_of(user, competition)`; lo comprueban `register_club`
  (solo ofrece las competiciones libres, `free_competitions`) y `accept_invitation`/`invitation` (`one_space_message`).
  En espacios sin SNP no hay cuenta SNP, sincronización ni paso de SNP en «Primeros pasos» o «Prepara la temporada».
  El alta elige la competición en un selector con escudo 3D (`core/competition_picker.py`, `static/js/competition-picker.js`):
  la tarjeta de una competición en la que la cuenta ya pertenece a un equipo (capitán, gestor o jugador) sale bloqueada
  con el nombre del equipo; cada ficha dice en qué países se juega (`Competition.countries`, `plays_in`; LAPI solo España)
  y `ClubForm.clean` lo exige; la división solo se pide si la ficha tiene `divisions`. Quien crea el equipo es su capitán.
  El color y el escudo en imagen de cada competición los ajusta el personal en el back-office («Aspecto», `core.CompetitionStyle`,
  `core/competition_style.py`); sin ajuste valen los de la ficha. Las reglas y las competiciones nuevas se añaden en el código.
  Tests: `core/tests_spaces.py`, `core/tests_competition_picker.py`, `core/tests_onboarding.py`, `core/tests_invitations.py`, `core/tests_space_invitations.py`.
- [V] Vistas unidas (`core/spaces.py`): con más de un espacio, Enfrentamientos, Calendario, Inicio (Pendiente y próximo
  enfrentamiento) juntan los espacios con el filtro «Todas · SNP · LAPI» (`?espacio=`, se recuerda en sesión, por defecto
  «Todas»). Cada tarjeta lleva la etiqueta de su competición y sus acciones según el rol en ese espacio.
- [V] Inicio por semanas (`core/views.py` `home`, igual para todos los roles): el carrusel «Próximo enfrentamiento» solo
  enseña los partidos abiertos de la semana natural (lunes a domingo) del más cercano desde hoy (la actual o, si en ella no
  queda ninguno, la siguiente con partidos). «Pendiente» muestra los vencidos y lo de los próximos 14 días (`HOME_PENDING_DAYS`) en
  páginas de 3 filas (`_home_pending_pages`), con el selector de `static/js/pending-pages.js`; los jugadores ven sus tareas
  (`player_todos`) en la misma tarjeta. El listado de Enfrentamientos oculta los abiertos a más de 14 días
  (`LIST_HORIZON_DAYS`) salvo con `?ver=todo`, búsqueda o rival.
  Estadísticas nunca mezcla equipos: Equipo, Jugador, Parejas y Rivales son siempre de una competición (chips SNP · LAPI;
  Equipo recuerda la suya en `TEAM_SPACE_KEY`, la primera vez la del primer equipo que gestiona). Lo global es de la persona:
  con jugador enlazado en dos o más espacios o con alguna ficha de un equipo anterior (`spaces.my_players`, `spaces.my_stats_page`,
  `my_stats_available`; ver «Equipo anterior» más abajo) hay una primera pestaña
  «Mis estadísticas» (`my_statistics`, `data_analyse/templates/stats_mine.html`, `static/js/stats_spaces.js`) con chips Todas · SNP · LAPI y
  el enlace Estadísticas del menú abre en ella. «Todas» cuenta sus partidos (no puntos) y pone cada competición al lado de
  la otra con su color (sets, local/visitante, ganados por temporada apilados con total, convocatorias en las que se
  apunta); SNP o LAPI (`?espacio=`) redirige a su ficha de jugador en esa competición, que mantiene la pestaña y los chips.
  En la interfaz no se dice «espacio» sino equipo/competición. El menú de usuario solo informa («Tus equipos»: equipo,
  competición y papel; `Membership.team_role_label`) y no cambia de espacio; con varios equipos la cabecera muestra el
  nombre del usuario. El espacio activo cambia sin aviso (`switch_to`): al abrir un enfrentamiento de otro espacio
  (`call_for_match`, `space_match`), con `?en=` (`follow_space`, antes de comprobar el rol), al abrir cualquier pantalla de
  gestión de un objeto de otro equipo suyo (`follow_object`/`follow_match`/`follow_call`/`follow_game`/`follow_player`:
  sigue al club del objeto antes de comprobar el rol, así un enlace de otra pestaña nunca da un 403 equivocado; si en ese
  equipo no tiene permiso, el 403 dice de qué equipo es y qué papel tiene, `_team_reason`) y al elegir competición en
  Estadísticas. «Nuevo enfrentamiento» (`choose_managed_space`) pregunta en qué equipo si gestiona más de uno
  (`match/templates/create_match_choose.html`) y va directo si gestiona uno; el formulario dice «Se creará en …» y envía con su `?en=`.
  Estadísticas › Advertencias solo la ven capitán y gestores (`manages_any`) y solo de los equipos que gestionan
  (`managed_consult_view`). Mi perfil lista la ficha de cada equipo («Mis fichas»). Cada competición tiene su color (SNP `--z-snp`, LAPI `--z-lapi`; el lima es de Zyra) y solo muestra lo que le aplica: `Competition.has_draws` oculta los empates en LAPI y las «pts» por partido salen solo con `ordered_pairs`. Con la convocatoria abierta se dice «apuntados»; «convocados», al cerrarla. Cerrar convocatoria (`close_call`) vuelve a comprobar la regla de fases finales (`force_finals`). Plantilla (`management_view`): si gestiona unos espacios y en otros solo juega, solo ve
  los que gestiona; Club y Rivales (`consult_view`) enseñan todos sus equipos (también donde solo juega, para consultarlos y
  abandonarlos); el selector SNP | LAPI sale si gestiona todos o es jugador en todos. El registro muestra desactivadas las
  competiciones en las que ya tiene equipo. Inicio con varios equipos: la tira de equipos los enseña todos («Tus equipos»,
  `home_teams`); quien es jugador en todos sus equipos no ve Plantilla en
  el menú (`hide_roster_nav`, `spaces.plays_only`); la ficha del jugador es una sola, la de Estadísticas › Jugador (cabecera con foto, perfil, «Editar» y, para quien gestiona, el número de advertencias; `show_player` redirige a ella), y Plantilla enlaza a esa misma URL. Pestañas de Estadísticas: Yo (`my_statistics`; con jugador enlazado en un solo equipo lleva a su ficha), Equipo, Jugadores, Parejas y Rivales. Advertencias (`warnings_statistics`) se gestiona desde Plantilla (solo capitán y gestores) y no es pestaña de Estadísticas. Jugador, Parejas y Rivales solo eligen SNP o LAPI (sin «Todas»). El informe puede incluir los partidos de la temporada
  en otras competiciones de los convocados con cuenta enlazada (`Match.report_other_competitions`), solo de los equipos que gestionan todos los destinatarios del informe (`report.can_share_other_competition`). Tests:
  `core/tests_spaces_unified.py`.
- [V] Se puede crear una cuenta sin club (`register_account`, o Google desde esa página): queda en `no_club` hasta aceptar una
  invitación o registrar un club. Back-office: KPI «Sin club» (`accounts_without_club`: activas y no staff), filtro `?kind=no_club`.
  Tests: `core/tests_account_without_club.py`, `AccountsWithoutClubTests` en `backoffice/tests_ops.py`.
- [V] Rol de gestor (`Membership.MANAGER`, hasta `MAX_MANAGERS`=2 por club): lo nombra y quita solo el capitán (`set_manager`, vista `set_manager_view`). `club_manager_required` (capitán o gestor) protege lo deportivo: enfrentamientos (también eliminarlos con el acta abierta), convocatorias, alineaciones, resultados, cierre y reapertura de acta, advertencias, jugadores y equipos. `club_admin_required` (solo capitán) protege miembros, invitaciones, traspaso, cuenta SNP, «Completar equipo», eliminar convocatorias, desenlazar jugadores y eliminar el club. Al traspasar la capitanía los gestores se mantienen; `admin_emails` incluye a los gestores. Prueba: `core/tests_roles.py` (cada URL por rol).
- [V] Un club tiene un único capitán (restricción `unique_captain_per_club`). Se cede con
  `transfer_captaincy` (vista `transfer_captaincy_view`) solo a un miembro enlazado a un `Player` del club
  (`eligible_successors`); el antiguo pasa a miembro y se borra la `SnpAccount` del club (eran sus credenciales) y se reabre «Primeros pasos»
  (`onboarding_dismissed_at=None`), cuyos 3 pasos son «Conecta SNP o añade a tus jugadores» («Añade a tus jugadores» fuera de la SNP), «Invita a tus jugadores» y «Crea tu primer enfrentamiento» (se muestran primero en la portada y ocultan los bloques vacíos mientras queden pendientes). El capitán no puede quitarse ni abandonar sin ceder antes.
- [V] Eliminar la cuenta («Mi perfil», `delete_account`): un capitán debe ceder antes la capitanía
  (`account_delete_blocker`); la ficha de jugador se desenlaza (o se borra si se elige). El capitán
  solo puede eliminar el club tras desvincular todas las demás cuentas. Tests: `core/tests_account_lifecycle.py`.
- [V] Un jugador solo puede jugar en clubes de una categoría; la pertenencia a un club es única por cuenta (regla anterior).
- [V] No hay aprobación del capitán al unirse por enlace de invitación (decisión de producto).
- [V] Si el único miembro abandona, el club se **archiva** tras escribir su nombre exacto
  (`club_name_matches`, `archive_club`): se quitan miembros, invitaciones y cuenta SNP, las fichas enlazadas pasan a `past_user` y se
  borran las fotos de las fichas sin cuenta; jugadores, partidos y resultados se conservan. Solo el personal lo borra de verdad
  (`delete_club`, back-office). Tests: `core/tests_delete_club.py`.
- [V] Quitar o abandonar desenlaza su `Player` (`remove_membership`); el jugador y sus estadísticas quedan. Salir del club es una baja de
  plantilla: la ficha pasa a `in_team=False` y el jugador sale de las convocatorias y alineaciones sin resultado de los enfrentamientos
  abiertos (`leave_open_matches`); lo ya jugado y los enfrentamientos cerrados no se tocan.
- [V] Baja de plantilla = salir del equipo (`dar_de_baja`, usado por `edit_player` al desmarcar «En el equipo» y por `manage_roster`): con
  cuenta enlazada quita la membresía (`remove_membership`; un gestor pierde también el rol) y queda libre para otro equipo de esa
  competición; sin cuenta solo sale de la plantilla y de las convocatorias abiertas. El capitán no se puede dar de baja
  (`removal_blocker`, `RemovalError`): antes traspasa la capitanía. Volver a su ficha anterior con «Soy yo» (`link_player`) es un alta
  (`in_team=True`). Al guardar una baja el capitán confirma en un popup (`static/js/baja-confirm.js`, sobre `static/js/confirm-modal.js`, que avisa de las
  cuentas afectadas) y el jugador con cuenta recibe un correo (`notify_removal` → `send_removed_email`, plantillas `emails/removed.*`, al confirmar
  la transacción; no sale si abandona él, si no tiene email o si el capitán le bloqueó los correos del club). Alta (`dar_de_alta`, desde `edit_player` o `manage_roster` al marcar «En el equipo»): una ficha sin cuenta anterior solo vuelve a la
  plantilla; si dejó una cuenta (`past_user`) esa cuenta recibe una invitación por email vinculada a la ficha (`Invitation.player`, 30 días,
  `send_rejoin_email`, plantillas `emails/rejoin.*`) y al aceptar recupera ficha y estadísticas (`players.copy.link_player`; la ficha vuelve a
  `in_team=True`). No se puede (`alta_blocker`, `AltaError`) si el email no existe, está bloqueado, ya es miembro o ya tiene equipo en esa
  competición (comprobado por email). Al dar de alta la ficha entra ya en la plantilla (`in_team=True`, `left_on=None`) para que el capitán pueda convocarla; si la cuenta no acepta o rechaza (`players.copy.decline`), la ficha sigue en la plantilla sin enlazar y el capitán decide. Al aceptar se enlaza la misma ficha (no se crea otra), así que sus partidos y estadísticas no cambian; enlazar la ficha (`_link`, también con «Soy yo») consume las invitaciones pendientes de esa ficha. Solo el capitán da de baja a fichas con cuenta (un gestor solo a fichas sin cuenta) y nadie se da de baja a sí mismo por ahí (`removal_blocker(player, by)`); la invitación de vuelta solo la acepta la cuenta titular de la ficha (`past_user`), y se ve y se responde también en «Sin equipo» (`core/templates/includes/copy_invitations.html`). La baja también borra las respuestas de disponibilidad de los enfrentamientos abiertos (`leave_open_matches`), avisa al capitán de los enfrentamientos que se quedan con huecos (`open_matches_with`) y «Eliminar mi cuenta» (`delete_account`) funciona como baja de la ficha que se conserva (`in_team=False`, `left_on`). Tests: `core/tests_baja.py`.
- [V] Alta de club: crea equipo propio (`is_own=True`, `in_group=True`) y membresía de capitán;
  el jugador del capitán se crea escribiendo su nombre o eligiéndolo del equipo traído de SNP (`CaptainSnpForm`).
- [V] Login con usuario o email (`ACCOUNT_LOGIN_METHODS`); verificación de email opcional
  (`ACCOUNT_EMAIL_VERIFICATION='optional'`, aviso y reenvío en «Mi perfil», `core/email_verification.py`). Google con un
  email existente entra en esa cuenta (`SOCIALACCOUNT_EMAIL_AUTHENTICATION_AUTO_CONNECT`); si el email local no estaba
  verificado se invalida su contraseña (`core/adapters.py`). Tests: `core/tests.py`.
- [V] Frenos en caché compartida (`core/ratelimit.py`, tabla `django_cache`; IP real con `TRUSTED_PROXY_COUNT`): login
  5 fallos → 15 min, registro, invitaciones, comprobación de contraseña y reenvíos (429).
- [V] «¿Has olvidado tu contraseña?» (`ZyraResetPasswordForm`): máx. 5 solicitudes por IP y 3 por email cada hora; pasado el
  límite no se envía correo pero la pantalla es la misma (no delata si la cuenta existe).
- [V] Cambiar el email en «Mi perfil» pide la contraseña actual (`EmailChangeForm`). Tests: `core/tests_profile.py`.
- [V] Usuario único sin distinguir mayúsculas (validación) y email único en la base de datos (índice `LOWER(email)`, migración `core/0019`); si dos registros chocan, el formulario muestra el error en vez de un 500. Tests: `core/tests_invitations.py`.

### Invitaciones

- [V] Por email: un solo uso. Enlace compartido (`reusable=True`): varios usos; solo vale el último,
  al generar otro el anterior se caduca (`create_invitation_link`; si ya hay uno activo, el botón pide confirmación y el sustituido se marca «Sustituida» / `Invitation.is_replaced`). Ambas caducan a las 24 h (las de ficha copiada, 30 días).
- [V] `accept_invitation` bloquea la fila (`select_for_update`) y rechaza: usada/caducada, club
  suspendido, email bloqueado, ya miembro, o miembro de otro club.
- [V] No se invita a un email que ya es miembro ni a uno bloqueado (`InviteMemberForm.clean_email`).
- [V] Los capitanes no crean cuentas ajenas: cada jugador crea la suya desde el enlace.
- [V] Invitación de ficha copiada (`Invitation.player`, `players/copy.py`): dura 30 días
  (`COPY_INVITATION_TTL`), llega por correo y sale en el Inicio («Aceptar y unirme» / «Rechazar»,
  `respond_copy_invitation`). Al aceptarla, `accept_invitation` crea la membresía como jugador y
  `link_player` enlaza la ficha. Al rechazarla se borra la invitación y la ficha queda sin cuenta.

## Jugadores

- [V] Un jugador pertenece siempre al equipo propio y hereda su categoría (`Player.save`, `Team.save`).
- [V] Una cuenta es como mucho un jugador por club (restricción en BD). Las reglas de elegir o crear jugador viven en
  `players/claim.py` (web y API). «Soy yo» (`link_player`) solo
  enlaza jugadores sin cuenta; el capitán puede desenlazar (`unlink_player`). Tests: `players/test_own_player.py`.
- [V] La persona es la cuenta (`claim.own_sheets`, `claim.person`): quien ya es o ha sido un jugador (`user` o `past_user`, en
  cualquier club) solo puede elegir su ficha anterior o una con su nombre o uno parecido (`is_similar`); el resto sale apagado
  (`available=False`; en la API `taken`) y da `other_person`. Con una sola ficha libre con su nombre se le pregunta «¿Eres tú?»
  (`suggested_sheet`), y si crea la suya (también al registrar otro equipo, `create_club`) es con su nombre, fijo, y su foto,
  posición y mano. Quien nunca ha tenido ficha elige libremente. Si el nombre no se parece, el capitán enlaza la ficha con un
  miembro sin jugador desde «Editar jugador» (`assign_player`, `claim.assign`). Tests: `players/tests_person.py`.
- [V] Al enlazar manda la foto de la ficha que la cuenta ya tiene en otro equipo y también su nombre, salvo que la elegida sea de un
  equipo SNP (`copy.take_person`): los puntos se asignan por nombre, así que el de SNP manda siempre y pasa a la ficha de LAPI.
- [V] Solo se elimina a mano (`delete_player`) un jugador sin cuenta que nunca ha jugado un partido; antes se avisa
  de lo que se pierde (convocatorias, advertencias, historial SNP; plantilla `players/templates/confirm_delete.html`).
  Si ha jugado, se da de baja (`in_team=False`): eliminarlo sacaba sus partidos de las cifras del equipo y de sus compañeros
  (`club_game_log` descarta partidos con hueco). Al borrar la cuenta con su ficha el modelo sigue conservando los partidos
  (`Game.removed_player_names`).
- [V] `in_team=False` saca al jugador de la plantilla sin borrarlo; los selectores de convocatoria
  muestran solo `in_team=True` más los ya convocados (`selectable_players`).
- [V] Nombres en caja de título al mostrarse (`full_name`, `short_name`, vía `proper_name`; los titulares los pasan a mayúsculas con CSS); texto plano sin HTML
  (`core/validators.py`). Nombres parecidos → aviso antes de guardar (`core/similarity.py`, cabecera `X-Similar-Check`).
- [V] «Copiar jugadores» (`players/copy.py`, vista `copy_players`): del equipo de otra competición de
  la misma cuenta al activo; hay que ser capitán o gestor en los dos (`managed_pairs`). Se copian
  nombre, apellidos, foto (mismo fichero), posición y mano; estadísticas, puntos SNP y convocatorias
  se quedan en el origen (`Player.copied_from`). Estados de `candidates`: `already` (ya tiene ficha,
  por copia, cuenta o nombre parecido), `other_team` (su cuenta está en otro equipo de esa
  competición), `member` (ya es miembro sin ficha: se enlaza directamente), `invite` (tiene cuenta:
  invitación) y `copy`. Si la plantilla pasa de `rules.max_roster` (LAPI 15) se avisa, no se impide.
- [V] Las fichas enlazadas a una misma cuenta comparten nombre, apellidos y foto: el `post_save` de
  `Player` llama a `sync_linked_sheets`. La posición y la mano son de cada equipo.
- [V] Mi perfil propone enlazar las fichas copiadas antes de que el jugador tuviera cuenta
  (`related_unlinked`): «Sí, enlazarla» (`join_and_link`, entra como jugador) o «No es mía»
  (`not_mine`, quita `copied_from`).

## Equipos

- [V] Un único equipo propio por club (restricción en BD).
- [V] No puede haber dos equipos del club con el mismo nombre normalizado (sin mayúsculas, tildes
  ni signos) en la misma división; los antiguos sin división cuentan para todas (`Teamform.clean`).
- [V] Equipo nuevo del grupo copia categoría, país y división del propio. «Gestionar equipos»
  (`manage_teams`) trata los rivales, del grupo y dados de baja (`in_group=False`), que se vuelven
  a dar de alta allí o desde el aviso de nombre parecido (`reactivate_team`, POST).
- [V] Eliminar un rival (`delete_team`, POST, capitán y gestores, no `is_own`, no durante la sincronización con SNP, con auditoría `team.delete`) solo si no tiene ningún enfrentamiento, abierto o cerrado (`team_matches`): `Match.local`/`visiting` son PROTECT y borrarlo se llevaría resultados, estadísticas y hojas. Con enfrentamientos, «Editar equipo» abre un popup que explica las consecuencias y ofrece «Dar de baja» (`deactivate_team`, `in_group=False`, conserva el historial); ya dado de baja, solo informa. Tests: `team/tests.py` (`DeleteRivalTests`).
- [V] `Team.default_time` (hora habitual de juego, opcional, solo equipo propio; vacía en los ya creados) se pide en el alta del club y en «Editar equipo» y precarga la hora del formulario de enfrentamiento cuando el equipo juega en casa (en visitante se vacía); siempre editable.
- [V] `Match.location` es una copia del lugar del equipo local al crear el partido. Al editar el lugar de un equipo, `match.locations.propagate_team_location` actualiza los enfrentamientos del club con el acta abierta en los que juega (local o visitante) y cuyo lugar sigue siendo el anterior; los de acta cerrada y los editados a mano no cambian. Sin correos. Tests: `team/tests.py` (`TeamLocationPropagationTests`).
- [V] El equipo propio nunca sale del grupo: `Team.save`, `Teamform.clean` y la migración
  `team/0006` lo fuerzan. Al crear un equipo se avisa de nombres parecidos aunque estén de baja.

## Partidos, convocatorias y actas

- [V] Visibilidad de la lista para jugadores (rol miembro): `Club.call_list_public` (por defecto falso; solo lo cambia el capitán, `core.views.set_call_list_visibility`, tarjeta «Lista de convocados» de Equipo). Capitán y gestores ven siempre los nombres; un jugador solo los ve con la convocatoria cerrada y el ajuste encendido (`match.views.players_see_list`). En otro caso la ficha (3D, clásica e histórica) no lleva ni nombres ni contador de apuntados: la tarjeta de convocatoria es pequeña y solo dice al jugador si está apuntado o convocado (`own_call_figure`); las parejas sí se muestran. Con la convocatoria abierta (o sin crear) tampoco ve las tarjetas de fase (`hide_phase_cards`): solo «¿Puedes jugar?» y la Previa. Con la convocatoria abierta, la pastilla del jugador dice lo que él respondió (Te has apuntado, Has dicho que no, Tu respuesta está pendiente), nunca lo que apuntó el capitán (`player_status`: `answer`). Al cerrar la convocatoria, la tarjeta lleva un check (convocado) o una cruz roja (no convocado). Tests: `match/tests_call_list.py`.
- [V] Los números del ciclo salen de la ficha de la competición (`core/competitions.py`, `competition_for`): partidos por enfrentamiento y sus puntos, convocados mínimos y partido de desempate. Hay dos: SNP (5 partidos 3-3-2-2-2, 10 convocados, desempate en el 3) y LAPI (3 partidos de 1 punto, 6 convocados, sin empate posible); cada club juega la de su espacio (`Club.competition`). El recomendador `match/advisor.py` recibe la ficha y el tipo de enfrentamiento: en la SNP ordena las parejas con la regla oficial 15.1 (`PairForm.order_key`: suma de puntos SNP, luego el mejor y el peor jugador individual; solo si persiste el empate decide la fuerza estimada); su objetivo es sumar puntos esperados en la fase regular (12.2: la clasificación suma puntos) y la probabilidad de ganar en Reto y Play Off, donde el empate a 6 lo decide la pareja del partido de desempate (`Competition.decisive_types`, `win_probability(decisive=True)`); sin `has_snp` (LAPI) usa solo historial y afinidad, sin orden de juego (cruce por sorteo), y la pantalla de parejas y el PDF no muestran puntos ni orden. Por eso mismo (`ordered_pairs=False`) Estadísticas no muestra en LAPI «Por número de partido» (equipo y jugador) ni «Balance de partidos por jugador». Tests: `core/tests_competitions.py`.

Orden obligatorio del ciclo (`match/views.py`) [V], cubierto por `match/tests_flow.py`:

1. **Partido** (`MatchForm`): el equipo propio juega como local o visitante; local ≠ visitante. Selector «Competición» bloqueado en la del espacio (`Club.competition`).
   Tipos según la competición (`Competition.match_types`): SNP Enfrentamiento, Reto, Play Off; LAPI Liga, Playoffs,
   Fase final (los enfrentamientos LAPI antiguos pasaron a Liga, migración match/0015). Solo la liga
   (`league_type`) tiene jornada (`Match.round_number`, opcional) y puntos de liga (`Match.league_points`: LAPI
   ganar 3-0 = 4, 2-1 = 3, perder = 1; total de la temporada en Estadísticas › Equipo, `match/league.py`). En
   Playoffs y Fase final (`final_types`), convocar a quien no ha jugado `finals_min_regular` (2) enfrentamientos de
   liga esa temporada pide marcar «Convocarlos igualmente» (`force_finals`, reglamento LAPI 8.2). Tests: `match/tests_league.py`.
   **No presentado** (competiciones con `no_show`: SNP y LAPI; no en amistosos): con el acta abierta, en cualquier
   fase, «Más» › «No se presentó el rival» / «No nos presentamos» (`mark_no_show`, capitán o gestor) quita
   parejas y resultados (los guarda en `Match.no_show_backup`, `match/no_show_backup.py`), guarda `Match.no_show` (`own`/`rival`) y cierra el acta con todos los puntos para el
   que sí se presentó (SNP 12-0, normativa 20.3; LAPI 3-0). Cuenta en el balance del equipo, sus rachas y Rivales (no como mayor victoria o peor
   derrota), no en jugadores, parejas ni asistencia (las consultas de convocatorias filtran `match__no_show=""`); no envía el correo de resultado.
   Puntos de liga: 4 si no se presentó el rival, 0 si no nos presentamos (las sanciones del reglamento no se
   muestran nunca). «Quitar no presentado» (`undo_no_show`) reabre el acta y devuelve las parejas y resultados guardados; reabrirla también lo quita.
   Amistoso: `match_type="amistoso"`; el rival se escribe por su nombre (un solo campo con sugerencias de los
   equipos existentes). Si coincide o se parece (`same_name`/`is_similar`) a un equipo del club, del grupo o no,
   `MatchForm` avisa al capitán y este elige «Es el mismo equipo» (`rival_link=<id>`, se une a su ficha) o «No, es un
   equipo nuevo» (`rival_link=new`; con el mismo nombre solo se puede unir). Si no, crea un `Team` con
   `in_group=False` (categoría, país y división del propio). No puede llamarse como el equipo propio. En casa no se
   pregunta el lugar (el del propio); fuera se escribe y es también el del equipo nuevo. Esos rivales vuelven a
   salir en el selector de rival y la importación de SNP puede darlos de alta en el grupo. `Match.rival_name` (sin
   `Team`, ese lado `NULL`) solo queda en los amistosos antiguos.
   **Sede neutral** (`Competition.neutral_types`, SNP: Play Off; LAPI: Playoffs y Fase final, tipos distintos): `MatchForm` fija `Match.neutral_venue=True`, sin
   «En casa / Fuera» (el propio ocupa el lado local solo para guardar el resultado) y con el rival escrito por su nombre
   (mismo aviso de coincidencia que en el amistoso); el lugar (la sede) siempre se pide, no se copia del equipo y
   el equipo nuevo se crea sin localidad.
   Un partido neutral cuenta en balance, rachas y rivales, pero no en Local y visitante (`Match.venue_side` None;
   `neutral` en `club_game_log`, `venue_matches`, `?lado=`, `advisor.build_forms`) y no muestra Local/Visitante en la
   ficha, el listado, las imágenes ni el informe PDF (`sede neutral`, sin columnas «Como …»). Los Play Off anteriores
   no se tocan; la Liga de LAPI no es neutral. Tests: `match/tests.py` (`PlayOffNeutralVenueTests`), `match/tests_league.py` (`LapiNeutralVenueTests`,
   `FriendlyManualRivalTests`), `data_analyse/tests_rivals.py` (`NeutralVenueStatsTests`).
2. **Convocatoria** (se crea y se edita con cualquier número de apuntados ≥ 1; el mínimo `min_call_players` de la competición, 10 SNP y 6 LAPI, solo cuenta al cerrarla): una por partido; si ya existe o el acta está cerrada → `existing_call`.
   Se edita mientras el acta siga abierta (`edit_call` mira `match.draft_mode`). Ya no hay historial de cambios de la convocatoria (se quitó `CallLog`); `view_call_log` solo muestra y pone advertencias, y responde 404 si la convocatoria no existe o es de otro club. Solo se convoca a jugadores con `in_team` (`club_players`; al editar se admiten los ya convocados).
   **Enlace de disponibilidad** (`call/availability.py`, `/match/disponibilidad/<token>/`): el capitán o gestor lo comparte (texto de WhatsApp prefabricado); exige sesión (como en Amazon, se mantiene mientras se use la cuenta: un año desde la última visita, también con Google; «Mantener la sesión iniciada» en el login, hasta cerrar el navegador si se desmarca y 12 h para el personal: `core/sessions.py`; «Cerrar sesión en los demás dispositivos» en Mi perfil) y ser miembro del equipo (quien no lo es, o el club suspendido, no ve ningún dato del enfrentamiento; un enlace sustituido da «Este enlace ya no es válido», 404; la página es `never_cache`); si la cuenta no tiene jugador enlazado se ofrece «Soy yo» antes de responder (en la ficha, la tarjeta «¿Puedes jugar?» le pide enlazar su jugador con un botón a «Mi jugador»: `must_link`, solo a quien no gestiona y con la convocatoria abierta). Respuestas Sí / No / Pendiente (observaciones solo con «Pendiente», se borran al cerrar el acta); es solo disponibilidad, la alineación la hace el capitán o gestor y los «Sí» llegan preseleccionados al crear la convocatoria («Marcar los que dicen Sí» al editarla). Solo capitán y gestores ven las respuestas (no pueden cambiarlas: cada jugador responde por sí mismo); el selector pinta cada tarjeta según la respuesta (Sí verde, No rojo, Pendiente amarillo, con icono y texto), nunca bloquea y, al elegir a alguien con No o Pendiente, cambia en su línea a «Dice que no · seleccionado» (o «Pendiente · seleccionado») y pide confirmación al guardar solo por los que entran ahora (`static/js/player-selector.js`); la respuesta del jugador no se toca; ya apuntados sin respuesta salen «Apuntado por el capitán». Se puede responder hasta cerrar la convocatoria o el acta; después el enlace dice «Convocatoria cerrada». Sin correos al capitán por cambios; recordatorio manual por correo a quien no ha respondido, solo del capitán (máx. uno por hora y enfrentamiento y diez al día por club; la espera se reserva antes de enviar, se libera si no sale ningún correo y falla cerrada si la caché cae; no se escribe a jugadores con «Bloquear correos del club» en su ficha, `Player.emails_muted`). Los enlaces usan `SITE_URL`. La tarjeta muestra Sí · No · Pendiente · Sin respuesta (los apuntados por el capitán cuentan en «Sin respuesta»). Cerrar la convocatoria por debajo del mínimo solo se admite si la competición tiene «pareja no presentada» y hay ≥2 jugadores (`lineup.short_call_allowed`, comprobado en servidor); con la convocatoria cerrada no se puede dejar por debajo del mínimo ni quitar a quien está en una pareja, y `update_games` no borra resultados. Al volver a cerrar tras reabrir no se reenvía el informe salvo la casilla «Volver a enviar el informe». Con la fecha ya pasada (`notifications.is_past_match`) no se envía el informe al cerrar la convocatoria, y con más de `OLD_MATCH_DAYS` (14) días (`is_old_match`) tampoco el aviso de resultado al cerrar el acta, salvo con la casilla (`resend_report` / `resend_email`). Tests: `call/tests_availability.py`, `call/tests_availability_review.py`.
3. **Cerrar convocatoria** (`close_call`, POST): abierta y con ≥1 apuntado; por debajo del mínimo de la competición solo cierra si el POST lleva `allow_short=1`, que añade la ficha tras un aviso «se va a cerrar con X jugadores menos» (bajas por lesión, etc.). Siempre se cierra aunque Con la convocatoria cerrada por debajo del mínimo, si la competición admite `pair_no_show` (solo SNP; en LAPI se sigue exigiendo el mínimo y las parejas completas), las parejas se alinean de dos en dos (`lineup.required_pairs`) y los partidos restantes se crean (o pasan al final al editar) como `Game.no_show=own` sin jugadores.
   falle el envío del informe.
4. **Partidos** (`create_game_for_match`): requiere convocatoria cerrada con ≥10. Alineación
   (`match/lineup.py`): 5 parejas completas, jugadores de la convocatoria, dos distintos por pareja,
   nadie en dos parejas. Partidos 1–2 valen 3 puntos, 3–5 valen 2.
5. **Resultado** (`match/scoring.py`): sets válidos 6-0…6-4, 7-5, 7-6; sin tercer set si una pareja
   gana los dos primeros; con 1-1 el tercero es obligatorio (set normal o super tie-break a 10 con
   2 de diferencia). Con `Result.retired` (partido finalizado por lesión) vale un resultado incompleto
   (`validate_retired_result`, p. ej. 7-5 / 3-0): gana quien va ganando (más sets, luego más juegos).
   En las competiciones con `injury_completes` (SNP 15.10 y LAPI) se indica la pareja lesionada (`Result.injured_side`) y
   gana siempre la sana: `complete_retired_result` le completa el set a medias a 6 (a 7 si la lesionada
   tenía 5 o 6) y los sets que falten 6-0 (3-2 queda 3-6 / 0-6). La pareja lesionada se elige con el botón «Incidencia» de cada partido, en el resultado de un partido y en «Poner resultados» (`match/templates/includes/result_row.html`, campos ocultos `retired` e `injured_side` con prefijo `gN_`); la etiqueta «Lesión» dice qué pareja se lesionó.
   Al guardar fija `Game.winner` y `Result.filled_sets` (`scoring.filled_count`: cuántos sets finales se rellenaron y no
   se jugaron). Las estadísticas de sets (`own_sets(..., played_only=True)`, `set_stats`) cuentan el partido y su
   victoria o derrota pero dejan fuera esos sets (roscos, decisivo, ventaja perdida, juegos); los resultados anteriores a este
   campo tienen 0. «¿Puede jugar fases finales?» de la ficha del jugador usa siempre la temporada en curso
   (`finals_eligibility`), y el ranking SNP de una temporada pasada (`records.snp_ranking`) usa los puntos de su última
   actualización en vez del valor actual.
   **Pareja no presentada** (`pair_no_show`, solo SNP, normativa 20.2): en «Poner resultados», «Incidencia»
   → «No se presentó» guarda por partido `Game.no_show` (`own`/`rival`/`both`), borra su resultado y sus jugadores (no cuenta para
   jugadores ni parejas). Al cerrar el acta `match/pair_no_show.py` (`apply`) deja los puntos en cada `Game.score`:
   un equipo sin una pareja → 6 puntos al cumplidor y 2/2/1/1 en los jugados (2 a las dos mejores parejas, las
   de número más bajo); 6-6 lo gana quien ganó los 4 jugados; dos o más parejas del mismo equipo → 0-12; la
   misma pareja en los dos → ese partido se anula; parejas distintas → cada uno pierde la suya con sus puntos.
   Tests: `match/tests_pair_no_show.py`.
6. **Cerrar acta** (`close_match`, POST): acta abierta y 5 partidos con resultado. Suma puntos,
   fija `Match.result` (valores canónicos en `match/outcomes.py`; `EMPATE` posible, p. ej. 6/6, salvo en Reto y Play Off: ahí el 6-6 lo decide el ganador del partido 3, `determine_match_result`) y `result_points`,
   y cierra `Game.draft_mode`. Con fecha futura exige `confirm_future`
   («Poner resultados» lo pregunta en un popup al pulsar «Guardar y cerrar acta»). Los resultados se pueden
   meter de una vez en `enter_results` (guardado parcial; «Guardar y cerrar acta»). La fase y la siguiente acción salen siempre de
   `match/phase.py` (`phase_of`/`phases_for`), que usan el inicio, el listado y la página del enfrentamiento. Con las parejas alineadas y sin resultados, hasta el día del enfrentamiento el estado es «Parejas listas» (`MatchPhase.waiting`): no sale en «Pendiente» ni como siguiente paso, pero se pueden apuntar resultados si se adelanta. Siempre son 5 partidos: no se contempla un acta con menos. Todo en una transacción.
7. **Reabrir acta** (`reopen_match`, POST, capitán o gestor): vuelve a borrador, resultado `NONE`, anota `reopened_at/by`. Un enfrentamiento con `was_closed` (reabrir el acta o `undo_no_show`) solo lo elimina el capitán (`delete_match`): el gestor puede reabrir para corregir, nunca borrar lo que ya estuvo cerrado.

**Bloqueo por resultados** [V] (`match.phase.has_results`, `match/tests_results_lock.py`): con algún `Result` guardado la convocatoria no se edita (`edit_call`; con `results_locked` su botón pasa a ser un popup) y `lineup.update_games` no deja cambiar pareja ni número de un partido con resultado (los sets irían a otra pareja). `delete_call` se rechaza con parejas alineadas. «Editar convocatoria» con resultados abre un popup informativo (botón `data-info-popup` de `static/js/confirm-modal.js`, `match/templates/includes/ficha_call_locked.html`) con los partidos que tienen resultado. La salida es `delete_result` (POST, desde la ficha y desde «Poner resultados» con `next=results`, acta abierta, capitán o gestor), que borra el resultado de un partido y su ganador sin recargar (`static/js/delete-result.js`, JSON con `X-Requested-With`).

Con el acta cerrada [V]: no se borra el partido (`delete_match`) ni su convocatoria (`delete_call`),
ni se editan parejas (`edit_game_match`).

- [V] Advertencias (`create_penalty`): solo a jugadores del club con `in_team=True`. El motivo (`kind`) es obligatorio y «Otro» exige detalle. Solo capitán y gestores las aplican, editan (`edit_penalty`: motivo y detalle, desde el historial de Estadísticas › Advertencias) y retiran (`delete_penalty`, que acepta `next` interno: «Quitar» en el registro de la convocatoria y «Deshacer» en el aviso, que lleva la URL en `extra_tags="undo=…"`); las de otros clubes se ignoran.
- [V] Play Off SNP (normativa 19.3): quien no ha jugado ningún Enfrentamiento ni Reto de la temporada con el equipo no puede ser convocado sin «Convocarlos igualmente» (`Competition.final_types=('playoff',)`, `finals_min_regular=1`, `regular_types`; `match/league.py`, misma regla y aviso que LAPI 8.2). Las tarjetas de elegibilidad de Estadísticas siguen siendo solo de LAPI (dependen de `league_type`).
- [V] Modelo de rendimiento de parejas (`match/pairing/rating.py`, fase B del motor; alimenta el motor `match/pairing/engine.py`): cada partido se resume en `y` (mitad victoria, mitad reparto de juegos de los sets jugados; los rellenados por lesión ya no están en el log), el nivel de un jugador mezcla su a priori de puntos SNP (relativo a los convocados, acotado a 0,40-0,60) con su evidencia ponderada por recencia (vida media 8 partidos, temporadas anteriores ×0,6) y la pareja añade sinergia, sede y complementariedad encogidas por muestra. Los parámetros de `Params` son valores de partida sin calibrar: `python manage.py evaluate_pairing [--competition snp] [--min-history N]` (solo lectura) mide log-loss y Brier del modelo nuevo frente al recomendador actual, solo puntos SNP, la tasa del club y 0,5. Tests: `match/tests_pairing_rating.py`.
- [V] Informe, pantalla de parejas y API (fase C2): leen el `PairingAnalysis` guardado al cerrar (si la convocatoria sigue abierta se calcula al momento sin guardar) a través de `match/pairing/present.py`, que compone los textos al leer (idioma de quien mira). No hay porcentaje de victoria por pareja: se muestran el orden oficial por suma SNP, los puntos esperados (y cuánto más que un reparto medio), el nivel de cada pareja con su fiabilidad, el aviso de alternativas equivalentes y los avisos de datos. El PDF enseña la A y una alternativa; la API (`suggestions[]`) añade `delta_expected`, `gain`, `total`, `equivalent` y `reliability` y mantiene `win` (probabilidad del conjunto) por compatibilidad. Tests: `match/tests_pairing_present.py`, `match/tests_report.py`.
- [V] Alineación sugerida (`suggested_lineup`, `match/advisor.py`): solo propone, no guarda. Necesita `players_per_lineup` convocados de la competición (10 SNP, 6 LAPI).
- [V] Dar de baja a todos los jugadores del equipo (`manage_roster`, `edit_player`) se permite, pero avisa antes de guardar y después.
- [V] Crear otro espacio con una cuenta que ya tiene jugador: no se pide el nombre, el nuevo jugador copia nombre y apellidos del primero (`register_club`).

## Informe PDF y correos

- [V] Informe mensual del jugador (`match/monthly_email.py`, `match/monthly_report.py`, `match/monthly_pdf.py`): `send_monthly_reports`
  manda el PDF del mes natural anterior a cada cuenta enlazada a un jugador (club no suspendido, email, `UserPreference.monthly_report`
  activo) que jugó partidos ese mes; `monthly_scope` (`todos`/`competitivos`) filtra los amistosos. Idempotente por
  `MonthlyReportDelivery(user, month)`: se reserva antes de enviar y se borra si el correo falla. El correo lleva enlace de baja con token
  firmado sin caducidad (`core/unsubscribe.py`, vista `monthly_unsubscribe`: GET confirma, POST con CSRF desactiva; cabecera
  `List-Unsubscribe`). Una cuenta recibe **un solo correo con un solo PDF** (`informe-mensual-AAAA-MM.pdf`): con fichas en una competición es su informe; con SNP y LAPI es un informe conjunto (partidos sumados, forma/sets/convocatorias/parejas por competición, puntos SNP nunca sumados con LAPI). Añade puesto en el equipo (`snp_rank`) y % de victorias de los últimos 6 meses (`monthly_trend`). El PDF añade convocatorias del mes (`monthly_calls`: apuntado y alineado / apuntado sin jugar /
  no apuntado, solo cerradas), evolución de `SnpScoreHistory` del mes (`monthly_snp`) y el panel «Sets clutch» (`set_stats`).
  Envío manual: `send_monthly_reports --user EMAIL [--month]` (opciones del job en backoffice) se salta la idempotencia y la baja,
  respeta el alcance y suma `MonthlyReportDelivery.manual_sends`/`last_manual_at`. Necesita `SITE_URL`. Programado en `JOBS` (`0 9 1 * *`); sin `run_scheduler`, un cron mensual del host que
  ejecute `python manage.py send_monthly_reports`. Tests: `match/tests_monthly.py`.

- [V] Al cerrar el acta (`do_close_match`) se avisa del resultado por email (`match/result_email.py`): un
  `MatchResultDelivery` por enfrentamiento y miembro activo del club con email (capitán incluido; club no
  suspendido) y `UserPreference.match_result_email` activo (por defecto sí; interruptor en «Mi perfil» y enlace de baja
  firmado `result_unsubscribe` con su propia sal, además de `List-Unsubscribe`). Es cola e idempotencia a la vez: se envía al
  momento y `send_call_reports` reintenta con `RETRY_DELAYS`; solo se avisa en el primer cierre: si el acta se
  reabre y se vuelve a cerrar (`Match.reopened_at`) no se envía nada más salvo que el capitán marque la casilla «Volver a enviar el correo» (`resend_email`, desmarcada por defecto) en la confirmación del cierre. Cuatro cabeceras (victoria, derrota, empate, amistoso, que avisa de que no
  cuenta en lo competitivo) con las 5 parejas, sets y puntos y el partido de quien lo recibe resaltado. Un fallo de envío
  nunca impide cerrar el acta. Back-office: «Salud de los servicios» muestra enviados/fallidos/pendientes, último envío y
  los avisos con problemas; los fallidos de 7 días suben a la bandeja de atención, a las alertas y al resumen semanal. Tests: `match/tests_result_email.py`. El envío comparte por enfrentamiento los partidos, parejas y resultados (`MatchData`) y encola con `bulk_create`: las consultas no crecen por destinatario (`match/tests_close_queries.py`).
- [V] Al cerrar la convocatoria se encola un `ReportDelivery` por capitán con email
  (`match/notifications.py`); se intenta al momento y `send_call_reports` reintenta a los 2, 10,
  30 y 120 min (`RETRY_DELAYS`); tras 5 intentos queda `failed` y se avisa al personal.
- [V] El PDF intenta caber en 2 páginas probando `LAYOUTS` cada vez más densos; si no cabe,
  numera sobre el total real (`match/report_pdf.py`, `render_report`). Tests: `match/tests_report.py`.
- [V] `Match.report_scope` (`todos`/`competitivos`, se elige al crear el partido y no se edita; por defecto
  `UserPreference.report_scope` de «Mi perfil») decide qué historia usa el informe: con `competitivos`
  `match/report.py` excluye los amistosos del registro de parejas, balance, precedentes y convocatorias.
- [V] Texto de usuario dentro del PDF se escapa (`report_pdf.esc`).
- [V] Remitente fijo join.zyra@gmail.com; la contraseña solo por `EMAIL_HOST_PASSWORD`.
  Correos y PDF salen en el idioma del usuario; los de procesos programados, en español (`Readme.md`).

## SNP

- [V] «Completar equipo» no duplica fichas copiadas: los jugadores sin puntos SNP
  (`same_player_options`) se ofrecen en «¿Es el mismo jugador?» y `confirm(team_import, same=...)`
  les da los puntos en vez de crear otra ficha.

- [V] Credenciales SNP cifradas con `FIELD_ENCRYPTION_KEY`, que admite varias claves separadas por comas (la primera cifra, todas descifran); para rotarla se pone la nueva delante, se ejecuta `rotate_encryption_key` y se quita la antigua. La contraseña de SNP nunca se muestra ni se sirve.
- [V] Cruce de nombres SNP ↔ jugador sin mayúsculas, tildes, categoría final ni segundo apellido
  ausente (`players/snp.py`, `match_scores`); ambiguos y sin pareja no se actualizan. Una coincidencia
  PARTIAL (nombre y un solo apellido) nunca asigna puntos: va a la lista `doubtful`; en «Completar equipo»
  sale como nombre nuevo con el jugador sugerido (`doubtful_id`) en «¿Es el mismo jugador?» y solo el capitán
  decide (una confirmación automática, `confirm(same=None)`, la deja pendiente).
- [V] Puntos SNP (`players/scraper.py`, `parse_score`): solo notación española (`66.406,25`, `65.000,00`); vacío o
  con otro formato es `None` (sin dato), nunca 0. Ese jugador conserva sus puntos y se avisa. `_check_sanity`
  (`players/snp.py`) descarta toda la lectura con `SnpTemporaryError` si ≥3 jugadores y ≥30 % de los emparejados
  llegan ilegibles, a 0 o con un cambio de más de ×5.
- [V] `update_snp_scores`: un ciclo por ejecución, lunes, martes y miércoles 05:00 (Madrid); solo clubes pendientes o
  con fallo reintentable. Una cuenta con fallo no reintentable (usuario/contraseña rechazados) no se reintenta
  hasta que el capitán la edite (`updated_at` posterior al último intento; evita bloquear su cuenta) salvo con
  `--club`/`--all`. Para ante 429/403/503 o fallos de red seguidos.
- [V] Correo masivo (`backoffice/views_crm.py`, `email_compose`): «Enviar» no envía en la petición, pone en cola un
  `MassEmail` con un `MassEmailRecipient` por persona (tope `MAX_RECIPIENTS`, el mismo correo pendiente no se duplica) y
  el proceso `send_mass_emails` (cada 5 min) lo envía con el cupo diario restante menos `EMAIL_MASS_RESERVE`; cada
  destinatario se anota al enviarse (reanudable sin repetir), se reintenta hasta `MAX_ATTEMPTS` y se puede cancelar en
  «Envíos en cola». Los segmentos (no la lista a mano) solo incluyen emails verificados (allauth `EmailAddress`) y nadie
  que tenga `UserPreference.news_email` apagado; cada correo lleva enlace de baja (`core/unsubscribe.py`, `news_unsubscribe`)
  y cabecera `List-Unsubscribe`.
- [V] Procesos programados: `JobSpec.max_minutes` (60 por defecto) es la duración tras la cual `send_staff_alerts` avisa
  de que un proceso lleva demasiado tiempo en marcha (no lo corta). `Cron.next_after` compara en UTC: en el cambio de hora de
  octubre nunca devuelve un instante pasado.
- [V] Mientras una búsqueda web está en marcha (`SnpTeamImport.RUNNING`) los capitanes ven en toda la web la barra de `core/templates/includes/sync_bar.html` (`progress`/`stage` del import, `sync_status`) y `not_while_syncing` bloquea `create_player`, `create_team` y `create_match`.
- [V] «Prepara la temporada» (`core/season_prep.py`, `Club.season_prep`): tarjeta del Inicio de capitanes y gestores del 1 de julio al 31 de octubre en clubes creados antes del 1 de julio; tres pasos (plantilla y rivales los marca a mano quien los revisa con `season_prep_step`; SNP se marca solo con una búsqueda web correcta de la temporada o con «Omitir este paso», solo capitán). «Ahora no» (`season_prep_dismiss`) solo capitán. Se oculta sola al completar los tres. Dentro de la tarjeta va la tarea de SNP (`sync_task(this_season=True)`), por lo que no sale la tarea suelta «Sincronizar datos». Tests: `core/tests_season_prep.py`.
- [V] «Mi forma» (`data_analyse/my_form.py`): tarjeta del Inicio solo para quien tiene su cuenta enlazada a un jugador (nada nuevo para el capitán que no juega). Solo partidos competitivos (los amistosos no cuentan en nada). Últimos 5 (del más antiguo a la izquierda al más reciente a la derecha), racha, balance (anillo de victorias y derrotas) y convocatorias son todos de la temporada actual: un solo gráfico, «jugadas Y de las X convocatorias cerradas en las que te apuntaste»; SNP = puntos actuales y gráfica escalonada a todo el ancho de los últimos 30 días (cada valor se mantiene hasta la siguiente actualización y llega hasta hoy; la última actualización anterior a la ventana es el valor de partida; sin ella, el eje empieza en la primera actualización; sin variación, línea centrada), máximo/mínimo y cambio respecto a la actualización anterior (`SnpScoreHistory`; misma definición que la columna «Evolución» de la tabla de plantilla); el botón de la tarjeta lleva a `player_statistics?en=<competición>&player=`. Con jugador en varias competiciones (`others`) suma partidos y convocatorias de todas (son partidos, no puntos), marca la competición de cada uno de los últimos partidos y da el desglose (`by_competition`); los puntos SNP son del jugador de la SNP y la tarjeta no cambia con el espacio activo. Cada usuario puede ocultarla y volver a mostrarla (`toggle_my_form`, `UserPreference.my_form_hidden`). Tests: `core/tests_my_form.py`.
- [V] «Pedir actualización a Zyra» (`players/snp_requests.py`, `SnpUpdateRequest`): solo el capitán (`snp_update_request`, POST, nota opcional) desde el paso de SNP de «Prepara la temporada» y desde Jugadores; una sola abierta por club. El personal la atiende en `/backoffice/snp-requests/` («Completar equipo» lanza el proceso `complete_snp_team` sin el límite de la web; «Marcar hecha» la cierra y cumple el paso de SNP de la temporada). Con más de `ALERT_OPEN_REQUESTS` (5) abiertas, `backoffice.alerts` envía el correo al personal. Tests: `core/tests_snp_requests.py`.
- [V] «Completar equipo» desde la web: solo UNA vez con éxito por temporada, contada desde el último 1 de julio (en el alta, con la cuenta SNP ya registrada o desde «Prepara la temporada»;
  `snp_import.web_import_done`, `season_window_start`), máx. 3 búsquedas al día con 1 min entre ellas (no cuentan las canceladas ni las rechazadas por cuenta SNP ya corregida; guardar la cuenta SNP con datos distintos pone `snp_import_failures` a 0). Si SNP rechazó la cuenta y no ha cambiado, no se relanza (`account_unchanged_after_failure`); la tarea «Conecta SNP o añade a tus jugadores» solo se marca con una búsqueda web hecha. Cada búsqueda fallida suma a
  `Club.snp_import_failures` (no cuenta si el servicio SNP está apagado); la portada del capitán muestra la tarea «Sincronizar datos» (`snp_import.sync_task`) hasta que haya una búsqueda web hecha: «Sincronizar datos»/«Reintentar» (si no hay bloqueo ni espera), «Ver progreso» y «Cancelar» si está en curso, y «Revisar cuenta SNP»; al llegar a `MAX_FAILED_SEARCHES` (3) la
  opción se oculta (`web_blocked`), se avisa al capitán de que el administrador ha sido notificado y al personal
  por email + auditoría `club.snp_import_blocked`. Después solo el back-office o el proceso automático
  (`players/snp_import.py`); el personal repone el contador desde la ficha del club. Los clubes con `Club.snp_unlimited` (editable en el back-office, ficha del club)
  no tienen límite. La búsqueda se encola (`SnpTeamImport` RUNNING sin `started_at`) y la procesa el trabajo
  `process_snp_imports` (cada minuto), no el proceso web.
- [V] Ventanas emergentes de SNP (`players/scraper.py`, `players/tests_snp_overlay.py`): SNP puede cubrir su web con un anuncio o aviso. `_dismiss_overlays` cierra cualquier diálogo visible (`OVERLAY_SELECTORS`; botón de `CLOSE_SELECTORS` o Escape) tras el login y antes de abrir el menú del país; `_click` sustituye a `.click()` en todos los pasos: si el clic no llega, cierra el diálogo, reintenta y, como último recurso, lanza `el.click()` desde la página. Nunca selectores de una campaña concreta.
- [V] Recuperación tras un fallo de la cuenta SNP (`players/snp_import.py`, `players/views.py`, `players/tests_snp_recovery.py`): `SnpScrapeError.DOWN` (`error_kind="down"`) marca los fallos de SNP caído o lento (reintentables sin tipo) y NO suman a `Club.snp_import_failures`; el rechazo de la cuenta sí. `friendly_message` da el texto llano de cada fallo (cuenta rechazada, SNP no responde) en la portada, la pantalla de espera y `complete_team_failed`. Si SNP rechazó la cuenta y no se ha tocado desde entonces (`account_unchanged_after_failure`), «Cuenta SNP» exige escribir la contraseña de nuevo (sin «mantener la actual»), rechaza la misma que falló, y al guardar relanza sola la búsqueda (`retry_after_account_fix`, con la misma confirmación automática y respetando límites; con espera, avisa de cuándo) y lleva a la espera o a Inicio. La pantalla «No hemos podido traer tu equipo» corrige la cuenta en su mismo formulario y ofrece «Seguir sin SNP». `send_snp_reminders` (diario 11:00) envía al capitán un correo a las 24 h y otro a los 5 días de un fallo de cuenta que nadie ha corregido (campo `SnpTeamImport.reminders_sent`, máximo 2, respeta el cupo de correos y nunca incluye contraseñas).
- [V] Registro del club (`register_club`, `static/js/register-wizard.js`): al pasar de «Tu cuenta» (y al salir del campo, y al enviar) se avisa si el usuario o el email ya existen (`username_check`, GET con `username` y/o `email`, sin distinguir mayúsculas, con límite por IP); al avanzar de paso la página sube y el cursor queda en el primer campo y, con SNP, al pulsar «Crear equipo» se comprueba la cuenta SNP ANTES de crear nada: `snp_login_check` (POST, anónimo, 6 por IP cada 10 min) encola una `SnpLoginCheck` (credenciales cifradas, borradas al atenderla), que atiende `process_snp_imports` con `snp_login.process_pending` (solo inicio de sesión, `scraper.check_login`; un solo Chromium, antes que las búsquedas); el formulario pregunta `snp_login_check_status`. Aceptada → crea el club; rechazada → error en la contraseña sin crear nada; SNP caído, apagado o límite → mensaje y «Crear el equipo sin comprobar» (es una ayuda, no una barrera). Una comprobación sin atender en 90 s caduca como «SNP no responde».
- [V] Cuenta SNP en la web (`snp_account`, `static/js/snp-account-check.js`): al guardar usuario y contraseña nuevos se comprueban antes con SNP (`snp_login_check`, mismas reglas que el registro; con SNP caído o límite se puede «Guardar sin comprobar»; con la contraseña vacía no se comprueba). Abierta desde la app (`?from=app`, SNP apagado en ella) al guardar lanza `start_search` con confirmación automática si se puede (`_start_app_search`) y muestra `players/templates/snp_app_done.html` con «Volver a la app» (`zyraapp://snp-listo`); «Editar» y «Cancelar» conservan `from=app`. Si la última búsqueda falló, la página dice el motivo (`_search_failure_text`). Sigue a `?en=` (`follow_space`) y en un equipo sin SNP (LAPI) no guarda ni busca nada: la sesión del navegador puede tener activo otro equipo.
- [V] El aviso «Añade un gestor» de Inicio solo sale con al menos 2 jugadores en el equipo (con uno solo no hay a quién nombrar).
- [V] Interruptor `ServiceSwitch` «snp» (back-office → Servicios): apagado, se bloquean sincronización y «Completar
  equipo» y el usuario ve que el servicio no está disponible. 3 fallos seguidos avisan por email al administrador
  (`players/snp_service.py`, repetición cada 6 h como máximo).
- [V] Interruptor `ServiceSwitch` «snp_app» («SNP en la app móvil», back-office → Servicios): apagado, la app no usa SNP
  (cuenta, importar, sincronizar, comprobar la cuenta al registrarse): la API responde `403 snp_web_only` y la app lo oculta
  y manda a la web, que no cambia (`api/snp_app.py`, `players/snp_service.app_enabled`). `/home` solo da `snp_sync` si la
  búsqueda falló, sin reintento desde la app (`api/views_setup.py`, `_sync`). Tests: `api/tests_snp.py`.
- [V] La temporada empieza el 1 de agosto (`SEASON_START_MONTH`). Al confirmar crea los que faltan y actualiza puntos de los existentes. Además lee en SNP «Competiciones → Clasificación» y crea como `in_group` (género/país/división del equipo propio, sin sede) los equipos del grupo que no existan (`core.similarity.is_similar`, sin duplicar); los existentes fuera del grupo se dan de alta en él, y si el club no tiene equipo propio, el que SNP marca en negrita lo será. Si ese paso falla no bloquea la importación de jugadores. Tests: `players/tests.py`.

## Estadísticas

- [V] Cambiar de equipo no pierde estadísticas: al salir del club la ficha conserva `past_user` y `left_on` (`remove_membership`) y
  «Yo» (`my_statistics`, solo `login_required`: funciona sin ningún club) muestra una fila por ficha, con la etiqueta «Equipo anterior» y sin
  enlace a ficha propia, y los gráficos juntan por competición las fichas de la misma (varios clubes); los puntos no se suman entre
  competiciones. Quien vuelve a un club (con cualquier invitación, web o app) y tiene una única ficha anterior sin cuenta en él (`past_user`) ve en `my_player` la pantalla «¿Eres tú?» (`players/templates/confirm_previous_sheet.html`): «Sí, soy yo» la enlaza (`link_player`, alta de vuelta) y «No, soy otra persona» (`?todos=1`) enseña la lista; sin ficha anterior, con la ficha liberada o reclamada por otra cuenta, o con varias, sale la lista con «Tu ficha anterior» marcada. Al enlazarla se limpian `past_user` y `left_on`.
  Una ficha con cuenta (`user` o `past_user`) no se elimina (`delete_player`), solo se da de baja; el capitán puede «Liberar ficha»
  (`release_player`) y solo entonces otra cuenta puede reclamarla (`Player.is_claimable_by`). Desde «Yo» se abren la ficha
  (`my_history_player`) y el enfrentamiento (`my_history_match`, solo si jugó en él; mismo 3D/clásico) de un equipo anterior, de solo
  lectura (`spaces.history_request`: membresía sin guardar, sin gestión ni enlaces a otros jugadores). Tests: `core/tests_history.py`.

- Un jugador solo cuenta convocatorias (apuntado, alineado, no apuntado; informe mensual incluido) desde su `joined_season`: `players.models.joined_by`. Los partidos jugados son hechos y no se filtran. El selector de convocatoria solo muestra las advertencias de la temporada actual (`call__match__season`); las estadísticas de advertencias siguen el selector de temporada.
- [V] Solo cuentan partidos con el acta cerrada (`pairs.club_game_log`, `calculate_match_statistics`). Las consultas de `Game`/`Call` filtran también `match__draft_mode=False`.
- [V] Una pareja es la misma con independencia de quién juegue en cada lado (`pairs.pair_key`);
  los rankings exigen un mínimo de partidos (`min_games_pair`).
- [V] Rivales (`data_analyse/rivals.py`): se agrupan por equipo (`Team.pk`, no por nombre: mismo nombre en dos divisiones = dos rivales) o, en amistosos con rival escrito a mano, por el nombre sin distinguir mayúsculas; solo enfrentamientos con el acta cerrada. La «Previa» (enfrentamiento y convocatoria) cuenta los cerrados anteriores contra el mismo rival, de cualquier tipo, y no se pinta sin historial; «mejor pareja» exige `MIN_GAMES_PAIR` partidos y alguna victoria.
- [V] Contexto único de Estadísticas (Equipo, Jugador, Parejas, Rivales, Advertencias): la competición es el equipo activo (`?en=`, `spaces.consult_view`; ya no hay `?espacio=` ni clave de sesión propia en Equipo), la temporada es la común (`core/season_choice.choose_season`, la actual salvo elección explícita, recordada en sesión) y el tipo es Competitivos por defecto (`stats_match_type`; `?match_type=todos` incluye los amistosos, como «Mi forma»). La temporada y el tipo van en el panel «Filtrar» (`data_analyse/templates/includes/stats_filters.html`), junto a las pestañas; `stats_filter_context` da el contador (lo que se aparta de esos valores), el texto de lo que se ve y «Borrar filtros», que vuelve a ellos y conserva jugador, pareja o rival; la competición, a la derecha del título. Rivales (lista y ficha) usa los mismos valores por defecto y lleva el filtro de tipo.
- [V] Cabecera que se entiende sin scroll (fase 4): Equipo muestra el balance una sola vez (V-E-D, % con su base y barra segmentada si hay empates) más la forma de los últimos 5 enfrentamientos y la racha (`team_card.form_and_streak`); la media SNP vive solo en el ranking SNP, que da su fecha de actualización (`records.snp_ranking` → `updated`, `stale` a los `SNP_STALE_DAYS`=6 días; la ficha del jugador también). En LAPI el bloque «Liga» junta la última jornada (`team_card.league_summary`) y la elegibilidad de fases finales de la temporada en curso (`finals_roster`, con las jornadas que le faltan a cada jugador); «No presentados y lesiones» solo sale si hay alguno. Yo (`my_statistics`) da el % de victorias global y por competición. Tests: `data_analyse/tests_comprender.py`.
- [V] Enfrentamientos (fase 9): la lista (`list_match`) agrupa según el rol en cada equipo: quien gestiona ve en una franja lo vencido sin cerrar («N enfrentamientos vencidos sin cerrar», el mismo número que «N vencidos» en «Pendiente» del Inicio) y el jugador ve en «Próximos» solo lo de hoy en adelante; lo pasado con el acta abierta va en «Jugados» con «Resultado pendiente». Los estados salen de `MatchPhase.label_for`: el jugador nunca lee tareas del capitán (tampoco en la ficha ni en el calendario). No lleva resumen de cifras (lo que el jugador debe responder, en Inicio; el balance, en Estadísticas › Equipo); el enfrentamiento cerrado es una línea (`z-fixture--closed`) con el marcador desde nuestro equipo (`club_score`) para capitán y jugador, y el recorrido `z-flow4` solo aparece en los abiertos del capitán o gestor (el jugador ve la tarjeta `is-player` en los próximos). En el acta (`match/templates/call_for_match.html`) el estado es único (junto al marcador, sin insignia de cabecera ni etiqueta «Acta cerrada»); las fases (`z-status4`) y la «Previa» solo con el acta abierta, y cerrada la sustituye el enlace «Historial contra…» (`rival_history_url`, `data_analyse/templatetags/rivals.py`). Tests: `match/tests_fase9.py`.
- [V] Densidad y accesibilidad (fase 8): las tarjetas de Estadísticas no llevan notas descriptivas (`st-card-note` no existe); la explicación que haga falta va en un tooltip «i» (`data_analyse/templates/includes/stat_tip.html`). Cada `st-section` declara `data-level` (understand/compare/deepen): en móvil `static/js/stats-mobile.js` solo deja siempre abiertas las de `understand` y pliega el resto (con `data-summary` como resumen). Glosario: enfrentamiento = cruce entre equipos, partido = juego de una pareja, «apuntado» = respuesta del jugador, «convocado» = lo decide el capitán; cada cifra lleva su unidad. Los lienzos de Chart.js llevan `aria-hidden` y su contenedor `role="img"`, con título y valores en el `aria-label` (plugin `zDescribe` de `static/js/chart-style.js`).
- [V] Parejas y Rivales (fase 7): sin pareja elegida, Parejas lista todas las parejas (`pair_list_context`, `comparison.sort_pairs`: `?orden=` jugados/mejor/peor/nombre, `?q=`, 15 por página; sin mínimo). La ficha de pareja es compacta (`compact`: solo resumen y últimos partidos) con menos de `MIN_PAIR_SHEET_GAMES` (2) partidos juntos; la evolución del % y el «Cambio» entre temporadas (`pairs.pair_summary`) siguen la regla de tendencias (`MIN_TREND_GAMES`). En LAPI (`not ordered_pairs`) el kicker es «N partidos juntos», sin Puntos, y los partidos llevan `type_label` y `round`. Rivales: `rival_summary` añade `pct` y ordena por `pct` o `worst` (el balance sigue aceptado). La ficha de rival usa `rivals.pairs_against` (mejores y peores parejas con `MIN_GAMES_PAIR`). Las tarjetas que solo dirían «no hay datos» no se renderizan. Tests: `data_analyse/tests.py`, `data_analyse/tests_rivals.py`, `match/tests_league.py`.
- [V] Comparaciones (fase 6, `data_analyse/comparison.py`): Equipo, Jugador, Pareja, «Yo» y el PDF mensual usan las mismas cinco situaciones de set (`SET_ROWS`: Tras ganar el 1.er set, Tras perder el 1.er set, Tie-breaks, Set decisivo, Roscos a favor sobre los sets jugados) y las que no tienen casos salen atenuadas con «Sin datos suficientes» (`empty` en la situación; sin ningún caso, mensaje «Todavía no hay resultados set a set»). Las situaciones se dibujan con `data_analyse/templates/includes/set_situations.html` (barras con título y descripción; «Yo» con una barra por competición). «Local y visitante» de Jugador y Pareja es un bloque (`venue_split`, `data_analyse/templates/includes/venue_split.html`) con la unidad escrita en partidos; Equipo mantiene sus dos tarjetas de enfrentamientos ganados / total. Una tendencia (evolución del % por temporada, `trend`) necesita al menos dos temporadas con `MIN_TREND_GAMES` (5) partidos, y el «Cambio» entre temporadas solo se calcula si las dos las alcanzan. En la ficha, «Compañeros» (`partner_rows`) ordena por partidos y muestra el % real; mejor y peor solo entre quienes tienen 5 o más. «Yo» muestra el % de victorias por temporada y competición (no volúmenes) y el compromiso como cifra por competición. Tests: `data_analyse/tests_comparison.py`. Toda barra o % lleva visible su base: `data_analyse/templates/includes/stat_bar_row.html` («N de M partidos/sets», unidad en `comparison.SET_UNITS`), `data_analyse/templates/includes/game_number_row.html` («2V – 1D · 3 partidos»), `data_analyse/templates/includes/venue_split.html`; nunca solo en `title` o tooltip.
- [V] Tabla de plantilla (fase 5, `data_analyse/roster_table.py`): sustituye al Top 5 y a los récords de jugador de Equipo y es la entrada de Estadísticas › Jugadores (sin `?player=`). Una fila por jugador `in_team` con jugados, V-D, % de victorias, % de convocatorias cerradas a las que se apuntó (`signup_by_player`, solo desde su `joined_season`) y, con SNP, puntos y último cambio. Opciones por URL: `?lado=` (todos/local/visitante) y `?orden=` (pct/played/signup/snp/name); todos salen en la tabla, pero en el orden por % solo encabezan quienes han jugado `MIN_RANKED_GAMES` (3) partidos o más (`enough`); el resto va detrás y apagado (Parejas sigue con su propio mínimo, 2). «Se apunta» respeta `?lado=` (solo convocatorias de enfrentamientos como local o visitante). En SNP, la columna «Evolución» muestra la subida o bajada de puntos (▲ +N / ▼ -N) de la última actualización en la que varió algún valor del equipo (`records.snp_ranking`: `delta`); si la actualización más reciente no cambió a nadie, se mantiene el cambio anterior en vez de poner «=» a todos. Sin gráfico. Equipo lleva cinco récords (racha de victorias con «sin perder», mayor victoria, peor derrota, mejor temporada, pareja con más victorias); no hay bloque «Puntos SNP» aparte: la media del equipo y su fecha de actualización van sobre la tabla (`roster.snp`); el balance por jugador 3/2 y la asistencia están en «Profundizar» (`st-fold`, plegado). Tests: `data_analyse/tests_roster.py`.
- [V] «Frente a la plantilla» (`data_analyse/squad_compare.py`, tarjeta de la ficha del jugador entre «Forma reciente» y «Partidos y sets», nivel `understand`): compara % de victorias, % de convocatorias a las que se apunta, % de sets ganados y, con SNP, puntos SNP o, en LAPI, jornadas de liga jugadas con la plantilla actual (`in_team`). Sigue la temporada y el tipo elegidos (la competición es el equipo activo; no mezcla competiciones). Media, rango y puesto cuentan solo a quien tiene `MIN_SAMPLE` (3) partidos (o convocatorias en «Se apunta»), o los que lleve el que más ha jugado si aún son menos (una liga LAPI con 2 jornadas compara igual); si el jugador no llega, o no hay 3 jugadores comparables en esa medida, la fila sale atenuada con «Sin datos suficientes» (la tarjeta siempre lleva las mismas medidas); si ninguna se puede calcular, la tarjeta no se dibuja. «En la media» si la diferencia es menor de 1 punto (5 en puntos SNP, 0,5 en jornadas). No sale en fichas de equipos anteriores (`history_view`). La explicación va en «i»; la barra es HTML decorativo y cada fila lleva su texto para lectores de pantalla. Tests: `data_analyse/tests_squad.py`.
- [V] «Reparto por partidos» (`data_analyse/game_share.py`, tarjeta de la ficha del jugador en «Partidos y sets», solo SNP: `rules.ordered_pairs` y sin liga): anillo con los partidos jugados como partido 1 a 5 (`sets.by_game_number`), con la temporada y el tipo elegidos. Estados: sin partidos (anillo gris y «—»), menos de `MIN_SAMPLE` = 3 (anillo gris con total y recuentos, sin porcentajes) y con datos (un sector por partido, su número dentro si pesa ≥ 7 %). El anillo es un SVG decorativo; los datos van en la lista. «Por número de partido» se mantiene.
- [V] Asistencia a convocatorias (`attendance.signup_attendance`): apuntados / (plantilla actual con `joined_by` + los apuntados que ya no están); «Todas» promedia por temporada. Sin historial de plantilla, las bajas que no se apuntaron no cuentan.
- [I] Las métricas se calculan en Python sobre el log de partidos; con muchos partidos por club
  conviene vigilar el rendimiento.

## Rendimiento (datos del reloj)

Contrato en `docs/api.md` § Rendimiento. Tests: `performance/tests.py`, `performance/tests_web.py` y `api/tests_performance.py`.

- [V] Apagado por defecto (`ServiceSwitch.PERFORMANCE`, back-office › Servicios): 403 en todo salvo borrar. Apagarlo no borra nada.
- [V] La grabación es de la cuenta, con o sin equipo. Solo la ve su dueño: ni capitán, ni gestores, ni personal. Sin permiso (`consent_at`) no se guarda nada; retirarlo no borra.
- [V] Al reloj llegan solo los enfrentamientos abiertos de hoy en adelante en los que está **convocado** y con la convocatoria cerrada. Un **suplente** (parejas puestas y él sin partido) no lo recibe hasta entrar en una pareja. La misma regla decide si puede unir una grabación.
- [V] Una grabación por persona y enfrentamiento; la segunda queda pendiente. Las pendientes no cuentan en ninguna media y se borran a los 30 días (`purge_pending_recordings`).
- [V] Repetir un envío nunca duplica ni deshace lo que la persona decidió (tipo, sets ajustados, pulso borrado). Lo borrado no se reimporta solo.
- [V] El tipo y el resultado de un enfrentamiento se leen siempre de él. Los entrenamientos cuentan con los amistosos; hacen falta 3 partidos de cada lado para comparar (`calc.MIN_MATCHES`).
- [V] Sets: ajustados por la persona > marcados en el reloj > estimados por juegos. Con el marcador completado por lesión (`filled_sets`) no se estiman. Un super tie-break pesa sus puntos entre 6.
- [V] Resultado de un entrenamiento (`friends/results.py`): reglas de `match/scoring.py`, pero puede quedarse en un set o en 1-1 (se acaba la hora de pista). Los rivales son uno o dos nombres. Los nombres son texto libre, sin enlace a fichas ni cuentas; `queries.known_names` solo los sugiere.
- [V] El resultado y los nombres de un entrenamiento se guardan en un partido aparte (`friends.FriendMatch`, `services.complete_training`), nunca en la fila del pulso. La grabación apunta al partido y el partido no sabe que lo grabaron. Borrar la grabación o unirla a un enfrentamiento conserva el partido si Amigos está encendido; apagado, borra el que solo existía como apunte propio y nunca uno compartido (`performance.services._delete_match`). Un partido con más cuentas no se cambia desde Rendimiento (`SharedMatch`).
- [V] Con «Pulso» apagado (`save_pulse`) las grabaciones siguientes se guardan sin pulso; las anteriores no cambian.
- [V] Web (`/rendimiento/`): siempre la cuenta que ha entrado, con o sin equipo. Apagado, 404 y sin pestaña. En «Entrar como» está bloqueada (`BLOCKED_PREFIXES`).
- [V] Menú: con 3 partidos de cada lado compara competitivos y amistosos; con menos, el último partido con la media de los demás.
- [V] La curva media reparte cada partido en 60 tramos iguales, porque no duran lo mismo (`calc.resample`, `calc.average_curve`).

## Amigos (perfiles y partidos compartidos)

Contrato en `docs/api.md` § Amigos. Tests: `friends/tests.py`, `friends/tests_web.py`, `friends/tests_duplicates.py`, `api/tests_friends.py` y `api/tests_friend_matches.py`, con cinco cuentas: dueña, compañero, seguidora, bloqueado y desconocida.

- [V] Apagado por defecto (`ServiceSwitch.FRIENDS`, back-office › Servicios), aparte del de Rendimiento: 403 en toda la API y 404 en toda la web, sin pestaña ni campana.
- [V] Ninguna respuesta lleva datos del reloj ni permite saber que alguien grabó: es idéntica con y sin grabación. La relación va solo de `Recording` al partido.
- [V] No hay perfil hasta que la persona elige público o privado. Público es visible para cualquier cuenta de Zyra; privado, solo para seguidores aceptados. `show_matches` y `show_balance` nacen apagados.
- [V] Sin permiso se responde 404, igual que si no existiera; un bloqueo no se distingue. Todo se calcula al preguntar: perder el permiso corta el acceso en ese momento.
- [V] Seguir pide email confirmado. Amigos = se siguen los dos. El buscador solo devuelve compañeros de equipos activos y amigos, con límite por cuenta. A los demás se llega con su enlace (24 h, uno vigente) o desde un partido jugado juntos.
- [V] Un partido lo apunta una persona (hasta 30 días atrás) y le cuenta ya; a cada cuenta le cuenta cuando lo acepta, con lo que aceptó (`counted_on`, `counted_sets`). Solo se puede poner a compañeros y amigos; el resto, por nombre.
- [V] Un mismo partido apuntado por dos personas (`friends/duplicates.py`, `services._settle`, `friends/tests_duplicates.py`): nunca se juntan solos, se pregunta. Se comparan desde el lado de la misma persona: mismo día (o el de al lado con el mismo resultado), menos de una hora de diferencia si los dos la dicen, y alguien en común en el mismo lado o el mismo resultado; «Dani» vale por «Daniel Mora». «Es el mismo» deja el que se acepta y quita el que apuntó ella, o deja el que ya había aceptado a otra persona. `services._lock_people` pone en fila a quienes lo apuntan a la vez.
- [V] Las grabaciones no se duplican ni se eligen: una por persona y partido, única por `workout_id`. Al quedarse con el otro partido, la suya pasa a él (señal `match_replaced`). Un entrenamiento que parece un partido de Amigos ofrece unirse (`services.link_same`).
- [V] Quien lo recibe acepta, propone otro resultado (no le cuenta mientras se resuelve) o dice «Yo no jugué» (también después; no se le puede volver a poner). Sin respuesta, la petición caduca a los 30 días. Se acepta una `version`: si cambió después de verlo, 409.
- [V] Solo lo cambia quien lo apuntó. Si cambia el día o el resultado, los demás lo aceptan otra vez y mientras conservan lo anterior. A quien aceptó no se le puede quitar ni mover.
- [V] Si quien lo apuntó lo borra o elimina su cuenta, lo conservan quienes lo aceptaron y ya no se puede cambiar. Un puesto sin nadie sale como «Jugador».
- [V] En un perfil solo salen partidos que aceptó además otra cuenta, y solo el nombre de quien aceptó y tiene un perfil que quien mira puede ver. Un nombre escrito no sale nunca; tampoco la hora ni el lugar.
- [V] Balances: 3 partidos con ganador como mínimo (`cards.MIN_MATCHES`). Estos partidos no entran en las estadísticas del equipo ni en los puntos SNP.
- [V] Avisos en la lista y en el iPhone (quién y qué día, nada más), nunca por correo; el mismo aviso no suena dos veces en una hora y «te sigue», nunca dos.
- [V] Web (`/amigos/`): siempre la cuenta que ha entrado, con o sin equipo; bloqueada en «Entrar como» (`BLOCKED_PREFIXES`). API y web comparten permisos (`people.Circle`), respuestas (`cards`) y límites (`limits`).
- [V] «Tu reloj» en un partido lo pinta `performance` con las grabaciones de quien mira, sin partido y del mismo día; `friends` solo avisa con la señal `match_answered`. Un partido con más cuentas se cambia solo en Amigos.
- [V] La foto de Amigos es del perfil, no de la ficha de jugador, y pasa por la misma moderación. Una denuncia (`backoffice/views_reports.py`) enseña al personal nombre, foto y motivos, nunca partidos ni salud; se resuelve a mano y no oculta nada sola.

## Fotos, moderación y bloqueos

- [V] Toda foto se valida, reduce y pasa a WebP (`core/images.py`, `process_image`); al cambiarla
  o borrar el objeto se borra el fichero antiguo (`connect_photo_cleanup`).
- [V] Con Rekognition activo, las rechazadas no se guardan; sin él (por defecto) quedan
  «Pendiente de revisar» para el personal (`PhotoCheck`). Tests: `core/test_images.py`.
- [V] Emails bloqueados (`core/blocklist.py`) no pueden registrarse, unirse ni ser invitados.
  Tests: `core/tests_blocklist.py`.
- [V] Cuentas sin confirmar (back-office › «Emails sin confirmar», `backoffice/views.py` `unverified_*`): se listan las cuentas no staff cuyo email no está verificado en allauth (`email_verification.unverified_users`). «Avisar» manda el enlace de confirmación y un plazo (`UNVERIFIED_ACCOUNT_DEADLINE_DAYS`, 7 por defecto, editable por aviso). Eliminar solo si el último aviso ya venció y se escribe el usuario; usa `delete_account` (un capitán pendiente no se borra). Cada aviso y eliminación queda en `AccountNoticeLog`. Sin plazo automático: todo manual. Tests: `backoffice/tests.py`.

## Idioma y accesibilidad

- [V] Español por defecto; inglés solo si se elige en el selector (cookie) o con `?lang=en` en la URL.
  No se mira el idioma del navegador (`LanguageMiddleware`). Tests: `core/tests_i18n.py`, `core/tests_seo.py`.
- [V] Guías públicas `/guia/` (`core/guides.py`, `GUIDES`): cada guía existe en es y en en como plantilla
  `core/templates/guides/<slug>.<idioma>.html` (no pasa por `.po`); título y descripción por idioma en `GUIDES`. Entran en el sitemap
  (`GuidesSitemap`) con hreflang y llevan JSON-LD `Article` + `BreadcrumbList` (`seo.guide_structured_data`). Una guía nueva: añadirla a `GUIDES`,
  crear sus dos plantillas y decir en `section` qué sección de la portada la enlaza (`link` = texto corto; `core/templates/includes/landing_guides.html`); su URL aparece sola en sitemap, portada y tests de accesibilidad. `/guia/plantilla-convocatoria-padel.pdf` es un PDF
  en blanco público (`build_template_pdf`). La imagen para compartir es `static/zyra/og-image-v2.png` (1200×630, `scripts/make_og_image.py`).
- [V] Pie «Hecho con Zyra · dominio» en el PDF de convocatoria, el informe mensual y los correos (`match.report_pdf.draw_made_with`,
  `core/emails.build_email`); sin `SITE_URL` solo el texto, sin enlace. Tests: `core/tests_seo.py`.
- [V] Cada página nueva debe añadirse a `core/tests_accessibility.py` (ver `docs/mantener-documentacion.md`).

## Temporada por defecto

`core/season_choice.choose_season`: `?season=` válida (o `all`) > última elección de la sesión > temporada actual > «Todas».
Lo usan el listado de enfrentamientos, las estadísticas (equipo, jugador, pareja) y las advertencias.
