from django.urls import path

from integrations import views

urlpatterns = [
    path('boards/<uuid:board_uuid>/integrations/manage/', views.integration_manage, name='integration_create'),
    path('integrations/manage/<uuid:integration_uuid>/', views.integration_manage, name='integration_manage'),
    path('integrations/delete/<uuid:integration_uuid>/', views.integration_delete, name='integration_delete'),
    path('integrations/<uuid:integration_uuid>/', views.integration_detail, name='integration_detail'),
    path('integrations/<uuid:integration_uuid>/requests/', views.integration_requests, name='integration_requests'),
    path('integrations/<uuid:integration_uuid>/key/', views.key_replace, name='integration_key_replace'),
    path('integrations/<uuid:integration_uuid>/revoke/', views.key_revoke, name='integration_revoke'),
    path('integrations/<uuid:integration_uuid>/webhook/', views.webhook_manage, name='integration_webhook'),
    path('integrations/<uuid:integration_uuid>/webhook/test/', views.webhook_test, name='integration_webhook_test'),
    path('integrations/<uuid:integration_uuid>/webhook/secret/', views.webhook_secret,
         name='integration_webhook_secret'),
]
