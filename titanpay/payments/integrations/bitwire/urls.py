from django.urls import path

from payments.integrations.bitwire.views import (
    BitwireAddFileView,
    BitwireBalanceView,
    BitwireCancelView,
    BitwireDepositView,
    BitwirePayoutView,
    BitwireSignInView,
)

app_name = "bitwire"

urlpatterns = [
    path("api/auth/sign-in", BitwireSignInView.as_view(), name="sign-in"),
    path("api/auth/sign-in/", BitwireSignInView.as_view(), name="sign-in-slash"),
    path("api/orders/deposit", BitwireDepositView.as_view(), name="deposit"),
    path("api/orders/deposit/", BitwireDepositView.as_view(), name="deposit-slash"),
    path("api/orders/payout", BitwirePayoutView.as_view(), name="payout"),
    path("api/orders/payout/", BitwirePayoutView.as_view(), name="payout-slash"),
    path("api/orders/balance", BitwireBalanceView.as_view(), name="balance"),
    path("api/orders/balance/", BitwireBalanceView.as_view(), name="balance-slash"),
    path("api/orders/<str:order_id>/cancel", BitwireCancelView.as_view(), name="cancel"),
    path("api/orders/<str:order_id>/cancel/", BitwireCancelView.as_view(), name="cancel-slash"),
    path("api/orders/<str:order_id>/add-file", BitwireAddFileView.as_view(), name="add-file"),
    path("api/orders/<str:order_id>/add-file/", BitwireAddFileView.as_view(), name="add-file-slash"),
]
