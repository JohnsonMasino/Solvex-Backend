from django.conf import settings
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, extend_schema
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.throttling import ScopedRateThrottle, UserRateThrottle
from rest_framework.views import APIView

from core.exceptions import BusinessError
from core.openapi import success_response_doc
from core.pagination import StandardPagination
from core.permissions import HasCronSecret, IsEmailVerified, IsKYCApproved
from core.responses import success_response
from core.throttles import WithdrawalThrottle

from . import docs, services
from .models import (
    Deposit, DepositStatus, EntryType, WalletTransaction, Withdrawal, WithdrawalStatus,
)
from .permissions import WITHDRAWAL_BLOCKED_CODE, WITHDRAWAL_BLOCKED_MESSAGE, IsWithdrawalAllowed
from .serializers import (
    ConfirmWithdrawalSerializer, DepositCreateSerializer, DepositFilterSerializer,
    DepositScreenshotSerializer, DepositSerializer, TransactionFilterSerializer,
    TransactionSerializer, WalletSerializer, WithdrawalCreateSerializer,
    WithdrawalFilterSerializer, WithdrawalSerializer,
)

TAG = "Wallet"
ID_PARAM = OpenApiParameter("id", str, OpenApiParameter.PATH, description="Record UUID.")
PAGE_PARAMS = [
    OpenApiParameter("page", int, description="Page number (default 1)."),
    OpenApiParameter("page_size", int, description="Items per page (default 20, max 100)."),
]

# API docs for the admin-managed withdrawal block.
_BLOCKED_VARIANT = {"code": WITHDRAWAL_BLOCKED_CODE, "message": WITHDRAWAL_BLOCKED_MESSAGE}
_BLOCKED_GUIDE = (
    "\n\n**Blocked accounts:** `403 withdrawal_blocked` means withdrawals are on hold for this user. "
    "Show the server `message` and link to support. Do not offer a retry."
)
WITHDRAWAL_BLOCKED = docs.wallet_error("Withdrawals are on hold for this account.", _BLOCKED_VARIANT)
WITHDRAWAL_FORBIDDEN = docs.wallet_error(
    "KYC is not approved, or withdrawals are on hold for this account.",
    {
        "code": "kyc_required",
        "message": "Complete identity verification (KYC) and wait for approval before using this feature.",
        "data": {"kyc_status": "pending"},
    },
    _BLOCKED_VARIANT,
)


def _paginated(view, request, queryset, serializer_class):
    paginator = StandardPagination()
    page = paginator.paginate_queryset(queryset, request, view=view)
    return paginator.get_paginated_response(serializer_class(page, many=True).data)


def _fmt_amount(value) -> str:
    return format(value.normalize(), "f")


# --------------------------------------------------------------------------- #
# Summary / config
# --------------------------------------------------------------------------- #
class WalletSummaryView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=[TAG], summary="Wallet summary",
        description=(
            "Returns the caller's USD balance buckets. Available to every logged-in user, with or without KYC. "
            "A user who has not completed KYC sees zeros until their first deposit is approved; after that the "
            "balance is real, but it can only be withdrawn or traded once KYC is approved.\n\n"
            "- `balance`: total funds.\n"
            "- `net_balance`: `balance - loan_outstanding`\n"
            "- `loan_outstanding`: total amount owed on active loans.\n"
            "- `locked_balance`: margin locked in open trades.\n"
            "- `pending_withdrawal_balance`: funds reserved by confirmed withdrawals awaiting admin processing "
            "(**amount + fee**).\n"
            "- `available_balance`: `balance - locked_balance - pending_withdrawal_balance`. Only this can be "
            "traded or withdrawn (and only by KYC-approved users)."
        ),
        responses={
            200: success_response_doc("WalletSummarySuccess", "Wallet balances.", example=docs.WALLET_EXAMPLE),
            401: docs.UNAUTH,
        },
    )
    def get(self, request):
        return success_response(WalletSerializer(services.get_or_create_wallet(request.user)).data)


class WalletConfigView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=[TAG], summary="Deposit / withdrawal configuration (with live rates and fee)",
        description=(
            "Returns the supported networks, deposit addresses, address regexes, minimums, the **live USD rate** "
            "for each network's asset (USDT / BTC / ETH) and the **withdrawal fee** (`withdrawal_fee_percent`, "
            "currently 1.5). Poll this endpoint every `rate_refresh_seconds` to keep the deposit and withdrawal "
            "estimates current. Available to every logged-in user, KYC or not.\n\n"
            "`withdrawal_enabled` is `true` for every network (USDT BEP20 / ERC20 / TRC20, BTC, ETH) that "
            "currently has a live rate. It says nothing about the user's KYC status: check "
            "`access.can_withdraw` from `GET /kyc/status/` for that.\n\n"
            "`screenshot_max_mb` and `screenshot_formats` describe the payment-screenshot upload limits."
            + docs.LIVE_RATE_GUIDE
            + docs.WITHDRAWAL_FEE_GUIDE
        ),
        responses={
            200: success_response_doc("WalletConfigSuccess", "Wallet configuration.", example=docs.CONFIG_EXAMPLE),
            401: docs.UNAUTH,
        },
    )
    def get(self, request):
        return success_response(services.get_config())


# --------------------------------------------------------------------------- #
# Deposits
# --------------------------------------------------------------------------- #
class DepositListCreateView(APIView):
    def get_permissions(self):
        if self.request.method == "POST":
            # Deposits do NOT require KYC. A verified email is enough.
            return [IsAuthenticated(), IsEmailVerified()]
        return [IsAuthenticated()]

    @extend_schema(
        tags=[TAG], summary="My deposits",
        description=(
            "Paginated list of the caller's deposit requests, newest first. Each item shows the `asset`, the crypto "
            "`amount`, and the `rate` / `usd_amount` that were frozen when the request was created, plus the "
            "payment-proof fields (`has_screenshot`, `screenshot_url`, `screenshot_thumbnail_url`, `paid_at`)."
        ),
        parameters=[
            OpenApiParameter("status", str, enum=[s.value for s in DepositStatus], description="Filter by status."),
            *PAGE_PARAMS,
        ],
        responses={
            200: success_response_doc("DepositListSuccess", "Paginated deposits.", example=docs.DEPOSIT_LIST_EXAMPLE),
            400: docs.VALIDATION,
            401: docs.UNAUTH,
        },
    )
    def get(self, request):
        f = DepositFilterSerializer(data=request.query_params)
        f.is_valid(raise_exception=True)
        qs = Deposit.objects.filter(user=request.user).order_by("-created_at")
        if f.validated_data.get("status"):
            qs = qs.filter(status=f.validated_data["status"])
        return _paginated(self, request, qs, DepositSerializer)

    @extend_schema(
        tags=[TAG], summary="Create deposit request",
        description=(
            "Creates a deposit request in USDT (`bep20`, `erc20`, `trc20`), BTC (`btc`) or ETH (`eth`). "
            "**KYC is NOT required**: any logged-in user with a verified email can deposit. "
            "The asset is decided by `network`. `amount` is in that asset's own units. The USD value is calculated "
            "from the **live market rate at the moment of this request** and frozen on the deposit. The company "
            "address is returned; funds are credited after admin confirmation.\n\n"
            "**This is step 1 of 3.** After paying, the user uploads a screenshot "
            "(`POST /wallet/deposits/{id}/screenshot/`) and then clicks *I have paid* "
            "(`POST /wallet/deposits/{id}/paid/`). This request stays plain JSON."
            + docs.ACCESS_GUIDE
            + docs.LIVE_RATE_GUIDE
        ),
        request=DepositCreateSerializer,
        examples=[
            OpenApiExample("USDT (TRC20)", value=docs.DEPOSIT_REQUEST, request_only=True),
            OpenApiExample("Bitcoin", value=docs.DEPOSIT_REQUEST_BTC, request_only=True),
        ],
        responses={
            201: success_response_doc(
                "DepositCreatedSuccess", "Deposit request created.", example=docs.DEPOSIT_CREATED_EXAMPLE,
            ),
            400: docs.wallet_error(
                "Invalid fields, or amount below the minimum (checked in USD at the live rate).",
                {"code": "validation_error", "message": "Please correct the highlighted fields.",
                 "errors": {"network": ['"ton" is not a valid choice.']}},
                {"code": "validation_error", "message": "Please correct the highlighted fields.",
                 "errors": {"amount": ["BTC supports at most 8 decimal places."]}},
                {"code": "deposit_below_minimum", "message": "The minimum deposit is 10.00 USD.",
                 "data": {"min_deposit_usd": "10.00"}},
            ),
            401: docs.UNAUTH,
            403: docs.EMAIL_NOT_VERIFIED,
            409: docs.wallet_error(
                "Pending-deposit cap reached or duplicate transaction hash.",
                {"code": "too_many_pending_deposits",
                 "message": "You have too many pending deposits. Please wait for them to be processed or cancel one.",
                 "data": {"max_pending_deposits": 5}},
                {"code": "tx_hash_already_used", "message": "This transaction hash has already been submitted."},
            ),
            429: docs.THROTTLED,
            503: docs.wallet_error(
                "Deposit address not configured for this network, or the live rate could not be fetched.",
                {"code": "deposit_unavailable",
                 "message": "Deposits on this network are temporarily unavailable. Please try another network later."},
                {"code": "rate_unavailable",
                 "message": "The live BTC rate is temporarily unavailable. Please try again in a moment."},
            ),
        },
    )
    def post(self, request):
        s = DepositCreateSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        data = s.validated_data
        deposit = services.create_deposit(
            request.user,
            network=data["network"],
            amount=data["amount"],
            tx_hash=data.get("tx_hash", ""),
        )
        return success_response(
            DepositSerializer(deposit).data,
            message=(
                f"Deposit request created. Send exactly {_fmt_amount(deposit.amount)} {deposit.asset.upper()} "
                f"on the {deposit.network.upper()} network to the address shown."
            ),
            status=201,
        )


class DepositDetailView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=[TAG], summary="Deposit detail",
        description=(
            "Returns one of the caller's deposits. Other users' ids return 404.\n\n"
            "Use it to resume the deposit flow: `status: pending` + `has_screenshot: false` -> show the upload "
            "step; `has_screenshot: true` and `paid_at: null` -> show the preview and the *I have paid* button; "
            "`paid_at` set -> show the waiting state."
        ),
        parameters=[ID_PARAM],
        responses={
            200: success_response_doc("DepositDetailSuccess", "Deposit.", example=docs.DEPOSIT_DETAIL_EXAMPLE),
            401: docs.UNAUTH, 404: docs.NOT_FOUND,
        },
    )
    def get(self, request, pk):
        deposit = Deposit.objects.filter(pk=pk, user=request.user).first()
        if deposit is None:
            raise BusinessError("not_found", "Not found.", status=404)
        return success_response(DepositSerializer(deposit).data)


class DepositScreenshotView(APIView):
    """Step 2 of the deposit flow: the user uploads a screenshot of the payment."""

    permission_classes = [IsAuthenticated, IsEmailVerified]
    # The project default is JSON only; this view alone accepts file uploads.
    parser_classes = [MultiPartParser]
    # Limits the upload rate per user (scope "image_upload" lives in REST_FRAMEWORK in settings.py).
    throttle_classes = [UserRateThrottle, ScopedRateThrottle]
    throttle_scope = "image_upload"

    @extend_schema(
        tags=[TAG], summary="Upload payment screenshot",
        description=(
            "Uploads (or replaces) the screenshot of the user's payment for a **pending** deposit. "
            "The image is stored privately in Cloudinary and the admin reviews it in the admin console before "
            "approving or declining the deposit.\n\n"
            "Send **`multipart/form-data`** with a single file field named **`screenshot`** "
            "(JPG, PNG, WEBP or HEIC, max `screenshot_max_mb` MB, default 5). The file type is checked on the "
            "server from the real file content.\n\n"
            "May be called again to replace the image **until the user clicks *I have paid***. After that the "
            "screenshot is locked (`409 deposit_already_paid`). KYC is not required."
            + docs.SCREENSHOT_GUIDE
        ),
        request={"multipart/form-data": DepositScreenshotSerializer},
        parameters=[ID_PARAM],
        responses={
            200: success_response_doc(
                "DepositScreenshotSuccess", "Screenshot stored; returns the updated deposit.",
                example=docs.DEPOSIT_SCREENSHOT_EXAMPLE,
                message="Screenshot uploaded. Click 'I have paid' to submit your deposit.",
            ),
            400: docs.wallet_error(
                "No file, not a real image, or too large.",
                {"code": "validation_error", "message": "Please correct the highlighted fields.",
                 "errors": {"screenshot": ["Please choose a screenshot of your payment."]}},
                {"code": "invalid_image", "message": "Upload a JPG, PNG, WEBP or HEIC image."},
                {"code": "image_too_large", "message": "The image is too large. The maximum size is 5 MB.",
                 "data": {"max_mb": 5}},
            ),
            401: docs.UNAUTH,
            403: docs.EMAIL_NOT_VERIFIED,
            404: docs.NOT_FOUND,
            409: docs.wallet_error(
                "The deposit is no longer pending, or it is already marked as paid.",
                {"code": "conflict", "message": "A screenshot can only be uploaded for a pending deposit.",
                 "data": {"status": "completed"}},
                {"code": "deposit_already_paid",
                 "message": "This deposit is already marked as paid, so the screenshot can no longer be changed.",
                 "data": {"status": "pending"}},
            ),
            429: docs.THROTTLED,
            502: docs.wallet_error(
                "The image host rejected or failed the upload.",
                {"code": "upload_failed", "message": "We couldn't upload your image. Please try again."},
            ),
            503: docs.wallet_error(
                "Image uploads are not configured on the server.",
                {"code": "upload_unavailable",
                 "message": "Image uploads are temporarily unavailable. Please try again later."},
            ),
        },
    )
    def post(self, request, pk):
        s = DepositScreenshotSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        deposit = services.attach_deposit_screenshot(request.user, pk, s.validated_data["screenshot"])
        return success_response(
            DepositSerializer(deposit).data,
            message="Screenshot uploaded. Click 'I have paid' to submit your deposit.",
        )


class DepositPaidView(APIView):
    """Step 3 of the deposit flow: the user's 'I have paid' click."""

    permission_classes = [IsAuthenticated, IsEmailVerified]

    @extend_schema(
        tags=[TAG], summary="I have paid",
        description=(
            "The user confirms they have sent the payment. **A screenshot must have been uploaded first** "
            "(`400 screenshot_required` otherwise). Sets `paid_at` and **locks the screenshot**. The deposit stays "
            "`pending` until an admin approves or declines it. Calling it again is safe and returns the same "
            "deposit. No request body."
            + docs.SCREENSHOT_GUIDE
        ),
        request=None, parameters=[ID_PARAM],
        responses={
            200: success_response_doc(
                "DepositPaidSuccess", "Payment confirmation recorded.", example=docs.DEPOSIT_PAID_EXAMPLE,
                message="Thanks! We've received your payment confirmation and will review it shortly.",
            ),
            400: docs.wallet_error(
                "No screenshot uploaded yet.",
                {"code": "screenshot_required", "message": "Please upload a screenshot of your payment first."},
            ),
            401: docs.UNAUTH,
            403: docs.EMAIL_NOT_VERIFIED,
            404: docs.NOT_FOUND,
            409: docs.wallet_error(
                "The deposit is no longer pending.",
                {"code": "conflict", "message": "Only pending deposits can be marked as paid.",
                 "data": {"status": "completed"}},
            ),
        },
    )
    def post(self, request, pk):
        deposit = services.confirm_deposit_paid(request.user, pk)
        return success_response(
            DepositSerializer(deposit).data,
            message="Thanks! We've received your payment confirmation and will review it shortly.",
        )


class DepositCancelView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=[TAG], summary="Cancel deposit",
        description="Cancels one of the caller's pending deposits.",
        request=None, parameters=[ID_PARAM],
        responses={
            200: success_response_doc(
                "DepositCancelSuccess", "Deposit cancelled.", example=docs.DEPOSIT_CANCELLED_EXAMPLE,
                message="Deposit cancelled.",
            ),
            401: docs.UNAUTH, 404: docs.NOT_FOUND,
            409: docs.wallet_error(
                "Only pending deposits can be cancelled.",
                {"code": "conflict", "message": "Only pending deposits can be cancelled.",
                 "data": {"status": "completed"}},
            ),
        },
    )
    def post(self, request, pk):
        deposit = services.cancel_deposit(request.user, pk)
        return success_response(DepositSerializer(deposit).data, message="Deposit cancelled.")


# --------------------------------------------------------------------------- #
# Withdrawals
# --------------------------------------------------------------------------- #
class WithdrawalListCreateView(APIView):
    def get_permissions(self):
        if self.request.method == "POST":
            # Withdrawals STILL require approved KYC, and the account must not be blocked.
            return [IsAuthenticated(), IsKYCApproved(), IsWithdrawalAllowed()]
        return [IsAuthenticated()]

    def get_throttles(self):
        if self.request.method == "POST":
            return [WithdrawalThrottle()]
        return super().get_throttles()

    @extend_schema(
        tags=[TAG], summary="My withdrawals",
        description=(
            "Paginated withdrawal history, newest first. OTP data and admin notes are never exposed.\n\n"
            "Each item includes the payout `asset` (`usdt` / `btc` / `eth`) and the fee breakdown: `usd_amount` "
            "(what the user receives), `fee_percent`, `fee_usd`, `total_usd` (= `usd_amount + fee_usd`, what "
            "leaves the balance), `amount` (exact amount of `asset` sent; `usdt_amount` is a deprecated alias with "
            "the same value) and the live `rate` (USD per 1 unit of `asset`) that was frozen at creation. "
            "Withdrawals created before fees existed have `fee_usd: \"0.00\"` and `total_usd` equal to `usd_amount`."
        ),
        parameters=[
            OpenApiParameter("status", str, enum=[s.value for s in WithdrawalStatus], description="Filter by status."),
            *PAGE_PARAMS,
        ],
        responses={
            200: success_response_doc("WithdrawalListSuccess", "Paginated withdrawals.", example=docs.WITHDRAWAL_LIST_EXAMPLE),
            400: docs.VALIDATION,
            401: docs.UNAUTH,
        },
    )
    def get(self, request):
        f = WithdrawalFilterSerializer(data=request.query_params)
        f.is_valid(raise_exception=True)
        qs = Withdrawal.objects.filter(user=request.user).order_by("-created_at")
        if f.validated_data.get("status"):
            qs = qs.filter(status=f.validated_data["status"])
        return _paginated(self, request, qs, WithdrawalSerializer)

    @extend_schema(
        tags=[TAG], summary="Start withdrawal",
        description=(
            "Validates the request (**KYC-approved users only**: Tier 1 users get `403 kyc_required`) and emails "
            "a one-time code. Funds are reserved only after the code "
            "is confirmed. **Withdrawals are available on every network**: USDT (`bep20`, `erc20`, `trc20`), "
            "BTC (`btc`) and ETH (`eth`). The payout asset is decided by `network`, and `address` must be a valid "
            "address for that network.\n\n"
            "`usd_amount` is the USD value the user wants to **receive**. The server converts it to the payout "
            "asset at the **live rate of that asset**, adds the **withdrawal fee** (`withdrawal_fee_percent`, "
            "currently 1.5%) on top, and freezes everything on the withdrawal: `asset`, `usd_amount`, "
            "`fee_percent`, `fee_usd`, `total_usd`, `amount` and `rate`. The user needs `total_usd` available, and "
            "`total_usd` is what is removed from the balance when the withdrawal is completed."
            + _BLOCKED_GUIDE
            + docs.WITHDRAWAL_FEE_GUIDE
        ),
        request=WithdrawalCreateSerializer,
        examples=[
            OpenApiExample("USDT (BEP20)", value=docs.WITHDRAWAL_REQUEST, request_only=True),
            OpenApiExample("Bitcoin", value=docs.WITHDRAWAL_REQUEST_BTC, request_only=True),
        ],
        responses={
            201: success_response_doc(
                "WithdrawalCreatedSuccess", "Withdrawal created; OTP emailed.", example=docs.WITHDRAWAL_CREATED_EXAMPLE,
                message="We've sent a 6-digit code to your email to confirm this withdrawal.",
            ),
            400: docs.wallet_error(
                "Invalid fields, address, amount, or insufficient funds (the fee is included in the amount needed).",
                {"code": "validation_error", "message": "Please correct the highlighted fields.",
                 "errors": {"usd_amount": ["A valid number is required."]}},
                {"code": "invalid_address", "message": "Enter a valid BEP20 wallet address."},
                {"code": "withdrawal_below_minimum", "message": "The minimum withdrawal is 20.00 USD.",
                 "data": {"min_withdrawal_usd": "20.00"}},
                {"code": "insufficient_balance",
                 "message": "Your balance is not enough to cover this withdrawal and its fee.",
                 "data": docs.BALANCES_WITH_TOTAL},
                {"code": "funds_in_use",
                 "message": "Part of your balance is in active trades or pending withdrawals and can't be withdrawn.",
                 "data": docs.BALANCES_WITH_TOTAL},
            ),
            401: docs.UNAUTH,
            403: WITHDRAWAL_FORBIDDEN,
            429: docs.THROTTLED,
            503: docs.wallet_error(
                "The live rate of the payout asset could not be fetched from any provider.",
                {"code": "rate_unavailable",
                 "message": "The live BTC rate is temporarily unavailable. Please try again in a moment."},
            ),
        },
    )
    def post(self, request):
        s = WithdrawalCreateSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        withdrawal, otp_sent = services.create_withdrawal(request.user, **s.validated_data)
        data = WithdrawalSerializer(withdrawal).data
        data["otp_sent"] = otp_sent
        data["expires_in_minutes"] = _expiry_minutes()
        return success_response(
            data,
            message="We've sent a 6-digit code to your email to confirm this withdrawal.",
            status=201,
        )


def _expiry_minutes() -> int:
    return settings.PENDING_TRANSACTION_EXPIRY_MINUTES


class WithdrawalDetailView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=[TAG], summary="Withdrawal detail",
        description=(
            "Returns one of the caller's withdrawals. Other users' ids return 404.\n\n"
            "Show the frozen breakdown from the response and never recompute it: `usd_amount` (user receives), "
            "`fee_usd` (`fee_percent`), `total_usd` (deducted from the balance), `amount` + `asset` (exact crypto "
            "sent; `usdt_amount` is a deprecated alias of `amount`) and `rate`."
        ),
        parameters=[ID_PARAM],
        responses={
            200: success_response_doc("WithdrawalDetailSuccess", "Withdrawal.", example=docs.WITHDRAWAL_DETAIL_EXAMPLE),
            401: docs.UNAUTH, 404: docs.NOT_FOUND,
        },
    )
    def get(self, request, pk):
        w = Withdrawal.objects.filter(pk=pk, user=request.user).first()
        if w is None:
            raise BusinessError("not_found", "Not found.", status=404)
        return success_response(WithdrawalSerializer(w).data)


class WithdrawalConfirmView(APIView):
    # IsWithdrawalAllowed also stops requests started before the user was blocked.
    permission_classes = [IsAuthenticated, IsWithdrawalAllowed]
    throttle_classes = [WithdrawalThrottle]

    @extend_schema(
        tags=[TAG], summary="Confirm withdrawal with OTP",
        description=(
            "Confirms the emailed code, **reserves `total_usd` (amount + fee)** and queues the withdrawal for admin "
            "processing. The response includes the updated `balances`: `pending_withdrawal_balance` increases and "
            "`available_balance` decreases by `total_usd`, while `balance` is unchanged until an admin completes "
            "the withdrawal. If it later fails, the full `total_usd` (fee included) is released."
            + _BLOCKED_GUIDE
        ),
        request=ConfirmWithdrawalSerializer, parameters=[ID_PARAM],
        examples=[OpenApiExample("Valid request", value=docs.CONFIRM_REQUEST, request_only=True)],
        responses={
            200: success_response_doc(
                "WithdrawalConfirmSuccess", "Withdrawal confirmed and pending admin processing.",
                example=docs.WITHDRAWAL_CONFIRMED_EXAMPLE,
                message="Withdrawal request submitted. It will be processed shortly.",
            ),
            400: docs.wallet_error(
                "Invalid code, expired request, or funds changed since creation.",
                {"code": "validation_error", "message": "Please correct the highlighted fields.",
                 "errors": {"otp": ["Enter the 6-digit code sent to your email."]}},
                {"code": "invalid_otp", "message": "The code you entered is incorrect.",
                 "data": {"attempts_remaining": 4}},
                {"code": "otp_attempts_exceeded",
                 "message": "Too many incorrect codes. Please start a new withdrawal."},
                {"code": "withdrawal_expired",
                 "message": "This withdrawal request has expired. Please start a new one."},
                {"code": "insufficient_balance",
                 "message": "Your balance is not enough to cover this withdrawal and its fee.",
                 "data": docs.BALANCES_WITH_TOTAL},
                {"code": "funds_in_use",
                 "message": "Part of your balance is in active trades or pending withdrawals and can't be withdrawn.",
                 "data": docs.BALANCES_WITH_TOTAL},
            ),
            401: docs.UNAUTH, 403: WITHDRAWAL_BLOCKED, 404: docs.NOT_FOUND,
            409: docs.wallet_error(
                "Not awaiting confirmation.",
                {"code": "conflict", "message": "This withdrawal is no longer awaiting confirmation.",
                 "data": {"status": "pending"}},
            ),
            429: docs.THROTTLED,
        },
    )
    def post(self, request, pk):
        s = ConfirmWithdrawalSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        withdrawal, balances = services.confirm_withdrawal(request.user, pk, s.validated_data["otp"])
        data = WithdrawalSerializer(withdrawal).data
        data["balances"] = balances
        return success_response(data, message="Withdrawal request submitted. It will be processed shortly.")


class WithdrawalResendOTPView(APIView):
    permission_classes = [IsAuthenticated, IsWithdrawalAllowed]
    throttle_classes = [WithdrawalThrottle]

    @extend_schema(
        tags=[TAG], summary="Resend withdrawal OTP",
        description=(
            "Issues a new code (the old one stops working) subject to a cooldown and a per-request resend limit. "
            "The rate, fee and amounts frozen on the withdrawal do not change."
            + _BLOCKED_GUIDE
        ),
        request=None, parameters=[ID_PARAM],
        responses={
            200: success_response_doc(
                "WithdrawalResendSuccess", "New code emailed.", example=docs.WITHDRAWAL_RESEND_EXAMPLE,
                message="A new code has been sent to your email.",
            ),
            400: docs.wallet_error(
                "Request expired.",
                {"code": "withdrawal_expired", "message": "This withdrawal request has expired. Please start a new one."},
            ),
            401: docs.UNAUTH, 403: WITHDRAWAL_BLOCKED, 404: docs.NOT_FOUND,
            409: docs.wallet_error(
                "Not awaiting confirmation.",
                {"code": "conflict", "message": "This withdrawal is no longer awaiting confirmation.",
                 "data": {"status": "pending"}},
            ),
            429: docs.wallet_error(
                "Cooldown, resend limit, or throttled.",
                {"code": "otp_cooldown", "message": "Please wait before requesting another code.",
                 "data": {"retry_after_seconds": 37}},
                {"code": "otp_resend_limit",
                 "message": "You have reached the resend limit. Please start a new withdrawal."},
                {"code": "throttled", "message": "Request was throttled.", "data": {"retry_after_seconds": 42}},
            ),
        },
    )
    def post(self, request, pk):
        otp_sent = services.resend_withdrawal_otp(request.user, pk)
        return success_response(
            {"otp_sent": otp_sent, "expires_in_minutes": _expiry_minutes()},
            message="A new code has been sent to your email." if otp_sent else "We couldn't send the email. Please try again.",
        )


class WithdrawalCancelView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=[TAG], summary="Cancel withdrawal",
        description=(
            "Cancels one of the caller's withdrawals that is still awaiting OTP confirmation. Nothing was reserved "
            "at that stage, so no fee is charged."
        ),
        request=None, parameters=[ID_PARAM],
        responses={
            200: success_response_doc(
                "WithdrawalCancelSuccess", "Withdrawal cancelled.", example=docs.WITHDRAWAL_CANCELLED_EXAMPLE,
                message="Withdrawal cancelled.",
            ),
            401: docs.UNAUTH, 404: docs.NOT_FOUND,
            409: docs.wallet_error(
                "Once confirmed, only an admin can handle the withdrawal.",
                {"code": "conflict", "message": "Only withdrawals awaiting confirmation can be cancelled.",
                 "data": {"status": "pending"}},
            ),
        },
    )
    def post(self, request, pk):
        w = services.cancel_withdrawal(request.user, pk)
        return success_response(WithdrawalSerializer(w).data, message="Withdrawal cancelled.")


# --------------------------------------------------------------------------- #
# Ledger
# --------------------------------------------------------------------------- #
class TransactionListView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=[TAG], summary="Ledger",
        description=(
            "Paginated ledger of every balance movement, newest first, with optional type and date filters.\n\n"
            "A completed withdrawal appears as **one** `withdrawal` entry whose `amount` is the **total deducted "
            "(amount + fee)** and whose `description` shows the split, e.g. `Withdrawal WDR-AB12CD34 completed "
            "(100.00 + 1.50 fee)`. The confirmation step appears as a `withdrawal_reserve` entry for the same "
            "total, and a failed withdrawal as a `withdrawal_release` entry."
        ),
        parameters=[
            OpenApiParameter("entry_type", str, enum=[e.value for e in EntryType], description="Filter by entry type."),
            OpenApiParameter("date_from", str, description="YYYY-MM-DD (inclusive)."),
            OpenApiParameter("date_to", str, description="YYYY-MM-DD (inclusive)."),
            *PAGE_PARAMS,
        ],
        responses={
            200: success_response_doc("TransactionListSuccess", "Paginated ledger.", example=docs.TRANSACTIONS_EXAMPLE),
            400: docs.wallet_error(
                "Invalid filter value.",
                {"code": "validation_error", "message": "Please correct the highlighted fields.",
                 "errors": {"date_from": ["Date has wrong format. Use one of these formats instead: YYYY-MM-DD."]}},
            ),
            401: docs.UNAUTH,
        },
    )
    def get(self, request):
        f = TransactionFilterSerializer(data=request.query_params)
        f.is_valid(raise_exception=True)
        v = f.validated_data
        qs = WalletTransaction.objects.filter(user=request.user).order_by("-created_at")
        if v.get("entry_type"):
            qs = qs.filter(entry_type=v["entry_type"])
        if v.get("date_from"):
            qs = qs.filter(created_at__date__gte=v["date_from"])
        if v.get("date_to"):
            qs = qs.filter(created_at__date__lte=v["date_to"])
        return _paginated(self, request, qs, TransactionSerializer)


# --------------------------------------------------------------------------- #
# Cron
# --------------------------------------------------------------------------- #
class ExpirePendingWithdrawalsView(APIView):
    authentication_classes = []
    permission_classes = [HasCronSecret]
    throttle_classes = []

    @extend_schema(
        tags=["Cron"], auth=[], summary="Expire unconfirmed withdrawals",
        description="Marks awaiting_otp withdrawals past their expiry as expired (max 100 per run). No money moves. Safe to run repeatedly.",
        request=None,
        parameters=[OpenApiParameter("X-Cron-Secret", str, OpenApiParameter.HEADER, required=True,
                                     description="Shared secret (CRON_SECRET_KEY).")],
        responses={
            200: success_response_doc(
                "WalletExpirePendingSuccess", "Summary of the run.", example=docs.CRON_EXAMPLE,
                message="Expired pending withdrawals.",
            ),
            403: docs.CRON_FORBIDDEN,
        },
    )
    def post(self, request):
        count = services.expire_pending_withdrawals()
        return success_response({"expired_withdrawals": count}, message="Expired pending withdrawals.")