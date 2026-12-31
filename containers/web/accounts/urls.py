from django.urls import path

from accounts import views

urlpatterns = [
    path('sign-up/', views.sign_up, name='sign_up'),
    path('sign-in/', views.SignInView.as_view(), name='login'),
    path('sign-out/', views.sign_out, name='logout'),
    path('account/', views.preferences, name='preferences'),
    path('account/display/', views.save_display_option, name='save_display_option'),
    path('account/password/', views.change_password, name='change_password'),
    path('account/delete/', views.account_delete, name='account_delete'),
]
