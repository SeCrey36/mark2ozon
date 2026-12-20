"""HTTP-клиент для обращения к API проверки маркировки «Честный ЗНАК» (ProverkaCheka)."""

import logging
import time
from typing import Any, BinaryIO, Dict, Optional, Tuple, Union

import httpx
from django.conf import settings

logger = logging.getLogger(__name__)


class CrptClientError(Exception):
    """Исключение при транспортной ошибке или некорректной конфигурации API ЧЗ."""


class ProverkaChekaClient:
    """
    Клиент для взаимодействия с эндпоинтом proverkacheka.com/api/v1/crpt/get.

    Поддерживает три способа идентификации кода: сырая строка `dmraw`,
    пара `gtin + sernum` и загрузка фото кода `imageFile`, а также
    повторные попытки (retry) при временных сетевых сбоях и ошибках 5xx.
    """

    def __init__(
        self,
        api_url: Optional[str] = None,
        token: Optional[str] = None,
        timeout: float = 15.0,
        max_retries: int = 2,
    ) -> None:
        """
        Инициализирует клиент с настройками из аргументов или Django settings.

        Args:
            api_url: URL API сервиса проверки маркировки.
            token: Секретный токен доступа (не логируется и не попадает в ошибки).
            timeout: Таймаут одного HTTP-запроса в секундах.
            max_retries: Количество повторных попыток при сетевом сбое или 5xx.
        """
        self.api_url = (api_url or getattr(settings, 'PROVERKACHEKA_API_URL', '')).strip()
        self.token = (token if token is not None else getattr(settings, 'PROVERKACHEKA_API_TOKEN', '')).strip()
        self.timeout = timeout
        self.max_retries = max_retries

    def _prepare_image_tuple(
        self,
        image_file: Union[BinaryIO, Tuple[str, bytes, str]],
    ) -> Tuple[str, bytes, str]:
        """
        Преобразует загруженный файл Django или кортеж в формат для multipart/form-data.

        Args:
            image_file: Объект UploadedFile / файловый поток либо кортеж (имя, байты, mime).

        Returns:
            Tuple[str, bytes, str]: Кортеж для передачи в httpx files={'imageFile': ...}.
        """
        if isinstance(image_file, tuple) and len(image_file) >= 2:
            filename = str(image_file[0] or 'datamatrix.jpg')
            content = image_file[1]
            content_type = str(image_file[2]) if len(image_file) > 2 else 'image/jpeg'
            return (filename, content, content_type)

        # Читаем байты из Django UploadedFile и возвращаем курсор в начало при наличии seek()
        if hasattr(image_file, 'seek'):
            image_file.seek(0)
        raw_bytes = image_file.read()
        if hasattr(image_file, 'seek'):
            image_file.seek(0)

        filename = getattr(image_file, 'name', 'datamatrix.jpg') or 'datamatrix.jpg'
        content_type = getattr(image_file, 'content_type', 'image/jpeg') or 'image/jpeg'
        return (filename, raw_bytes, content_type)

    def fetch(
        self,
        *,
        dmraw: Optional[str] = None,
        gtin: Optional[str] = None,
        sernum: Optional[str] = None,
        image_file: Optional[Union[BinaryIO, Tuple[str, bytes, str]]] = None,
    ) -> Dict[str, Any]:
        """
        Отправляет запрос в API «Честного ЗНАКа» и возвращает JSON-ответ.

        Args:
            dmraw: Сырая строка DataMatrix (приоритетный текстовый способ).
            gtin: 14-значный GTIN товара для ручного ввода.
            sernum: Серийный номер упаковки для ручного ввода.
            image_file: Изображение DataMatrix-кода (загружается как multipart).

        Returns:
            Dict[str, Any]: Распарсенный JSON-ответ внешнего сервиса.

        Raises:
            CrptClientError: При отсутствии токена, неверных аргументах,
                сетевой ошибке или не-200 HTTP-ответе после всех попыток.
        """
        if not self.api_url:
            raise CrptClientError('Не задан URL API маркировки (PROVERKACHEKA_API_URL).')
        if not self.token:
            raise CrptClientError('Не задан токен доступа к API маркировки (PROVERKACHEKA_API_TOKEN).')

        form_data: Dict[str, str] = {'token': self.token}
        files_payload = None

        if image_file is not None:
            # Режим 4: распознавание DataMatrix на стороне API по загруженной картинке
            files_payload = {'imageFile': self._prepare_image_tuple(image_file)}
            mode_label = 'image_file'
        elif dmraw:
            # Режим 2: передача сырой строки DataMatrix
            form_data['dmraw'] = dmraw
            mode_label = 'dmraw'
        elif gtin and sernum:
            # Режим 1: передача пары GTIN и серийного номера
            form_data['gtin'] = gtin
            form_data['sernum'] = sernum
            mode_label = 'gtin+sernum'
        else:
            raise CrptClientError('Нужно передать dmraw, пару gtin+sernum или image_file.')

        last_error: Optional[Exception] = None

        # Выполняем запрос с ретраями на сетевые сбои и временные ошибки 5xx
        for attempt in range(self.max_retries + 1):
            try:
                logger.info('Запрос к API ЧЗ (режим=%s, попытка=%d)', mode_label, attempt + 1)
                with httpx.Client(timeout=self.timeout) as client:
                    if files_payload is not None:
                        resp = client.post(self.api_url, data=form_data, files=files_payload)
                    else:
                        resp = client.post(self.api_url, data=form_data)

                if resp.status_code >= 500:
                    raise httpx.HTTPStatusError(
                        f'Сервер ЧЗ вернул HTTP {resp.status_code}',
                        request=resp.request,
                        response=resp,
                    )

                if resp.status_code != 200:
                    raise CrptClientError(f'API ЧЗ вернул статус HTTP {resp.status_code}')

                payload = resp.json()
                if not isinstance(payload, dict):
                    raise CrptClientError('API ЧЗ вернул некорректный формат JSON (ожидался объект).')
                return payload

            except CrptClientError:
                raise
            except (httpx.RequestError, httpx.HTTPStatusError, ValueError) as exc:
                last_error = exc
                logger.warning('Сбой запроса к API ЧЗ (попытка %d): %s', attempt + 1, exc)
                if attempt < self.max_retries:
                    time.sleep(0.4 * (attempt + 1))

        raise CrptClientError(f'Не удалось получить ответ от API ЧЗ: {last_error}')
