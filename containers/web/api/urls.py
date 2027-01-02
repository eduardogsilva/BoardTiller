from django.urls import path

from api import views
from api.api import api

urlpatterns = [
    path('api/v1/guide.md', views.guide, name='api_guide'),
    path('api/v1/integrations.md', views.integration_guide, name='integration_guide'),
    path('api/v1/', api.urls),
    path('api/v1/<path:address>', views.unknown_address),
]
