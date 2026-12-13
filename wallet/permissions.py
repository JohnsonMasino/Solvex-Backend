"""Wallet-specific permissions."""
from rest_framework.permissions import BasePermission

from core.exceptions import BusinessError

from .models import WithdrawalBlock

WITHDRAWAL_BLOCKED_CODE = "withdrawal_blocked"
WITHDRAWAL_BLOCKED_MESSAGE = (
    "We can't process your withdrawal request at the moment. Please contact support to resolve this issue."
)


class IsWithdrawalAllowed(BasePermission):
    """Refuses users whose email is listed in admin > Wallet > Blocked withdrawals.

    Raises BusinessError (instead of returning False) so the frontend gets the usual error
    envelope with its own `code` and `message`.
    """

    def has_permission(self, request, view):
        if WithdrawalBlock.is_blocked(request.user.email):
            raise BusinessError(WITHDRAWAL_BLOCKED_CODE, WITHDRAWAL_BLOCKED_MESSAGE, status=403)
        return True