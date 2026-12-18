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
    path('notifications/', views.notifications),
    path('devices/', views.register_device),
]
