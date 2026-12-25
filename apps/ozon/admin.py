"""Регистрация моделей модуля ozon в админ-панели Django."""

from django.contrib import admin

from .models import OzonCategoryAttribute, OzonCategoryNode, OzonDictionaryValue


@admin.register(OzonCategoryNode)
class OzonCategoryNodeAdmin(admin.ModelAdmin):
    """Конфигурация отображения кэша листовых категорий Ozon."""

    list_display = (
        'description_category_id',
        'type_id',
        'root_category_name',
        'category_name',
        'type_name',
        'disabled',
        'updated_at',
    )
    list_filter = ('root_category_name', 'disabled')
    search_fields = ('full_path', 'category_name', 'type_name', 'description_category_id', 'type_id')
    readonly_fields = ('updated_at',)


@admin.register(OzonCategoryAttribute)
class OzonCategoryAttributeAdmin(admin.ModelAdmin):
    """Конфигурация отображения схемы атрибутов категорий Ozon."""

    list_display = (
        'attribute_id',
        'name',
        'category_node',
        'type',
        'is_required',
        'dictionary_id',
        'category_dependent',
        'is_dictionary_cached',
    )
    list_filter = ('is_required', 'category_dependent', 'is_dictionary_cached', 'type')
    search_fields = ('attribute_id', 'name', 'category_node__full_path')
    list_select_related = ('category_node',)
    readonly_fields = ('updated_at',)


@admin.register(OzonDictionaryValue)
class OzonDictionaryValueAdmin(admin.ModelAdmin):
    """Конфигурация отображения локального кэша значений словарей Ozon."""

    list_display = (
        'dictionary_id',
        'value_id',
        'value',
        'category_node',
        'updated_at',
    )
    list_filter = ('dictionary_id',)
    search_fields = ('value', 'dictionary_id', 'value_id', 'category_node__full_path')
    list_select_related = ('category_node',)
    readonly_fields = ('updated_at',)
