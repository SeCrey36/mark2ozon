"""Шлюз OzonGateway с реализациями RealOzonClient (HTTP) и MockOzonClient (фикстуры)."""

from __future__ import annotations

import json
import logging
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
from django.conf import settings
from pydantic import ValidationError

from apps.ozon.schemas import (
    OzonAttributeDTO,
    OzonAttributesResponseDTO,
    OzonDictionaryValueDTO,
    OzonDictionaryValuesResponseDTO,
    OzonImportInfoResponseDTO,
    OzonImportResponseDTO,
    OzonProductImportRequestDTO,
    OzonTreeNodeDTO,
    OzonTreeResponseDTO,
)

logger = logging.getLogger(__name__)


class OzonGatewayError(Exception):
    """Базовое исключение слоя интеграции с Ozon Seller API."""


class OzonAuthError(OzonGatewayError):
    """Ошибка авторизации или отсутствия ключей Client-Id / Api-Key."""


class OzonRateLimitError(OzonGatewayError):
    """Исчерпаны повторные попытки при превышении лимита запросов (HTTP 429)."""


class OzonValidationError(OzonGatewayError):
    """Ошибка валидации входного payload (например, карточки для /v3/product/import)."""


class OzonGateway(ABC):
    """
    Абстрактный контракт интеграции с Ozon Seller API (паттерн Adapter / Gateway).

    Позволяет бизнес-логике, командам синхронизации и тестам работать одинаково
    как с боевым API Ozon (`RealOzonClient`), так и с локальными фикстурами
    (`MockOzonClient`).
    """

    @abstractmethod
    def get_category_tree(self, language: str = 'RU') -> List[OzonTreeNodeDTO]:
        """Возвращает дерево категорий Ozon."""

    @abstractmethod
    def get_category_attributes(
        self,
        description_category_id: int,
        type_id: int,
        language: str = 'RU',
    ) -> List[OzonAttributeDTO]:
        """Возвращает список атрибутов для листовой пары (description_category_id, type_id)."""

    @abstractmethod
    def get_attribute_values(
        self,
        description_category_id: int,
        type_id: int,
        attribute_id: int,
        last_value_id: int = 0,
        limit: int = 100,
        language: str = 'RU',
    ) -> OzonDictionaryValuesResponseDTO:
        """Возвращает одну страницу значений справочника атрибута."""

    @abstractmethod
    def search_attribute_values(
        self,
        description_category_id: int,
        type_id: int,
        attribute_id: int,
        value: str,
        limit: int = 20,
    ) -> List[OzonDictionaryValueDTO]:
        """Выполняет поиск значений справочника атрибута по подстроке (для гигантских словарей)."""

    @abstractmethod
    def import_products(self, items: List[Dict[str, Any]]) -> OzonImportResponseDTO:
        """Отправляет пакет товаров на создание/обновление через /v3/product/import."""

    @abstractmethod
    def get_import_info(self, task_id: int) -> OzonImportInfoResponseDTO:
        """Возвращает статус и ошибки асинхронной задачи импорта (/v1/product/import/info)."""


class RealOzonClient(OzonGateway):
    """
    Боевой HTTP-клиент для Ozon Seller API на базе httpx.

    Поддерживает заголовки Client-Id / Api-Key, таймауты и повторные попытки
    с экспоненциальной задержкой (exponential backoff) при сетевых сбоях,
    HTTP 429 (с учетом Retry-After) и временных ошибках 5xx.
    """

    def __init__(
        self,
        client_id: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: float = 20.0,
        max_retries: int = 3,
        backoff_base: float = 0.5,
        max_retry_after: float = 30.0,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        """
        Инициализирует клиент Ozon Seller API.

        Args:
            client_id: Идентификатор кабинета продавца (из аргумента или settings).
            api_key: Секретный API-ключ (никогда не логируется и не попадает в ошибки).
            base_url: Базовый URL API (по умолчанию https://api-seller.ozon.ru).
            timeout: Таймаут одного HTTP-запроса в секундах.
            max_retries: Максимальное количество повторных попыток при 429/5xx/сбое сети.
            backoff_base: Базовая задержка в секундах для exponential backoff.
            max_retry_after: Верхний предел ожидания по заголовку Retry-After.
            transport: Пользовательский транспорт httpx (удобно для unit-тестов).
        """
        self.client_id = (
            client_id if client_id is not None else getattr(settings, 'OZON_CLIENT_ID', '')
        ).strip()
        self.api_key = (
            api_key if api_key is not None else getattr(settings, 'OZON_API_KEY', '')
        ).strip()
        self.base_url = (
            base_url or getattr(settings, 'OZON_API_BASE_URL', 'https://api-seller.ozon.ru')
        ).strip().rstrip('/')
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.max_retry_after = max_retry_after
        self._transport = transport

    def _compute_retry_delay(self, attempt: int, response: Optional[httpx.Response] = None) -> float:
        """Вычисляет паузу перед следующей попыткой с учетом Retry-After."""
        if response is not None:
            retry_after_raw = response.headers.get('Retry-After', '').strip()
            if retry_after_raw:
                try:
                    retry_after = float(retry_after_raw)
                    if retry_after >= 0:
                        return min(retry_after, self.max_retry_after)
                except ValueError:
                    pass
        return self.backoff_base * (2 ** attempt)

    def _post(self, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        Выполняет POST-запрос к Ozon Seller API с ретраями и безопасной обработкой ошибок.

        Args:
            path: Относительный путь метода API (например, '/v1/description-category/tree').
            payload: Тело запроса в формате JSON-словаря.

        Returns:
            Dict[str, Any]: Распарсенный JSON-ответ сервера.

        Raises:
            OzonAuthError: Если ключи отсутствуют или Ozon вернул HTTP 401/403.
            OzonRateLimitError: Если исчерпаны попытки при HTTP 429.
            OzonGatewayError: При прочих сетевых сбоях, ошибках 4xx/5xx или битом JSON.
        """
        if not self.client_id or not self.api_key:
            raise OzonAuthError(
                'Не заданы OZON_CLIENT_ID и OZON_API_KEY для обращения к живому Ozon Seller API.'
            )

        # секретный api_key передается только в заголовках и никогда не логируется
        headers = {
            'Client-Id': self.client_id,
            'Api-Key': self.api_key,
            'Content-Type': 'application/json',
        }

        last_error: Optional[Exception] = None
        last_status: Optional[int] = None

        with httpx.Client(
            base_url=self.base_url,
            headers=headers,
            timeout=self.timeout,
            transport=self._transport,
        ) as client:
            for attempt in range(self.max_retries + 1):
                try:
                    logger.info('Запрос к Ozon API %s (попытка=%d)', path, attempt + 1)
                    resp = client.post(path, json=payload)
                    last_status = resp.status_code

                    # ошибки авторизации не имеют смысла повторять
                    if resp.status_code in (401, 403):
                        raise OzonAuthError(
                            f'Ошибка авторизации Ozon API (HTTP {resp.status_code}) для {path}. '
                            'Проверьте Client-Id и права Api-Key.'
                        )

                    if resp.status_code == 429:
                        last_error = OzonRateLimitError(
                            f'Превышен лимит запросов Ozon API (HTTP 429) для {path}.'
                        )
                        if attempt < self.max_retries:
                            delay = self._compute_retry_delay(attempt, resp)
                            logger.warning(
                                'Ozon API вернул HTTP 429 на %s, повтор через %.2f с',
                                path,
                                delay,
                            )
                            time.sleep(delay)
                            continue
                        raise last_error

                    if resp.status_code >= 500:
                        last_error = OzonGatewayError(
                            f'Сервер Ozon API вернул временную ошибку HTTP {resp.status_code} для {path}.'
                        )
                        if attempt < self.max_retries:
                            delay = self._compute_retry_delay(attempt)
                            logger.warning(
                                'Ozon API вернул HTTP %d на %s, повтор через %.2f с',
                                resp.status_code,
                                path,
                                delay,
                            )
                            time.sleep(delay)
                            continue
                        raise last_error

                    if resp.status_code >= 400:
                        raise OzonGatewayError(
                            f'Ozon API вернул HTTP {resp.status_code} для {path}.'
                        )

                    data = resp.json()
                    if not isinstance(data, dict):
                        raise OzonGatewayError(
                            f'Ozon API вернул неожиданный формат JSON для {path} (ожидался объект).'
                        )
                    return data

                except (OzonAuthError, OzonRateLimitError):
                    raise
                except OzonGatewayError as exc:
                    # не повторяем клиентские ошибки 4xx; 5xx уже обработаны выше
                    if last_status is not None and 400 <= last_status < 500:
                        raise
                    last_error = exc
                    if attempt >= self.max_retries:
                        raise
                except (httpx.RequestError, ValueError) as exc:
                    last_error = exc
                    logger.warning(
                        'Сетевой или JSON-сбой Ozon API на %s (попытка %d): %s',
                        path,
                        attempt + 1,
                        type(exc).__name__,
                    )
                    if attempt < self.max_retries:
                        delay = self._compute_retry_delay(attempt)
                        time.sleep(delay)
                        continue
                    break

        raise OzonGatewayError(f'Не удалось выполнить запрос к Ozon API {path}: {last_error}')

    def get_category_tree(self, language: str = 'RU') -> List[OzonTreeNodeDTO]:
        """Запрашивает дерево категорий Ozon через /v1/description-category/tree."""
        raw = self._post('/v1/description-category/tree', {'language': language})
        try:
            return OzonTreeResponseDTO.model_validate(raw).result
        except ValidationError as exc:
            raise OzonGatewayError(f'Невалидная схема дерева категорий Ozon: {exc}') from exc

    def get_category_attributes(
        self,
        description_category_id: int,
        type_id: int,
        language: str = 'RU',
    ) -> List[OzonAttributeDTO]:
        """Запрашивает схему атрибутов категории через /v1/description-category/attribute."""
        raw = self._post(
            '/v1/description-category/attribute',
            {
                'description_category_id': description_category_id,
                'type_id': type_id,
                'language': language,
            },
        )
        try:
            return OzonAttributesResponseDTO.model_validate(raw).result
        except ValidationError as exc:
            raise OzonGatewayError(f'Невалидная схема атрибутов категории Ozon: {exc}') from exc

    def get_attribute_values(
        self,
        description_category_id: int,
        type_id: int,
        attribute_id: int,
        last_value_id: int = 0,
        limit: int = 100,
        language: str = 'RU',
    ) -> OzonDictionaryValuesResponseDTO:
        """Запрашивает страницу значений словаря через /v1/description-category/attribute/values."""
        raw = self._post(
            '/v1/description-category/attribute/values',
            {
                'description_category_id': description_category_id,
                'type_id': type_id,
                'attribute_id': attribute_id,
                'language': language,
                'last_value_id': last_value_id,
                'limit': limit,
            },
        )
        try:
            return OzonDictionaryValuesResponseDTO.model_validate(raw)
        except ValidationError as exc:
            raise OzonGatewayError(f'Невалидная схема значений словаря Ozon: {exc}') from exc

    def search_attribute_values(
        self,
        description_category_id: int,
        type_id: int,
        attribute_id: int,
        value: str,
        limit: int = 20,
    ) -> List[OzonDictionaryValueDTO]:
        """Ищет значения словаря на лету через /v1/description-category/attribute/values/search."""
        raw = self._post(
            '/v1/description-category/attribute/values/search',
            {
                'description_category_id': description_category_id,
                'type_id': type_id,
                'attribute_id': attribute_id,
                'value': value,
                'limit': limit,
            },
        )
        items = raw.get('result', [])
        if not isinstance(items, list):
            raise OzonGatewayError('Невалидный ответ поиска словаря Ozon (ожидался список result).')
        try:
            return [OzonDictionaryValueDTO.model_validate(item) for item in items]
        except ValidationError as exc:
            raise OzonGatewayError(f'Невалидный элемент результата поиска словаря Ozon: {exc}') from exc

    def import_products(self, items: List[Dict[str, Any]]) -> OzonImportResponseDTO:
        """Отправляет карточки в /v3/product/import и возвращает task_id."""
        raw = self._post('/v3/product/import', {'items': items})
        result = raw.get('result', raw)
        try:
            return OzonImportResponseDTO.model_validate(result)
        except ValidationError as exc:
            raise OzonGatewayError(f'Невалидный ответ /v3/product/import: {exc}') from exc

    def get_import_info(self, task_id: int) -> OzonImportInfoResponseDTO:
        """Запрашивает статус импорта в /v1/product/import/info."""
        raw = self._post('/v1/product/import/info', {'task_id': task_id})
        result = raw.get('result', raw)
        try:
            return OzonImportInfoResponseDTO.model_validate(result)
        except ValidationError as exc:
            raise OzonGatewayError(f'Невалидный ответ /v1/product/import/info: {exc}') from exc


class MockOzonClient(OzonGateway):
    """
    Локальный Mock-клиент Ozon Seller API на базе эталонных JSON-фикстур.

    Используется для офлайн-разработки, автотестов и безопасной демонстрации
    без расхода квот и без обращения к боевому кабинету селлера.
    """

    def __init__(self, fixtures_dir: Optional[Path] = None) -> None:
        """
        Загружает эталонные фикстуры Ozon из указанной директории.

        Args:
            fixtures_dir: Путь к каталогу с JSON-фикстурами (по умолчанию fixtures/ozon/).
        """
        self.fixtures_dir = Path(fixtures_dir or (Path(settings.FIXTURES_DIR) / 'ozon'))
        self._tree_cache: Optional[List[OzonTreeNodeDTO]] = None
        self._attributes_cache: Optional[Dict[Tuple[int, int], List[OzonAttributeDTO]]] = None
        self._dictionaries_cache: Optional[Dict[int, List[OzonDictionaryValueDTO]]] = None
        self._import_examples_cache: Optional[Dict[str, Any]] = None

    def _load_json(self, filename: str) -> Dict[str, Any]:
        """Читает и парсит JSON-файл из директории фикстур."""
        file_path = self.fixtures_dir / filename
        if not file_path.exists():
            raise OzonGatewayError(f'Не найдена эталонная фикстура Ozon: {file_path}')
        try:
            return json.loads(file_path.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError) as exc:
            raise OzonGatewayError(f'Ошибка чтения фикстуры {file_path}: {exc}') from exc

    def _load_attributes_map(self) -> Dict[Tuple[int, int], List[OzonAttributeDTO]]:
        """Загружает и индексирует все файлы attributes_*.json по паре (category_id, type_id)."""
        if self._attributes_cache is not None:
            return self._attributes_cache

        mapping: Dict[Tuple[int, int], List[OzonAttributeDTO]] = {}
        for attr_file in sorted(self.fixtures_dir.glob('attributes_*.json')):
            raw = json.loads(attr_file.read_text(encoding='utf-8'))
            parsed = OzonAttributesResponseDTO.model_validate(raw)
            if parsed.description_category_id is not None and parsed.type_id is not None:
                mapping[(parsed.description_category_id, parsed.type_id)] = parsed.result

        self._attributes_cache = mapping
        return mapping

    def _load_dictionaries_map(self) -> Dict[int, List[OzonDictionaryValueDTO]]:
        """Загружает и сортирует по ID все словари из dictionary_values_sample.json."""
        if self._dictionaries_cache is not None:
            return self._dictionaries_cache

        raw = self._load_json('dictionary_values_sample.json')
        dicts_raw = raw.get('dictionaries', {})
        mapping: Dict[int, List[OzonDictionaryValueDTO]] = {}

        for dict_id_str, dict_payload in dicts_raw.items():
            dict_id = int(dict_id_str)
            values = [
                OzonDictionaryValueDTO.model_validate(item)
                for item in dict_payload.get('result', [])
            ]
            # сортируем по id для предсказуемой постраничной выборки через last_value_id
            values.sort(key=lambda item: item.id)
            mapping[dict_id] = values

        self._dictionaries_cache = mapping
        return mapping

    def _load_import_examples(self) -> Dict[str, Any]:
        """Загружает эталонные примеры ответов импорта из import_response_examples.json."""
        if self._import_examples_cache is None:
            self._import_examples_cache = self._load_json('import_response_examples.json')
        return self._import_examples_cache

    def _find_dictionary_id(
        self,
        description_category_id: int,
        type_id: int,
        attribute_id: int,
    ) -> int:
        """Находит dictionary_id атрибута внутри схемы указанной категории."""
        attrs = self.get_category_attributes(description_category_id, type_id)
        for attr in attrs:
            if attr.id == attribute_id:
                return attr.dictionary_id
        return 0

    def get_category_tree(self, language: str = 'RU') -> List[OzonTreeNodeDTO]:
        """Возвращает дерево категорий из category_tree_subset.json."""
        if self._tree_cache is None:
            raw = self._load_json('category_tree_subset.json')
            self._tree_cache = OzonTreeResponseDTO.model_validate(raw).result
        return self._tree_cache

    def get_category_attributes(
        self,
        description_category_id: int,
        type_id: int,
        language: str = 'RU',
    ) -> List[OzonAttributeDTO]:
        """Возвращает атрибуты категории из соответствующего файла attributes_*.json."""
        mapping = self._load_attributes_map()
        return mapping.get((description_category_id, type_id), [])

    def get_attribute_values(
        self,
        description_category_id: int,
        type_id: int,
        attribute_id: int,
        last_value_id: int = 0,
        limit: int = 100,
        language: str = 'RU',
    ) -> OzonDictionaryValuesResponseDTO:
        """Эмулирует постраничную выдачу значений словаря по курсору last_value_id."""
        dictionary_id = self._find_dictionary_id(description_category_id, type_id, attribute_id)
        if dictionary_id <= 0:
            return OzonDictionaryValuesResponseDTO(result=[], has_next=False)

        all_values = self._load_dictionaries_map().get(dictionary_id, [])
        filtered = [item for item in all_values if item.id > last_value_id]
        page = filtered[:limit]
        has_next = len(filtered) > limit
        return OzonDictionaryValuesResponseDTO(result=page, has_next=has_next)

    def search_attribute_values(
        self,
        description_category_id: int,
        type_id: int,
        attribute_id: int,
        value: str,
        limit: int = 20,
    ) -> List[OzonDictionaryValueDTO]:
        """Эмулирует поиск значений словаря по подстроке без учета регистра."""
        dictionary_id = self._find_dictionary_id(description_category_id, type_id, attribute_id)
        if dictionary_id <= 0:
            return []

        all_values = self._load_dictionaries_map().get(dictionary_id, [])
        needle = (value or '').strip().lower()
        if not needle:
            return all_values[:limit]

        matched = [item for item in all_values if needle in item.value.lower()]
        return matched[:limit]

    def import_products(self, items: List[Dict[str, Any]]) -> OzonImportResponseDTO:
        """
        Базово валидирует структуру payload через Pydantic и возвращает эталонный task_id.

        Raises:
            OzonValidationError: Если переданные товары нарушают базовый контракт /v3/product/import.
        """
        try:
            OzonProductImportRequestDTO.model_validate({'items': items})
        except ValidationError as exc:
            raise OzonValidationError(f'Ошибка валидации payload /v3/product/import: {exc}') from exc

        examples = self._load_import_examples()
        return OzonImportResponseDTO.model_validate(examples['import_response']['result'])

    def get_import_info(self, task_id: int) -> OzonImportInfoResponseDTO:
        """
        Возвращает эталонный шаблон статуса импорта из import_response_examples.json.

        Для удобного тестирования обоих исходов при `task_id == 0` возвращает пример failed.
        """
        examples = self._load_import_examples()
        key = 'import_info_failed' if task_id == 0 else 'import_info_imported'
        return OzonImportInfoResponseDTO.model_validate(examples[key]['result'])


def get_ozon_gateway(
    *,
    use_mock: Optional[bool] = None,
    client_id: Optional[str] = None,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
) -> OzonGateway:
    """
    Фабрика выбора реализации шлюза OzonGateway (Mock или Real).

    Args:
        use_mock: Явный флаг режима. Если None, берется из settings.OZON_USE_MOCK.
        client_id: Необязательное переопределение Client-Id для конкретного селлера.
        api_key: Необязательное переопределение Api-Key для конкретного селлера.
        base_url: Необязательное переопределение хоста API.

    Returns:
        OzonGateway: Экземпляр MockOzonClient или RealOzonClient.
    """
    mock_enabled = getattr(settings, 'OZON_USE_MOCK', True) if use_mock is None else use_mock
    if mock_enabled:
        return MockOzonClient()
    return RealOzonClient(client_id=client_id, api_key=api_key, base_url=base_url)
