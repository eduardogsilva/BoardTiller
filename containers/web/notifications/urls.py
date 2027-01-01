from django.urls import path

from notifications import views

urlpatterns = [
    path('notifications/', views.notification_list, name='notification_list'),
    path('notifications/read/', views.notification_read_all, name='notification_read_all'),
    path('notifications/status/', views.notification_status, name='notification_status'),
    path('notifications/settings/', views.notification_settings, name='notification_settings'),
    path('boards/<uuid:board_uuid>/mute/', views.board_mute, name='board_mute'),
]
