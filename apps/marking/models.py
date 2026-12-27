"""Модели базы данных модуля цифровой маркировки (apps/marking)."""

import re
from django.conf import settings
from django.db import models
from django.utils.text import slugify

# Таблица транслитерации кириллицы в латиницу для формирования ЧПУ (SEO slug)
_CYRILLIC_TO_LATIN = {
    'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ё': 'e',
    'ж': 'zh', 'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k', 'л': 'l', 'м': 'm',
    'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u',
    'ф': 'f', 'х': 'h', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'sch', 'ъ': '',
    'ы': 'y', 'ь': '', 'э': 'e', 'ю': 'yu', 'я': 'ya',
}


def build_seo_slug(product_name: str, gtin: str) -> str:
    """
    Формирует человекочитаемый уникальный SEO-slug для страницы товара.

    Транслитерирует кириллицу в латиницу, очищает спецсимволы и добавляет
    суффикс -{gtin} для гарантированной уникальности между моделями.

    Args:
        product_name: Наименование товара из «Честного ЗНАКа».
        gtin: 14-значный идентификатор GTIN товара.

    Returns:
        str: Строка slug длиной до 255 символов.
    """
    raw_name = (product_name or '').strip().lower()
    # Посимвольно транслитерируем кириллицу для читаемого латинского URL
    transliterated = ''.join(_CYRILLIC_TO_LATIN.get(ch, ch) for ch in raw_name)
    base_slug = slugify(transliterated)
    clean_gtin = re.sub(r'[^0-9a-zA-Z]', '', gtin or '') or 'item'

    if not base_slug:
        return f'product-{clean_gtin}'[:255]

    suffix = f'-{clean_gtin}'
    max_base_len = 255 - len(suffix)
    return f'{base_slug[:max_base_len].rstrip("-")}{suffix}'


class MarkedProduct(models.Model):
    """
    Пополняемый справочник уникальных маркированных товаров (3NF: сущность товара по GTIN).

    Содержит общие характеристики номенклатуры из Национального каталога и
    служит основой как для генерации карточек Ozon, так и для будущих SEO-страниц.
    """

    gtin = models.CharField(
        'GTIN товара (14 цифр)',
        max_length=14,
        unique=True,
        db_index=True,
    )
    slug = models.SlugField(
        'SEO-идентификатор (slug)',
        max_length=255,
        unique=True,
        db_index=True,
    )
    barcode_ean13 = models.CharField(
        'Штрихкод EAN-13',
        max_length=13,
        blank=True,
        db_index=True,
    )
    product_name = models.CharField('Наименование товара', max_length=500, blank=True)
    brand = models.CharField('Бренд / Производитель', max_length=255, blank=True, db_index=True)
    category_cz = models.CharField('Товарная группа ЧЗ', max_length=64, blank=True, db_index=True)
    tnvd = models.CharField('Код ТН ВЭД ЕАЭС', max_length=20, blank=True, db_index=True)
    country = models.CharField('Страна производства', max_length=128, blank=True)

    # Очищенные структурированные данные Национального каталога
    attributes_json = models.JSONField('Характеристики товара', default=list, blank=True)
    images_json = models.JSONField('Ссылки на фотографии', default=list, blank=True)
    certs_json = models.JSONField('Сертификаты и декларации', default=list, blank=True)

    scans_count = models.PositiveIntegerField('Количество сканирований', default=0)
    created_at = models.DateTimeField('Дата первого обнаружения', auto_now_add=True)
    updated_at = models.DateTimeField('Дата последнего обновления', auto_now=True)

    class Meta:
        verbose_name = 'Маркированный товар (GTIN)'
        verbose_name_plural = 'Маркированные товары (GTIN)'
        ordering = ['-updated_at']

    def __str__(self) -> str:
        """Возвращает человекочитаемое представление товара в админке и логах."""
        title = self.product_name or 'Без названия'
        return f'{title} [{self.gtin}]'


class MarkingScan(models.Model):
    """
    Журнал каждого конкретного сканирования экземпляра маркировки (3NF: событие).

    Каждый вызов сканирования обращается к внешнему API без кэширования,
    фиксирует индивидуальный серийный номер, статус оборота и предупреждения.
    """

    class InputMode(models.TextChoices):
        """Поддерживаемые способы передачи кода маркировки."""

        RAW_CODE = 'raw_code', 'Строка DataMatrix / EAN'
        MANUAL = 'manual', 'Ручной ввод GTIN + Serial'
        IMAGE_FILE = 'image_file', 'Файл изображения кода'

    # старые записи и история удалённых пользователей остаются без владельца
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='marking_scans',
        verbose_name='Владелец скана',
    )
    product = models.ForeignKey(
        MarkedProduct,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='scans',
        verbose_name='Товар из каталога',
    )
    input_mode = models.CharField(
        'Способ ввода',
        max_length=20,
        choices=InputMode.choices,
        default=InputMode.RAW_CODE,
    )
    raw_code = models.TextField('Исходная строка кода', blank=True)
    gtin = models.CharField('GTIN экземпляра', max_length=14, blank=True, db_index=True)
    serial = models.CharField('Серийный номер (AI 21)', max_length=128, blank=True, db_index=True)

    # Статусы конкретного экземпляра из ответа «Честного ЗНАКа»
    status_cz = models.CharField('Статус проверки ЧЗ', max_length=64, blank=True)
    outer_status = models.CharField('Статус оборота кода', max_length=64, blank=True, db_index=True)
    withdraw_reason = models.CharField('Причина выбытия', max_length=64, blank=True)
    crpt_found = models.BooleanField('Данные получены из ЧЗ', default=False, db_index=True)

    # Диагностика, предупреждения и полный слепок для воспроизводимости
    warnings_json = models.JSONField('Предупреждения', default=list, blank=True)
    normalized_json = models.JSONField('Нормализованный паспорт', default=dict, blank=True)
    raw_crpt_response = models.JSONField('Сырой ответ API ЧЗ', default=dict, blank=True)

    scanned_at = models.DateTimeField('Дата и время сканирования', auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = 'Скан кода маркировки'
        verbose_name_plural = 'Сканы кодов маркировки'
        ordering = ['-scanned_at']

    def __str__(self) -> str:
        """Возвращает краткую сводку сканирования с GTIN и статусом."""
        status_label = self.outer_status or ('OK' if self.crpt_found else 'LOCAL_ONLY')
        return f'Scan #{self.pk} ({self.gtin or "no-gtin"} | {status_label})'
