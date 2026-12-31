from django.urls import path

from boards import views

urlpatterns = [
    path('boards/manage/', views.board_manage, name='board_create'),
    path('boards/manage/<uuid:board_uuid>/', views.board_manage, name='board_manage'),
    path('boards/delete/<uuid:board_uuid>/', views.board_delete, name='board_delete'),
    path('boards/<uuid:board_uuid>/', views.board_detail, name='board_detail'),
    path('boards/<uuid:board_uuid>/archive/', views.board_archive, name='board_archive'),
    path('boards/<uuid:board_uuid>/labels/', views.label_manage, name='label_list'),
    path('boards/<uuid:board_uuid>/labels/<uuid:label_uuid>/', views.label_manage, name='label_manage'),
    path('boards/<uuid:board_uuid>/columns/', views.column_create, name='column_create'),
    path('labels/delete/<uuid:label_uuid>/', views.label_delete, name='label_delete'),
    path('columns/<uuid:column_uuid>/rename/', views.column_rename, name='column_rename'),
    path('columns/<uuid:column_uuid>/move/', views.column_move, name='column_move'),
    path('columns/<uuid:column_uuid>/cards/', views.card_create, name='card_create'),
    path('cards/<uuid:card_uuid>/', views.card_detail, name='card_detail'),
    path('cards/manage/<uuid:card_uuid>/', views.card_manage, name='card_manage'),
    path('cards/<uuid:card_uuid>/move/', views.card_move, name='card_move'),
    path('cards/<uuid:card_uuid>/complete/', views.card_complete, name='card_complete'),
    path('cards/<uuid:card_uuid>/checklists/', views.checklist_create, name='checklist_create'),
    path('cards/<uuid:card_uuid>/comments/', views.comment_create, name='comment_create'),
    path('archive/<str:object_type>/<uuid:object_uuid>/', views.item_archive, name='item_archive'),
    path('archive/<str:object_type>/<uuid:object_uuid>/restore/', views.item_restore, name='item_restore'),
    path('archive/<str:object_type>/<uuid:object_uuid>/delete/', views.item_delete, name='item_delete'),
    path('checklists/<uuid:checklist_uuid>/items/', views.item_create, name='checklist_item_create'),
    path('checklists/delete/<uuid:checklist_uuid>/', views.checklist_delete, name='checklist_delete'),
    path('checklist-items/<uuid:item_uuid>/complete/', views.item_complete, name='checklist_item_complete'),
    path('checklist-items/delete/<uuid:item_uuid>/', views.item_remove, name='checklist_item_delete'),
    path('comments/manage/<uuid:comment_uuid>/', views.comment_manage, name='comment_manage'),
    path('comments/delete/<uuid:comment_uuid>/', views.comment_delete, name='comment_delete'),
]
