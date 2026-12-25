"""DRF-сериализаторы для read-only API справочников Ozon (apps/ozon)."""

from rest_framework import serializers

from apps.ozon.models import OzonCategoryAttribute, OzonCategoryNode


class OzonCategoryNodeSerializer(serializers.ModelSerializer):
    """Сериализатор листовой категории Ozon из локального кэша БД."""

    class Meta:
        model = OzonCategoryNode
        fields = [
            'id',
            'description_category_id',
            'type_id',
            'category_name',
            'type_name',
            'root_category_name',
            'full_path',
            'parent_chain',
            'disabled',
            'updated_at',
        ]
        read_only_fields = fields


class OzonCategoryAttributeSerializer(serializers.ModelSerializer):
    """Сериализатор схемы атрибута категории Ozon."""

    class Meta:
        model = OzonCategoryAttribute
        fields = [
            'attribute_id',
            'name',
            'description',
            'type',
            'is_required',
            'is_collection',
            'is_aspect',
            'dictionary_id',
            'max_value_count',
            'complex_id',
            'group_id',
            'group_name',
            'category_dependent',
            'is_dictionary_cached',
            'updated_at',
        ]
        read_only_fields = fields


class OzonDictionaryValueResultSerializer(serializers.Serializer):
    """Отдельное найденное значение справочника атрибута Ozon."""

    id = serializers.IntegerField(help_text='Идентификатор значения в словаре Ozon')
    value = serializers.CharField(help_text='Текстовое представление значения')
    info = serializers.CharField(allow_blank=True, default='', help_text='Доп. информация')
    picture = serializers.CharField(allow_blank=True, default='', help_text='URL картинки')


class OzonAttributeValuesSearchQuerySerializer(serializers.Serializer):
    """Валидатор query-параметров поиска значений словаря Ozon."""

    description_category_id = serializers.IntegerField(
        min_value=1,
        help_text='ID категории Ozon (description_category_id)',
    )
    type_id = serializers.IntegerField(
        min_value=1,
        help_text='ID типа товара Ozon (type_id)',
    )
    attribute_id = serializers.IntegerField(
        min_value=1,
        help_text='ID атрибута (например, 85 — Бренд, 10097 — Цвет товара)',
    )
    query = serializers.CharField(
        required=False,
        allow_blank=True,
        default='',
        max_length=200,
        help_text='Подстрока для поиска значения (регистр не учитывается)',
    )
    limit = serializers.IntegerField(
        required=False,
        default=20,
        min_value=1,
        max_value=100,
        help_text='Максимальное число возвращаемых значений (1–100)',
    )


class OzonAttributeValuesSearchResponseSerializer(serializers.Serializer):
    """Формат ответа гибридного поиска значений справочника атрибута Ozon."""

    source = serializers.ChoiceField(
        choices=['cache', 'gateway'],
        help_text='Источник ответа: локальный кэш БД (cache) или шлюз API (gateway)',
    )
    attribute_id = serializers.IntegerField()
    dictionary_id = serializers.IntegerField()
    count = serializers.IntegerField()
    results = OzonDictionaryValueResultSerializer(many=True)
