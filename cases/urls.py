from django.urls import path
from . import views

urlpatterns = [
    path("", views.case_list, name="case_list"),
    path("signup/", views.signup, name="signup"),
    path("how-it-works/", views.how_it_works, name="how_it_works"),
    path("settings/session/", views.session_settings, name="session_settings"),
    path("settings/browser/", views.save_browser_preferences, name="save_browser_preferences"),
    path("clients/new/", views.client_create, name="client_create"),
    path("clients/<int:pk>/edit/", views.client_update, name="client_update"),
    path("clients/<int:pk>/delete/", views.client_delete, name="client_delete"),
    path("cases/new/", views.case_create, name="case_create"),
    path("cases/<int:pk>/", views.case_detail, name="case_detail"),
    path("cases/<int:pk>/edit/", views.case_update, name="case_update"),
    path("cases/<int:pk>/delete/", views.case_delete, name="case_delete"),
    path("cases/<int:case_pk>/upload/", views.document_upload, name="document_upload"),
    path("cases/<int:case_pk>/ask/", views.ask_question, name="ask_question"),
    path("documents/<int:pk>/", views.document_detail, name="document_detail"),
    path("documents/<int:pk>/scan/", views.document_scan, name="document_scan"),
    path("documents/<int:pk>/edit/", views.document_update, name="document_update"),
    path("documents/<int:pk>/delete/", views.document_delete, name="document_delete"),
    path("documents/<int:pk>/download/", views.document_download, name="document_download"),
    path("documents/<int:pk>/analyze/", views.document_analyze, name="document_analyze"),
    path("documents/<int:pk>/confirm/", views.document_confirm, name="document_confirm"),
]
