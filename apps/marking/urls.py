"""Маршрутизация URL модуля цифровой маркировки (/api/v1/marking/)."""

from django.urls import path

from .views import (
    MarkedProductDetailView,
    MarkedProductListView,
    MarkingScanListView,
    ScanMarkingView,
)

urlpatterns = [
    path('scan/', ScanMarkingView.as_view(), name='marking-scan'),
    path('products/', MarkedProductListView.as_view(), name='marking-product-list'),
    path('products/<str:gtin>/', MarkedProductDetailView.as_view(), name='marking-product-detail'),
    path('scans/', MarkingScanListView.as_view(), name='marking-scan-list'),
]
