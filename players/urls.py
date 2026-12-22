"""URLs de jugadores, cuenta SNP, «Completar equipo» y perfil propio."""
from django.urls import path
from .views import (create_player, list_players, edit_player, delete_player, show_player, manage_roster, snp_account, snp_account_delete,
                    complete_team_start, snp_login_check, snp_login_check_status, snp_update_request, dismiss_snp_update_tip, complete_team_status, sync_status, complete_team_failed, complete_team_confirm, complete_team_cancel, complete_team_welcome,
                    my_player, link_player, unlink_player, assign_player, release_player, toggle_player_emails, copy_players)

urlpatterns = (
    path("create_player",create_player, name='create_player'),
    path("list_players",list_players, name='list_players'),
    path("edit_player/<pid:player_id>",edit_player, name='edit_player'),
    path("delete_player/<pid:player_id>", delete_player, name='delete_player'),
    path("player_details/<pid:player_id>/",show_player, name = 'show_player' ),
    path("snp/", snp_account, name="snp_account"),
    path("snp/delete/", snp_account_delete, name="snp_account_delete"),
    path("snp/check/", snp_login_check, name="snp_login_check"),
    path("snp/check/<pid:check_id>/", snp_login_check_status, name="snp_login_check_status"),
    path("complete_team/", complete_team_start, name="complete_team_start"),
    path("snp-update-request/", snp_update_request, name="snp_update_request"),
    path("snp-update-request/cerrar/", dismiss_snp_update_tip, name="dismiss_snp_update_tip"),
    path("complete_team/sync_status/", sync_status, name="sync_status"),
    path("complete_team/<pid:import_id>/", complete_team_status, name="complete_team_status"),
    path("complete_team/<pid:import_id>/failed/", complete_team_failed, name="complete_team_failed"),
    path("complete_team/<pid:import_id>/confirm/", complete_team_confirm, name="complete_team_confirm"),
    path("complete_team/<pid:import_id>/cancel/", complete_team_cancel, name="complete_team_cancel"),
    path("complete_team/<pid:import_id>/welcome/", complete_team_welcome, name="complete_team_welcome"),
    path("roster/", manage_roster, name="manage_roster"),
    path("copy/", copy_players, name="copy_players"),
    path("me/", my_player, name="my_player"),
    path("me/link/<pid:player_id>/", link_player, name="link_player"),
    path("unlink/<pid:player_id>/", unlink_player, name="unlink_player"),
    path("assign/<pid:player_id>/", assign_player, name="assign_player"),
    path("release/<pid:player_id>/", release_player, name="release_player"),
    path("emails/<pid:player_id>/", toggle_player_emails, name="toggle_player_emails"),
)