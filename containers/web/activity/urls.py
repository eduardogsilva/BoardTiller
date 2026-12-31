from django.urls import path

from activity import views

urlpatterns = [
    path('activity/', views.activity_log, name='activity_log'),
    path('activity/<str:object_type>/<uuid:object_uuid>/', views.history, name='history'),
]
