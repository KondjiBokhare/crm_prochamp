from django.urls import path

from .views import (
    MeView,
    OrganizationCreateView,
    RegisterView,
    RoleAccessView,
    StaffUserDetailView,
    StaffUserListCreateView,
    custom_login,
    custom_logout,
    custom_refresh,
    resend_verification_email,
    verify_email,
)

from .browser_refresh import browser_csrf
from .customer_password_reset import request_customer_password_reset, confirm_customer_password_reset
from .staff_invitation_views import StaffInvitationView
from .action_quota_views import MyActionQuotaView
from .mfa_views import verify_mfa_login

from .recovery_authorization import RecoveryQueueView, RecoveryDecisionView

from .emergency_lock import SecurityLockQueueView, SecurityLockDecisionView
from .temporary_admin import TemporaryAdminView
from .session_management import StaffSessionView

urlpatterns = [
    path("csrf/", browser_csrf, name="browser-csrf"),
    path("temporary-admin/", TemporaryAdminView.as_view(), name="temporary-admin"),
    path("security-locks/", SecurityLockQueueView.as_view(), name="security-lock-queue"),
    path("security-locks/<int:pk>/decision/", SecurityLockDecisionView.as_view(), name="security-lock-decision"),
    path("recovery-requests/", RecoveryQueueView.as_view(), name="recovery-queue"),
    path("recovery-requests/<uuid:pk>/decision/", RecoveryDecisionView.as_view(), name="recovery-decision"),
    path("action-quota/", MyActionQuotaView.as_view(), name="my-action-quota"),
    path("staff-invitations/", StaffInvitationView.as_view(), name="staff-invitations"),
    path("register/", RegisterView.as_view(), name="register"),
    path("login/", custom_login, name="custom-login"),
    path("password-reset/request/", request_customer_password_reset, name="customer-password-reset-request"),
    path("password-reset/confirm/", confirm_customer_password_reset, name="customer-password-reset-confirm"),
    path("mfa/verify/", verify_mfa_login, name="verify-mfa-login"),
    path("refresh/", custom_refresh, name="custom-refresh"),
    path("logout/", custom_logout, name="custom-logout"),
    path("verify-email/", verify_email, name="verify-email"),
    path("resend-verification/", resend_verification_email, name="resend-verification"),
    path("me/", MeView.as_view(), name="me"),
    path("role-access/", RoleAccessView.as_view(), name="role-access"),

    # Superadmin-only tenant and organization-admin management.
    path("staff/", StaffUserListCreateView.as_view(), name="staff-list-create"),
    path("staff/<int:pk>/sessions/", StaffSessionView.as_view(), name="staff-sessions"),
    path("staff/<int:pk>/", StaffUserDetailView.as_view(), name="staff-detail"),
    path("organizations/", OrganizationCreateView.as_view(), name="organization-list-create"),
]
