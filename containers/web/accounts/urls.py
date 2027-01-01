from django.urls import path

from accounts import views
from accounts.challenge import login_challenge

urlpatterns = [
    path('challenge/<str:scope>/', login_challenge, name='login_challenge'),
    path('sign-up/', views.sign_up, name='sign_up'),
    path('email/verify/', views.unverified_email, name='unverified_email'),
    path('email/verify/<str:token>/', views.verify_email, name='verify_email'),
    path('sign-in/', views.SignInView.as_view(), name='login'),
    path('sign-in/code/', views.sign_in_code, name='sign_in_code'),
    path('password/recover/', views.recover_password, name='recover_password'),
    path('password/reset/<uuid:user_uuid>/<str:token>/', views.reset_password, name='reset_password'),
    path('sign-out/', views.sign_out, name='logout'),
    path('account/', views.preferences, name='preferences'),
    path('account/sessions/<uuid:session_uuid>/end/', views.session_end, name='session_end'),
    path('account/display/', views.save_display_option, name='save_display_option'),
    path('account/email/', views.change_email, name='change_email'),
    path('account/password/', views.change_password, name='change_password'),
    path('account/delete/', views.account_delete, name='account_delete'),
]
