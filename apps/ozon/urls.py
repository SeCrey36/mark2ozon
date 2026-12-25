"""Маршрутизация URL модуля ozon (/api/v1/ozon/)."""

from django.urls import path

from .views import (
    OzonAttributeValuesSearchView,
    OzonCategoryAttributeListView,
    OzonCategoryListView,
)

urlpatterns = [
    path(
        'categories/',
        OzonCategoryListView.as_view(),
        name='ozon-category-list',
    ),
    path(
        'categories/<int:description_category_id>/<int:type_id>/attributes/',
        OzonCategoryAttributeListView.as_view(),
        name='ozon-category-attributes',
    ),
    path(
        'attributes/values-search/',
        OzonAttributeValuesSearchView.as_view(),
        name='ozon-attribute-values-search',
    ),
]
