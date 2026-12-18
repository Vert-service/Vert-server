from django.urls import path

from . import views

urlpatterns = [
    path('auth/email/request/', views.email_request),
    path('auth/email/verify/', views.email_verify),
    path('auth/signup/', views.signup),
    path('auth/login/', views.login),
    path('auth/logout/', views.logout),
    path('auth/me/', views.me),
]
