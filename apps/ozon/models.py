"""Модели базы данных модуля интеграции с Ozon Seller API (apps/ozon)."""

from django.db import models
from django.db.models import Q


class OzonCategoryNode(models.Model):
    """
    Локальный кэш листовых пар (description_category_id, type_id) дерева категорий Ozon.

    Хранит только конечные узлы, для которых в Ozon разрешено создание карточки товара,
    а также полный путь от корня дерева для фильтрации и контекста LLM на Этапе 3.
    """

    description_category_id = models.BigIntegerField(
        'ID категории Ozon',
        db_index=True,
    )
    type_id = models.BigIntegerField(
        'ID типа товара Ozon',
        db_index=True,
    )
    category_name = models.CharField('Название категории', max_length=255)
    type_name = models.CharField('Название типа товара', max_length=255)
    root_category_name = models.CharField(
        'Корневая ветка каталога',
        max_length=255,
        blank=True,
        db_index=True,
    )
    full_path = models.CharField(
        'Полный путь в дереве',
        max_length=1000,
        db_index=True,
    )
    parent_chain = models.JSONField('Цепочка родительских разделов', default=list, blank=True)
    disabled = models.BooleanField('Недоступна для создания', default=False, db_index=True)
    updated_at = models.DateTimeField('Дата синхронизации', auto_now=True)

    class Meta:
        verbose_name = 'Категория Ozon (листовой узел)'
        verbose_name_plural = 'Категории Ozon (листовые узлы)'
        ordering = ['full_path']
        constraints = [
            models.UniqueConstraint(
                fields=['description_category_id', 'type_id'],
                name='uq_ozon_category_type',
            ),
        ]

    def __str__(self) -> str:
        """Возвращает человекочитаемый путь и пару идентификаторов категории."""
        return f'{self.full_path} [{self.description_category_id}/{self.type_id}]'


class OzonCategoryAttribute(models.Model):
    """
    Кэш схемы атрибутов конкретной листовой категории Ozon.

    Используется на Этапе 3 (валидация обязательных полей и подсказки для LLM)
    и для определения, нужно ли искать значения словаря локально или через API.
    """

    category_node = models.ForeignKey(
        OzonCategoryNode,
        on_delete=models.CASCADE,
        related_name='attributes',
        verbose_name='Категория Ozon',
    )
    attribute_id = models.BigIntegerField('ID атрибута Ozon', db_index=True)
    name = models.CharField('Название атрибута', max_length=255)
    description = models.TextField('Описание атрибута', blank=True, default='')
    type = models.CharField('Тип значения', max_length=64)
    is_required = models.BooleanField('Обязательный', default=False, db_index=True)
    is_collection = models.BooleanField('Множественный выбор', default=False)
    is_aspect = models.BooleanField('Объединяющий (аспект)', default=False)
    dictionary_id = models.BigIntegerField('ID словаря Ozon', default=0, db_index=True)
    max_value_count = models.PositiveIntegerField('Макс. число значений', default=1)
    complex_id = models.BigIntegerField('ID комплексного атрибута', default=0)
    group_id = models.BigIntegerField('ID группы атрибутов', default=0)
    group_name = models.CharField('Название группы', max_length=255, blank=True, default='')
    category_dependent = models.BooleanField('Зависит от категории', default=False)
    # показывает, что значения небольшого словаря успешно сохранены в OzonDictionaryValue
    is_dictionary_cached = models.BooleanField(
        'Словарь закэширован локально',
        default=False,
        db_index=True,
    )
    updated_at = models.DateTimeField('Дата синхронизации', auto_now=True)

    class Meta:
        verbose_name = 'Атрибут категории Ozon'
        verbose_name_plural = 'Атрибуты категорий Ozon'
        ordering = ['-is_required', 'name']
        constraints = [
            models.UniqueConstraint(
                fields=['category_node', 'attribute_id'],
                name='uq_ozon_category_attribute',
            ),
        ]
        indexes = [
            models.Index(fields=['category_node', 'is_required'], name='idx_ozon_attr_cat_req'),
        ]

    def __str__(self) -> str:
        """Возвращает название, ID атрибута и признак обязательности."""
        req_flag = ' *' if self.is_required else ''
        return f'{self.name} ({self.attribute_id}){req_flag}'


class OzonDictionaryValue(models.Model):
    """
    Гибридный локальный кэш значений небольших справочников Ozon.

    Для общих словарей (`category_dependent=False`, например Пол, Страна, Сезон)
    поле `category_node` остается `NULL`. Для зависимых от категории словарей
    (`category_dependent=True`, например Цвет, Размер, Материал) значение
    привязывается к конкретному `OzonCategoryNode`.
    """

    dictionary_id = models.BigIntegerField('ID словаря Ozon', db_index=True)
    category_node = models.ForeignKey(
        OzonCategoryNode,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name='dictionary_values',
        verbose_name='Категория (для зависимых словарей)',
    )
    value_id = models.BigIntegerField('ID значения в словаре', db_index=True)
    value = models.CharField('Текстовое значение', max_length=500, db_index=True)
    info = models.TextField('Дополнительное описание', blank=True, default='')
    picture = models.CharField('URL изображения', max_length=1000, blank=True, default='')
    updated_at = models.DateTimeField('Дата синхронизации', auto_now=True)

    class Meta:
        verbose_name = 'Значение словаря Ozon'
        verbose_name_plural = 'Значения словарей Ozon'
        ordering = ['dictionary_id', 'value']
        # два частичных ограничения нужны, т.к. обычный UNIQUE в SQL пропускает дубли с NULL
        constraints = [
            models.UniqueConstraint(
                fields=['dictionary_id', 'value_id'],
                condition=Q(category_node__isnull=True),
                name='uq_ozon_dict_global_value',
            ),
            models.UniqueConstraint(
                fields=['dictionary_id', 'category_node', 'value_id'],
                condition=Q(category_node__isnull=False),
                name='uq_ozon_dict_cat_value',
            ),
        ]
        indexes = [
            models.Index(fields=['dictionary_id', 'value'], name='idx_ozon_dict_val_text'),
            models.Index(fields=['dictionary_id', 'category_node'], name='idx_ozon_dict_cat'),
        ]

    def __str__(self) -> str:
        """Возвращает значение словаря, его ID и область действия (global/cat)."""
        scope = f'cat={self.category_node_id}' if self.category_node_id else 'global'
        return f'[{self.dictionary_id}/{scope}] {self.value} ({self.value_id})'
