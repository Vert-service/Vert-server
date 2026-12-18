from django.urls import path

from . import views

urlpatterns = [
    path('catalog/sports/', views.sports),
    path('catalog/leagues/', views.leagues),
    path('catalog/leagues/<int:league_id>/clubs/', views.clubs),
    path('catalog/clubs/<int:club_id>/players/', views.players),
]
