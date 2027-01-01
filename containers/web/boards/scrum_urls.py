from django.urls import path

from boards import scrum_views as views

urlpatterns = [
    path('boards/<uuid:board_uuid>/backlog/', views.backlog, name='backlog'),
    path('boards/<uuid:board_uuid>/backlog/cards/', views.backlog_card_create, name='backlog_card_create'),
    path('boards/<uuid:board_uuid>/report/', views.sprint_report, name='sprint_report'),
    path('boards/<uuid:board_uuid>/epics/', views.epic_manage, name='epic_list'),
    path('boards/<uuid:board_uuid>/epics/<uuid:epic_uuid>/', views.epic_manage, name='epic_manage'),
    path('epics/delete/<uuid:epic_uuid>/', views.epic_delete, name='epic_delete'),
    path('boards/<uuid:board_uuid>/sprints/', views.sprint_manage, name='sprint_create'),
    path('boards/<uuid:board_uuid>/sprints/<uuid:sprint_uuid>/', views.sprint_manage, name='sprint_manage'),
    path('sprints/<uuid:sprint_uuid>/start/', views.sprint_start, name='sprint_start'),
    path('sprints/<uuid:sprint_uuid>/complete/', views.sprint_complete, name='sprint_complete'),
    path('sprints/delete/<uuid:sprint_uuid>/', views.sprint_delete, name='sprint_delete'),
    path('cards/<uuid:card_uuid>/plan/', views.card_plan, name='card_plan'),
]
