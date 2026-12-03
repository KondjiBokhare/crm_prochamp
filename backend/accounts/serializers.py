from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from rest_framework import serializers
from .email_utils import send_verification_email
from .models import Organization
from .approval_authorities import effective_authorities, STAGES, ORDINARY_ROLES
from .turnstile import verify_turnstile
User = get_user_model()

STAFF_ROLE_CHOICES = [
    (value, label)
    for value, label in User.Role.choices
    if value not in {User.Role.CUSTOMER, User.Role.PLATFORM_ADMIN, User.Role.PLATFORM_SECURITY_OFFICER}
]

def split_display_name(value):
    """Split a full name into first name and last name."""
    parts = " ".join(str(value or "").split()).split(" ", 1)

    return parts[0], parts[1] if len(parts) > 1 else ""

# Organization serializer
class OrganizationSerializer(serializers.ModelSerializer):
    """Serialize organization details for CRM API responses."""

    class Meta:
        model = Organization
        fields = [
            "id",
            "name",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "created_at",
            "updated_at",
        ]


# Public customer registration serializer

class RegisterSerializer(serializers.ModelSerializer):
    """
    Register a customer through the single public registration API.

    The client cannot assign its own role or organization.
    """

    password = serializers.CharField(
        write_only=True,
        min_length=8,
        trim_whitespace=False,
    )

    turnstile_token = serializers.CharField(write_only=True)

    class Meta:
        model = User
        fields = [
            "id",
            "email",
            "password",
            "first_name",
            "last_name",
            "turnstile_token",
        ]
        read_only_fields = ["id"]


    def validate_email(self, value):
        value = User.objects.normalize_email(value.strip().lower())

        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError(
                "A user with this email already exists."
            )

        return value


    def validate_password(self, value):
        """Apply Django's configured password validators."""
        validate_password(value)
        return value

    def validate_turnstile_token(self, value):
        request = self.context.get("request")
        remote_ip = request.META.get("REMOTE_ADDR") if request else None

        if not verify_turnstile(value, remote_ip):
            raise serializers.ValidationError(
                "Bot verification failed. Please try again."
            )

        return value

    def create(self, validated_data):
        """Create the customer and related CRM records atomically."""
        from crm.storefront_utils import (
            ensure_storefront_customer,
            get_storefront_organization,
        )

        validated_data.pop("turnstile_token")
        password = validated_data.pop("password")
        organization = get_storefront_organization()

        if organization is None:
            raise serializers.ValidationError({
                "detail": (
                    "The CRM organization is not configured. "
                    "Set a valid STOREFRONT_ORGANIZATION_ID."
                )
            })

        with transaction.atomic():
            user = User.objects.create_user(
                password=password,
                role=User.Role.CUSTOMER,
                # Account is activated once the user confirms their email.
                is_active=False,
                organization=organization,
                **validated_data,
            )

            # Creates the CRM profile and customer record.
            ensure_storefront_customer(user, organization)

        send_verification_email(user)

        return user

# Authenticated user profile serializer
class UserSerializer(serializers.ModelSerializer):
    """Serialize the authenticated user's profile and CRM permissions."""

    permissions = serializers.ListField(
        child=serializers.CharField(),
        source="crm_permissions",
        read_only=True,
    )

    temporary_admin_expires_at = serializers.SerializerMethodField()

    def get_temporary_admin_expires_at(self, obj):
        from .temporary_admin import current_grant, session_eligible
        request = self.context.get('request')
        grant = current_grant(obj)
        return grant.expires_at.isoformat() if request and session_eligible(request, obj, grant) else None

    recovery_authority = serializers.SerializerMethodField()

    def get_recovery_authority(self, obj):
        from .recovery_authorization import recovery_authority
        return recovery_authority(obj)

    approval_authorities = serializers.SerializerMethodField()

    def get_approval_authorities(self, obj):
        return effective_authorities(obj)

    organization_id = serializers.IntegerField(
        read_only=True,
        allow_null=True,
    )

    class Meta:
        model = User

        fields = [
            "id",
            "email",
            "role",
            "is_superuser",
            "is_active",
            "date_joined",
            "first_name",
            "last_name",
            "permissions",
            "approval_authorities",
            "recovery_authority",
            "temporary_admin_expires_at",
            "organization_id",
        ]

        read_only_fields = fields

# Admin staff and user management serializer
# class StaffUserSerializer(serializers.ModelSerializer):
#     """
#     Admin-only serializer for creating and managing CRM accounts.

#     Admins can create staff accounts and change existing users'
#     roles, including promoting customers to staff.

#     API views using this serializer must enforce Admin permissions.
#     """

#     name = serializers.CharField(
#         write_only=True,
#         required=False,
#         allow_blank=False,
#         max_length=150,
#     )

#     password = serializers.CharField(
#         write_only=True,
#         required=False,
#         min_length=8,
#         trim_whitespace=False,
#     )

#     # All roles are supported when updating existing users.
#     # Customer creation through this staff endpoint is prohibited.
#     role = serializers.ChoiceField(
#         choices=User.Role.choices,
#         required=True,
#     )

#     organization = serializers.PrimaryKeyRelatedField(
#         queryset=Organization.objects.all(),
#         required=False,
#         allow_null=True,
#     )

#     # Accept the frontend's `active` field while storing `is_active`.
#     active = serializers.BooleanField(
#         source="is_active",
#         write_only=True,
#         required=False,
#     )

#     class Meta:
#         model = User
#         fields = [
#             "id",
#             "name",
#             "email",
#             "role",
#             "organization",
#             "is_active",
#             "active",
#             "date_joined",
#             "first_name",
#             "last_name",
#             "password",
#         ]
#         read_only_fields = [
#             "id",
#             "is_active",
#             "date_joined",
#             "first_name",
#             "last_name",
#         ]

#     def validate_email(self, value):
#         """Normalize email and reject duplicate accounts."""
#         value = User.objects.normalize_email(value.strip().lower())

#         existing_users = User.objects.filter(email__iexact=value)

#         if self.instance is not None:
#             existing_users = existing_users.exclude(
#                 pk=self.instance.pk
#             )

#         if existing_users.exists():
#             raise serializers.ValidationError(
#                 "A user with this email address already exists."
#             )

#         return value

#     def validate_password(self, value):
#         """Apply Django's configured password validators."""
#         try:
#             validate_password(value, user=self.instance)
#         except DjangoValidationError as exc:
#             raise serializers.ValidationError(
#                 list(exc.messages)
#             ) from exc

#         return value

#     def validate(self, attrs):
#         """Validate staff creation and protect administrator accounts."""
#         request = self.context.get("request")


#         # Creating a new staff account

#         if self.instance is None:
#             if not attrs.get("name", "").strip():
#                 raise serializers.ValidationError({
#                     "name": "This field is required."
#                 })

#             if not attrs.get("password"):
#                 raise serializers.ValidationError({
#                     "password": "This field is required."
#                 })

#             if attrs.get("role") == User.Role.CUSTOMER:
#                 raise serializers.ValidationError({
#                     "role": (
#                         "Customer accounts must be created through "
#                         "the public registration endpoint."
#                     )
#                 })

#             if attrs.get("role") == User.Role.ADMIN and not attrs.get("organization"):
#                 raise serializers.ValidationError({
#                     "organization": "An organization is required for an organization Admin."
#                 })

#             return attrs

#         # --------------------------------------------------------
#         # Updating an existing account
#         # --------------------------------------------------------

#         current = self.instance
#         next_role = attrs.get("role", current.role)
#         next_active = attrs.get("is_active", current.is_active)
#         next_organization = attrs.get("organization", current.organization)

#         if current.is_superuser:
#             raise serializers.ValidationError({
#                 "detail": "Superadmin accounts cannot be managed through the staff API."
#             })

#         if next_role == User.Role.ADMIN and next_organization is None:
#             raise serializers.ValidationError({
#                 "organization": "An organization is required for an organization Admin."
#             })

#         # Prevent an administrator from locking themselves out.
#         if request and request.user.pk == current.pk:
#             if (
#                 not next_active
#                 or next_role != current.role
#             ):
#                 raise serializers.ValidationError({
#                     "detail": (
#                         "You cannot deactivate or change the role "
#                         "of your own signed-in account."
#                     )
#                 })

#         # Preserve at least one active Admin account.
#         if (
#             current.role == User.Role.ADMIN
#             and (
#                 next_role != User.Role.ADMIN
#                 or not next_active
#             )
#         ):
#             active_admins = User.objects.filter(
#                 role=User.Role.ADMIN,
#                 is_active=True,
#                 organization=current.organization,
#             ).count()

#             if active_admins <= 1:
#                 raise serializers.ValidationError({
#                     "detail": (
#                         "At least one active Admin account must remain."
#                     )
#                 })

#         return attrs

#     def create(self, validated_data):
#         """Create a staff account with a hashed password."""
#         name = validated_data.pop("name")
#         password = validated_data.pop("password")

#         first_name, last_name = split_display_name(name)

#         validated_data["first_name"] = first_name
#         validated_data["last_name"] = last_name

#         return User.objects.create_user(
#             password=password,
#             **validated_data,
#         )

#     def update(self, instance, validated_data):
#         """
#         Update an account, including role changes and password changes.

#         A registered CUSTOMER can be promoted by an authorized Admin.
#         """
#         name = validated_data.pop("name", None)
#         password = validated_data.pop("password", None)

#         if name is not None:
#             instance.first_name, instance.last_name = (
#                 split_display_name(name)
#             )

#         for attribute, value in validated_data.items():
#             setattr(instance, attribute, value)

#         if password:
#             instance.set_password(password)

#         instance.save()

#         return instance


# new class updated

# Admin staff and user management serializer

PAGE_PERMISSION_KEYS = [
    "dashboard",
    "customers",
    "leads",
    "orders",
    "shipments",
    "returns",
    "orderActivity",
    "support",
    "customerDetails",
    "interactions",
    "segments",
    "campaigns",
    "communications",
    "analytics",
    "auditLogs",
    "banners",
    "products",
    "productReviews",
    "categories",
    "storefrontSettings",
    "homepagePromotions",
    "userManagement",
    "inventory",
    "coupons",
    "abandonedCarts",
]


class StaffUserSerializer(serializers.ModelSerializer):
    """
    Super Admin creates staff accounts.
    Organization Admin can update only CRM permissions
    for staff in their own organization.
    """

    name = serializers.CharField(
        write_only=True,
        required=False,
        allow_blank=False,
        max_length=150,
    )

    password = serializers.CharField(
        write_only=True,
        required=False,
        min_length=8,
        trim_whitespace=False,
    )

    role = serializers.ChoiceField(
        choices=STAFF_ROLE_CHOICES,
        required=True,
    )

    organization = serializers.PrimaryKeyRelatedField(
        queryset=Organization.objects.all(),
        required=False,
        allow_null=False,
    )

    permissions = serializers.ListField(
        child=serializers.ChoiceField(
            choices=PAGE_PERMISSION_KEYS,
        ),
        source="crm_permissions",
        required=False,
    )

    approval_authorities = serializers.DictField(
        child=serializers.ChoiceField(choices=STAGES), required=False,
    )

    expected_role = serializers.ChoiceField(choices=sorted(ORDINARY_ROLES), required=False, write_only=True)
    role_change_reason = serializers.CharField(max_length=500, required=False, write_only=True)
    cross_department_confirmed = serializers.BooleanField(required=False, write_only=True)
    department_change_allowed = serializers.SerializerMethodField()

    def get_department_change_allowed(self, obj):
        from .staff_department import eligible_target
        return eligible_target(obj)

    action_quota_limit = serializers.IntegerField(required=False, allow_null=True, min_value=1, max_value=1000)
    action_quota_ceiling = serializers.SerializerMethodField()

    def get_action_quota_ceiling(self, obj):
        return settings.ACTION_QUOTA_TOTAL_LIMIT

    def validate_action_quota_limit(self, value):
        if value is not None and value > settings.ACTION_QUOTA_TOTAL_LIMIT:
            raise serializers.ValidationError("Limit cannot exceed the platform ceiling.")
        return value

    active = serializers.BooleanField(
        source="is_active",
        write_only=True,
        required=False,
    )

    class Meta:
        model = User
        fields = [
            "id",
            "name",
            "email",
            "role",
            "organization",
            "permissions",
            "approval_authorities",
            "action_quota_limit",
            "action_quota_ceiling",
            "expected_role",
            "role_change_reason",
            "cross_department_confirmed",
            "department_change_allowed",
            "is_active",
            "active",
            "date_joined",
            "first_name",
            "last_name",
            "password",
        ]

        read_only_fields = [
            "id",
            "is_active",
            "date_joined",
            "first_name",
            "last_name",
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["approval_authorities"] = effective_authorities(instance)
        return data

    def validate_email(self, value):
        value = User.objects.normalize_email(
            value.strip().lower()
        )

        existing = User.objects.filter(
            email__iexact=value
        )

        if self.instance is not None:
            existing = existing.exclude(
                pk=self.instance.pk
            )

        if existing.exists():
            raise serializers.ValidationError(
                "A user with this email already exists."
            )

        return value

    def validate_permissions(self, value):
        if "auditLogs" in value:
            raise serializers.ValidationError("Audit log access is reserved for organization administrators and is not a grantable page.")
        return value

    def validate_password(self, value):
        try:
            validate_password(
                value,
                user=self.instance,
            )
        except DjangoValidationError as exc:
            raise serializers.ValidationError(
                list(exc.messages)
            ) from exc

        return value

    def validate(self, attrs):
        if self.instance is None:
            if not attrs.get("name", "").strip():
                raise serializers.ValidationError({
                    "name": "Staff name is required."
                })

            if not attrs.get("password"):
                raise serializers.ValidationError({
                    "password": "An initial password is required."
                })

            if not attrs.get("organization"):
                raise serializers.ValidationError({
                    "organization": (
                        "Choose an organization for this staff account."
                    )
                })

        if attrs.get("role") == User.Role.CUSTOMER:
            raise serializers.ValidationError({
                "role": "Customer accounts cannot be created as staff."
            })

        return attrs

    def create(self, validated_data):
        name = validated_data.pop("name")
        password = validated_data.pop("password")

        first_name, last_name = split_display_name(name)

        validated_data.setdefault(
            "crm_permissions",
            [],
        )

        # create_user() calls set_password(), so raw passwords
        # are never written directly into the database.
        return User.objects.create_user(
            password=password,
            first_name=first_name,
            last_name=last_name,
            **validated_data,
        )

    def update(self, instance, validated_data):
        name = validated_data.pop("name", None)
        password = validated_data.pop("password", None)

        if name is not None:
            first_name, last_name = split_display_name(name)
            instance.first_name = first_name
            instance.last_name = last_name

        for field, value in validated_data.items():
            setattr(instance, field, value)

        if password:
            instance.set_password(password)

        instance.save()
        if password:
            from django.utils import timezone
            from .temporary_admin import revoke_sessions
            revoke_sessions(instance, timezone.now())
        return instance