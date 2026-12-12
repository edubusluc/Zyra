"""
URLs de la app core (montadas en /core/): inicio de sesión, alta de club, cambio de
club, «Mi perfil», miembros e invitaciones.
"""
from django.urls import path
from django.contrib.auth import views as auth_views
from . import views

urlpatterns = (
    path('login/', views.ThrottledLoginView.as_view(), name='login'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('register_club/', views.register_club, name='register_club'),
    path('register/', views.register, name='register'),
    path('register_account/', views.register_account, name='register_account'),
    path('no_club/', views.no_club, name='no_club'),
    path('switch_club/', views.switch_club, name='switch_club'),
    path('season-prep/dismiss/', views.season_prep_dismiss, name='season_prep_dismiss'),
    path('season-prep/<str:key>/', views.season_prep_step, name='season_prep_step'),
    path('onboarding/dismiss/', views.dismiss_onboarding, name='dismiss_onboarding'),
    path('manager-welcome/dismiss/', views.dismiss_manager_welcome, name='dismiss_manager_welcome'),
    path('my-form/toggle/', views.toggle_my_form, name='toggle_my_form'),
    path('manager-tip/dismiss/', views.dismiss_manager_tip, name='dismiss_manager_tip'),
    path('welcome/', views.member_welcome, name='member_welcome'),
    path('profile/', views.my_profile, name='my_profile'),
    path('profile/apple/unlink/', views.unlink_apple, name='unlink_apple'),
    path('profile/logout-everywhere/', views.logout_everywhere, name='logout_everywhere'),
    path('profile/sheets/<int:pk>/link/', views.link_related_sheet, name='link_related_sheet'),
    path('profile/sheets/<int:pk>/not-mine/', views.reject_related_sheet, name='reject_related_sheet'),
    path('profile/verify-email/', views.resend_verification, name='resend_verification'),
    path('profile/export/', views.export_my_data, name='export_my_data'),
    path('profile/delete/', views.delete_account_view, name='delete_account'),
    path('club/', views.club_home, name='club_home'),
    path('club/call-list/', views.set_call_list_visibility, name='set_call_list_visibility'),
    path('members/', views.club_members, name='club_members'),
    path('members/leave/', views.leave_club, name='leave_club'),
    path('members/<pid:membership_id>/update/', views.update_member, name='update_member'),
    path('members/<pid:membership_id>/manager/', views.set_manager_view, name='set_manager'),
    path('members/<pid:membership_id>/transfer/', views.transfer_captaincy_view, name='transfer_captaincy'),
    path('members/<pid:membership_id>/remove/', views.remove_member, name='remove_member'),
    path('members/invitations/new/', views.create_invitation, name='create_invitation'),
    path('members/invitations/link/', views.create_invitation_link, name='create_invitation_link'),
    path('members/invitations/<pid:invitation_id>/revoke/', views.revoke_invitation, name='revoke_invitation'),
    path('monthly-report/unsubscribe/<str:token>/', views.monthly_unsubscribe, name='monthly_unsubscribe'),
    path('match-result/unsubscribe/<str:token>/', views.result_unsubscribe, name='result_unsubscribe'),
    path('news/unsubscribe/<str:token>/', views.news_unsubscribe, name='news_unsubscribe'),
    path('invite/<str:token>/', views.invitation, name='invitation'),
    path('invite/<str:token>/respond/', views.respond_copy_invitation, name='respond_copy_invitation'),
    path('password-check/', views.password_check, name='password_check'),
    path('username-check/', views.username_check, name='username_check'),
)
