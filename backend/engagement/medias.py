"""Contrôle des fichiers téléversés et nettoyage du texte mis en forme.

Objectif : qu'un indicateur « Image » contienne bien une image, qu'un module
« Vidéo » contienne bien une vidéo lisible par les navigateurs, etc. Le type est
vérifié à la fois sur l'extension et sur le type MIME annoncé, et la taille est
plafonnée pour rester compatible avec l'hébergement.
"""

from html import escape
from html.parser import HTMLParser
from pathlib import Path

from rest_framework import serializers

MO = 1024 * 1024

# Formats lisibles nativement par les navigateurs (pas de .avi / .mkv / .wmv).
FORMATS = {
    'IMAGE': {
        'extensions': {'.jpg', '.jpeg', '.png', '.webp', '.gif'},
        'mime': ('image/',),
        'max': 10 * MO,
        'libelle': 'une image JPG, PNG, WebP ou GIF',
    },
    'VIDEO': {
        'extensions': {'.mp4', '.webm', '.mov', '.m4v'},
        'mime': ('video/',),
        'max': 80 * MO,
        'libelle': 'une vidéo MP4, WebM ou MOV',
    },
    'PDF': {
        'extensions': {'.pdf'},
        'mime': ('application/pdf',),
        'max': 20 * MO,
        'libelle': 'un document PDF',
    },
}


def valider_fichier(fichier, type_attendu, champ='fichier'):
    """Lève une ValidationError si le fichier ne correspond pas au type attendu."""
    regle = FORMATS[type_attendu]
    extension = Path(fichier.name or '').suffix.lower()
    mime = (getattr(fichier, 'content_type', '') or '').lower()
    if extension not in regle['extensions']:
        raise serializers.ValidationError(
            {champ: f'Format non accepté : ajoutez {regle["libelle"]}.'}
        )
    # Certains navigateurs envoient application/octet-stream : l'extension fait alors foi.
    if mime and mime != 'application/octet-stream' and not mime.startswith(regle['mime']):
        raise serializers.ValidationError(
            {champ: f'Le fichier envoyé n’est pas {regle["libelle"]}.'}
        )
    if fichier.size > regle['max']:
        raise serializers.ValidationError(
            {champ: f'Fichier trop lourd : {regle["max"] // MO} Mo maximum.'}
        )


# ---------------------------------------------------------------------------
# Texte mis en forme : liste blanche de balises
# ---------------------------------------------------------------------------
BALISES = {
    'p', 'br', 'strong', 'b', 'em', 'i', 'u', 's', 'h2', 'h3', 'ul', 'ol', 'li',
    'blockquote', 'a', 'hr',
}
BALISES_VIDES = {'br', 'hr'}


class _Nettoyeur(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.sortie = []
        self.ignore = 0  # profondeur dans <script>/<style>

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.ignore += 1
            return
        if self.ignore or tag not in BALISES:
            return
        if tag == 'a':
            href = dict(attrs).get('href') or ''
            if not href.lower().startswith(('http://', 'https://', 'mailto:')):
                self.sortie.append('<a>')
                return
            self.sortie.append(
                f'<a href="{escape(href, quote=True)}" target="_blank" rel="noopener noreferrer">'
            )
            return
        self.sortie.append(f'<{tag}>')

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.ignore = max(0, self.ignore - 1)
            return
        if self.ignore or tag not in BALISES or tag in BALISES_VIDES:
            return
        self.sortie.append(f'</{tag}>')

    def handle_data(self, data):
        if not self.ignore:
            self.sortie.append(escape(data, quote=False))


def nettoyer_html(html):
    """Ne conserve que la mise en forme simple (titres, gras, listes, liens…)."""
    if not html:
        return ''
    parser = _Nettoyeur()
    parser.feed(html)
    parser.close()
    return ''.join(parser.sortie).strip()
