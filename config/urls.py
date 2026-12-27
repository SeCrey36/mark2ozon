"""Корневая маршрутизация URL проекта Mark2Ozon."""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularRedocView,
    SpectacularSwaggerView,
)
from .views import HealthCheckView

urlpatterns = [
    # Административная панель Django
    path('admin/', admin.site.urls),
    path('api-auth/', include('rest_framework.urls')),

    # Системная проверка работоспособности и режима работы (mock/live)
    path('api/v1/health/', HealthCheckView.as_view(), name='health-check'),

    # Маршруты предметных модулей API v1
    path('api/v1/accounts/', include('apps.accounts.urls')),
    path('api/v1/marking/', include('apps.marking.urls')),
    path('api/v1/ozon/', include('apps.ozon.urls')),
    path('api/v1/normalizer/', include('apps.normalizer.urls')),
    path('api/v1/cards/', include('apps.cards.urls')),

    # Интерактивная документация OpenAPI 3 / Swagger / ReDoc
    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
    path('api/docs/', SpectacularSwaggerView.as_view(url_name='schema'), name='swagger-ui'),
    path('api/redoc/', SpectacularRedocView.as_view(url_name='schema'), name='redoc'),
]

# В режиме разработки раздаем загруженные медиафайлы средствами Django
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
