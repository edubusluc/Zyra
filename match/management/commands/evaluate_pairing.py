"""Comando que valida el modelo de rendimiento de parejas contra el historial real de los clubes (solo lectura)."""
from django.core.management.base import BaseCommand, CommandError

from core.models import Club
from data_analyse.pairs import COMPETITIVE
from match.pairing.backtest import (
    evaluate_club, evaluate_grid, format_grid, format_results, merge_results, new_results,
)


class Command(BaseCommand):
    """Backtest: para cada enfrentamiento cerrado, qué probabilidad daba cada modelo a lo que pasó."""
    help = ("Compara el modelo de rendimiento de parejas con el recomendador actual y con líneas base usando solo "
            "lo que se sabía antes de cada enfrentamiento. No escribe nada en la base de datos.")

    def add_arguments(self, parser):
        """Opciones: competición, club, historial mínimo y ámbito de los partidos."""
        parser.add_argument("--competition", choices=("snp", "lapi"), help="Solo los clubes de esta competición.")
        parser.add_argument("--club", type=int, help="Solo el club con este id.")
        parser.add_argument("--min-history", type=int, default=15,
                            help="Partidos previos mínimos del club para evaluar un enfrentamiento (15).")
        parser.add_argument("--grid", action="store_true",
                            help="Prueba variantes de los parámetros (beta, a priori, sinergia…) y las ordena por log-loss.")
        parser.add_argument("--all-types", action="store_true", help="Incluye amistosos (por defecto, solo competitivos).")

    def handle(self, *args, **options):
        """Evalúa cada club y muestra el total; avisa si no hay datos suficientes."""
        clubs = Club.objects.all().order_by("pk")
        if options["competition"]:
            clubs = clubs.filter(competition=options["competition"])
        if options["club"]:
            clubs = clubs.filter(pk=options["club"])
        if not clubs.exists():
            raise CommandError("No hay ningún club con esos filtros.")
        match_type = None if options["all_types"] else COMPETITIVE
        if options["grid"]:
            self.stdout.write(format_grid(evaluate_grid(list(clubs), options["min_history"], match_type)))
            return
        total, matches, used = new_results(), 0, 0
        for club in clubs:
            results, evaluated = evaluate_club(club, min_history=options["min_history"], match_type=match_type)
            if evaluated:
                used += 1
                matches += evaluated
                merge_results(total, results)
                self.stdout.write(f"Club {club.pk} ({club.competition}): {evaluated} enfrentamientos evaluados")
        self.stdout.write(f"\n{used} clubes, {matches} enfrentamientos evaluados\n")
        if not matches:
            self.stdout.write("No hay historial suficiente: baja --min-history o espera a tener más partidos.")
            return
        self.stdout.write(format_results(total))
