from django.urls import path

from . import views

urlpatterns = [
    path('me/', views.me),
    path('leagues/<int:league_id>/predictions/', views.predictions),
    path('leagues/<int:league_id>/crowd/', views.crowd),
    path('leagues/<int:league_id>/overconfidence/', views.overconfidence),
    path('leaderboard/', views.leaderboard),
    path('alerts/rules/', views.alert_rules),
    path('alerts/check/', views.alerts_check),
    path('alerts/preferences/', views.alert_preferences),
    path('leagues/<int:league_id>/match-predictions/', views.match_predictions),
    path('leagues/<int:league_id>/path/', views.path_calc),
    path('paths/', views.saved_paths),
    path('notifications/', views.notifications),
    path('devices/', views.register_device),
    path('membership/', views.membership_info),
    path('membership/sync/', views.membership_sync),
    path('webhooks/revenuecat/', views.revenuecat_webhook),
    path('points/', views.point_status),
    path('points/checkin/', views.point_checkin),
    path('points/redeem/', views.point_redeem),
    path('pro/status/', views.pro_status),
    path('pro/leagues/<int:league_id>/simulate/', views.pro_simulate),
    path('pro/embed/<int:league_id>/', views.pro_embed),
    path('creator/', views.creator_settings),
    path('widget/<int:league_id>/', views.creator_widget),
]
