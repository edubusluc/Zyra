"""Rutas de Rendimiento (``/rendimiento/``): los datos del reloj de la cuenta, con o sin equipo."""
from django.urls import path

from . import views

urlpatterns = [
    path("", views.menu, name="performance"),
    path("comparativa/", views.comparison, name="performance_comparison"),
    path("partidos/", views.recordings, name="performance_recordings"),
    path("partidos/<uuid:workout_id>/", views.recording_detail, name="performance_recording"),
    path("partidos/<uuid:workout_id>/identificar/", views.identify, name="performance_identify"),
    path("partidos/<uuid:workout_id>/borrar/", views.delete_recording, name="performance_delete"),
    path("entrenamiento/", views.training, name="performance_training"),
    path("amigos/<pid:match_id>/", views.friend_match, name="performance_friend_match"),
    path("opciones/", views.options, name="performance_options"),
    path("opciones/guardar/", views.save_option, name="performance_save_option"),
    path("opciones/pulso/", views.save_max_pulse, name="performance_max_pulse"),
    path("opciones/borrar/", views.clear, name="performance_clear"),
]
