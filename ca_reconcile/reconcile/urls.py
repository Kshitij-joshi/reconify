from django.urls import path
from . import views

urlpatterns = [
    # Auth
    path('', views.login_view, name='home'),
    path('register/', views.register_view, name='register'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    
    # Client Management
    path('clients/', views.client_list_view, name='clients_list'),
    path('clients/add/', views.client_create_view, name='client_add'),
    path('clients/<uuid:client_id>/edit/', views.client_update_view, name='client_edit'),
    path('clients/<uuid:client_id>/delete/', views.client_delete_view, name='client_delete'),
    
    # Client Dashboard & Ingestion
    path('clients/<uuid:client_id>/dashboard/', views.client_dashboard_view, name='client_dashboard'),
    path('jobs/<uuid:job_id>/status/', views.job_status_view, name='job_status'),
    
    # Reconciliation Details & Reports
    path('clients/<uuid:client_id>/records/', views.records_list_view, name='records_list'),
    path('clients/<uuid:client_id>/report/', views.download_report_view, name='download_report'),
    path('templates/download/', views.download_template_view, name='download_template'),
]
