"""Comando que muestra el análisis de parejas de una convocatoria (lectura; con --save lo guarda)."""
from django.core.management.base import BaseCommand, CommandError

from call.models import Call
from match.pairing import engine, store


class Command(BaseCommand):
    """Muestra, en texto, la alineación recomendada y las alternativas de la convocatoria de un enfrentamiento."""
    help = ("Calcula el análisis de parejas de la convocatoria del enfrentamiento indicado (id público del partido, MAT…) "
            "y lo muestra. Sirve para revisarlo sin tocar el informe. Con --save lo guarda como al cerrar la convocatoria.")

    def add_arguments(self, parser):
        """Opciones: enfrentamiento y guardar."""
        parser.add_argument("match", help="Id público del enfrentamiento (MAT…).")
        parser.add_argument("--save", action="store_true", help="Guarda el análisis (solo si la convocatoria está cerrada).")

    def handle(self, *args, **options):
        """Calcula y escribe el resumen."""
        call = Call.objects.filter(match__public_id=options["match"]).select_related("match__club").first()
        if call is None:
            raise CommandError("No hay convocatoria para ese enfrentamiento.")
        if options["save"]:
            if call.draft_mode:
                raise CommandError("La convocatoria sigue abierta: no se guarda su análisis.")
            row = store.refresh(call)
            if row is None:
                raise CommandError("No se pudo calcular el análisis (mira el log).")
            data = row.payload
        else:
            data = engine.analyse(store.build_inputs(call))
        self.stdout.write(format_analysis(data))


def format_analysis(data):
    """Texto legible del análisis ``data`` (el ``payload`` de ``engine.analyse``)."""
    names = {p["id"]: p["name"] for p in data["players"]}
    lines = [f"Estado {data['status']} · modo {data['mode']} · objetivo {data['objective']} · "
             f"{data['club_games']} partidos previos · {data['considered']} combinaciones",
             f"Avisos: {', '.join(data['warnings']) or 'ninguno'} · puntos SNP al {data['snp_updated'] or '—'} · "
             f"robustez {data['robustness']} · equivalentes {data['equivalent']} · ganancia sobre un reparto medio {data['gain_vs_baseline']} pts"]
    lines.append("Jugadores (nivel, fiabilidad, partidos):")
    for p in sorted(data["players"], key=lambda p: -p["level"]):
        lines.append(f"  {p['name']:<20} {p['level']:.3f}  {p['reliability']:.2f}  {p['games']}  SNP {p['snp'] or '—'}")
    for lineup in data["lineups"]:
        lines.append(f"\nAlineación {lineup['key']} ({lineup['strategy']}): {lineup['expected']} pts esperados "
                     f"({lineup['delta_expected']:+}), {lineup['changed_pairs']} parejas distintas de A")
        for pair in lineup["pairs"]:
            a, b = pair["ids"]
            lines.append(f"  {pair['slot']} ({pair['value']} pts) {names[a]} / {names[b]}  suma SNP {pair['snp_sum']}  "
                         f"nivel {pair['level']:.3f}  fiab. {pair['reliability']}  juntos {pair['games_together']}")
        if lineup["bench"]:
            lines.append("  Descansan: " + ", ".join(names[i] for i in lineup["bench"]))
    return "\n".join(lines)
