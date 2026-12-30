"""Guide d'utilisation d'AgriBoussole transmis à Boussole.

Boussole ne connaît l'interface que par ce texte : sans lui, elle inventerait
des menus. Chaque rôle reçoit la partie commune et sa propre partie, pour
limiter les tokens envoyés à Groq.

À METTRE À JOUR à chaque ajout, renommage ou suppression d'écran ou de menu
(libellés repris de ``agriboussolefrontend/src/components/layout/``).
"""

from __future__ import annotations

__all__ = ["platform_guide"]

COMMON_GUIDE = """- AgriBoussole est une application web installable sur téléphone comme une application (PWA), depuis le menu du navigateur.
- Langue : bouton globe en haut de l'écran (français, anglais, fon, wolof, diola). Le changement est immédiat.
- Annuaire des structures (accessible sans compte) : recherche (nom, ville, service, besoin) et filtres Pays, Ville, Typologie, Public cible et Stade. Chaque fiche présente la structure et ses contacts.
- Inscription : « Créer mon profil » pour un entrepreneur ; « Devenir une SAEI » pour une structure d'accompagnement. Connexion : bouton « Connexion » (adresse e-mail + mot de passe).
- Mot de passe oublié : il n'y a pas encore de réinitialisation automatique ; il faut contacter l'administration de la plateforme.
- Profil : menu du compte (avatar en haut à droite) → « Mon profil » pour modifier ses informations et sa photo.
- Messagerie : icône bulle en haut de l'écran ; les conversations sont actualisées automatiquement."""

ROLE_GUIDES: dict[str, str] = {
    "ENTREPRENEUR": """Menu en haut de l'écran : Offres, Formations, Indicateurs, Messages, Boussole IA ; le menu du compte donne accès à « Ma phase », « Mon profil » et à l'Annuaire.
- Ma phase : quiz de 7 questions qui détermine la phase de maturité du projet (score sur 21) et propose des structures recommandées selon le pays, la ville et la phase. Bouton « Refaire le quiz » pour le recommencer.
- Offres : programmes publiés par les SAEI ; bouton « Postuler à une offre ». Le suivi des réponses se fait dans « Mes candidatures » (statut mis à jour par la SAEI).
- Formations : onglet « Catalogue » (recherche, interrupteur « Adaptées à ma phase ») et onglet « Mes formations ». Il faut s'inscrire pour ouvrir les modules ; chaque module se marque « terminé » et une barre indique la progression.
- Indicateurs : publications des SAEI (textes, images, vidéos) ; on peut aimer et commenter.
- Contacter une structure : depuis sa fiche dans l'Annuaire, « Contacter via la plateforme » (demande d'insertion, crée une conversation et prévient la structure par e-mail) ou « Contacter sur WhatsApp » si un numéro est renseigné.
- Messages : conversations avec les SAEI ; « Évaluer l'équipe SAEI » permet de noter une structure sur 5 étoiles.""",
    "SAEI": """Avant la première connexion, la demande d'accréditation (formulaire « Devenir une SAEI », justificatif facultatif) doit être validée par un administrateur ; la connexion est refusée tant que la demande est en attente.
Menu latéral (repliable) :
- Pilotage : « Mon espace » (chiffres clés et actions rapides), « Entrepreneurs » (profils, phase, bouton « Envoyer la notification » pour un message personnel), « Mes offres » (« Créer une offre », puis traitement des « Candidatures reçues »), « Formations », « Indicateurs » (publier un texte, une image ou une vidéo dans le fil vu par les entrepreneurs).
- Formations : créer une formation (titre, phase visée, filière, image), lui ajouter des modules (texte, lien vidéo YouTube, fichier), les réordonner, puis « Publier » (au moins un module requis). La liste des inscrits montre la progression de chacun ; la SAEI reçoit un e-mail à chaque inscription.
- Équipe & échanges : « Mon équipe » (membres, « Nouvelle tâche ou formation », évaluations reçues), « Notifications » (icône cloche), « Messagerie ».
- Outils : « Studio de contenu » (créer un visuel : modèle Annonce, Chiffre clé, Témoignage ou Événement ; format carré, portrait, story ou bannière ; couleurs, photo de fond, logo ; puis « Télécharger (PNG) » ou « Publier dans le fil »), « Boussole IA ».
- Compte : « Mon profil » (logo, site web, téléphone et e-mail de la structure).""",
    "ADMIN": """Menu latéral :
- Tableau de bord : filtres pays, typologie, source et période ; chiffres clés, indicateurs d'impact (femmes, jeunes, quiz complétés, entrepreneurs accompagnés et formés), tableau par pays, activité et journal.
- Demandes SAEI : approuver ou rejeter une demande, ouvrir le justificatif, supprimer un compte SAEI (avec option de retirer la fiche de l'annuaire).
- Utilisateurs : activer ou désactiver un compte. Administrateurs : ajouter ou retirer un administrateur.
- Statistiques, Import / export Excel et Paramètres et journal sont encore en préparation.""",
}


def platform_guide(role: str | None) -> str:
    """Retourne le guide d'utilisation adapté au rôle de l'utilisateur.

    Args:
        role: ``ENTREPRENEUR``, ``SAEI`` ou ``ADMIN`` ; l'entrepreneur par défaut.

    Returns:
        La partie commune suivie de la partie propre au rôle.
    """
    key = (role or "").strip().upper()
    return f"{COMMON_GUIDE}\n{ROLE_GUIDES.get(key, ROLE_GUIDES['ENTREPRENEUR'])}"
