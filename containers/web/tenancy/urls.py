from django.urls import path

from tenancy import views

urlpatterns = [
    path('', views.home, name='home'),
    path('organizations/manage/', views.organization_manage, name='organization_create'),
    path('organizations/manage/<uuid:organization_uuid>/', views.organization_manage, name='organization_manage'),
    path('organizations/delete/<uuid:organization_uuid>/', views.organization_delete, name='organization_delete'),
    path('organizations/transfer/<uuid:organization_uuid>/', views.organization_transfer, name='organization_transfer'),
    path('organizations/transfer/<uuid:organization_uuid>/cancel/', views.transfer_cancel, name='transfer_cancel'),
    path('transfers/<uuid:transfer_uuid>/', views.transfer_answer, name='transfer_answer'),
    path('organizations/<uuid:organization_uuid>/', views.organization_detail, name='organization_detail'),
    path('share/<str:scope_type>/<uuid:scope_uuid>/', views.members, name='members'),
    path('share/<str:scope_type>/<uuid:scope_uuid>/invite/', views.member_invite, name='member_invite'),
    path('invitations/', views.invitations, name='invitations'),
    path('invitations/<uuid:invitation_uuid>/resend/', views.invitation_resend, name='invitation_resend'),
    path('invitations/<uuid:invitation_uuid>/cancel/', views.invitation_cancel, name='invitation_cancel'),
    path('invitations/accept/<str:token>/', views.invitation, name='invitation'),
    path('share/<str:scope_type>/<uuid:scope_uuid>/leave/', views.leave, name='leave'),
    path('share/<str:scope_type>/<uuid:scope_uuid>/<uuid:assignment_uuid>/role/', views.member_role,
         name='member_role'),
    path('share/<str:scope_type>/<uuid:scope_uuid>/<uuid:assignment_uuid>/remove/', views.member_remove,
         name='member_remove'),
]
