from django.urls import include, path

urlpatterns = [
    path('', include('core.urls')),
    path('', include('accounts.urls')),
    path('', include('tenancy.urls')),
    path('', include('assistants.urls')),
    path('', include('integrations.urls')),
    path('', include('activity.urls')),
    path('', include('boards.urls')),
    path('', include('boards.scrum_urls')),
    path('', include('api.urls')),
    path('', include('mcp.urls')),
    path('', include('notifications.urls')),
    path('', include('automations.urls')),
]
