"""Tableau de bord d'administration : indicateurs réels et vue multi-pays.

`GET /api/admin/dashboard/?pays=&typologie=&source=&periode=`

- `pays` (BJ, SN, CI) filtre structures, SAEI et entrepreneurs ;
- `typologie` et `source` filtrent uniquement les structures ;
- `periode` (7j, 30j, 12m, tout) borne les nouveautés, l'activité et le journal.

Les agrégats sont calculés en Python : les volumes (quelques centaines de
structures, quelques milliers d'entrepreneurs) le permettent, et le calcul reste
identique sous SQLite et PostgreSQL (regroupement par jour/mois en heure locale).
"""

from collections import Counter
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.views import APIView

from engagement.models import Candidature, Formation, InscriptionFormation, MembreEquipe, Offre
from structures.models import Pays, Structure
from .models import EntrepreneurProfile, Phase, Role, SaeiProfile, Status, TypeProfil, User
from .permissions import IsAdmin

TYPOLOGIES = [
    ('incubateur', 'Incubateur', 'est_incubateur'),
    ('accelerateur', 'Accélérateur', 'est_accelerateur'),
    ('recherche_innovation', 'Recherche & innovation', 'est_recherche_innovation'),
    ('appui_technique', 'Appui technique', 'est_appui_technique'),
    ('financement', 'Financement', 'est_structure_financement'),
    ('plateforme_reseau', 'Plateforme & réseau', 'est_plateforme_reseau'),
]
TYPOLOGIE_FIELDS = {code: field for code, _label, field in TYPOLOGIES}

PERIODES = {
    '7j': ('7 derniers jours', 7),
    '30j': ('30 derniers jours', 30),
    '12m': ('12 derniers mois', 365),
    'tout': ('Depuis le lancement', None),
}

# Stades tels qu'écrits dans la base des structures (« Idéation; Création; … »).
STADES_STRUCTURES = [
    ('Idéation', 'idéation'),
    ('Création', 'création'),
    ('Croissance', 'croissance'),
    ('Passage à l’échelle', 'passage à l'),
]

MOIS = ['janv.', 'févr.', 'mars', 'avr.', 'mai', 'juin', 'juil.', 'août', 'sept.', 'oct.', 'nov.', 'déc.']


def _pct(part, total):
    return round(part * 100 / total) if total else 0


def _local_date(value):
    return timezone.localtime(value).date() if timezone.is_aware(value) else value.date()


def _structure_complete_ratio(structure):
    checks = [
        bool(structure.ville_siege_id),
        bool(structure.email_structure or structure.contact_email),
        bool(structure.telephone_structure or structure.contact_telephone),
        bool(structure.stade.strip()),
        bool(structure.public_cible.strip()),
        bool(structure.service.strip() or structure.besoin_couvert.strip()),
    ]
    return sum(checks) / len(checks)


def _saei_name(profile):
    if profile.structure_id and profile.structure:
        return profile.structure.nom
    return profile.nom_structure_demandee


def _user_name(user):
    return ' '.join([user.first_name, user.last_name]).strip() or user.email


def _buckets(periode, today, earliest):
    """Retourne (granularité, liste de clés, libellés) pour la série d'activité."""
    if periode in ('7j', '30j'):
        days = PERIODES[periode][1]
        keys = [today - timedelta(days=offset) for offset in range(days - 1, -1, -1)]
        return 'jour', keys, [key.strftime('%d/%m') for key in keys]

    def index(value):
        return value.year * 12 + value.month - 1

    last = index(today)
    if periode == '12m':
        first = last - 11
    else:
        # Depuis la première inscription, au plus 36 mois pour rester lisible.
        first = max(index(earliest) if earliest else last, last - 35)
    keys = [(i // 12, i % 12 + 1) for i in range(first, last + 1)]
    return 'mois', keys, [f'{MOIS[m - 1]} {str(y)[2:]}' for y, m in keys]


class AdminDashboardView(APIView):
    permission_classes = [IsAdmin]

    def get(self, request):
        params = request.query_params
        pays = params.get('pays', '').upper()
        pays = pays if pays in Pays.values else ''
        typologie = params.get('typologie', '')
        typologie = typologie if typologie in TYPOLOGIE_FIELDS else ''
        source = params.get('source', '')
        source = source if source in ('enquetee', 'revue_documentaire') else ''
        periode = params.get('periode', '30j')
        periode = periode if periode in PERIODES else '30j'

        now = timezone.now()
        today = timezone.localdate()
        days = PERIODES[periode][1]
        start = now - timedelta(days=days) if days else None
        in_period = (lambda value: value is not None and value >= start) if start else (
            lambda value: value is not None
        )

        # ------------------------------------------------------------ Données
        structures_all = Structure.objects.filter(est_publiee=True).select_related('ville_siege')
        if source:
            structures_all = structures_all.filter(source=source)
        if typologie:
            structures_all = structures_all.filter(**{TYPOLOGIE_FIELDS[typologie]: True})
        structures = structures_all.filter(pays=pays) if pays else structures_all
        structures = list(structures)
        structures_all = list(structures_all)

        entrepreneurs_all = list(EntrepreneurProfile.objects.select_related('user'))
        entrepreneurs = [e for e in entrepreneurs_all if not pays or e.pays == pays]

        saei_profiles_all = list(SaeiProfile.objects.select_related('user', 'structure'))
        saei_profiles = [p for p in saei_profiles_all if not pays or p.pays == pays]

        accompagnes_ids = set(MembreEquipe.objects.values_list('entrepreneur_id', flat=True)) | set(
            Candidature.objects.filter(statut=Candidature.Statut.ACCEPTEE).values_list(
                'entrepreneur_id', flat=True
            )
        )
        en_formation_ids = set(InscriptionFormation.objects.values_list('entrepreneur_id', flat=True))

        # ------------------------------------------------------------ KPI
        pending = [p for p in saei_profiles if p.user.status == Status.PENDING]
        nouveaux = [e for e in entrepreneurs if in_period(e.user.date_joined)]
        completude = (
            round(sum(_structure_complete_ratio(s) for s in structures) * 100 / len(structures))
            if structures
            else 0
        )
        saei_actives = [
            p for p in saei_profiles if p.user.status == Status.APPROVED and p.user.is_active
        ]

        kpis = {
            'structures': {
                'label': 'Structures',
                'value': len(structures),
                'badge': 'Annuaire',
                'description': 'Fiches publiées dans l’annuaire',
            },
            'demandes': {
                'label': 'Demandes SAEI',
                'value': len(pending),
                'badge': 'À traiter' if pending else 'À jour',
                'description': 'Comptes à valider',
            },
            'entrepreneurs': {
                'label': 'Entrepreneurs',
                'value': len(entrepreneurs),
                'badge': 'Inscrits',
                'description': 'Inscrits sur la plateforme',
                'trend': f'+{len(nouveaux)}',
                'trendDirection': 'up',
            },
            'completude': {
                'label': 'Complétude',
                'value': completude,
                'unit': '%',
                'badge': 'Optimal' if completude >= 80 else 'À améliorer',
                'description': 'Qualité des fiches structures',
            },
        }

        # ------------------------------------------------------------ Impact
        total = len(entrepreneurs)
        femmes = sum(1 for e in entrepreneurs if e.est_femme)
        jeunes = sum(1 for e in entrepreneurs if e.est_jeune)
        quiz = sum(1 for e in entrepreneurs if e.phase)
        accompagnes = sum(1 for e in entrepreneurs if e.id in accompagnes_ids)
        en_formation = sum(1 for e in entrepreneurs if e.id in en_formation_ids)
        impact = {
            'entrepreneurs': total,
            'nouveaux': len(nouveaux),
            'indicateurs': [
                {'key': 'femmes', 'label': 'Femmes', 'value': femmes, 'pct': _pct(femmes, total)},
                {'key': 'jeunes', 'label': 'Jeunes', 'value': jeunes, 'pct': _pct(jeunes, total)},
                {'key': 'quiz', 'label': 'Phase identifiée (quiz)', 'value': quiz, 'pct': _pct(quiz, total)},
                {
                    'key': 'accompagnes',
                    'label': 'Accompagnés par une SAEI',
                    'value': accompagnes,
                    'pct': _pct(accompagnes, total),
                },
                {
                    'key': 'formation',
                    'label': 'Inscrits à une formation',
                    'value': en_formation,
                    'pct': _pct(en_formation, total),
                },
            ],
        }

        phase_counts = Counter(e.phase for e in entrepreneurs if e.phase)
        phases = [
            {'code': code, 'label': label, 'value': phase_counts.get(code, 0), 'pct': _pct(phase_counts.get(code, 0), quiz)}
            for code, label in Phase.choices
        ]
        profil_counts = Counter(e.type_profil for e in entrepreneurs)
        profils = [
            {'code': code, 'label': label, 'value': profil_counts.get(code, 0)}
            for code, label in TypeProfil.choices
            if profil_counts.get(code, 0)
        ]

        # ------------------------------------------------------------ Structures
        par_pays = Counter(s.pays for s in structures_all)
        structures_par_pays = [
            {'code': code, 'name': label, 'value': par_pays.get(code, 0)}
            for code, label in Pays.choices
            if not pays or code == pays
        ]
        structures_par_typologie = [
            {'name': label, 'value': sum(1 for s in structures if getattr(s, field)), 'color': f'var(--chart-{index + 1})'}
            for index, (_code, label, field) in enumerate(TYPOLOGIES)
        ]
        structures_par_typologie = [row for row in structures_par_typologie if row['value']]

        renseignes = [s for s in structures if s.stade.strip()]
        stades_couverts = [
            {
                'label': label,
                'value': _pct(sum(1 for s in renseignes if needle in s.stade.lower()), len(renseignes)),
            }
            for label, needle in STADES_STRUCTURES
        ]

        villes = Counter(
            (s.ville_siege.nom if s.ville_siege else '').strip().title() for s in structures
        )
        villes.pop('', None)
        couverture = [{'ville': ville, 'structures': count} for ville, count in villes.most_common(8)]

        # ------------------------------------------------------------ Vue multi-pays
        vue_pays = []
        for code, label in Pays.choices:
            entr = [e for e in entrepreneurs_all if e.pays == code]
            n = len(entr)
            pays_structures = [s for s in structures_all if s.pays == code]
            dates = [s.date_maj for s in pays_structures if s.date_maj]
            vue_pays.append(
                {
                    'code': code,
                    'name': label,
                    'structures': len(pays_structures),
                    'saeiActives': sum(
                        1
                        for p in saei_profiles_all
                        if p.pays == code and p.user.status == Status.APPROVED and p.user.is_active
                    ),
                    'entrepreneurs': n,
                    'femmesPct': _pct(sum(1 for e in entr if e.est_femme), n),
                    'jeunesPct': _pct(sum(1 for e in entr if e.est_jeune), n),
                    'quizPct': _pct(sum(1 for e in entr if e.phase), n),
                    'accompagnesPct': _pct(sum(1 for e in entr if e.id in accompagnes_ids), n),
                    'derniereMaj': max(dates).isoformat() if dates else None,
                }
            )

        # ------------------------------------------------------------ Activité
        offres = Offre.objects.select_related('saei')
        candidatures = Candidature.objects.select_related('entrepreneur')
        if pays:
            offres = offres.filter(saei__pays=pays)
            candidatures = candidatures.filter(entrepreneur__pays=pays)
        offres = list(offres)
        candidatures = list(candidatures)

        earliest_candidates = [e.user.date_joined for e in entrepreneurs]
        earliest = _local_date(min(earliest_candidates)) if earliest_candidates else None
        granularite, keys, labels = _buckets(periode, today, earliest)

        def bucket(value):
            local = _local_date(value)
            return local if granularite == 'jour' else (local.year, local.month)

        inscriptions_c = Counter(bucket(e.user.date_joined) for e in entrepreneurs)
        quiz_c = Counter(bucket(e.phase_completed_at) for e in entrepreneurs if e.phase_completed_at)
        candidatures_c = Counter(bucket(c.created_at) for c in candidatures)
        series = [
            {
                'periode': label,
                'inscriptions': inscriptions_c.get(key, 0),
                'quiz': quiz_c.get(key, 0),
                'candidatures': candidatures_c.get(key, 0),
            }
            for key, label in zip(keys, labels)
        ]
        total_inscriptions = sum(row['inscriptions'] for row in series)
        total_quiz = sum(row['quiz'] for row in series)
        pic = max(series, key=lambda row: row['inscriptions'] + row['quiz'], default=None)
        activite = {
            'granularite': granularite,
            'series': series,
            'indicateurs': [
                {'label': 'Inscriptions', 'value': str(total_inscriptions)},
                {'label': 'Quiz réalisés', 'value': str(total_quiz)},
                {'label': 'Candidatures', 'value': str(sum(row['candidatures'] for row in series))},
            ],
            'analyse': [
                {
                    'label': 'Pic d’activité',
                    'value': f"{pic['periode']} · {pic['inscriptions'] + pic['quiz']}" if pic and (pic['inscriptions'] + pic['quiz']) else '—',
                },
                {'label': 'Offres publiées', 'value': str(sum(1 for o in offres if in_period(o.created_at)))},
                {
                    'label': 'Formations publiées',
                    'value': str(
                        Formation.objects.filter(statut=Formation.Statut.PUBLIEE)
                        .filter(Q(saei__pays=pays) if pays else Q())
                        .count()
                    ),
                },
            ],
        }

        # ------------------------------------------------------------ Journal
        journal = []
        for profile in saei_profiles:
            user = profile.user
            if user.approved_at and in_period(user.approved_at):
                journal.append(
                    (
                        user.approved_at,
                        _user_name(user.approved_by) if user.approved_by else 'Administrateur',
                        f'Approbation de la demande SAEI · {_saei_name(profile)}',
                    )
                )
            if user.status == Status.PENDING and in_period(user.date_joined):
                journal.append(
                    (user.date_joined, _user_name(user), f'Nouvelle demande SAEI · {_saei_name(profile)}')
                )
        for entrepreneur in nouveaux:
            journal.append(
                (
                    entrepreneur.user.date_joined,
                    _user_name(entrepreneur.user),
                    f'Inscription entrepreneur · {entrepreneur.ville.title()} ({entrepreneur.get_pays_display()})',
                )
            )
        for offre in offres:
            if in_period(offre.created_at):
                journal.append((offre.created_at, _saei_name(offre.saei), f'Offre publiée · {offre.titre}'))
        journal.sort(key=lambda row: row[0], reverse=True)
        journal = [
            {
                'date': timezone.localtime(when).strftime('%d/%m/%Y %H:%M'),
                'auteur': auteur,
                'action': action,
            }
            for when, auteur, action in journal[:12]
        ]

        admins = User.objects.filter(role=Role.ADMIN, is_active=True).count()

        return Response(
            {
                'updatedAt': now.isoformat(),
                'filtres': {'pays': pays, 'typologie': typologie, 'source': source, 'periode': periode},
                'periodeLabel': PERIODES[periode][0],
                'kpis': kpis,
                'impact': impact,
                'phases': phases,
                'profils': profils,
                'structuresParPays': structures_par_pays,
                'structuresParTypologie': structures_par_typologie,
                'stadesCouverts': stades_couverts,
                'couverture': couverture,
                'vuePays': vue_pays,
                'activite': activite,
                'journal': journal,
                'administrateurs': admins,
                'saeiActives': len(saei_actives),
            }
        )
