from django.urls import path

from assistants import views

urlpatterns = [
    path('assistants/', views.assistant_list, name='assistant_list'),
    path('assistants/manage/', views.assistant_manage, name='assistant_create'),
    path('assistants/manage/<uuid:assistant_uuid>/', views.assistant_manage, name='assistant_manage'),
    path('assistants/delete/<uuid:assistant_uuid>/', views.assistant_delete, name='assistant_delete'),
    path('assistants/<uuid:assistant_uuid>/', views.assistant_detail, name='assistant_detail'),
    path('assistants/<uuid:assistant_uuid>/work/', views.assistant_work, name='assistant_work'),
    path('assistants/<uuid:assistant_uuid>/keys/', views.api_key_manage, name='api_key_create'),
    path('api-keys/<uuid:api_key_uuid>/revoke/', views.api_key_revoke, name='api_key_revoke'),
]
