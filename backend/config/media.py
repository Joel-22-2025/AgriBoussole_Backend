"""Diffusion des fichiers médias quand ils sont stockés sur le disque du serveur.

Contrairement à ``django.views.static.serve``, cette vue gère les requêtes
HTTP *Range* (réponse 206) : indispensable pour lire une vidéo sur Safari / iOS
et pour se déplacer dans une vidéo sur tous les navigateurs.
"""

import mimetypes
import os
import re
from pathlib import Path

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse, StreamingHttpResponse
from django.utils._os import safe_join
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.http import require_http_methods

RANGE_RE = re.compile(r'bytes=(\d*)-(\d*)$')
CHUNK = 64 * 1024

mimetypes.add_type('video/mp4', '.mp4')
mimetypes.add_type('video/mp4', '.m4v')
mimetypes.add_type('video/webm', '.webm')
mimetypes.add_type('video/quicktime', '.mov')
mimetypes.add_type('image/webp', '.webp')


def _iter_file(path, start, length):
    with open(path, 'rb') as handle:
        handle.seek(start)
        remaining = length
        while remaining > 0:
            data = handle.read(min(CHUNK, remaining))
            if not data:
                break
            remaining -= len(data)
            yield data


# Les PDF sont affichés dans un <object> par le frontend (autre origine) :
# X-Frame-Options: DENY bloquerait l'aperçu. Un média n'est pas une page
# interactive, il n'y a donc pas de risque de clickjacking.
@xframe_options_exempt
@require_http_methods(['GET', 'HEAD'])
def serve_media(request, path):
    try:
        full_path = Path(safe_join(settings.MEDIA_ROOT, path))
    except Exception as exc:  # chemin sortant de MEDIA_ROOT
        raise Http404() from exc
    if not full_path.is_file():
        raise Http404('Fichier introuvable.')

    size = full_path.stat().st_size
    content_type = mimetypes.guess_type(full_path.name)[0] or 'application/octet-stream'
    match = RANGE_RE.match(request.headers.get('Range', '').strip())

    if match and (match.group(1) or match.group(2)):
        first, last = match.groups()
        if first:
            start = int(first)
            end = int(last) if last else size - 1
        else:  # suffixe : les N derniers octets
            start = max(0, size - int(last))
            end = size - 1
        end = min(end, size - 1)
        if start > end or start >= size:
            response = HttpResponse(status=416)
            response['Content-Range'] = f'bytes */{size}'
            return response
        length = end - start + 1
        response = StreamingHttpResponse(
            _iter_file(full_path, start, length) if request.method == 'GET' else iter(()),
            status=206,
            content_type=content_type,
        )
        response['Content-Range'] = f'bytes {start}-{end}/{size}'
        response['Content-Length'] = str(length)
    else:
        response = FileResponse(open(full_path, 'rb'), content_type=content_type)
        response['Content-Length'] = str(size)

    response['Accept-Ranges'] = 'bytes'
    response['Cache-Control'] = 'public, max-age=86400'
    # Les PDF s'ouvrent dans le lecteur du navigateur plutôt que d'être téléchargés.
    response['Content-Disposition'] = f'inline; filename="{os.path.basename(full_path)}"'
    return response
