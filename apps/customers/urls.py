from django.urls import path

from . import views

app_name = "customers"

urlpatterns = [
    path("", views.CustomerListView.as_view(), name="list"),
    path("new/", views.CustomerCreateView.as_view(), name="create"),
    path("<slug:slug>/", views.CustomerDetailView.as_view(), name="detail"),
    path("<slug:slug>/edit/", views.CustomerUpdateView.as_view(), name="update"),
    path("<slug:slug>/tenants/new/", views.TenantCreateView.as_view(), name="tenant_create"),
    path("<slug:slug>/delete/", views.delete_customer, name="delete"),
    path("<slug:slug>/deactivate/", views.deactivate_customer, name="deactivate"),
    path("<slug:slug>/contacts/add/", views.add_contact, name="add_contact"),
    path("<slug:slug>/contacts/<int:pk>/delete/", views.delete_contact, name="delete_contact"),
]
