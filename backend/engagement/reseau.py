"""Réseau AgriBoussole : mises en relation, groupes et discussions.

Règles :
- un entrepreneur voit les autres entrepreneurs, leur envoie une invitation ;
  une fois acceptée, ils peuvent discuter en privé ;
- un entrepreneur crée des groupes (ouverts ou sur invitation), y invite ses
  pairs ; un groupe ouvert peut être rejoint librement par tout entrepreneur ;
- une SAEI approuvée voit les autres SAEI de son pays et leur écrit directement.
"""

from django.db import transaction
from django.db.models import Count, Max, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import Role, Status, User
from accounts.permissions import IsEntrepreneur
from .models import (
    Discussion,
    InscriptionFormation,
    Invitation,
    MessageDiscussion,
    Participation,
)


# ---------------------------------------------------------------------------
# Outils
# ---------------------------------------------------------------------------
def _nom(user):
    if user.role == Role.SAEI:
        saei = getattr(user, 'saei_profile', None)
        if saei is not None:
            if saei.structure_id and saei.structure:
                return saei.structure.nom
            return saei.nom_structure_demandee
    return ' '.join([user.first_name, user.last_name]).strip() or user.email.split('@')[0]


def _pays(user):
    profil = getattr(user, 'saei_profile', None) if user.role == Role.SAEI else getattr(
        user, 'entrepreneur_profile', None
    )
    return getattr(profil, 'pays', '')


def _photo(user, request):
    if user.role == Role.SAEI:
        saei = getattr(user, 'saei_profile', None)
        logo = saei.structure.logo if saei and saei.structure_id and saei.structure else None
        fichier = logo
    else:
        profil = getattr(user, 'entrepreneur_profile', None)
        fichier = profil.photo_profil if profil else None
    if not fichier:
        return None
    try:
        url = fichier.url
    except ValueError:
        return None
    return request.build_absolute_uri(url) if request and url.startswith('/') else url


def personne(user, request=None):
    """Représentation publique et minimale d'un utilisateur (pas d'email)."""
    data = {
        'id': user.id,
        'nom': _nom(user),
        'role': user.role,
        'pays': _pays(user),
        'photo': _photo(user, request),
    }
    if user.role == Role.ENTREPRENEUR:
        profil = getattr(user, 'entrepreneur_profile', None)
        data.update(
            {
                'ville': getattr(profil, 'ville', ''),
                'filiere': getattr(profil, 'filiere', ''),
                'phase': getattr(profil, 'phase', None),
            }
        )
    elif user.role == Role.SAEI:
        saei = getattr(user, 'saei_profile', None)
        data.update({'ville': getattr(saei, 'ville', ''), 'filiere': '', 'phase': None})
    return data


def sont_contacts(a, b):
    return Invitation.objects.filter(
        Q(emetteur=a, destinataire=b) | Q(emetteur=b, destinataire=a),
        type=Invitation.Type.CONTACT,
        statut=Invitation.Statut.ACCEPTEE,
    ).exists()


def peut_discuter(a, b):
    """Deux personnes peuvent-elles ouvrir une discussion directe ?"""
    if a == b or not b.is_active:
        return False
    if a.role == Role.SAEI and b.role == Role.SAEI:
        return (
            a.status == Status.APPROVED
            and b.status == Status.APPROVED
            and _pays(a)
            and _pays(a) == _pays(b)
        )
    if a.role == Role.ENTREPRENEUR and b.role == Role.ENTREPRENEUR:
        return sont_contacts(a, b)
    return False


def discussion_directe(a, b):
    """Retrouve ou crée la discussion directe entre deux personnes."""
    existante = (
        Discussion.objects.filter(type=Discussion.Type.DIRECTE, participations__user=a)
        .filter(participations__user=b)
        .first()
    )
    if existante:
        return existante
    with transaction.atomic():
        discussion = Discussion.objects.create(type=Discussion.Type.DIRECTE, createur=a)
        Participation.objects.create(discussion=discussion, user=a)
        Participation.objects.create(discussion=discussion, user=b)
    return discussion


def _participation(discussion, user):
    participation = discussion.participations.filter(user=user).first()
    if participation is None:
        raise PermissionDenied('Vous ne participez pas à cette discussion.')
    return participation


def _est_saei_approuvee(user):
    return user.role == Role.SAEI and user.status == Status.APPROVED


def _verifier_acces_reseau(user):
    if user.role == Role.ENTREPRENEUR or _est_saei_approuvee(user):
        return
    raise PermissionDenied('Le réseau est réservé aux entrepreneurs et aux SAEI validées.')


class ReseauPagination(PageNumberPagination):
    page_size = 24
    page_size_query_param = 'page_size'
    max_page_size = 100


# ---------------------------------------------------------------------------
# Sérialiseurs
# ---------------------------------------------------------------------------
class MessageDiscussionSerializer(serializers.ModelSerializer):
    sender_id = serializers.IntegerField(source='sender.id', read_only=True)
    sender_nom = serializers.SerializerMethodField()
    est_moi = serializers.SerializerMethodField()

    class Meta:
        model = MessageDiscussion
        fields = ['id', 'sender_id', 'sender_nom', 'est_moi', 'content', 'created_at']
        read_only_fields = ['created_at']

    def get_sender_nom(self, obj):
        return _nom(obj.sender)

    def get_est_moi(self, obj):
        request = self.context.get('request')
        return bool(request and obj.sender_id == request.user.id)


def serialiser_discussion(discussion, user, request):
    participations = list(discussion.participations.select_related('user'))
    moi = next((p for p in participations if p.user_id == user.id), None)
    dernier = discussion.messages.order_by('-created_at').select_related('sender').first()
    non_lus = discussion.messages.exclude(sender=user)
    if moi and moi.lu_jusqua:
        non_lus = non_lus.filter(created_at__gt=moi.lu_jusqua)
    autres = [p.user for p in participations if p.user_id != user.id]
    if discussion.type == Discussion.Type.DIRECTE:
        titre = _nom(autres[0]) if autres else 'Discussion'
    else:
        titre = discussion.nom
    return {
        'id': discussion.id,
        'type': discussion.type,
        'titre': titre,
        'nom': discussion.nom,
        'description': discussion.description,
        'est_ouvert': discussion.est_ouvert,
        'est_admin': bool(moi and moi.est_admin),
        'est_membre': moi is not None,
        'membres_count': len(participations),
        'interlocuteur': personne(autres[0], request) if discussion.type == Discussion.Type.DIRECTE and autres else None,
        'membres': [personne(p.user, request) for p in participations][:50],
        'dernier_message': MessageDiscussionSerializer(dernier, context={'request': request}).data
        if dernier
        else None,
        'non_lus': non_lus.count() if moi else 0,
        'updated_at': discussion.updated_at,
        'created_at': discussion.created_at,
    }


def serialiser_invitation(invitation, request):
    return {
        'id': invitation.id,
        'type': invitation.type,
        'statut': invitation.statut,
        'message': invitation.message,
        'emetteur': personne(invitation.emetteur, request),
        'destinataire': personne(invitation.destinataire, request),
        'groupe': {'id': invitation.groupe_id, 'nom': invitation.groupe.nom} if invitation.groupe_id else None,
        'created_at': invitation.created_at,
        'repondu_le': invitation.repondu_le,
    }


# ---------------------------------------------------------------------------
# Annuaire
# ---------------------------------------------------------------------------
class AnnuaireView(APIView):
    """Entrepreneur : les autres entrepreneurs. SAEI : les SAEI de son pays."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        _verifier_acces_reseau(user)
        search = request.query_params.get('search', '').strip()

        if user.role == Role.SAEI:
            pays = _pays(user)
            queryset = (
                User.objects.filter(role=Role.SAEI, status=Status.APPROVED, is_active=True)
                .filter(saei_profile__pays=pays)
                .exclude(pk=user.pk)
                .select_related('saei_profile', 'saei_profile__structure')
            )
            if search:
                queryset = queryset.filter(
                    Q(saei_profile__nom_structure_demandee__icontains=search)
                    | Q(saei_profile__structure__nom__icontains=search)
                    | Q(saei_profile__ville__icontains=search)
                )
            queryset = queryset.order_by('saei_profile__nom_structure_demandee')
        else:
            queryset = (
                User.objects.filter(role=Role.ENTREPRENEUR, is_active=True)
                .exclude(pk=user.pk)
                .select_related('entrepreneur_profile')
            )
            if request.query_params.get('pays'):
                queryset = queryset.filter(entrepreneur_profile__pays=request.query_params['pays'])
            if search:
                queryset = queryset.filter(
                    Q(first_name__icontains=search)
                    | Q(last_name__icontains=search)
                    | Q(entrepreneur_profile__ville__icontains=search)
                    | Q(entrepreneur_profile__filiere__icontains=search)
                )
            queryset = queryset.order_by('-last_login', '-date_joined')

        paginator = ReseauPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)

        # Statut de relation pour chaque personne de la page.
        ids = [u.id for u in page]
        invitations = Invitation.objects.filter(type=Invitation.Type.CONTACT).filter(
            Q(emetteur=user, destinataire_id__in=ids) | Q(destinataire=user, emetteur_id__in=ids)
        ).exclude(statut=Invitation.Statut.REFUSEE)
        relation = {}
        for invitation in invitations:
            autre = invitation.destinataire_id if invitation.emetteur_id == user.id else invitation.emetteur_id
            if invitation.statut == Invitation.Statut.ACCEPTEE:
                relation[autre] = {'statut': 'CONTACT', 'invitation_id': invitation.id}
            elif autre not in relation:
                sens = 'ENVOYEE' if invitation.emetteur_id == user.id else 'RECUE'
                relation[autre] = {'statut': sens, 'invitation_id': invitation.id}

        resultats = []
        for autre in page:
            data = personne(autre, request)
            if user.role == Role.SAEI:
                data['relation'] = {'statut': 'CONTACT', 'invitation_id': None}
            else:
                data['relation'] = relation.get(autre.id, {'statut': 'AUCUNE', 'invitation_id': None})
            resultats.append(data)
        return paginator.get_paginated_response(resultats)


# ---------------------------------------------------------------------------
# Invitations
# ---------------------------------------------------------------------------
class InvitationListCreateView(APIView):
    permission_classes = [IsEntrepreneur]

    def get(self, request):
        queryset = (
            Invitation.objects.filter(Q(emetteur=request.user) | Q(destinataire=request.user))
            .select_related('emetteur', 'destinataire', 'groupe')
            .order_by('-created_at')[:200]
        )
        return Response([serialiser_invitation(i, request) for i in queryset])

    def post(self, request):
        user = request.user
        type_invitation = request.data.get('type') or Invitation.Type.CONTACT
        destinataire = get_object_or_404(
            User, pk=request.data.get('destinataire_id'), role=Role.ENTREPRENEUR, is_active=True
        )
        if destinataire == user:
            raise ValidationError({'destinataire_id': 'Vous ne pouvez pas vous inviter vous-même.'})
        message = (request.data.get('message') or '').strip()[:500]

        if type_invitation == Invitation.Type.CONTACT:
            if sont_contacts(user, destinataire):
                raise ValidationError({'destinataire_id': 'Vous êtes déjà en relation.'})
            # Invitation inverse en attente : on l'accepte directement.
            inverse = Invitation.objects.filter(
                emetteur=destinataire, destinataire=user,
                type=Invitation.Type.CONTACT, statut=Invitation.Statut.EN_ATTENTE,
            ).first()
            if inverse:
                inverse.statut = Invitation.Statut.ACCEPTEE
                inverse.repondu_le = timezone.now()
                inverse.save(update_fields=['statut', 'repondu_le'])
                discussion_directe(user, destinataire)
                return Response(serialiser_invitation(inverse, request), status=status.HTTP_200_OK)
            invitation, created = Invitation.objects.get_or_create(
                emetteur=user, destinataire=destinataire, type=Invitation.Type.CONTACT,
                statut=Invitation.Statut.EN_ATTENTE, defaults={'message': message},
            )
        elif type_invitation == Invitation.Type.GROUPE:
            groupe = get_object_or_404(Discussion, pk=request.data.get('groupe_id'), type=Discussion.Type.GROUPE)
            _participation(groupe, user)
            if groupe.participations.filter(user=destinataire).exists():
                raise ValidationError({'destinataire_id': 'Cette personne fait déjà partie du groupe.'})
            invitation, created = Invitation.objects.get_or_create(
                emetteur=user, destinataire=destinataire, type=Invitation.Type.GROUPE,
                groupe=groupe, statut=Invitation.Statut.EN_ATTENTE, defaults={'message': message},
            )
        else:
            raise ValidationError({'type': 'Type d’invitation inconnu.'})

        return Response(
            serialiser_invitation(invitation, request),
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class InvitationRepondreView(APIView):
    """POST {"accepter": true|false} par le destinataire ; DELETE pour annuler (émetteur)."""

    permission_classes = [IsEntrepreneur]

    def post(self, request, pk):
        invitation = get_object_or_404(
            Invitation, pk=pk, destinataire=request.user, statut=Invitation.Statut.EN_ATTENTE
        )
        accepter = request.data.get('accepter') in (True, 'true', '1', 1)
        invitation.statut = Invitation.Statut.ACCEPTEE if accepter else Invitation.Statut.REFUSEE
        invitation.repondu_le = timezone.now()
        invitation.save(update_fields=['statut', 'repondu_le'])
        discussion = None
        if accepter:
            if invitation.type == Invitation.Type.CONTACT:
                discussion = discussion_directe(invitation.emetteur, request.user)
            elif invitation.groupe_id:
                Participation.objects.get_or_create(discussion=invitation.groupe, user=request.user)
                discussion = invitation.groupe
        data = serialiser_invitation(invitation, request)
        data['discussion_id'] = discussion.id if discussion else None
        return Response(data)

    def delete(self, request, pk):
        invitation = get_object_or_404(
            Invitation, pk=pk, emetteur=request.user, statut=Invitation.Statut.EN_ATTENTE
        )
        invitation.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# Discussions et groupes
# ---------------------------------------------------------------------------
class DiscussionListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        _verifier_acces_reseau(request.user)
        queryset = (
            Discussion.objects.filter(participations__user=request.user)
            .annotate(dernier=Max('messages__created_at'))
            .order_by('-updated_at')
            .distinct()
        )
        if request.query_params.get('type') in Discussion.Type.values:
            queryset = queryset.filter(type=request.query_params['type'])
        return Response([serialiser_discussion(d, request.user, request) for d in queryset[:100]])


class DiscussionDirecteView(APIView):
    """Ouvre (ou retrouve) la discussion directe avec un utilisateur."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        _verifier_acces_reseau(request.user)
        autre = get_object_or_404(User, pk=request.data.get('user_id'))
        if not peut_discuter(request.user, autre):
            if request.user.role == Role.ENTREPRENEUR:
                raise PermissionDenied('Envoyez d’abord une invitation : la discussion s’ouvre quand elle est acceptée.')
            raise PermissionDenied('Vous ne pouvez écrire qu’aux structures validées de votre pays.')
        discussion = discussion_directe(request.user, autre)
        contenu = (request.data.get('message') or '').strip()
        if contenu:
            MessageDiscussion.objects.create(discussion=discussion, sender=request.user, content=contenu[:4000])
            discussion.save(update_fields=['updated_at'])
        return Response(serialiser_discussion(discussion, request.user, request), status=status.HTTP_200_OK)


class GroupeListCreateView(APIView):
    """GET : groupes ouverts que l'on peut rejoindre. POST : créer un groupe."""

    permission_classes = [IsEntrepreneur]

    def get(self, request):
        search = request.query_params.get('search', '').strip()
        queryset = (
            Discussion.objects.filter(type=Discussion.Type.GROUPE, est_ouvert=True)
            .exclude(participations__user=request.user)
            .annotate(nb=Count('participations'))
            .order_by('-nb', '-updated_at')
        )
        if search:
            queryset = queryset.filter(Q(nom__icontains=search) | Q(description__icontains=search))
        return Response([serialiser_discussion(d, request.user, request) for d in queryset[:60]])

    def post(self, request):
        nom = (request.data.get('nom') or '').strip()
        if len(nom) < 3:
            raise ValidationError({'nom': 'Donnez un nom d’au moins 3 caractères au groupe.'})
        with transaction.atomic():
            groupe = Discussion.objects.create(
                type=Discussion.Type.GROUPE,
                nom=nom[:120],
                description=(request.data.get('description') or '').strip()[:1000],
                est_ouvert=request.data.get('est_ouvert') not in (False, 'false', '0', 0),
                createur=request.user,
            )
            Participation.objects.create(discussion=groupe, user=request.user, est_admin=True)
            ids = request.data.get('inviter_ids') or []
            for destinataire in User.objects.filter(pk__in=ids, role=Role.ENTREPRENEUR).exclude(pk=request.user.pk):
                Invitation.objects.get_or_create(
                    emetteur=request.user, destinataire=destinataire, type=Invitation.Type.GROUPE,
                    groupe=groupe, statut=Invitation.Statut.EN_ATTENTE,
                )
        return Response(serialiser_discussion(groupe, request.user, request), status=status.HTTP_201_CREATED)


class GroupeAdhesionView(APIView):
    """POST : rejoindre un groupe ouvert. DELETE : quitter le groupe."""

    permission_classes = [IsEntrepreneur]

    def post(self, request, pk):
        groupe = get_object_or_404(Discussion, pk=pk, type=Discussion.Type.GROUPE)
        invite = Invitation.objects.filter(
            groupe=groupe, destinataire=request.user, statut=Invitation.Statut.EN_ATTENTE
        )
        if not groupe.est_ouvert and not invite.exists():
            raise PermissionDenied('Ce groupe est sur invitation uniquement.')
        Participation.objects.get_or_create(discussion=groupe, user=request.user)
        invite.update(statut=Invitation.Statut.ACCEPTEE, repondu_le=timezone.now())
        return Response(serialiser_discussion(groupe, request.user, request))

    def delete(self, request, pk):
        groupe = get_object_or_404(Discussion, pk=pk, type=Discussion.Type.GROUPE)
        groupe.participations.filter(user=request.user).delete()
        if not groupe.participations.exists():
            groupe.delete()
        elif not groupe.participations.filter(est_admin=True).exists():
            premier = groupe.participations.order_by('rejoint_le').first()
            premier.est_admin = True
            premier.save(update_fields=['est_admin'])
        return Response(status=status.HTTP_204_NO_CONTENT)


class DiscussionMessagesView(APIView):
    """GET (?after=<id>) : messages ; POST {"content": "..."} : écrire."""

    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        discussion = get_object_or_404(Discussion, pk=pk)
        participation = _participation(discussion, request.user)
        queryset = discussion.messages.select_related('sender')
        after = request.query_params.get('after')
        if after and after.isdigit():
            queryset = queryset.filter(id__gt=int(after))
        else:
            queryset = queryset.order_by('-created_at')[:200]
            queryset = sorted(queryset, key=lambda m: m.created_at)
        participation.lu_jusqua = timezone.now()
        participation.save(update_fields=['lu_jusqua'])
        return Response(MessageDiscussionSerializer(queryset, many=True, context={'request': request}).data)

    def post(self, request, pk):
        discussion = get_object_or_404(Discussion, pk=pk)
        participation = _participation(discussion, request.user)
        contenu = (request.data.get('content') or '').strip()
        if not contenu:
            raise ValidationError({'content': 'Le message ne peut pas être vide.'})
        if discussion.type == Discussion.Type.DIRECTE:
            autre = discussion.participations.exclude(user=request.user).select_related('user').first()
            if autre is None or not peut_discuter(request.user, autre.user):
                raise PermissionDenied('Cette discussion n’est plus active.')
        message = MessageDiscussion.objects.create(
            discussion=discussion, sender=request.user, content=contenu[:4000]
        )
        discussion.save(update_fields=['updated_at'])
        participation.lu_jusqua = timezone.now()
        participation.save(update_fields=['lu_jusqua'])
        return Response(
            MessageDiscussionSerializer(message, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )


# ---------------------------------------------------------------------------
# Tableau de bord entrepreneur
# ---------------------------------------------------------------------------
class EntrepreneurDashboardView(APIView):
    permission_classes = [IsEntrepreneur]

    def get(self, request):
        user = request.user
        profil = user.entrepreneur_profile
        inscriptions = InscriptionFormation.objects.filter(entrepreneur=profil)
        attribuees = inscriptions.filter(attribuee_le__isnull=False)
        contacts = Invitation.objects.filter(
            Q(emetteur=user) | Q(destinataire=user),
            type=Invitation.Type.CONTACT, statut=Invitation.Statut.ACCEPTEE,
        ).count()
        groupes = Participation.objects.filter(user=user, discussion__type=Discussion.Type.GROUPE).count()
        non_lus = 0
        for participation in Participation.objects.filter(user=user).select_related('discussion'):
            messages = participation.discussion.messages.exclude(sender=user)
            if participation.lu_jusqua:
                messages = messages.filter(created_at__gt=participation.lu_jusqua)
            non_lus += messages.count()
        return Response(
            {
                'formations_attribuees': attribuees.count(),
                'formations_attribuees_terminees': attribuees.filter(termine_le__isnull=False).count(),
                'formations_suivies': inscriptions.count(),
                'formations_terminees': inscriptions.filter(termine_le__isnull=False).count(),
                'invitations_recues': Invitation.objects.filter(
                    destinataire=user, statut=Invitation.Statut.EN_ATTENTE
                ).count(),
                'contacts': contacts,
                'groupes': groupes,
                'messages_non_lus': non_lus,
                'phase': profil.phase,
                'score_phase': profil.score_phase,
            }
        )
