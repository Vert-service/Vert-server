from django.urls import path

from . import views

urlpatterns = [
    path('health/', views.health),
    path('leagues/', views.league_list),
    path('leagues/<int:league_id>/standings/', views.standings),
    path('leagues/<int:league_id>/fixtures/', views.fixtures),
    path('leagues/<int:league_id>/probabilities/', views.probabilities),
    path('leagues/<int:league_id>/simulate/', views.simulate),
    path('leagues/<int:league_id>/scenarios/', views.scenarios),
    path('leagues/<int:league_id>/key-matches/', views.key_matches),
    path('leagues/<int:league_id>/rooting/', views.rooting_guide),
    path('leagues/<int:league_id>/live/', views.live_overview),
    path('leagues/<int:league_id>/timeline/', views.probability_timeline),
    path('leagues/<int:league_id>/timeline/<int:round_no>/commentary/', views.timeline_commentary),
    path('live/<int:match_id>/events/', views.live_event),
]
