from django.urls import path

from payments.integrations.express.views import (
    BalanceView,
    ExchangeCancelView,
    ExchangeDetailView,
    ExchangeReceiptView,
    ExchangeView,
    PaymentSettingsView,
    WithdrawalView,
)

app_name = "express"

urlpatterns = [
    path("payment_settings/", PaymentSettingsView.as_view(), name="payment-settings"),
    path("exchange/", ExchangeView.as_view(), name="exchange"),
    path("exchange/<str:order_id>/", ExchangeDetailView.as_view(), name="exchange-status"),
    path("exchange/<str:order_id>/cancel/", ExchangeCancelView.as_view(), name="exchange-cancel"),
    path("exchange/<str:order_id>/upload-receipt/", ExchangeReceiptView.as_view(), name="exchange-receipt"),
    path("balance/", BalanceView.as_view(), name="balance"),
    path("balance/withdrawal/", WithdrawalView.as_view(), name="withdrawal"),
]
