from django.apps import AppConfig


class CrmConfig(AppConfig):
    name = 'crm'

    def ready(self):
        from . import notification_email  # noqa: F401 - register signal receivers
