"""DRF-сериализаторы для API модуля цифровой маркировки (apps/marking)."""

from rest_framework import serializers

from .models import MarkedProduct, MarkingScan


class ScanMarkingRequestSerializer(serializers.Serializer):
    """
    Валидатор входящего запроса на сканирование кода маркировки.

    Поддерживает три взаимно дополняющих режима:
    1. raw_code (сырая строка DataMatrix / EAN-13);
    2. gtin + sernum (ручной ввод);
    3. image_file (фотография кода через multipart/form-data).
    """

    # trim_whitespace=False обязателен, чтобы не потерять управляющий \u001d в начале кода
    raw_code = serializers.CharField(
        required=False,
        allow_blank=False,
        trim_whitespace=False,
        help_text='Сырая строка DataMatrix-кода (включая разделитель \\u001d) или EAN-13',
    )
    gtin = serializers.CharField(
        required=False,
        max_length=14,
        help_text='14-значный код GTIN (используется в паре с sernum)',
    )
    sernum = serializers.CharField(
        required=False,
        max_length=128,
        help_text='Серийный номер упаковки (используется в паре с gtin)',
    )
    image_file = serializers.FileField(
        required=False,
        allow_empty_file=False,
        help_text='Файл фотографии DataMatrix-кода (multipart/form-data)',
    )

    def validate(self, attrs):
        """
        Проверяет наличие хотя бы одного полного набора входных данных.

        Args:
            attrs: Словарь предварительно провалидированных полей запроса.

        Returns:
            dict: Подтвержденные атрибуты запроса.

        Raises:
            serializers.ValidationError: Если данные не заданы или передана неполная пара.
        """
        raw_code = attrs.get('raw_code')
        gtin = attrs.get('gtin')
        sernum = attrs.get('sernum')
        image_file = attrs.get('image_file')

        if image_file is None and not raw_code and not (gtin or sernum):
            raise serializers.ValidationError(
                'Передайте raw_code, пару gtin + sernum или файл image_file.'
            )

        if bool(gtin) != bool(sernum):
            raise serializers.ValidationError(
                'Для ручного режима необходимо передать оба поля: gtin и sernum.'
            )

        return attrs


class MarkedProductSerializer(serializers.ModelSerializer):
    """Сериализатор карточки уникального маркированного товара из каталога БД."""

    scans_count = serializers.IntegerField(source='user_count', read_only=True)
    created_at = serializers.DateTimeField(source='first_seen', read_only=True)
    updated_at = serializers.DateTimeField(source='last_seen', read_only=True)

    class Meta:
        model = MarkedProduct
        fields = [
            'id',
            'gtin',
            'slug',
            'barcode_ean13',
            'product_name',
            'brand',
            'category_cz',
            'tnvd',
            'country',
            'attributes_json',
            'images_json',
            'certs_json',
            'scans_count',
            'created_at',
            'updated_at',
        ]
        read_only_fields = fields


class MarkingScanSerializer(serializers.ModelSerializer):
    """Сериализатор результата сканирования с вложенной карточкой товара."""

    product = MarkedProductSerializer(read_only=True)

    class Meta:
        model = MarkingScan
        fields = [
            'id',
            'input_mode',
            'gtin',
            'serial',
            'status_cz',
            'outer_status',
            'withdraw_reason',
            'crpt_found',
            'warnings_json',
            'normalized_json',
            'product',
            'scanned_at',
        ]
        read_only_fields = fields
