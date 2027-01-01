from django.urls import path

from mcp import views

urlpatterns = [
    path('mcp', views.mcp, name='mcp'),
    path('mcp/', views.mcp),
    path('.well-known/oauth-protected-resource/mcp', views.resource_metadata, name='mcp_resource'),
    path('.well-known/oauth-protected-resource', views.resource_metadata),
    path('.well-known/oauth-authorization-server', views.authorization_metadata),
    path('oauth/authorize/', views.authorize, name='mcp_authorize'),
    path('oauth/token/', views.token, name='mcp_token'),
    path('oauth/register/', views.register, name='mcp_register'),
    path('connections/<uuid:connection_uuid>/revoke/', views.connection_revoke, name='connection_revoke'),
]
