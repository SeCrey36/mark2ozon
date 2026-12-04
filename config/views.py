"""Системные представления (views) корневого уровня проекта Mark2Ozon."""

from django.conf import settings
from drf_spectacular.utils import extend_schema
from rest_framework import permissions, response, serializers, status, views


class HealthCheckResponseSerializer(serializers.Serializer):
    """Сериализатор ответа проверки состояния бэкенда и внешних интеграций."""

    status = serializers.CharField(help_text="Общий статус работоспособности API")
    ozon_mode = serializers.ChoiceField(
        choices=['mock', 'live'],
        help_text="Текущий режим работы шлюза Ozon Seller API",
    )
    crpt_configured = serializers.BooleanField(
        help_text="Признак наличия токена API «Честный ЗНАК» в окружении",
    )
    llm_configured = serializers.BooleanField(
        help_text="Признак наличия ключа LLM-провайдера в окружении",
    )


class HealthCheckView(views.APIView):
    """
    Эндпоинт проверки состояния сервиса (Health Check).

    Возвращает статус доступности API, текущий режим интеграции с Ozon
    (mock/live) и флаги конфигурации внешних сервисов без раскрытия секретов.
    """

    permission_classes = [permissions.AllowAny]

    @extend_schema(
        responses={200: HealthCheckResponseSerializer},
        summary="Проверка состояния сервиса и режима интеграций",
        tags=["System"],
    )
    def get(self, request):
        """
        Обрабатывает GET-запрос проверки состояния системы.

        Args:
            request: Входящий HTTP-запрос DRF.

        Returns:
            Response: JSON-объект со статусом сервиса и флагами конфигурации.
        """
        # Определяем режим работы с Ozon: mock при включенном флаге или отсутствии ключей
        is_mock = bool(
            getattr(settings, 'OZON_USE_MOCK', True)
            or not getattr(settings, 'OZON_CLIENT_ID', '')
            or not getattr(settings, 'OZON_API_KEY', '')
        )

        payload = {
            'status': 'ok',
            'ozon_mode': 'mock' if is_mock else 'live',
            'crpt_configured': bool(getattr(settings, 'PROVERKACHEKA_API_TOKEN', '')),
            'llm_configured': bool(getattr(settings, 'LLM_API_KEY', '')),
        }
        return response.Response(payload, status=status.HTTP_200_OK)
