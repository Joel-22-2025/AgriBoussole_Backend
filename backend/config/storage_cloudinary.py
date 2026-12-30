"""Stockage des médias sur Cloudinary (activé si la variable CLOUDINARY_URL existe).

Pourquoi : le disque d'un service Render gratuit est effacé à chaque
redéploiement ou mise en veille ; les images, vidéos et PDF téléversés
disparaîtraient. Cloudinary conserve les fichiers et les diffuse via un CDN
(avec la lecture progressive des vidéos).

Le nom enregistré en base reste court (< 100 caractères) :
``cld/<resource_type>/<public_id>``. Les PDF et documents sont envoyés en
ressource « raw » (la diffusion des PDF « image » est bloquée par défaut sur les
comptes gratuits).
"""

import uuid
from pathlib import Path

from django.core.files.storage import Storage
from django.utils.deconstruct import deconstructible

IMAGES = {'.jpg', '.jpeg', '.png', '.webp', '.gif'}
VIDEOS = {'.mp4', '.webm', '.mov', '.m4v', '.ogg'}
PREFIX = 'cld/'


def resource_type_for(name):
    extension = Path(name).suffix.lower()
    if extension in IMAGES:
        return 'image'
    if extension in VIDEOS:
        return 'video'
    return 'raw'


@deconstructible
class CloudinaryMediaStorage(Storage):
    def __init__(self, folder='agriboussole'):
        self.folder = folder

    @staticmethod
    def _sdk():
        import cloudinary  # noqa: F401  (configuré par CLOUDINARY_URL)
        import cloudinary.uploader

        return cloudinary

    def _parse(self, name):
        if not name.startswith(PREFIX):
            raise ValueError(f'Nom Cloudinary invalide : {name}')
        resource_type, public_id = name[len(PREFIX):].split('/', 1)
        return resource_type, public_id

    def _save(self, name, content):
        cloudinary = self._sdk()
        extension = Path(name).suffix.lower()
        resource_type = resource_type_for(name)
        dossier = str(Path(name).parent).replace('\\', '/').strip('./')
        base = f'{self.folder}/{dossier}/{uuid.uuid4().hex[:16]}'
        # Pour « raw », l'extension fait partie de l'identifiant public.
        public_id = f'{base}{extension}' if resource_type == 'raw' else base
        content.seek(0)
        options = {'public_id': public_id, 'resource_type': resource_type, 'overwrite': False}
        if resource_type == 'video':
            cloudinary.uploader.upload_large(content, chunk_size=6 * 1024 * 1024, **options)
        else:
            cloudinary.uploader.upload(content, **options)
        stored_id = public_id if resource_type == 'raw' else f'{public_id}{extension}'
        return f'{PREFIX}{resource_type}/{stored_id}'

    def url(self, name):
        cloudinary = self._sdk()
        resource_type, stored_id = self._parse(name)
        cloud_name = cloudinary.config().cloud_name
        return f'https://res.cloudinary.com/{cloud_name}/{resource_type}/upload/{stored_id}'

    def delete(self, name):
        if not name or not name.startswith(PREFIX):
            return
        cloudinary = self._sdk()
        resource_type, stored_id = self._parse(name)
        public_id = stored_id if resource_type == 'raw' else str(Path(stored_id).with_suffix(''))
        cloudinary.uploader.destroy(public_id, resource_type=resource_type, invalidate=True)

    def exists(self, name):
        return False  # chaque fichier reçoit un identifiant unique

    def size(self, name):
        return 0

    def get_available_name(self, name, max_length=None):
        return name
