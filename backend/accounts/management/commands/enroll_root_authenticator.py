"""Initial root enrollment only; never reset or unlock a root account."""
from accounts.admin_sites import root_identity
from .enroll_platform_authenticator import Command as InitialEnrollmentCommand


class Command(InitialEnrollmentCommand):
    help = 'Initial root authenticator enrollment from a private interactive console. No reset.'
    account_label = 'Root account'

    @staticmethod
    def eligible(user, role):
        return root_identity(user)
