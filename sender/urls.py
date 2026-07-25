from django.urls import path
from . import views

urlpatterns = [
    path('', views.sidebar_layout, name='sidebar_layout'),
    path('contacts/', views.contacts_view, name='contacts'),
    path('contacts/add/', views.add_contact, name='add_contact'),
    path('contacts/edit/<int:contact_id>/', views.edit_contact, name='edit_contact'),
    path('contacts/delete/<int:contact_id>/', views.delete_contact, name='delete_contact'),
    path('contacts/import/', views.import_excel, name='import_excel'),
    path('contacts/history/<int:contact_id>/', views.contact_history, name='contact_history'),
    path('contacts/preferences/', views.save_preferences, name='save_preferences'),
    path('process/', views.process_view, name='process'),
    path('process/live/<int:campaign_id>/', views.live_report_status, name='live_report_status'),
    path('reports/', views.reports_view, name='reports'),
    path('reports/stats/<int:campaign_id>/', views.live_report_stats, name='live_stats'),
    path('reports/logs/<int:campaign_id>/', views.campaign_logs_detail_view, name='campaign_logs_detail'),
    path('reports/title/<int:campaign_id>/', views.save_campaign_title, name='save_campaign_title'),
]
