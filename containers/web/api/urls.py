from django.urls import path

from api import views
from api.api import api

urlpatterns = [
    path('api/', views.overview, name='api_overview'),
    path('api/v1/guide.md', views.guide, name='api_guide'),
    path('api/v1/', api.urls),
]
