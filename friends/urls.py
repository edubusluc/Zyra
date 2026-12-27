"""Rutas de Amigos (``/amigos/``): personas y partidos compartidos de la cuenta, con o sin equipo."""
from django.urls import path

from . import views, views_matches

urlpatterns = [
    path("", views.home, name="friends"),
    path("entrar/", views.start, name="friends_start"),
    path("gente/<slug:kind>/", views.people_list, name="friends_people"),
    path("solicitudes/", views.requests_list, name="friends_requests"),
    path("solicitudes/<pid:person_id>/", views.answer_request, name="friends_request_answer"),
    path("avisos/", views.notice_list, name="friends_notices"),
    path("mi-perfil/", views.my_profile, name="friends_me"),
    path("mi-perfil/guardar/", views.save_option, name="friends_save_option"),
    path("mi-perfil/foto/", views.save_photo, name="friends_photo"),
    path("mi-perfil/vista/", views.preview, name="friends_preview"),
    path("invitar/", views.invite, name="friends_invite"),
    path("enlace/<str:token>/", views.open_link, name="friends_link"),
    path("persona/<pid:person_id>/", views.person, name="friends_person"),
    path("persona/<pid:person_id>/hacer/", views.person_action, name="friends_person_action"),
    path("persona/<pid:person_id>/<slug:kind>/", views.person_people, name="friends_person_people"),
    path("bloqueo/<pid:block_id>/quitar/", views.unblock, name="friends_unblock"),
    path("partidos/", views_matches.match_list, name="friends_matches"),
    path("partidos/nuevo/", views_matches.note, name="friends_note"),
    path("partidos/<pid:match_id>/", views_matches.match_page, name="friends_match"),
    path("partidos/<pid:match_id>/cambiar/", views_matches.edit, name="friends_edit"),
    path("partidos/<pid:match_id>/resultado/", views_matches.propose, name="friends_propose"),
    path("partidos/<pid:match_id>/responder/", views_matches.answer, name="friends_answer"),
    path("partidos/<pid:match_id>/invitar/<int:slot>/", views_matches.invite_player, name="friends_invite_player"),
    path("partido-compartido/<str:token>/", views_matches.join, name="friends_join"),
]
