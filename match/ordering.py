"""Orden común de los enfrentamientos: fecha y, dentro del mismo día, hora.

Los que no tienen hora van al final de su día. Lo usan el listado y el calendario de la web, la API de la
app (Partidos, Inicio) y los selectores de «Próximo enfrentamiento».
"""
from django.db.models import F

# Próximos y pendientes: lo más cercano primero (por fecha, luego por hora).
UPCOMING_ORDER = (F("start_date").asc(), F("start_time").asc(nulls_last=True), "id")
# Jugados: lo más reciente primero (por fecha, luego por hora).
PLAYED_ORDER = (F("start_date").desc(), F("start_time").desc(nulls_last=True), "-id")
