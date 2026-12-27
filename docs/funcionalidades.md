# Funcionalidades

Qué puede hacer cada persona en Zyra. Los enlaces a la derecha llevan al código que lo implementa.

## Roles

| Rol | Quién es | Qué puede hacer |
|---|---|---|
| **Capitán** | Quien crea el club o a quien otro capitán da ese rol. | Todo lo de su club: jugadores, equipos, partidos, convocatorias, miembros, cuenta SNP. |
| **Gestor** | Miembro al que el capitán da ese rol (hasta dos por club). | Lo deportivo: crear enfrentamientos, convocatorias, alineaciones y resultados, cerrar actas, advertencias, jugadores (también eliminarlos) y equipos. Recibe los informes por correo. No gestiona miembros ni invitaciones, la cuenta SNP, ni reabre o elimina enfrentamientos, ni elimina el club. |
| **Miembro** | Jugador invitado al club. | Ver partidos, convocatorias, jugadores y estadísticas; enlazar su cuenta con su jugador y subir su foto. |
| **Personal** (staff) | Equipo de Zyra. | Back-office: métricas, clubes, usuarios, procesos, revisión de fotos. |
| **Superusuario** | Dueño de la plataforma. | Además, consola SQL, importación de datos y el admin de Django. |

Cada cuenta pertenece a un solo club: quien ya es miembro o capitán de uno no puede registrar
otro ni unirse a otro hasta que abandone el suyo (los clubes suspendidos no cuentan). Las cuentas
que ya estaban en varios clubes conservan el selector de club. Todos los datos se filtran por
el club activo: lo de otro club da 404. Sin permiso, la página «Sin permiso» explica por qué
([`core.decorators`](referencia/core/decorators.md)).

## Cuentas y clubes

- **Registro de club**: usuario, email y contraseña (requisitos en vivo y botón para verla) o con
  Google. La página se abre arriba, sin saltar a ningún campo. Crea el club, su equipo propio y deja a la persona como capitán.
  Su jugador se crea de una de dos formas: **conectando su cuenta de SNP**, que guarda la cuenta, trae
  todo el equipo con sus puntos y al terminar le pide elegir cuál de esos jugadores es él («Soy yo»); o
  escribiendo su nombre y apellidos (como en SNP; con Google se rellenan del perfil y, si no vienen, se
  avisa de que hay que escribirlos). Antes de crear el club se comprueba la cuenta de SNP (error en el mismo formulario
  sin crear nada; si SNP no responde se puede crear igualmente) y se avisa si el usuario ya existe. Si aun así falla la
  búsqueda, la pantalla del fallo corrige los datos y reintenta en el mismo sitio (al guardar se vuelve a buscar el
  equipo sola), con mensajes llanos y un correo de recuperación a las 24 horas y a los 5 días
  ([`core.views.register_club`](referencia/core/views.md), [`core.services`](referencia/core/services.md)).
- **Entrar con Google**: si el email ya existe, entra en esa cuenta y no crea otra
  ([`core.adapters`](referencia/core/adapters.md)).
- **Inicio de sesión con freno**: demasiados intentos fallidos devuelven 429.
- **Miembros**: lista, cambio de rol (hacer o quitar gestor; traspasar la capitanía a un gestor lo hace capitán y los demás gestores se mantienen), quitar del club (nunca el último capitán; su cuenta se
  desenlaza de su jugador), invitaciones por email (un solo uso) o por enlace compartido (lo
  pueden usar varias personas, con contador de cuántas se han unido; al generar uno nuevo el
  anterior deja de funcionar y solo se ve el último), ambas válidas 24 h;
  pendientes paginadas de 10 en 10 con buscador por email.
- **Abandonar el club**: desde el menú de usuario, con confirmación. La cuenta se desenlaza de su
  jugador (que se conserva) y el último capitán no puede irse sin nombrar a otro. Si el capitán
  es el único miembro, al irse se elimina el club con todos sus datos (equipos, jugadores,
  fotos, partidos, convocatorias, sanciones y cuenta SNP); el popup lo avisa y pide escribir el
  nombre del club para confirmar.
- **Emails sin confirmar**: en el back-office, listado de cuentas cuyo email no se ha confirmado (con su fecha de registro), aviso por correo con el enlace de confirmación y un plazo, y eliminación de la cuenta una vez vencido; todo queda registrado con fecha y autor.
- **Suspensiones y emails bloqueados**: el personal puede suspender un club o una cuenta y bloquear
  emails para que no se registren ([`core.blocklist`](referencia/core/blocklist.md)).
- **Idioma**: español o inglés con el selector de la cabecera.
- **Guías para capitanes** (`/guia/`, públicas, en español e inglés): cómo organizar las parejas, cómo funcionan los puntos SNP y una plantilla de convocatoria en PDF para imprimir (`/guia/plantilla-convocatoria-padel.pdf`, sin registro). Cada una se enlaza desde su sección de la portada (Convoca, Alinea y Compite) y todas desde el pie.
- **«Hecho con Zyra»**: el pie del informe de convocatoria, del informe mensual y de los correos enlaza a la web.
- **Desplegables**: todos los `<select>` de la web (y del back-office) usan un desplegable propio con el estilo de Zyra (`static/js/custom-select.js`), manejable con teclado; el `<select>` original sigue siendo el que viaja en el formulario.

## Inicio del club

**Primeros pasos** para el capitán de un club nuevo: conectar SNP o añadir jugadores, invitar a sus
jugadores y crear el primer enfrentamiento. Se muestran los primeros en la portada, con un solo botón
«Siguiente paso» y los bloques vacíos ocultos; cada paso se marca solo cuando el club ya lo tiene
y la lista desaparece al completarla o al cerrarla ([`core.onboarding`](referencia/core/onboarding.md)).
Los clubes que ya existían no la ven. Si el email no está confirmado, un aviso único ofrece
«Reenviar» y «Cambiar email»; hasta que «Completar equipo» salga bien, otra tarjeta («Sincronizar datos») lo lanza, lo sigue o ofrece «Reintentar».

El registro de un club va **en 3 pasos** (club, cuenta, jugador) con barra de progreso, validación al
salir de cada campo, resumen «Faltan N campos» y foco en el primer error; categoría y nacionalidad vienen
rellenas (Masculino y España) y SNP preseleccionado. Quien acepta una invitación ve una bienvenida de una
pantalla (capitán, equipo y próxima convocatoria) antes de elegir su jugador.

Próximo partido con cuenta atrás, jugador y pareja en racha de victorias (con enlace a sus
estadísticas) y aviso al capitán si el club no tiene cuenta SNP
([`core.views.home`](referencia/core/views.md)).

## Club (menú)

Sección **Club** del menú principal: Miembros e invitaciones, Mi equipo, Rivales y Cuenta SNP (`core/templates/club.html`). El menú de cuenta solo guarda Mi perfil, idioma y Cerrar sesión. El listado «Equipos» es ahora **Rivales** (sin el equipo propio, que se edita desde Club › Mi equipo).

## Fases del enfrentamiento

La página del enfrentamiento muestra las fases Convocatoria · Parejas · Resultados · Acta, un único botón «Siguiente: …» y un menú «Más». El inicio del capitán lista lo **Pendiente** (una fila por enfrentamiento abierto) y el del jugador indica si está convocado y con quién juega. La lógica está en `match/phase.py`. Los resultados de los 5 partidos se rellenan de una vez en «Resultados del enfrentamiento».

**Próximo enfrentamiento**: el Inicio enseña el enfrentamiento abierto más cercano en una tarjeta lima. Si hay más (hasta tres), el siguiente queda por debajo, asomando por el lado y difuminado; se cambia de tarjeta con el selector de debajo (una pastilla por enfrentamiento con su competición y su día, y flechas en escritorio), arrastrando, tocando la que asoma o con las flechas del teclado. Cada tarjeta muestra la competición y el estado del jugador en ese enfrentamiento.

**Mi forma**: quien tiene su cuenta enlazada a un jugador ve en el Inicio la tarjeta «Mi forma»: sus últimos 5 partidos de la temporada (V/D, del más antiguo al más reciente), la racha, el balance de la temporada (anillo de victorias y derrotas), de las convocatorias en las que se ha apuntado a cuántas ha ido (una sola barra) y sus puntos SNP con una gráfica a todo el ancho de los últimos 30 días (fechas de inicio y fin, máximo y mínimo y la diferencia; al pasar el ratón sobre ella se ve el valor y la fecha de ese punto). Solo cuentan los partidos competitivos. Se puede **ocultar** y **volver a mostrar** (botón «Mostrar mi forma») sin afectar a nadie más; con «Mis estadísticas» se abren sus estadísticas de jugador.

## Prepara la temporada

Del 1 de julio al 31 de octubre, el Inicio del capitán y de los gestores (en los clubes que ya existían el 1 de julio) enseña la tarjeta **«Prepara la temporada»** ([`core.season_prep`](referencia/core/season_prep.md)) con tres pasos: revisar la plantilla, actualizar desde SNP y revisar rivales y divisiones. La plantilla y los rivales los marca a mano quien los revisa («Ya la he revisado»); el paso de SNP se marca solo cuando «Completar equipo» sale bien esa temporada (o el capitán lo omite) y es solo del capitán. Se oculta sola al completar los tres, o con «Ahora no» (capitán). **«Completar equipo» desde la web se puede usar una vez por temporada** (desde el 1 de julio), no una vez por club.

**Pedir actualización a Zyra**: si han llegado jugadores nuevos, o la búsqueda propia falla o ya se hizo esta temporada, el capitán puede pedir (con una nota opcional) que el personal de Zyra complete el equipo desde SNP, desde el paso de SNP de la tarjeta o desde Jugadores. Solo hay una petición abierta por club; mientras tanto se ve «Zyra la está revisando». El personal las atiende en el back-office («Peticiones de SNP»): al marcarla hecha, el paso de SNP de la temporada queda cumplido. Con más de cinco peticiones abiertas se avisa por correo al personal.

## Calendario de enfrentamientos

En Enfrentamientos hay dos vistas: **Lista** y **Calendario**. El calendario (`match/month_view.py`, vista `calendar_match`) enseña un mes (`?month=AAAA-MM`, por defecto el actual) con todos los enfrentamientos del club: próximos, jugados con su marcador, con el acta abierta y amistosos. Es de solo lectura para todos los miembros, no envía correos ni crea avisos, y en móvil se pinta como agenda por días. «Compartir resultado» (capitán y gestores, acta cerrada) genera una imagen vertical 1080×1350 con el estilo de la web (local y visitante, marcador, resultado y puntos de cada partido con la pareja propia; «No presentada» cuando falta una pareja) y la comparte desde el menú del móvil; en el ordenador la descarga y abre WhatsApp con el texto (negrita, emojis y una línea por partido).

## Jugadores

- Alta, edición (foto incluida) y baja. Al borrar un jugador sus partidos se conservan con su nombre
  ([`players.views`](referencia/players/views.md)).
- Nombres con mayúscula inicial (en mayúsculas solo en titulares y en el PDF de la convocatoria); posición (derecha, revés, mixto) y si sigue en el equipo.
- **Plantilla**: marcar de una vez quién está en el equipo.
- **Mi perfil** (menú de la cuenta): email y contraseña de la cuenta con opción de cambiarlos (el email
  pide la contraseña actual; en las cuentas solo de Google el email lo gestiona Google y se puede añadir una contraseña sin pedir la actual, sin perder el acceso con Google) y el jugador
  enlazado, que se pulsa para editarlo, o el botón para enlazarse a uno, y las preferencias de la cuenta
  (datos del informe PDF por defecto) y el informe mensual por email: activarlo o desactivarlo y elegir si cuenta todos
  los partidos o solo los competitivos; el correo trae además un enlace para darse de baja sin iniciar sesión.
  También el aviso del resultado por email cuando se cierra el acta de un enfrentamiento del club (activado por defecto, con su
  propio enlace de baja en el correo) ([`core.views.my_profile`](referencia/core/views.md)).
- **Mi jugador**: cada miembro enlaza su cuenta con su jugador y sube su foto. Al elegir quién es
  ve en lima los jugadores libres y apagados los ya enlazados, el buscador filtra mientras escribe
  y «Soy yo» pide confirmación con su nombre y apellidos. Quien ya ha jugado en otro equipo solo puede
  elegir una ficha con su nombre o crear la suya con sus datos; si el nombre no se parece, el capitán la
  enlaza desde «Editar jugador». Las fotos se
  validan (opcionalmente con AWS Rekognition) y el personal las revisa
  ([`core.images`](referencia/core/images.md), [`core.moderation`](referencia/core/moderation.md)).
- **Cuenta SNP** del club, cifrada ([`core.crypto`](referencia/core/crypto.md)), para:
    - **Puntos SNP**: proceso diario que entra en snpgalaxy.com y actualiza los puntos de cada
      jugador, con histórico y gráfico ([`players.snp`](referencia/players/snp.md),
      [`players.scraper`](referencia/players/scraper.md)).
    - **Completar equipo** (sin botón en Jugadores; en el alta, con «Reintentar» en la portada si falla, o desde el back-office): trae de SNP los jugadores que faltan y actualiza los puntos SNP de los
      que ya están, para revisar y confirmar; los nuevos llegan sin posición y se avisa al capitán de
      que la complete. Una vez al mes y, para no saturar SNP, como mucho tres búsquedas al día con
      cinco minutos entre una y otra; los clubes marcados como «sin límites» en el back-office
      no los tienen ([`players.snp_import`](referencia/players/snp_import.md)).
    - La cuenta solo pide usuario y contraseña: si tiene varios equipos en SNP, se usa el que se llama
      como el equipo del club.

## Equipos

- Equipo propio y rivales con categoría (masculino o femenino), país y división
  (Future, 500, 1000, Grand Slam). No se repite un nombre dentro de la misma división y avisa
  de nombres parecidos ([`team`](referencia/team/index.md), [`core.similarity`](referencia/core/similarity.md)).
- Un equipo nuevo sale relleno con los datos del propio.
- El equipo propio guarda su **hora habitual de juego** (opcional): se pide al crear el club y en «Editar equipo», y llega escrita al crear un enfrentamiento como local (editable).
- «Editar equipo» muestra, junto al formulario, el escudo del equipo en 3D (el mismo de la ficha del enfrentamiento) que oscila de lado a lado sin dar la vuelta, con el nombre, la etiqueta «Tu equipo» o «Rival» y la división, categoría, país y ubicación. Se actualiza al escribir y al elegir un escudo nuevo; con movimiento reducido queda quieto. En móvil va arriba, compacto. Las ayudas de los campos son tooltips «i».
- **Gestionar equipos**: editar varios a la vez (en el grupo, división...).

## Partidos

El ciclo de un enfrentamiento ([`match.views`](referencia/match/views.md)):

1. **Crear partido**: competitivo (enfrentamiento, reto o play off) o amistoso; el equipo propio
   juega siempre como local o visitante; en un amistoso el rival puede ser un equipo del grupo
   o un nombre escrito a mano (no se crea ningún equipo, el nombre se guarda en el partido);
   calendario propio de Zyra. Un selector «Datos del informe PDF» elige si las estadísticas del informe usan
   todos los partidos o solo los competitivos (los amistosos quedan fuera); su valor por defecto se guarda en
   «Mi perfil» (enlace «Edita tus preferencias» bajo el selector).
   La fecha se puede cambiar después (lápiz junto a la fecha en la página del partido) mientras el acta no esté
   cerrada; la temporada se recalcula y los listados, estadísticas e informe usan la nueva fecha.
2. **Convocatoria**: elegir jugadores (con sus sanciones a la vista); se puede editar mientras el acta esté abierta; las
   **advertencias** de cada convocatoria están en [`callLog`](referencia/callLog/index.md).
   **Disponibilidad**: en la ficha, el capitán y los gestores tienen un enlace por enfrentamiento (con texto listo para WhatsApp). Cada jugador inicia sesión (la sesión dura 30 días), enlaza su cuenta con su jugador si aún no lo estaba y responde Sí, No o Aún no sé (con un comentario opcional en «Aún no sé»), y puede cambiarlo hasta que se cierra la convocatoria. Solo capitán y gestores ven las respuestas y pueden cambiarlas; los «Sí» llegan marcados al crear la convocatoria. Hay botones para enviar un recordatorio por correo a quien no ha respondido y para crear un enlace nuevo.
3. **Cerrar convocatoria** (mínimo 10 jugadores; con menos, la ficha avisa de cuántos faltan antes de cerrar igualmente): envía el **informe PDF** a los capitanes; lo que
   falle se reintenta solo cada 5 minutos. El informe recomienda cómo formar las parejas según el
   historial del club ([`match.advisor`](referencia/match/advisor.md)) y cabe en dos páginas aunque la
   convocatoria sea grande: se compacta solo y, si aun así no cabe, sigue sin dejar huecos. También se puede descargar o
   reenviar ([`match.report_pdf`](referencia/match/report_pdf.md), [`match.notifications`](referencia/match/notifications.md)).
4. **Parejas**: 5 partidos; los dos primeros valen 3 puntos y el resto 2. Cada jugador se elige
   con un buscador que filtra al escribir o desde la lista desplegable (solo convocados que no
   están ya en otra pareja, con sus puntos SNP). A la derecha se ve en vivo el orden de juego por
   la suma de puntos SNP. El botón **Alineación sugerida** rellena las 5 parejas con la
   recomendación del informe (y **Ver la alternativa**, con la segunda); después se puede cambiar
   cualquier pareja. Se pueden reordenar mientras el acta está abierta
   ([`match.lineup`](referencia/match/lineup.md)).
5. **Resultados** por sets, con validación ([`match.scoring`](referencia/match/scoring.md)). Mientras
   se escribe solo se avisa de los sets no válidos y, al final, del ganador del partido.
6. **Cerrar actas**: con los 5 resultados, calcula los puntos y el ganador; si la eliminatoria
   queda empatada a puntos (6-6), el partido queda como **empate**; en **Reto y Play Off** no hay empate y gana quien ganó el partido 3. Un partido cerrado ya no se
   puede cambiar ni borrar.

- **Sanciones**: advertencias a jugadores desde el registro de la convocatoria, con un motivo (no se presentó, llegó tarde, baja de última hora, comportamiento u otro con detalle). Al aplicarlas, el aviso ofrece «Deshacer» y el capitán puede «Quitar» cualquiera después; el motivo se ve en el selector de convocatoria y en el historial de advertencias ([`penalty`](referencia/penalty/index.md)).
- Lista de partidos compacta (una fila por partido, marcador en verde si se ganó, en rojo si se
  perdió y en gris si fue empate) con resumen de ganados, empatados, perdidos y pendientes.
  Selector de temporada: la actual por defecto, «Todas», las tres más recientes y un buscador para
  las más antiguas. Buscador por nombre de equipo o lugar y filtro por rival (equipos del grupo y
  rivales escritos a mano); sin temporada elegida, buscan en todas.
- En el detalle del partido la convocatoria va por posición en varias columnas; las posiciones con
  más de 8 jugadores muestran primero los que juegan y el resto con «Ver N más».

## Estadísticas

Todas con filtro Todos / Competitivos / Amistosos y selector de temporada
([`data_analyse.views`](referencia/data_analyse/views.md), [`data_analyse.pairs`](referencia/data_analyse/pairs.md)):

- **Equipo**: eliminatorias 6-6 de Reto y Play Off a favor y en contra, victorias, empates y derrotas (en total y por temporada), local / visitante,
  mejores jugadores y parejas, gráficos, % de victorias por número de partido (1 a 5), sets
  (set decisivo, tie-breaks, remontadas, cerrar el partido, sets ajustados, roscos), récords
  ([`data_analyse.records`](referencia/data_analyse/records.md)) y ranking SNP de la plantilla con
  la media del equipo en cada actualización.
- **Jugador**: balance, con quién juega mejor, grado de afinidad (en el equipo o incluyendo
  antiguos), evolución de puntos SNP, por número de partido, **sets clutch** y **apuntado y
  alineado** (en cuántas convocatorias a las que se apunta acaba jugando).
- **Parejas**: mejores y peores parejas y detalle de una pareja (rachas, temporadas, sets, últimos
  partidos).
- **Rivales**: balance contra cada rival (jugados, ganados, empatados, perdidos, puntos y último resultado; todas las
  temporadas por defecto, ordenable, con buscador por nombre y paginado de 15 en 15, sin filtro de tipo) y ficha de cada uno con su historial paginado (con el tipo de enfrentamiento), filtro de tipo y sus mejores parejas contra él
  ([`data_analyse.rivals`](referencia/data_analyse/rivals.md)). El bloque **Previa** (balance, último resultado y mejor
  pareja contra ese rival) aparece en el enfrentamiento y al crear o editar la convocatoria, solo si hay historial.

Las reglas de sets están en [`data_analyse.sets`](referencia/data_analyse/sets.md): tie-break es un
set 7-6, el tercer set puede ser un super tie-break a 10 y un 0-0 antiguo en el tercer set se ignora.
- **Avisos**: sanciones por jugador y temporada.

### Rendimiento

Con el interruptor del back-office encendido, cada persona ve lo que grabó su reloj, tenga equipo o no. Nadie más lo ve.

- **Menú**: la media de sus partidos competitivos frente a los amistosos y entrenamientos (pulso y esfuerzo), el último partido frente a
  su media, todos los partidos y las opciones. Con menos de 3 partidos de cada lado compara el último con la media de los demás.
- **Comparativa**: 3 meses, temporada o todo; qué cambia más, pulso durante el partido, medias, esfuerzo y cada partido.
- **Todos los partidos**: por tipo, y dos marcados se comparan al lado. La ficha trae el pulso con los sets, su tabla y el esfuerzo.
- **Por identificar**: se une al enfrentamiento de ese día en el que estaba convocado o se guarda como entrenamiento, con resultado y jugadores.
  Los nombres son libres; se sugieren los de sus entrenamientos anteriores y la plantilla de sus equipos.
- **Opciones**: qué se guarda, pulso máximo, descargar y borrar (solo el pulso o todo).

### Amigos

Con el interruptor del back-office encendido, con o sin equipo. La primera vez cada persona elige si su perfil es público o privado.

- **Portada**: partidos por aceptar, los últimos partidos, el buscador (solo compañeros de equipo y amigos), a quién sigues y quién te sigue.
- **Apuntar partido**: día, hora y lugar, los cuatro puestos de la pista y el resultado. A los demás les llega para que lo acepten; quien no
  tiene cuenta puede ocupar su puesto con un enlace.
- **Partido**: aceptar, proponer otro resultado o «Yo no jugué». Quien lo apuntó lo cambia, resuelve lo que le proponen o lo borra.
- **Perfil**: balance en amistosos, el que tenéis juntos y los partidos que enseña. Seguir, quitar de mis seguidores, bloquear y denunciar.
- **Mi perfil**: foto, público o privado, qué se enseña, cuentas bloqueadas y verlo como otra persona.
- **Tu reloj**: la grabación de ese partido, solo para quien la grabó. Nadie más sabe que existe.

## Back-office

Solo para el personal, en `/backoffice/` ([`backoffice`](referencia/backoffice/index.md)):

- Dashboard con KPIs, usuarios conectados y carga de la web por minuto.
- **Uso de la plataforma**: enfrentamientos, convocatorias cerradas y resultados por semana, qué
  partes de la web usan los clubes y los clubes más activos.
- **Salud de los servicios**: informes por email enviados y fallidos, cuentas SNP con error o sin
  sincronizar, procesos programados de la semana y errores 500 en 24 h.
- Clubes y usuarios, con suspensión y borrado de fotos.
- Revisión de fotos subidas.
- **Procesos programados** (cron, hora de Madrid) con historial y traza en directo:
  puntos SNP, envío de informes, completar equipo y limpiezas
  ([`backoffice.jobs`](referencia/backoffice/jobs.md), [`backoffice.scheduler`](referencia/backoffice/scheduler.md)).
- **Consola SQL** de solo lectura con autocompletado, relaciones con punto y exportación CSV
  (superusuario) ([`backoffice.sql`](referencia/backoffice/sql.md)).
- **Interruptor de Rendimiento** (Servicios): enciende o apaga los datos del reloj. Nace apagado y el personal nunca ve los datos de
  una persona ([`performance`](referencia/performance/index.md)).
- **Interruptor de Amigos** (Servicios), también apagado al principio, y **Denuncias** de perfiles: motivo, quién denuncia y la foto. De ahí se
  va a la ficha del usuario para actuar ([`backoffice.views_reports`](referencia/backoffice/views_reports.md)).
- **Importación CSV** de jugadores, equipos y partidos, todo o nada y con deshacer
  ([`backoffice.importer`](referencia/backoffice/importer.md)).

## Comandos de mantenimiento

| Comando | Para qué |
|---|---|
| `run_scheduler` | Lanza los procesos programados; debe ejecutarse cada minuto en el servidor, o una sola vez con `--loop [--interval N]`. |
| `purge_backoffice_data` | Borra consultas SQL, auditoría, correos, errores y actividad diaria antiguos. |
| `demo_performance <usuario>` | Solo en local (DEBUG): enciende Rendimiento y le inventa partidos del reloj. `--borrar` los quita. |
| `demo_friends <usuario>` | Solo en local (DEBUG): enciende Amigos e inventa seis cuentas con partidos; da por confirmado el email del usuario. `--borrar` las quita. |
| `purge_pending_recordings` | Borra las grabaciones del reloj sin asignar pasados 30 días. |
| `snapshot_daily_metrics` | Guarda el resumen del día (`DailyMetric`). |
| `send_staff_alerts` | Avisa por correo al personal de problemas nuevos y resueltos. |
| `send_staff_digest` | Envía al personal el resumen semanal (`--dry-run` solo lo muestra). |
| `send_query_exports` | Envía por correo el CSV de las consultas SQL con exportación programada. |
| `sql_readonly_role` | Genera (o con `--apply` crea) el rol de PostgreSQL de solo lectura de la consola SQL. |
| `update_snp_scores` | Actualiza los puntos SNP (lo lanza el programador). |
| `complete_snp_team` | Trae jugadores desde SNP para un club. |
| `add_group_teams` | Crea los equipos del grupo de un club desde la clasificación de SNP (solo equipos, sin jugadores). |
| `send_call_reports` | Reintenta los informes de convocatoria y los avisos de resultado pendientes. |
| `send_monthly_reports` | Envía a cada jugador con cuenta su informe PDF del mes anterior (idempotente; programado el día 1; ver `--month`, `--dry-run`, `--limit`; `--user EMAIL` lo envía a mano a una cuenta aunque ya lo tenga). Sin `run_scheduler`, basta un cron mensual en el servidor. |
| `copy_sqlite_to_db` | Copia una base de datos SQLite a PostgreSQL. |
| `adopt_repo_migrations` | Adapta bases de datos antiguas a las migraciones del repositorio. |
| `move_photos_to_media` | Pasa fotos antiguas a `media/`. |
| `clear_database.py` / `populate_db.py` | Empezar de cero y cargar los datos de partida. |
