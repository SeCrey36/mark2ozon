"""Pydantic v2 DTO-схемы для ответов и запросов Ozon Seller API (apps/ozon)."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

# Допустимые значения ставки НДС в методе /v3/product/import Ozon Seller API
_ALLOWED_VAT_VALUES = frozenset({'0', '0.05', '0.07', '0.1', '0.2'})


class OzonTreeNodeDTO(BaseModel):
    """Узел дерева категорий Ozon из ответа /v1/description-category/tree."""

    description_category_id: Optional[int] = None
    category_name: Optional[str] = None
    type_id: Optional[int] = None
    type_name: Optional[str] = None
    disabled: bool = False
    children: List[OzonTreeNodeDTO] = Field(default_factory=list)


# Перестраиваем схему рекурсивной модели для корректной валидации вложенных children
OzonTreeNodeDTO.model_rebuild()


class OzonTreeResponseDTO(BaseModel):
    """Полный ответ метода /v1/description-category/tree."""

    result: List[OzonTreeNodeDTO]


class OzonAttributeDTO(BaseModel):
    """Описание отдельного атрибута категории из /v1/description-category/attribute."""

    id: int
    name: str
    description: str = ''
    type: str
    is_collection: bool = False
    is_required: bool = False
    is_aspect: bool = False
    dictionary_id: int = 0
    max_value_count: int = 1
    complex_id: int = 0
    group_id: int = 0
    group_name: str = ''
    category_dependent: bool = False


class OzonAttributesResponseDTO(BaseModel):
    """Полный ответ метода /v1/description-category/attribute."""

    description_category_id: Optional[int] = None
    type_id: Optional[int] = None
    result: List[OzonAttributeDTO]


class OzonDictionaryValueDTO(BaseModel):
    """Элемент справочника допустимых значений атрибута Ozon."""

    id: int
    value: str
    info: str = ''
    picture: str = ''


class OzonDictionaryValuesResponseDTO(BaseModel):
    """Страница ответа метода /v1/description-category/attribute/values."""

    result: List[OzonDictionaryValueDTO] = Field(default_factory=list)
    has_next: bool = False


class OzonImportAttributeValueDTO(BaseModel):
    """Отдельное значение атрибута в теле запроса /v3/product/import."""

    dictionary_value_id: Optional[int] = None
    value: str


class OzonImportAttributeDTO(BaseModel):
    """Атрибут карточки товара в теле запроса /v3/product/import."""

    complex_id: int = 0
    id: int = Field(..., gt=0)
    values: List[OzonImportAttributeValueDTO] = Field(default_factory=list)


class OzonProductImportItemDTO(BaseModel):
    """
    Базовая схема одного товара для метода POST /v3/product/import.

    Проверяет критичные ограничения контракта Ozon Seller API: строковый формат
    и положительность цены, соотношение old_price > price, положительные габариты
    и использование только публичных HTTPS-ссылок для изображений.
    """

    offer_id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    description_category_id: int = Field(..., gt=0)
    type_id: int = Field(..., gt=0)
    price: str
    old_price: Optional[str] = None
    vat: str = '0'
    depth: int = Field(..., gt=0)
    width: int = Field(..., gt=0)
    height: int = Field(..., gt=0)
    weight: int = Field(..., gt=0)
    dimension_unit: Literal['mm', 'cm', 'in'] = 'mm'
    weight_unit: Literal['g', 'kg', 'lb'] = 'g'
    barcode: Optional[str] = None
    images: List[str] = Field(default_factory=list)
    attributes: List[OzonImportAttributeDTO] = Field(default_factory=list)

    @field_validator('offer_id', 'name')
    @classmethod
    def validate_non_blank(cls, value: str) -> str:
        """Отсекает строки, состоящие только из пробелов."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError('Поле не может быть пустым или состоять из пробелов.')
        return cleaned

    @field_validator('price', mode='before')
    @classmethod
    def validate_price_is_positive_str(cls, value: object) -> str:
        """Проверяет, что цена передана строкой и является числом строго больше нуля."""
        # ozon требует цену именно строкой (например "12990.00"), а не float/int
        if not isinstance(value, str):
            raise ValueError('Поле price должно быть строкой (например, "12990.00").')
        try:
            decimal_price = Decimal(value.strip())
        except (InvalidOperation, AttributeError) as exc:
            raise ValueError('Поле price должно содержать корректное десятичное число.') from exc
        if decimal_price <= 0:
            raise ValueError('Поле price должно быть строго больше нуля.')
        return value.strip()

    @field_validator('old_price', mode='before')
    @classmethod
    def validate_old_price_type(cls, value: object) -> Optional[str]:
        """Проверяет строковый тип зачеркнутой цены, если она указана."""
        if value is None or value == '':
            return None
        if not isinstance(value, str):
            raise ValueError('Поле old_price должно быть строкой (например, "14990.00").')
        try:
            decimal_old = Decimal(value.strip())
        except (InvalidOperation, AttributeError) as exc:
            raise ValueError('Поле old_price должно содержать корректное десятичное число.') from exc
        if decimal_old <= 0:
            raise ValueError('Поле old_price должно быть строго больше нуля.')
        return value.strip()

    @field_validator('vat')
    @classmethod
    def validate_vat(cls, value: str) -> str:
        """Проверяет, что ставка НДС входит в допустимый список Ozon."""
        cleaned = value.strip()
        if cleaned not in _ALLOWED_VAT_VALUES:
            raise ValueError(
                f'Недопустимая ставка НДС "{cleaned}". '
                f'Разрешены: {", ".join(sorted(_ALLOWED_VAT_VALUES))}.'
            )
        return cleaned

    @field_validator('images')
    @classmethod
    def validate_images_https(cls, values: List[str]) -> List[str]:
        """Проверяет, что все ссылки на изображения используют протокол https://."""
        for url in values:
            if not isinstance(url, str) or not url.strip().startswith('https://'):
                raise ValueError(
                    f'Ссылка на изображение "{url}" должна быть публичным HTTPS-URL (https://...).'
                )
        return [url.strip() for url in values]

    @model_validator(mode='after')
    def validate_old_price_greater_than_price(self) -> OzonProductImportItemDTO:
        """Проверяет, что зачеркнутая цена (old_price) строго больше основной цены."""
        if self.old_price is not None:
            if Decimal(self.old_price) <= Decimal(self.price):
                raise ValueError('Поле old_price должно быть строго больше поля price.')
        return self


class OzonProductImportRequestDTO(BaseModel):
    """Тело запроса метода POST /v3/product/import (от 1 до 100 товаров за вызов)."""

    items: List[OzonProductImportItemDTO] = Field(..., min_length=1, max_length=100)


class OzonImportResponseDTO(BaseModel):
    """Результат постановки задачи импорта в /v3/product/import."""

    task_id: int


class OzonImportErrorDTO(BaseModel):
    """Описание отдельной ошибки валидации/модерации из /v1/product/import/info."""

    code: str = ''
    field: str = ''
    attribute_id: Optional[int] = None
    attribute_name: str = ''
    message: str = ''
    level: str = 'error'


class OzonImportInfoItemDTO(BaseModel):
    """Статус обработки одной карточки в ответе /v1/product/import/info."""

    offer_id: str = ''
    product_id: int = 0
    status: str = ''
    errors: List[OzonImportErrorDTO] = Field(default_factory=list)


class OzonImportInfoResponseDTO(BaseModel):
    """Результат метода /v1/product/import/info."""

    items: List[OzonImportInfoItemDTO] = Field(default_factory=list)
    total: int = 0
