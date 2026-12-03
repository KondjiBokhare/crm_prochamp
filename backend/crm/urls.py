"""CRM routes, grouped by functional area.

`urlpatterns` is included at `/api/crm/`; `storefront_urlpatterns` is included
at `/api/storefront/account/` by the project URL configuration.
"""

from django.urls import path

from . import views
from .promotion_approvals import BannerCapabilities, BannerTargets, BannerApproval, BannerDecision, PromotionCapabilities, PromotionTargets, PromotionApproval, PromotionDecision
from .lead_approvals import LeadCapabilities, LeadTargets, LeadStaff, LeadApprovalView, LeadDecisionView
from .communication_approvals import CommunicationApproval, CommunicationDecision, CommunicationCapabilities
from .segment_approvals import SegmentCapabilities, SegmentApprovalView, SegmentDecisionView
from .storefront_settings_approvals import StorefrontSettingsSnapshot, StorefrontSettingsApproval, StorefrontSettingsDecision, StorefrontSettingsHistory
from .campaign_approvals import Capabilities as CampaignCapabilities, Targets as CampaignTargets, Segments as CampaignSegments, CampaignApprovalView, CampaignDecisionView
from .review_approvals import Capabilities as ReviewCapabilities, Targets as ReviewTargets, ReviewApprovalView, ReviewDecisionView, CustomerEdit
from .support_approvals import Capabilities as SupportCapabilities, Targets as SupportTargets, SupportApprovalView, SupportDecisionView
from .return_approvals import CustomerReturnView, ReturnCapabilitiesView, ReturnRecordsView, ReturnApprovalView, ReturnDecisionView
from .shipment_approvals import ShipmentCapabilitiesView, ShipmentTargetsView, ShipmentApprovalView, ShipmentDecisionView
from .order_fulfillment_approvals import FulfillmentCapabilitiesView, FulfillmentTargetsView, FulfillmentApprovalView, FulfillmentDecisionView
from .razorpay_service import RazorpayCapabilityView, RazorpayStartView, RazorpayVerifyView, RazorpayReconcileView
from .coupon_approvals import CouponApprovalView, CouponApprovalDecisionView, CouponApprovalCapabilitiesView
from .business_approvals import CategoryApprovalView, CategoryApprovalDecisionView, CategoryApprovalCapabilitiesView
from .product_approvals import ProductApprovalView, ProductApprovalDecisionView, ProductApprovalCapabilitiesView
from .inventory_approvals import InventoryApprovalView, InventoryApprovalDecisionView, InventoryApprovalCapabilitiesView, InventoryApprovalTargetsView, InventorySummaryView
from .return_disposition import DispositionCapabilitiesView, DispositionRecordsView, DispositionApprovalView, DispositionDecisionView


# Tenant CRM: customer records, interactions, orders, campaigns, reporting.
from .approval_center import ApprovalCenterView

urlpatterns = [
    path("approvals/center/", ApprovalCenterView.as_view(), name="approval-center"),
    path("approvals/storefront-settings/snapshot/", StorefrontSettingsSnapshot.as_view(), name="storefront-settings-approval-snapshot"),
    path("approvals/storefront-settings/history/", StorefrontSettingsHistory.as_view(), name="storefront-settings-approval-history"),
    path("approvals/storefront-settings/", StorefrontSettingsApproval.as_view(), name="storefront-settings-approval-list"),
    path("approvals/storefront-settings/<int:pk>/decision/", StorefrontSettingsDecision.as_view(), name="storefront-settings-approval-decision"),
    path("approvals/banners/capabilities/", BannerCapabilities.as_view(), name="banners-approval-capabilities"),
    path("approvals/banners/targets/", BannerTargets.as_view(), name="banners-approval-targets"),
    path("approvals/banners/", BannerApproval.as_view(), name="banners-approval-list"),
    path("approvals/banners/<int:pk>/decision/", BannerDecision.as_view(), name="banners-approval-decision"),
    path("approvals/homepage-promotions/capabilities/", PromotionCapabilities.as_view(), name="homepage-promotions-approval-capabilities"),
    path("approvals/homepage-promotions/targets/", PromotionTargets.as_view(), name="homepage-promotions-approval-targets"),
    path("approvals/homepage-promotions/", PromotionApproval.as_view(), name="homepage-promotions-approval-list"),
    path("approvals/homepage-promotions/<int:pk>/decision/", PromotionDecision.as_view(), name="homepage-promotions-approval-decision"),
    path("approvals/leads/capabilities/", LeadCapabilities.as_view(), name="lead-approval-capabilities"),
    path("approvals/leads/targets/", LeadTargets.as_view(), name="lead-approval-targets"),
    path("approvals/leads/staff/", LeadStaff.as_view(), name="lead-approval-staff"),
    path("approvals/leads/", LeadApprovalView.as_view(), name="lead-approval-list"),
    path("approvals/leads/<int:pk>/decision/", LeadDecisionView.as_view(), name="lead-approval-decision"),
    path("approvals/communications/capabilities/", CommunicationCapabilities.as_view(), name="communication-approval-capabilities"),
    path("approvals/communications/", CommunicationApproval.as_view(), name="communication-approval-list"),
    path("approvals/communications/<int:pk>/decision/", CommunicationDecision.as_view(), name="communication-approval-decision"),
    path("approvals/segments/capabilities/", SegmentCapabilities.as_view(), name="segment-approval-capabilities"),
    path("approvals/segments/", SegmentApprovalView.as_view(), name="segment-approval-list"),
    path("approvals/segments/<int:pk>/decision/", SegmentDecisionView.as_view(), name="segment-approval-decision"),
    path("approvals/campaigns/capabilities/", CampaignCapabilities.as_view(), name="campaign-approval-capabilities"),
    path("approvals/campaigns/targets/", CampaignTargets.as_view(), name="campaign-approval-targets"),
    path("approvals/campaigns/segments/", CampaignSegments.as_view(), name="campaign-approval-segments"),
    path("approvals/campaigns/", CampaignApprovalView.as_view(), name="campaign-approval-list"),
    path("approvals/campaigns/<int:pk>/decision/", CampaignDecisionView.as_view(), name="campaign-approval-decision"),
    path("approvals/product-reviews/capabilities/", ReviewCapabilities.as_view()),
    path("approvals/product-reviews/targets/", ReviewTargets.as_view()),
    path("approvals/product-reviews/", ReviewApprovalView.as_view()),
    path("approvals/product-reviews/<int:pk>/decision/", ReviewDecisionView.as_view()),
    path("approvals/support/capabilities/", SupportCapabilities.as_view(), name="support-approval-capabilities"),
    path("approvals/support/targets/", SupportTargets.as_view(), name="support-approval-targets"),
    path("approvals/support/", SupportApprovalView.as_view(), name="support-approval-list"),
    path("approvals/support/<int:pk>/decision/", SupportDecisionView.as_view(), name="support-approval-decision"),
    path("approvals/returns/capabilities/", ReturnCapabilitiesView.as_view(), name="return-approval-capabilities"),
    path("approvals/returns/records/", ReturnRecordsView.as_view(), name="return-approval-records"),
    path("approvals/returns/", ReturnApprovalView.as_view(), name="return-approval-list"),
    path("approvals/returns/<int:pk>/decision/", ReturnDecisionView.as_view(), name="return-approval-decision"),
    path("approvals/shipments/capabilities/", ShipmentCapabilitiesView.as_view(), name="shipment-approval-capabilities"),
    path("approvals/shipments/targets/", ShipmentTargetsView.as_view(), name="shipment-approval-targets"),
    path("approvals/shipments/", ShipmentApprovalView.as_view(), name="shipment-approval-list"),
    path("approvals/shipments/<int:pk>/decision/", ShipmentDecisionView.as_view(), name="shipment-approval-decision"),
    path("approvals/orders/capabilities/", FulfillmentCapabilitiesView.as_view(), name="fulfillment-capabilities"),
    path("approvals/orders/targets/", FulfillmentTargetsView.as_view(), name="fulfillment-targets"),
    path("approvals/orders/", FulfillmentApprovalView.as_view(), name="fulfillment-approval-list"),
    path("approvals/orders/<int:pk>/decision/", FulfillmentDecisionView.as_view(), name="fulfillment-approval-decision"),
    path("customers/", views.CustomerListCreateView.as_view(), name="customer-list-create"),
    path("customers/<int:pk>/", views.CustomerDetailView.as_view(), name="customer-detail"),
    path("customers/<int:customer_id>/profile-overview/", views.CustomerProfileOverviewView.as_view(), name="customer-profile-overview"),
    path("customers/<int:customer_id>/profile-image/", views.CustomerProfileImageView.as_view(), name="customer-profile-image"),
    path("interactions/", views.InteractionListCreateView.as_view(), name="interaction-list-create"),
    path("interactions/<int:pk>/", views.InteractionDetailView.as_view(), name="interaction-detail"),
    path("orders/", views.OrderListCreateView.as_view(), name="order-list-create"),
    path("orders/<str:order_number>/", views.OrderDetailView.as_view(), name="order-detail"),
    path("shipments/", views.OrderShipmentListCreateView.as_view(), name="order-shipment-list-create"),
    path("shipments/<int:pk>/", views.OrderShipmentDetailView.as_view(), name="order-shipment-detail"),
    path("returns/", views.OrderReturnRequestListCreateView.as_view(), name="order-return-list-create"),
    path("returns/<int:pk>/status/", views.OrderReturnRequestStatusView.as_view(), name="order-return-status"),
    path("order-activity/", views.OrderActivityListCreateView.as_view(), name="order-activity-list-create"),
    path("segments/", views.SegmentListCreateView.as_view(), name="segment-list-create"),
    path("segments/<int:pk>/", views.SegmentDetailView.as_view(), name="segment-detail"),
    path("segments/<int:pk>/preview/", views.SegmentPreviewView.as_view(), name="segment-preview"),
    path("campaigns/", views.CampaignListCreateView.as_view(), name="campaign-list-create"),
    path("campaigns/<int:pk>/", views.CampaignDetailView.as_view(), name="campaign-detail"),
    path("campaign-responses/", views.CampaignResponseListCreateView.as_view(), name="campaign-response-list-create"),
    path("campaign-responses/<int:pk>/", views.CampaignResponseDetailView.as_view(), name="campaign-response-detail"),
    path("analytics/", views.AnalyticsView.as_view(), name="analytics"),
    path("audit-logs/", views.AuditLogListView.as_view(), name="audit-log-list"),
    path("audit-logs/export/", views.AuditLogExportView.as_view(), name="audit-log-export"),
    path("audit-logs/integrity/", views.AuditLogIntegrityView.as_view(), name="audit-log-integrity"),
    path("audit-logs/security-alerts/", views.StaffSecurityAlertListView.as_view(), name="staff-security-alerts"),

    # Catalogue and inventory. GET product routes are public; writes are Management-only.
    path("approvals/categories/capabilities/", CategoryApprovalCapabilitiesView.as_view(), name="category-approval-capabilities"),
    path("approvals/categories/", CategoryApprovalView.as_view(), name="category-approval-list"),
    path("approvals/categories/<int:pk>/decision/", CategoryApprovalDecisionView.as_view(), name="category-approval-decision"),
    path("categories/", views.CategoryListCreateView.as_view(), name="category-list-create"),
    path("categories/<int:pk>/status/", views.CategoryStatusView.as_view(), name="category-status"),
    path("approvals/products/capabilities/", ProductApprovalCapabilitiesView.as_view(), name="product-approval-capabilities"),
    path("approvals/products/", ProductApprovalView.as_view(), name="product-approval-list"),
    path("approvals/products/<int:pk>/decision/", ProductApprovalDecisionView.as_view(), name="product-approval-decision"),
    path("products/", views.ProductListCreateView.as_view(), name="product-list-create"),
    path("products/<int:pk>/", views.ProductDetailView.as_view(), name="product-detail"),
    path("products/<int:pk>/status/", views.ProductStatusView.as_view(), name="product-status"),
    path("approvals/inventory/disposition/capabilities/", DispositionCapabilitiesView.as_view(), name="disposition-capabilities"),
    path("approvals/inventory/disposition/records/", DispositionRecordsView.as_view(), name="disposition-records"),
    path("approvals/inventory/disposition/", DispositionApprovalView.as_view(), name="disposition-approval-list"),
    path("approvals/inventory/disposition/<int:pk>/decision/", DispositionDecisionView.as_view(), name="disposition-approval-decision"),
    path("approvals/inventory/capabilities/", InventoryApprovalCapabilitiesView.as_view(), name="inventory-approval-capabilities"),
    path("approvals/inventory/products/", InventoryApprovalTargetsView.as_view(), name="inventory-approval-targets"),
    path("approvals/inventory/", InventoryApprovalView.as_view(), name="inventory-approval-list"),
    path("approvals/inventory/<int:pk>/decision/", InventoryApprovalDecisionView.as_view(), name="inventory-approval-decision"),
    path("inventory/summary/", InventorySummaryView.as_view(), name="inventory-summary"),
    path("inventory/movements/", views.InventoryMovementsView.as_view(), name="inventory-movements"),
    path("approvals/coupons/capabilities/", CouponApprovalCapabilitiesView.as_view(), name="coupon-approval-capabilities"),
    path("approvals/coupons/", CouponApprovalView.as_view(), name="coupon-approval-list"),
    path("approvals/coupons/<int:pk>/decision/", CouponApprovalDecisionView.as_view(), name="coupon-approval-decision"),
    path("coupons/", views.DiscountCouponListCreateView.as_view(), name="discount-coupon-list-create"),
    path("coupons/<int:pk>/", views.DiscountCouponDetailView.as_view(), name="discount-coupon-detail"),
    path("abandoned-carts/", views.AbandonedCartListView.as_view(), name="abandoned-cart-list"),
    path("product-reviews/", views.CRMProductReviewListView.as_view(), name="product-review-list"),
    path("product-reviews/<int:pk>/status/", views.CRMProductReviewStatusView.as_view(), name="product-review-status"),


    # Support, lead management, marketing, communications, and notifications.
    path("support-tickets/", views.SupportTicketListCreateView.as_view(), name="support-ticket-list-create"),
    path("support-tickets/<str:ticket_id>/", views.SupportTicketDetailView.as_view(), name="support-ticket-detail"),
    path("support-tickets/<str:ticket_id>/messages/", views.SupportTicketMessagesView.as_view(), name="support-ticket-messages"),
    path("leads/", views.LeadListCreateView.as_view(), name="lead-list-create"),
    path("leads/<str:lead_id>/", views.LeadDetailView.as_view(), name="lead-detail"),
    path("leads/<str:lead_id>/follow-ups/", views.LeadFollowUpView.as_view(), name="lead-follow-ups"),
    path("leads/<str:lead_id>/convert/", views.LeadConvertView.as_view(), name="lead-convert"),
    path("banners/", views.BannerListCreateView.as_view(), name="banner-list-create"),
    path("banners/<int:pk>/", views.BannerDetailView.as_view(), name="banner-detail"),
    path("banners/<int:pk>/status/", views.BannerStatusView.as_view(), name="banner-status"),
    path("homepage-promotions/", views.HomepagePromotionSettingsView.as_view(), name="homepage-promotion-settings"),
    path("storefront-settings/", views.CrmSettingsView.as_view(), name="storefront-settings"),
    path("communication-templates/", views.CommunicationTemplateListCreateView.as_view(), name="communication-template-list-create"),
    path("communication-templates/<int:pk>/", views.CommunicationTemplateDetailView.as_view(), name="communication-template-detail"),
    path("communications/audiences/", views.CommunicationAudienceListView.as_view(), name="communication-audiences"),
    path("communications/history/", views.CommunicationHistoryListView.as_view(), name="communication-history"),
    path("communications/dispatch/", views.CommunicationDispatchView.as_view(), name="communication-dispatch"),
    path("notifications/", views.NotificationListCreateView.as_view(), name="notification-list-create"),
    path("notifications/read-all/", views.NotificationReadAllView.as_view(), name="notification-read-all"),
    path("notifications/<int:pk>/read/", views.NotificationReadView.as_view(), name="notification-read"),
    path("behavior-analytics/", views.CustomerBehaviorAnalyticsView.as_view(), name="behavior-analytics"),

]


# Public storefront APIs.  These are included at `/api/storefront/`.
storefront_public_urlpatterns = [
    path("cart/", views.CrmCartView.as_view(), name="storefront-cart"),
    path("coupons/validate/", views.CrmCouponValidationView.as_view(), name="storefront-coupon-validate"),
    path("wishlist/", views.CrmWishlistView.as_view(), name="storefront-wishlist"),
    path("products/<int:product_id>/reviews/", views.CrmProductReviewsView.as_view(), name="storefront-product-reviews"),
    path("products/", views.CrmProductListView.as_view(), name="storefront-products"),
    path("categories/", views.CrmCategoryListView.as_view(), name="storefront-categories"),
    path("banners/", views.CrmBannerListView.as_view(), name="storefront-banners"),
    path("banners/<int:pk>/<str:metric>/", views.CrmBannerMetricView.as_view(), name="storefront-banner-metric"),
    path("homepage-promotions/", views.CrmHomepagePromotionSettingsView.as_view(), name="storefront-homepage-promotions"),
    path("settings/", views.CrmPublicSettingsView.as_view(), name="storefront-settings-public"),
    path("behavior-events/", views.CrmBehaviorEventView.as_view(), name="storefront-behavior-event"),
    path("recommendations/", views.CrmRecommendationsView.as_view(), name="storefront-recommendations"),
]


# Signed-in customer account APIs.  These are included at
# `/api/storefront/account/`.
storefront_account_urlpatterns = [
    path("reviews/<int:pk>/", CustomerEdit.as_view()),
    path("summary/", views.StorefrontCustomerSummaryView.as_view(), name="storefront-customer-summary", ),
    path("profile/", views.StorefrontCustomerProfileView.as_view(), name="storefront-customer-profile"),

    path("profile-image/", views.StorefrontCustomerProfileImageView.as_view(), 
    name="storefront-customer-profile-image"),
    path(
    "reviews/",
    views.StorefrontCustomerReviewListView.as_view(),
    name="storefront-customer-reviews",
),
    path(
        "notifications/",
        views.StorefrontCustomerNotificationListView.as_view(),
        name="storefront-customer-notifications",
    ),
    path(
        "notifications/read-all/",
        views.StorefrontCustomerNotificationReadAllView.as_view(),
        name="storefront-customer-notifications-read-all",
    ),
    path(
        "notifications/<int:pk>/read/",
        views.StorefrontCustomerNotificationReadView.as_view(),
        name="storefront-customer-notification-read",
    ),

    path("addresses/", views.StorefrontAddressListCreateView.as_view(), name="storefront-customer-address-list-create"),
    path("addresses/<int:pk>/", views.StorefrontAddressDetailView.as_view(), name="storefront-customer-address-detail"),
    path("payment-methods/", views.StorefrontSavedPaymentMethodListCreateView.as_view(), name="storefront-customer-payment-method-list-create"),
    path("payment-methods/<int:pk>/", views.StorefrontSavedPaymentMethodDetailView.as_view(), name="storefront-customer-payment-method-detail"),
    path("orders/", views.StorefrontOrderListCreateView.as_view(), name="storefront-customer-order-list-create"),
    path("payments/capabilities/", RazorpayCapabilityView.as_view(), name="razorpay-test-capability"),
    path("orders/<str:order_number>/returns/", CustomerReturnView.as_view(), name="customer-order-returns"),
    path("orders/<str:order_number>/payment/start/", RazorpayStartView.as_view(), name="razorpay-test-start"),
    path("orders/<str:order_number>/payment/verify/", RazorpayVerifyView.as_view(), name="razorpay-test-verify"),
    path("orders/<str:order_number>/payment/reconcile/", RazorpayReconcileView.as_view(), name="razorpay-test-reconcile"),
    path("orders/import-legacy/", views.StorefrontLegacyOrderImportView.as_view(), name="storefront-customer-order-legacy-import"),
    path("orders/<str:order_number>/", views.StorefrontOrderDetailView.as_view(), name="storefront-customer-order-detail"),
    path("support-tickets/", views.StorefrontSupportTicketListCreateView.as_view(), name="storefront-customer-support-list-create"),
    path("support-tickets/import-legacy/", views.StorefrontLegacySupportTicketImportView.as_view(), name="storefront-customer-support-legacy-import"),
    path("support-tickets/<str:ticket_code>/", views.StorefrontSupportTicketDetailView.as_view(), name="storefront-customer-support-detail"),
    path("support-tickets/<str:ticket_code>/messages/", views.StorefrontSupportTicketDetailView.as_view(), name="storefront-customer-support-messages"),
]

# Compatibility name for callers that previously imported this module's
# storefront URL list directly.
storefront_urlpatterns = storefront_account_urlpatterns
