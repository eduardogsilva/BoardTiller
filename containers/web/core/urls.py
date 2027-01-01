from django.urls import path

from core import views

urlpatterns = [
    path('manifest.webmanifest', views.manifest, name='manifest'),
    path('sw.js', views.service_worker, name='service_worker'),
    path('offline/', views.offline, name='offline'),
    path('ping/', views.ping, name='ping'),
    path('updates/', views.updates, name='updates'),
    path('language/', views.set_language, name='set_language'),
]
