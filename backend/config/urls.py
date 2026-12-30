from django.conf import settings
from django.contrib import admin
from django.urls import include, path, re_path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/auth/', include('accounts.urls')),
    path('api/admin/', include('accounts.admin_urls')),
    path('api/', include('structures.urls')),
    path('api/engagement/', include('engagement.urls')),
    path('api/ai/', include('ai.urls')),
    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
    path('api/docs/', SpectacularSwaggerView.as_view(url_name='schema'), name='docs'),
]

from config.media import serve_media  # noqa: E402

if settings.SERVE_MEDIA:
    # Diffusion des médias stockés sur disque (y compris en production), avec
    # prise en charge des requêtes Range pour la lecture des vidéos.
    urlpatterns += [re_path(r'^media/(?P<path>.+)$', serve_media, name='media')]
