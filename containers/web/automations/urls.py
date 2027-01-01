from django.urls import path

from automations import views

urlpatterns = [
    path('boards/<uuid:board_uuid>/automations/', views.automation_list, name='automation_list'),
    path('boards/<uuid:board_uuid>/automations/add/<str:type>/', views.automation_create, name='automation_create'),
    path('automations/<uuid:automation_uuid>/', views.automation_manage, name='automation_manage'),
    path('boards/<uuid:board_uuid>/automations/preview/<str:type>/', views.automation_draft_preview,
         name='automation_draft_preview'),
    path('automations/<uuid:automation_uuid>/preview/', views.automation_preview, name='automation_preview'),
    path('automations/<uuid:automation_uuid>/toggle/', views.automation_toggle, name='automation_toggle'),
    path('automations/<uuid:automation_uuid>/duplicate/', views.automation_duplicate, name='automation_duplicate'),
    path('automations/<uuid:automation_uuid>/run/', views.automation_run, name='automation_run'),
    path('automations/<uuid:automation_uuid>/runs/', views.automation_runs, name='automation_runs'),
    path('automations/delete/<uuid:automation_uuid>/', views.automation_delete, name='automation_delete'),
]
