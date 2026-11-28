from rest_framework import status

from core.exceptions import DomainError


class ProtectedAccount(DomainError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "protected_account"
    default_message = (
        "Admin accounts cannot be changed through the application. "
        "Use the seed_demo or createsuperuser management commands instead."
    )


class RoleNotAssignable(DomainError):
    status_code = status.HTTP_400_BAD_REQUEST
    code = "role_not_assignable"
    default_message = "Only the auditor and technician roles can be assigned."
    field = "role"
