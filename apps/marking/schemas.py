"""Pydantic v2 DTO-схемы модуля цифровой маркировки (apps/marking)."""

from datetime import date, datetime
from typing import Dict, List, Optional

from pydantic import BaseModel, Field


class ParsedGS1Data(BaseModel):
    """Результат локального разбора строки GS1 DataMatrix или EAN-штрихкода."""

    raw_code: str = Field(description='Исходная строка кода маркировки')
    gtin: Optional[str] = Field(default=None, description='14-значный идентификатор GTIN')
    barcode_ean13: Optional[str] = Field(
        default=None,
        description='13-значный штрихкод EAN-13 (извлекается из GTIN с ведущим нулем)',
    )
    serial: Optional[str] = Field(default=None, description='Серийный номер экземпляра (AI 21)')
    expiration_date: Optional[date] = Field(default=None, description='Срок годности (AI 17)')
    production_date: Optional[date] = Field(default=None, description='Дата производства (AI 11)')
    batch_lot: Optional[str] = Field(default=None, description='Номер партии (AI 10)')
    crypto_tail: Optional[str] = Field(default=None, description='Криптохвост проверки подлинности (AI 91-93)')
    is_valid_gs1: bool = Field(default=False, description='Признак корректно распознанной GS1-структуры')


class MarkingAttributeDTO(BaseModel):
    """Унифицированный атрибут товара, извлеченный из блоков screen.items ЧЗ."""

    label: str = Field(description='Название характеристики из Национального каталога')
    value: str = Field(description='Очищенное строковое значение характеристики')
    source_block: str = Field(default='attributes_card', description='Тип исходного блока screen.items')


class MarkingCertificateDTO(BaseModel):
    """Сведения о разрешительном документе или декларации соответствия товара."""

    cert_type: str = Field(default='', description='Тип документа (сертификат / декларация)')
    number: str = Field(default='', description='Регистрационный номер документа')
    date: str = Field(default='', description='Дата регистрации документа')


class NormalizedMarkingItem(BaseModel):
    """
    Нормализованный паспорт товара и экземпляра маркировки.

    Используется как единый контракт между модулем приема кодов (apps/marking)
    и модулем ИИ-нормализации / создания карточек (apps/normalizer, apps/cards).
    """

    gtin: Optional[str] = Field(default=None, description='14-значный GTIN товара')
    barcode_ean13: Optional[str] = Field(default=None, description='Штрихкод EAN-13 для маркетплейсов')
    serial: Optional[str] = Field(default=None, description='Серийный номер конкретной упаковки')
    product_name: str = Field(default='', description='Наименование товара из ГИС МТ')
    brand: str = Field(default='', description='Бренд или производитель товара')
    category_cz: str = Field(default='', description='Товарная группа «Честного ЗНАКа» (shoes, lp, perfumery...)')
    tnvd: str = Field(default='', description='Очищенный код ТН ВЭД ЕАЭС без пробелов')
    country: str = Field(default='', description='Страна производства или эмиссии')
    emission_type: str = Field(default='', description='Тип ввода/производства (LOCAL, FOREIGN, REMAINS...)')
    pack_type: str = Field(default='', description='Тип упаковки (UNIT, GROUP, BUNDLE...)')
    status_cz: str = Field(default='', description='Статус проверки чека/кода')
    outer_status: str = Field(default='', description='Статус кода идентификации (INTRODUCED, RETIRED...)')
    withdraw_reason: str = Field(default='', description='Причина вывода из оборота')
    produced_date: Optional[datetime] = Field(default=None, description='Дата производства товара')
    introduced_date: Optional[datetime] = Field(default=None, description='Дата ввода кода в оборот')
    expire_date: Optional[datetime] = Field(default=None, description='Дата истечения срока годности')
    attributes: List[MarkingAttributeDTO] = Field(
        default_factory=list,
        description='Очищенный список характеристик из Национального каталога',
    )
    chips: List[Dict[str, str]] = Field(
        default_factory=list,
        description='Короткие теги из карточки main_card.chips',
    )
    images: List[str] = Field(
        default_factory=list,
        description='Прямые URL фотографий товара из group_card.images',
    )
    certificates: List[MarkingCertificateDTO] = Field(
        default_factory=list,
        description='Список деклараций и сертификатов из doc_links',
    )
    warnings: List[str] = Field(
        default_factory=list,
        description='Предупреждения (выбыл из оборота, просрочен, ЧЗ недоступен и т.п.)',
    )
    crpt_found: bool = Field(
        default=False,
        description='True, если данные успешно получены из API «Честный ЗНАК»',
    )
