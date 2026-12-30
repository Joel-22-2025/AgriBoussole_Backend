"""Espace de formation : parcours publiés par les SAEI, suivis par les entrepreneurs.

Règles d'accès :
- une SAEI approuvée crée, modifie et supprime ses formations et leurs modules,
  et consulte la progression de ses inscrits ;
- un entrepreneur voit les formations publiées, s'y inscrit et marque les
  modules terminés ; le contenu des modules n'est visible qu'après inscription ;
- une SAEI peut attribuer une formation (même non publiée) à des entrepreneurs :
  ils la retrouvent dans leur tableau de bord et confirment la lecture de chaque
  module ;
- un administrateur consulte toutes les formations (lecture seule).
"""

from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, serializers, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import EntrepreneurProfile, Phase
from accounts.permissions import IsApprovedSaei, IsEntrepreneur
from .medias import nettoyer_html, valider_fichier
from .models import (
    Conversation,
    Formation,
    InscriptionFormation,
    Message,
    ModuleFormation,
    ProgressionModule,
)


def _role(user):
    return getattr(user, 'role', None)


def _saei_profile(user):
    return getattr(user, 'saei_profile', None) if _role(user) == 'SAEI' else None


def _entrepreneur_profile(user):
    return getattr(user, 'entrepreneur_profile', None) if _role(user) == 'ENTREPRENEUR' else None


def _inscription_for(formation, user):
    entrepreneur = _entrepreneur_profile(user)
    if entrepreneur is None:
        return None
    return InscriptionFormation.objects.filter(formation=formation, entrepreneur=entrepreneur).first()


def _progression(inscription, modules_count):
    if inscription is None:
        return None
    termines = inscription.progressions.count()
    pourcentage = round(termines * 100 / modules_count) if modules_count else 0
    return {
        'modules_termines': termines,
        'modules_total': modules_count,
        'pourcentage': pourcentage,
        'termine_le': inscription.termine_le,
    }


# ---------------------------------------------------------------------------
# Sérialiseurs
# ---------------------------------------------------------------------------
class ModuleFormationSerializer(serializers.ModelSerializer):
    termine = serializers.SerializerMethodField()

    class Meta:
        model = ModuleFormation
        fields = [
            'id', 'ordre', 'titre', 'type_contenu', 'contenu', 'video_url', 'fichier',
            'duree_minutes', 'termine',
        ]

    def validate(self, attrs):
        instance = self.instance
        type_contenu = attrs.get('type_contenu', getattr(instance, 'type_contenu', 'TEXTE'))
        fichier = attrs.get('fichier')
        existant = getattr(instance, 'fichier', None) if instance else None
        if 'contenu' in attrs:
            attrs['contenu'] = nettoyer_html(attrs['contenu'])

        if type_contenu == ModuleFormation.TypeContenu.TEXTE:
            contenu = attrs.get('contenu', getattr(instance, 'contenu', ''))
            if not contenu:
                raise serializers.ValidationError({'contenu': 'Rédigez le contenu du module.'})
            attrs['fichier'] = None
            attrs['video_url'] = ''
        elif type_contenu == ModuleFormation.TypeContenu.VIDEO:
            video_url = attrs.get('video_url', getattr(instance, 'video_url', ''))
            if fichier is not None:
                valider_fichier(fichier, 'VIDEO')
                attrs['video_url'] = ''
            elif not existant and not video_url:
                raise serializers.ValidationError(
                    {'fichier': 'Ajoutez une vidéo (MP4, WebM, MOV) ou un lien YouTube / Vimeo.'}
                )
        else:
            if fichier is not None:
                valider_fichier(fichier, type_contenu)
            elif not existant:
                libelle = 'un document PDF' if type_contenu == 'PDF' else 'une image'
                raise serializers.ValidationError({'fichier': f'Ajoutez {libelle}.'})
            attrs['video_url'] = ''
        return attrs

    def get_termine(self, obj):
        done = self.context.get('modules_termines')
        return obj.id in done if done is not None else False

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not self.context.get('acces_contenu', True):
            # Avant inscription, seuls le titre et la durée sont visibles.
            data['contenu'] = ''
            data['video_url'] = ''
            data['fichier'] = None
        return data


class FormationSerializer(serializers.ModelSerializer):
    saei_nom = serializers.SerializerMethodField()
    saei_pays = serializers.CharField(source='saei.pays', read_only=True)
    phase_cible_label = serializers.SerializerMethodField()
    modules_count = serializers.IntegerField(read_only=True)
    inscrits_count = serializers.IntegerField(read_only=True)
    est_inscrit = serializers.SerializerMethodField()
    progression = serializers.SerializerMethodField()

    class Meta:
        model = Formation
        fields = [
            'id', 'saei_nom', 'saei_pays', 'titre', 'description', 'objectifs',
            'phase_cible', 'phase_cible_label', 'filiere', 'duree', 'image', 'statut',
            'created_at', 'updated_at', 'modules_count', 'inscrits_count',
            'est_inscrit', 'progression', 'attribution',
        ]
        read_only_fields = ['created_at', 'updated_at']

    attribution = serializers.SerializerMethodField()

    def validate_phase_cible(self, value):
        if value and value not in Phase.values:
            raise serializers.ValidationError('Phase inconnue.')
        return value

    def get_saei_nom(self, obj):
        saei = obj.saei
        if saei.structure_id and saei.structure:
            return saei.structure.nom
        return saei.nom_structure_demandee

    def get_phase_cible_label(self, obj):
        return Phase(obj.phase_cible).label if obj.phase_cible in Phase.values else ''

    def _inscription(self, obj):
        cache = self.context.setdefault('_inscriptions', {})
        if obj.id not in cache:
            request = self.context.get('request')
            cache[obj.id] = _inscription_for(obj, request.user) if request else None
        return cache[obj.id]

    def get_est_inscrit(self, obj):
        return self._inscription(obj) is not None

    def get_attribution(self, obj):
        inscription = self._inscription(obj)
        if inscription is None or inscription.attribuee_le is None:
            return None
        saei = inscription.attribuee_par
        nom = ''
        if saei is not None:
            nom = saei.structure.nom if saei.structure_id and saei.structure else saei.nom_structure_demandee
        return {
            'saei_nom': nom,
            'attribuee_le': inscription.attribuee_le.isoformat(),
            'echeance': inscription.echeance.isoformat() if inscription.echeance else None,
        }

    def get_progression(self, obj):
        count = getattr(obj, 'modules_count', None)
        if count is None:
            count = obj.modules.count()
        return _progression(self._inscription(obj), count)


class FormationDetailSerializer(FormationSerializer):
    modules = serializers.SerializerMethodField()

    class Meta(FormationSerializer.Meta):
        fields = FormationSerializer.Meta.fields + ['modules']

    def get_modules(self, obj):
        request = self.context.get('request')
        user = request.user if request else None
        owner = _saei_profile(user) is not None and obj.saei_id == _saei_profile(user).id
        inscription = self._inscription(obj)
        termines = (
            set(inscription.progressions.values_list('module_id', flat=True))
            if inscription
            else None
        )
        context = {
            **self.context,
            'acces_contenu': owner or inscription is not None or _role(user) == 'ADMIN',
            'modules_termines': termines,
        }
        return ModuleFormationSerializer(obj.modules.all(), many=True, context=context).data


class InscritSerializer(serializers.ModelSerializer):
    entrepreneur_id = serializers.IntegerField(source='entrepreneur.id', read_only=True)
    nom = serializers.SerializerMethodField()
    email = serializers.EmailField(source='entrepreneur.user.email', read_only=True)
    pays = serializers.CharField(source='entrepreneur.pays', read_only=True)
    phase = serializers.CharField(source='entrepreneur.phase', read_only=True)
    progression = serializers.SerializerMethodField()

    class Meta:
        model = InscriptionFormation
        fields = [
            'id', 'entrepreneur_id', 'nom', 'email', 'pays', 'phase', 'created_at', 'progression',
            'attribuee_le', 'echeance',
        ]

    def get_nom(self, obj):
        user = obj.entrepreneur.user
        return ' '.join([user.first_name, user.last_name]).strip() or user.email

    def get_progression(self, obj):
        return _progression(obj, self.context['modules_count'])


# ---------------------------------------------------------------------------
# Vues
# ---------------------------------------------------------------------------
def _formations_queryset():
    return Formation.objects.select_related('saei', 'saei__structure').annotate(
        modules_count=Count('modules', distinct=True),
        inscrits_count=Count('inscriptions', distinct=True),
    )


def _visible_formations(user):
    queryset = _formations_queryset()
    saei = _saei_profile(user)
    if saei is not None:
        return queryset.filter(saei=saei)
    if _role(user) == 'ADMIN':
        return queryset
    entrepreneur = _entrepreneur_profile(user)
    if entrepreneur is not None:
        # Formations publiées + formations attribuées (même non publiées).
        attribuees = InscriptionFormation.objects.filter(entrepreneur=entrepreneur).values('formation_id')
        return queryset.filter(Q(statut=Formation.Statut.PUBLIEE) | Q(id__in=attribuees))
    return queryset.filter(statut=Formation.Statut.PUBLIEE)


def _owned_formation(user, pk):
    saei = _saei_profile(user)
    if saei is None:
        raise PermissionDenied('Seule la SAEI propriétaire peut modifier cette formation.')
    return get_object_or_404(Formation, pk=pk, saei=saei)


class FormationPagination(PageNumberPagination):
    page_size = 12
    page_size_query_param = 'page_size'
    max_page_size = 100


class FormationListCreateView(generics.ListCreateAPIView):
    """Liste des formations visibles et création par une SAEI approuvée."""

    serializer_class = FormationSerializer
    pagination_class = FormationPagination

    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsApprovedSaei()]
        return [IsAuthenticated()]

    def get_queryset(self):
        params = self.request.query_params
        queryset = _visible_formations(self.request.user)
        search = params.get('search', '').strip()
        if search:
            queryset = queryset.filter(
                Q(titre__icontains=search)
                | Q(description__icontains=search)
                | Q(filiere__icontains=search)
            )
        if params.get('phase'):
            queryset = queryset.filter(Q(phase_cible=params['phase']) | Q(phase_cible=''))
        if params.get('attribuees') in ('1', 'true'):
            entrepreneur = _entrepreneur_profile(self.request.user)
            queryset = (
                queryset.filter(
                    inscriptions__entrepreneur=entrepreneur, inscriptions__attribuee_le__isnull=False
                )
                if entrepreneur
                else queryset.none()
            )
        if params.get('mes') in ('1', 'true'):
            entrepreneur = _entrepreneur_profile(self.request.user)
            queryset = queryset.filter(inscriptions__entrepreneur=entrepreneur) if entrepreneur else queryset.none()
        return queryset.order_by('-updated_at')

    def perform_create(self, serializer):
        serializer.save(saei=self.request.user.saei_profile)


class FormationDetailView(generics.RetrieveUpdateDestroyAPIView):
    """Détail (avec modules) ; modification et suppression par la SAEI propriétaire."""

    serializer_class = FormationDetailSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return _visible_formations(self.request.user).prefetch_related('modules')

    def check_object_permissions(self, request, obj):
        super().check_object_permissions(request, obj)
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            saei = _saei_profile(request.user)
            if saei is None or obj.saei_id != saei.id:
                raise PermissionDenied('Seule la SAEI propriétaire peut modifier cette formation.')


class ModuleCreateView(generics.CreateAPIView):
    serializer_class = ModuleFormationSerializer
    permission_classes = [IsApprovedSaei]

    def create(self, request, *args, **kwargs):
        # Propriété vérifiée avant la validation du contenu (404 plutôt que 400).
        _owned_formation(request.user, self.kwargs['formation_id'])
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        formation = _owned_formation(self.request.user, self.kwargs['formation_id'])
        ordre = serializer.validated_data.get('ordre') or formation.modules.count() + 1
        serializer.save(formation=formation, ordre=ordre)


class ModuleDetailView(generics.UpdateAPIView, generics.DestroyAPIView):
    serializer_class = ModuleFormationSerializer
    permission_classes = [IsApprovedSaei]

    def get_queryset(self):
        return ModuleFormation.objects.filter(formation__saei=self.request.user.saei_profile)


class InscriptionView(APIView):
    """Inscription (POST) et désinscription (DELETE) d'un entrepreneur."""

    permission_classes = [IsEntrepreneur]

    def post(self, request, pk):
        formation = get_object_or_404(Formation, pk=pk, statut=Formation.Statut.PUBLIEE)
        inscription, created = InscriptionFormation.objects.get_or_create(
            formation=formation, entrepreneur=request.user.entrepreneur_profile
        )
        if created:
            from .views import _notify

            _notify(
                'AgriBoussole — nouvelle inscription à une formation',
                f'{request.user.email} s’est inscrit à la formation « {formation.titre} ».',
                [formation.saei.user.email],
            )
        return Response(
            {'est_inscrit': True, 'progression': _progression(inscription, formation.modules.count())},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    def delete(self, request, pk):
        InscriptionFormation.objects.filter(
            formation_id=pk, entrepreneur=request.user.entrepreneur_profile
        ).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class ModuleTermineView(APIView):
    """Marque un module comme terminé (POST) ou non terminé (DELETE)."""

    permission_classes = [IsEntrepreneur]

    def _context(self, request, pk):
        module = get_object_or_404(ModuleFormation, pk=pk)
        inscription = InscriptionFormation.objects.filter(
            formation=module.formation, entrepreneur=request.user.entrepreneur_profile
        ).first()
        if inscription is None:
            raise ValidationError({'formation': 'Inscrivez-vous à la formation pour suivre ses modules.'})
        return module, inscription

    def _respond(self, module, inscription):
        total = module.formation.modules.count()
        termines = inscription.progressions.count()
        terminee = total > 0 and termines >= total
        if terminee and inscription.termine_le is None:
            inscription.termine_le = timezone.now()
            inscription.save(update_fields=['termine_le'])
        elif not terminee and inscription.termine_le is not None:
            inscription.termine_le = None
            inscription.save(update_fields=['termine_le'])
        return Response({'module_id': module.id, 'progression': _progression(inscription, total)})

    def post(self, request, pk):
        module, inscription = self._context(request, pk)
        ProgressionModule.objects.get_or_create(inscription=inscription, module=module)
        return self._respond(module, inscription)

    def delete(self, request, pk):
        module, inscription = self._context(request, pk)
        ProgressionModule.objects.filter(inscription=inscription, module=module).delete()
        return self._respond(module, inscription)


class InscritsListView(generics.ListAPIView):
    """Entrepreneurs inscrits à une formation de la SAEI, avec leur progression."""

    serializer_class = InscritSerializer
    permission_classes = [IsApprovedSaei]
    pagination_class = None

    def get_queryset(self):
        self.formation = _owned_formation(self.request.user, self.kwargs['pk'])
        return (
            self.formation.inscriptions.select_related('entrepreneur', 'entrepreneur__user')
            .prefetch_related('progressions')
        )

    def get_serializer_context(self):
        context = super().get_serializer_context()
        formation = getattr(self, 'formation', None)
        context['modules_count'] = formation.modules.count() if formation else 0
        return context


class AttribuerFormationView(APIView):
    """Attribue une formation de la SAEI à un ou plusieurs entrepreneurs.

    Corps : {"entrepreneur_ids": [1, 2], "echeance": "2027-01-31" (facultatif),
    "message": "..." (facultatif)}. Chaque entrepreneur reçoit une notification.
    """

    permission_classes = [IsApprovedSaei]

    def post(self, request, pk):
        formation = _owned_formation(request.user, pk)
        saei = formation.saei
        ids = request.data.get('entrepreneur_ids') or []
        if not isinstance(ids, list) or not ids:
            raise ValidationError({'entrepreneur_ids': 'Sélectionnez au moins un entrepreneur.'})
        echeance = serializers.DateField(allow_null=True, required=False).run_validation(
            request.data.get('echeance') or None
        )
        message_libre = (request.data.get('message') or '').strip()
        entrepreneurs = EntrepreneurProfile.objects.filter(pk__in=ids).select_related('user')
        if not entrepreneurs:
            raise ValidationError({'entrepreneur_ids': 'Aucun entrepreneur valide.'})

        maintenant = timezone.now()
        attribues = []
        for entrepreneur in entrepreneurs:
            inscription, _ = InscriptionFormation.objects.get_or_create(
                formation=formation, entrepreneur=entrepreneur
            )
            inscription.attribuee_par = saei
            inscription.attribuee_le = maintenant
            inscription.echeance = echeance
            inscription.save(update_fields=['attribuee_par', 'attribuee_le', 'echeance'])
            attribues.append(entrepreneur.id)

            contenu = f'Une formation vous a été attribuée : « {formation.titre} ».'
            if echeance:
                contenu += f' À terminer avant le {echeance.strftime("%d/%m/%Y")}.'
            if message_libre:
                contenu += f'\n\n{message_libre}'
            conversation, _ = Conversation.objects.get_or_create(
                entrepreneur=entrepreneur, saei=saei, sujet='Notification'
            )
            Message.objects.create(
                conversation=conversation,
                sender=request.user,
                content=contenu,
                type_message=Message.TypeMessage.NOTIFICATION,
            )
            from .views import _notify

            _notify(
                'AgriBoussole — une formation vous a été attribuée',
                f'{contenu}\n\nConnectez-vous à AgriBoussole pour la suivre.',
                [entrepreneur.user.email],
            )
        return Response({'attribues': attribues}, status=status.HTTP_200_OK)
