"""Tests du tableau de bord admin, du justificatif SAEI et de la suppression d'une SAEI."""

from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import EntrepreneurProfile, Role, SaeiProfile, Status, User
from structures.models import Structure


def auth(user):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(user).access_token}')
    return client


@pytest.fixture
def admin(db):
    return User.objects.create_user(
        email='admin.dash@test.bj', password='Admin12345!', role=Role.ADMIN, status=Status.APPROVED
    )


def make_entrepreneur(email, pays, **extra):
    user = User.objects.create_user(
        email=email, password='Pass12345!', role=Role.ENTREPRENEUR, status=Status.APPROVED
    )
    return EntrepreneurProfile.objects.create(
        user=user, pays=pays, ville='Ville', type_profil='startup', **extra
    )


@pytest.mark.django_db
def test_dashboard_indicateurs_reels_et_filtre_pays(admin):
    Structure.objects.create(nom='Inc BJ', pays='BJ', est_incubateur=True, stade='Idéation; Création')
    Structure.objects.create(nom='Fin SN', pays='SN', est_structure_financement=True, source='revue_documentaire')
    Structure.objects.create(nom='Cachée', pays='BJ', est_publiee=False)
    make_entrepreneur('a@test.bj', 'BJ', est_femme=True, est_jeune=True, phase='CREATION')
    make_entrepreneur('b@test.bj', 'BJ', est_jeune=True)
    old = make_entrepreneur('c@test.sn', 'SN', est_femme=True, phase='IDEATION')
    old.user.date_joined = timezone.now() - timedelta(days=90)
    old.user.save()

    client = auth(admin)
    data = client.get('/api/admin/dashboard/').data
    assert data['kpis']['structures']['value'] == 2
    assert data['kpis']['entrepreneurs']['value'] == 3
    assert data['impact']['nouveaux'] == 2  # période par défaut : 30 jours
    femmes = next(i for i in data['impact']['indicateurs'] if i['key'] == 'femmes')
    assert femmes == {'key': 'femmes', 'label': 'Femmes', 'value': 2, 'pct': 67}
    assert len(data['activite']['series']) == 30
    assert {row['code']: row['entrepreneurs'] for row in data['vuePays']} == {'BJ': 2, 'SN': 1, 'CI': 0}

    bj = client.get('/api/admin/dashboard/?pays=BJ&periode=tout').data
    assert bj['kpis']['structures']['value'] == 1
    assert bj['kpis']['entrepreneurs']['value'] == 2
    jeunes = next(i for i in bj['impact']['indicateurs'] if i['key'] == 'jeunes')
    assert jeunes['pct'] == 100
    assert bj['stadesCouverts'][0] == {'label': 'Idéation', 'value': 100}

    typo = client.get('/api/admin/dashboard/?typologie=financement&source=revue_documentaire').data
    assert typo['kpis']['structures']['value'] == 1

    douze = client.get('/api/admin/dashboard/?periode=12m').data
    assert douze['activite']['granularite'] == 'mois' and len(douze['activite']['series']) == 12


@pytest.mark.django_db
def test_dashboard_reserve_aux_admins():
    user = User.objects.create_user(
        email='entr.only@test.bj', password='Pass12345!', role=Role.ENTREPRENEUR, status=Status.APPROVED
    )
    assert auth(user).get('/api/admin/dashboard/').status_code == 403


@pytest.mark.django_db
def test_justificatif_telechargeable_par_admin(admin, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        user = User.objects.create_user(
            email='saei.justif@test.bj', password='Pass12345!', role=Role.SAEI, status=Status.PENDING
        )
        profile = SaeiProfile.objects.create(
            user=user, nom_structure_demandee='Justif', pays='BJ', ville='Cotonou',
            telephone_structure='+22900000000',
            justificatif=SimpleUploadedFile('statuts.pdf', b'%PDF-1.4 test', content_type='application/pdf'),
        )
        listing = auth(admin).get('/api/admin/saei-requests/').data['results']
        assert listing[0]['has_justificatif'] is True

        response = auth(admin).get(f'/api/admin/saei-requests/{profile.id}/justificatif/')
        assert response.status_code == 200
        assert response['Content-Type'] == 'application/pdf'
        assert b''.join(response.streaming_content) == b'%PDF-1.4 test'

        assert auth(user).get(f'/api/admin/saei-requests/{profile.id}/justificatif/').status_code == 403

        empty = SaeiProfile.objects.create(
            user=User.objects.create_user(email='nojustif@test.bj', password='Pass12345!', role=Role.SAEI),
            nom_structure_demandee='Sans', pays='BJ', ville='Cotonou', telephone_structure='1',
        )
        assert auth(admin).get(f'/api/admin/saei-requests/{empty.id}/justificatif/').status_code == 404


def make_saei(email, structure):
    user = User.objects.create_user(email=email, password='Pass12345!', role=Role.SAEI, status=Status.APPROVED)
    return SaeiProfile.objects.create(
        user=user, structure=structure, nom_structure_demandee=structure.nom, pays='BJ',
        ville='Cotonou', telephone_structure='1',
    )


@pytest.mark.django_db
def test_suppression_saei_retire_ou_supprime_la_structure(admin):
    gardee = Structure.objects.create(nom='Gardée', pays='BJ')
    profile = make_saei('del1@test.bj', gardee)
    response = auth(admin).delete(f'/api/admin/saei/{profile.id}/')
    assert response.status_code == 200 and response.data['structure'] == 'retiree'
    assert not User.objects.filter(email='del1@test.bj').exists()
    gardee.refresh_from_db()
    assert gardee.est_publiee is False

    supprimee = Structure.objects.create(nom='Supprimée', pays='BJ')
    profile = make_saei('del2@test.bj', supprimee)
    response = auth(admin).delete(f'/api/admin/saei/{profile.id}/?structure=supprimer')
    assert response.data['structure'] == 'supprimee'
    assert not Structure.objects.filter(pk=supprimee.pk).exists()

    assert auth(admin).delete('/api/admin/saei/999999/').status_code == 404
