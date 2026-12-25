"""
URL configuration for the AvaPay project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.conf import settings
from django.contrib import admin
from django.urls import include, path, re_path
from django.views.static import serve

from payments.fairpay_views import FairpayWebhookView
from payments.expayone_views import ExpayoneWebhookView
from payments.protocol_views import ProtocolWebhookView
from payments.playments_views import PlaymentsDepositWebhookView, PlaymentsWithdrawalWebhookView
from payments.astrum_views import AstrumPayinWebhookView, AstrumPayoutWebhookView
from payments.concored_views import ConcoredWebhookView
from payments.bitzone_views import bitzone_webhook_view
from payments.plutus_views import plutus_webhook_view
from payments.syndicate_views import syndicate_webhook_view
from payments.gipay_views import GipayWebhookView
from payments.layerone_views import LayeroneWebhookView
from payments.visionx_views import VisionxWebhookView
from payments.patriotpay_views import PatriotpayWebhookView
from payments.prochub_views import ProchubWebhookView
from payments.nexus_views import NexusWebhookView
from payments.prisma_views import PrismaWebhookView
from payments.payplat_views import PayplatWebhookView
from payments.grx_views import GrxWebhookView
from payments.pipay_views import PipayWebhookView
from payments.fynzah_views import FynzahWebhookView
from payments.triada_views import TriadaWebhookView
from payments.payment_page import (
    payment_page,
    payment_page_preview,
    payment_page_preview_index,
    public_payment_catalog,
    payment_page_psb_open,
    payment_page_gazprom_open,
    payment_page_redirect,
)
from payments.payment_page_assets import serve_payment_page_asset
from payments.psb_payform import psb_payform_api, psb_payform_app_launch, psb_payform_shell, serve_psb_static
from basics.security_txt import security_txt

admin.site.site_header = admin.site.site_title = 'AvaPay'
admin.site.index_title = 'AvaPay administration'
from drf_yasg.views import get_schema_view
from rest_framework import permissions
from drf_yasg import openapi


urlpatterns = [
    path('.well-known/security.txt', security_txt, name='security-txt'),
    path('security.txt', security_txt, name='security-txt-root'),
    path('mhbncejicnc3iom3c3/admin/', admin.site.urls),
    path('api/v1/base/', include('basics.urls', 'basics')),
    path('api/v1/merchant/', include('merchant.urls', 'merchant')),
    path('api/v1/trade/', include('trade.urls', 'trade')),
    path('api/v1/auth/', include('usermanagement.urls')),
    path('api/v1/payments/', include('payments.urls', 'payments')),
    path('api/v1/integrations/melbet/', include('payments.integrations.melbet.urls', 'melbet')),
    path(
        'api/v1/integrations/melbet_smart/',
        include('payments.integrations.melbet.urls', namespace='melbet_smart'),
    ),
    path('api/v1/integrations/1xbet/', include('payments.integrations.onexbet.urls', 'onexbet')),
    path('api/v1/bot/', include('bots.urls', 'bots')),
    path('api/v1/sms/', include('sms.urls', 'sms')),
    path('api/v1/webhooks/psp/fairpay/', FairpayWebhookView.as_view(), name='webhook-fairpay'),
    path('api/v1/webhooks/psp/expayone/', ExpayoneWebhookView.as_view(), name='webhook-expayone'),
    path('api/v1/webhooks/psp/protocol/', ProtocolWebhookView.as_view(), name='webhook-protocol'),
    path('api/v1/webhooks/psp/playments/deposit/', PlaymentsDepositWebhookView.as_view(), name='webhook-playments-deposit'),
    path('api/v1/webhooks/psp/playments/withdrawal/', PlaymentsWithdrawalWebhookView.as_view(), name='webhook-playments-withdrawal'),
    path('api/v1/webhooks/psp/astrum/payout/', AstrumPayoutWebhookView.as_view(), name='webhook-astrum-payout'),
    path('api/v1/webhooks/psp/astrum/payin/', AstrumPayinWebhookView.as_view(), name='webhook-astrum-payin'),
    path('api/v1/webhooks/psp/concored/', ConcoredWebhookView.as_view(), name='webhook-concored'),
    path('api/v1/webhooks/psp/bitzone/', bitzone_webhook_view, name='webhook-bitzone'),
    path('api/v1/webhooks/psp/plutus/', plutus_webhook_view, name='webhook-plutus'),
    path('api/v1/webhooks/psp/syndicate/', syndicate_webhook_view, name='webhook-syndicate'),
    path('api/v1/webhooks/psp/gipay', GipayWebhookView.as_view(), name='webhook-gipay-no-slash'),
    path('api/v1/webhooks/psp/gipay/', GipayWebhookView.as_view(), name='webhook-gipay'),
    path('api/v1/webhooks/psp/layerone', LayeroneWebhookView.as_view(), name='webhook-layerone-no-slash'),
    path('api/v1/webhooks/psp/layerone/', LayeroneWebhookView.as_view(), name='webhook-layerone'),
    path('api/v1/webhooks/psp/visionx', VisionxWebhookView.as_view(), name='webhook-visionx-no-slash'),
    path('api/v1/webhooks/psp/visionx/', VisionxWebhookView.as_view(), name='webhook-visionx'),
    path('api/v1/webhooks/psp/patriotpay', PatriotpayWebhookView.as_view(), name='webhook-patriotpay-no-slash'),
    path('api/v1/webhooks/psp/patriotpay/', PatriotpayWebhookView.as_view(), name='webhook-patriotpay'),
    path('api/v1/webhooks/psp/prochub', ProchubWebhookView.as_view(), name='webhook-prochub-no-slash'),
    path('api/v1/webhooks/psp/prochub/', ProchubWebhookView.as_view(), name='webhook-prochub'),
    path('api/v1/webhooks/psp/nexus', NexusWebhookView.as_view(), name='webhook-nexus-no-slash'),
    path('api/v1/webhooks/psp/nexus/', NexusWebhookView.as_view(), name='webhook-nexus'),
    path('api/v1/webhooks/psp/prisma', PrismaWebhookView.as_view(), name='webhook-prisma-no-slash'),
    path('api/v1/webhooks/psp/prisma/', PrismaWebhookView.as_view(), name='webhook-prisma'),
    path('api/v1/webhooks/psp/payplat', PayplatWebhookView.as_view(), name='webhook-payplat-no-slash'),
    path('api/v1/webhooks/psp/payplat/', PayplatWebhookView.as_view(), name='webhook-payplat'),
    path('api/v1/webhooks/psp/grx', GrxWebhookView.as_view(), name='webhook-grx-no-slash'),
    path('api/v1/webhooks/psp/grx/', GrxWebhookView.as_view(), name='webhook-grx'),
    path('api/v1/webhooks/psp/pipay', PipayWebhookView.as_view(), name='webhook-pipay-no-slash'),
    path('api/v1/webhooks/psp/pipay/', PipayWebhookView.as_view(), name='webhook-pipay'),
    path('api/v1/webhooks/psp/fynzah', FynzahWebhookView.as_view(), name='webhook-fynzah-no-slash'),
    path('api/v1/webhooks/psp/fynzah/', FynzahWebhookView.as_view(), name='webhook-fynzah'),
    path('api/v1/webhooks/psp/triada', TriadaWebhookView.as_view(), name='webhook-triada-no-slash'),
    path('api/v1/webhooks/psp/triada/', TriadaWebhookView.as_view(), name='webhook-triada'),
    # Express paths are checked after every other /api/v1/ route, so those handlers stay in place.
    path('api/v1/', include('payments.integrations.express.urls', 'express')),
    path('', include('payments.integrations.bitwire.urls', 'bitwire')),
    path('prometheus-X60iSjSJB4PA2mdqDnA1mRBZbmGpapdMpwZ6L29c', include('django_prometheus.urls')),
    path(
        "payment-page-assets/<str:filename>",
        serve_payment_page_asset,
        name="payment-page-asset",
    ),
    path(
        'preview/payment-page/',
        payment_page_preview_index,
        name='payment-page-preview-index',
    ),
    path('', public_payment_catalog, name='public-payment-catalog'),
    path(
        'preview/payment-page/<str:design>/',
        payment_page_preview,
        name='payment-page-preview',
    ),
    # Платёжная страница (invoice / redirect): pay.{domain}/{uuid}
    path('<uuid:pay_in_id>/', payment_page, name='payment-page'),
    path('<uuid:pay_in_id>/psb-open/', payment_page_psb_open, name='payment-page-psb-open'),
    path('<uuid:pay_in_id>/gazprom-open/', payment_page_gazprom_open, name='payment-page-gazprom-open'),
    path('<uuid:pay_in_id>/redirect/', payment_page_redirect, name='payment-page-redirect'),
    path('api/v2/external/payments/payins/forms/<uuid:pay_in_id>', psb_payform_api, name='psb-payform-api'),
    path('assets/<str:filename>', serve_psb_static, {'bucket': 'assets'}, name='psb-payform-asset'),
    path('fonts/<str:filename>', serve_psb_static, {'bucket': 'fonts'}, name='psb-payform-font'),
    path('instructions/<str:filename>', serve_psb_static, {'bucket': 'instructions'}, name='psb-payform-instruction'),
    path('paymentRequest/<uuid:pay_in_id>/psb-app/', psb_payform_app_launch, name='psb-payform-app'),
    path('paymentRequest/<uuid:pay_in_id>/', psb_payform_shell, name='psb-payform-request'),
    path('paymentProcessing/<uuid:pay_in_id>/', psb_payform_shell, name='psb-payform-processing'),
    path('paymentConfirmed/<uuid:pay_in_id>/', psb_payform_shell, name='psb-payform-confirmed'),
    path('paymentCancelled/<uuid:pay_in_id>/', psb_payform_shell, name='psb-payform-cancelled'),
    path('paymentExpired/<uuid:pay_in_id>/', psb_payform_shell, name='psb-payform-expired'),
    path('paymentBankRedirect/<uuid:pay_in_id>/', psb_payform_shell, name='psb-payform-bank'),
    path('paymentError/<uuid:pay_in_id>/', psb_payform_shell, name='psb-payform-error'),
    path('paymentError/', psb_payform_shell, name='psb-payform-error-plain'),
    path('paymentNotFound/', psb_payform_shell, name='psb-payform-missing'),
    re_path(
        r"^media/(?P<path>.*)$",
        serve,
        {"document_root": settings.MEDIA_ROOT},
        name="media",
    ),
    re_path(
        r"^static/(?P<path>.*)$",
        serve,
        {"document_root": settings.STATIC_ROOT},
        name="static",
    ),
    # path('swagger/', schema_view.with_ui('swagger', cache_timeout=0), name='schema-swagger-ui'),
    # path('redoc/', schema_view.with_ui('redoc', cache_timeout=0), name='schema-redoc'),
]
