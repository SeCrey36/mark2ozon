"""Регистрация моделей модуля цифровой маркировки в админ-панели Django."""

from django.contrib import admin

from .models import MarkedProduct, MarkingScan


@admin.register(MarkedProduct)
class MarkedProductAdmin(admin.ModelAdmin):
    """Конфигурация отображения справочника маркированных товаров (GTIN)."""

    list_display = (
        'gtin',
        'product_name',
        'brand',
        'category_cz',
        'tnvd',
        'scans_count',
        'updated_at',
    )
    list_filter = ('category_cz', 'country')
    search_fields = ('gtin', 'barcode_ean13', 'product_name', 'brand', 'tnvd', 'slug')
    readonly_fields = ('scans_count', 'created_at', 'updated_at')


@admin.register(MarkingScan)
class MarkingScanAdmin(admin.ModelAdmin):
    """Конфигурация отображения журнала сканирований экземпляров маркировки."""

    list_display = (
        'id',
        'gtin',
        'serial',
        'owner',
        'input_mode',
        'outer_status',
        'crpt_found',
        'product',
        'scanned_at',
    )
    list_filter = ('input_mode', 'crpt_found', 'outer_status')
    search_fields = ('gtin', 'serial', 'raw_code', 'product__product_name')
    # Запрещаем ручное редактирование сырых слепков и истории сканов
    readonly_fields = ('scanned_at', 'raw_crpt_response', 'normalized_json', 'warnings_json')
