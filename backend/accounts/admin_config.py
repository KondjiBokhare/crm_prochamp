from django.contrib.admin.apps import AdminConfig


class RootAdminConfig(AdminConfig):
    default_site = "accounts.admin_sites.RootAdminSite"
