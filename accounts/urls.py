from django.urls import path

from . import views

urlpatterns = [
    path('auth/email/request/', views.email_request),
    path('auth/email/verify/', views.email_verify),
    path('auth/phone/request/', views.phone_request),
    path('auth/phone/verify/', views.phone_verify),
    path('auth/signup/', views.signup),
    path('auth/login/', views.login),
    path('auth/password/request/', views.password_request),
    path('auth/password/reset/', views.password_reset),
    path('auth/logout/', views.logout),
    path('auth/me/', views.me),
]
