"""Tests de l'espace de formation (SAEI ↔ entrepreneurs)."""

import pytest
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import EntrepreneurProfile, Role, SaeiProfile, Status, User
from engagement.models import Formation, InscriptionFormation


def auth(user):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(user).access_token}')
    return client


def make_saei(email, status=Status.APPROVED):
    user = User.objects.create_user(email=email, password='Pass12345!', role=Role.SAEI, status=status)
    profile = SaeiProfile.objects.create(
        user=user, nom_structure_demandee=f'Structure {email}', pays='BJ', ville='Cotonou',
        telephone_structure='+22900000000',
    )
    return user, profile


def make_entrepreneur(email):
    user = User.objects.create_user(
        email=email, password='Pass12345!', role=Role.ENTREPRENEUR, status=Status.APPROVED
    )
    EntrepreneurProfile.objects.create(
        user=user, pays='BJ', ville='Cotonou', type_profil='startup', phase='CREATION'
    )
    return user


@pytest.mark.django_db
def test_parcours_formation_complet():
    saei_user, _ = make_saei('saei.formation@test.bj')
    entrepreneur = make_entrepreneur('entr.formation@test.bj')
    saei_client = auth(saei_user)
    entr_client = auth(entrepreneur)

    # La SAEI crée une formation (brouillon) et deux modules.
    created = saei_client.post(
        '/api/engagement/formations/',
        {'titre': 'Maraîchage durable', 'description': 'Les bases', 'phase_cible': 'CREATION'},
        format='json',
    )
    assert created.status_code == 201, created.data
    formation_id = created.data['id']
    assert created.data['statut'] == 'BROUILLON'
    for titre in ('Sol et compost', 'Irrigation'):
        module = saei_client.post(
            f'/api/engagement/formations/{formation_id}/modules/',
            {'titre': titre, 'contenu': f'Contenu {titre}'},
            format='json',
        )
        assert module.status_code == 201, module.data

    # Un brouillon n'est pas visible par les entrepreneurs.
    assert entr_client.get('/api/engagement/formations/').data['count'] == 0
    assert entr_client.get(f'/api/engagement/formations/{formation_id}/').status_code == 404

    published = saei_client.patch(
        f'/api/engagement/formations/{formation_id}/', {'statut': 'PUBLIEE'}, format='json'
    )
    assert published.status_code == 200

    # Avant inscription : titres visibles, contenu masqué.
    detail = entr_client.get(f'/api/engagement/formations/{formation_id}/').data
    assert detail['est_inscrit'] is False
    assert [m['titre'] for m in detail['modules']] == ['Sol et compost', 'Irrigation']
    assert all(m['contenu'] == '' for m in detail['modules'])

    # L'entrepreneur ne peut pas modifier la formation.
    assert entr_client.patch(
        f'/api/engagement/formations/{formation_id}/', {'titre': 'Piratage'}, format='json'
    ).status_code == 403

    # Inscription puis progression.
    assert entr_client.post(f'/api/engagement/formations/{formation_id}/inscription/').status_code == 201
    detail = entr_client.get(f'/api/engagement/formations/{formation_id}/').data
    assert detail['modules'][0]['contenu'] == 'Contenu Sol et compost'
    first, second = (m['id'] for m in detail['modules'])

    step = entr_client.post(f'/api/engagement/modules/{first}/terminer/')
    assert step.data['progression']['pourcentage'] == 50
    step = entr_client.post(f'/api/engagement/modules/{second}/terminer/')
    assert step.data['progression']['pourcentage'] == 100
    assert step.data['progression']['termine_le'] is not None
    step = entr_client.delete(f'/api/engagement/modules/{second}/terminer/')
    assert step.data['progression']['pourcentage'] == 50
    assert step.data['progression']['termine_le'] is None

    mes = entr_client.get('/api/engagement/formations/?mes=1').data
    assert mes['count'] == 1 and mes['results'][0]['progression']['pourcentage'] == 50

    # La SAEI voit ses inscrits et leur progression.
    inscrits = saei_client.get(f'/api/engagement/formations/{formation_id}/inscrits/')
    assert inscrits.status_code == 200
    assert inscrits.data[0]['email'] == 'entr.formation@test.bj'
    assert inscrits.data[0]['progression']['pourcentage'] == 50

    # Désinscription.
    assert entr_client.delete(f'/api/engagement/formations/{formation_id}/inscription/').status_code == 204
    assert not InscriptionFormation.objects.exists()


@pytest.mark.django_db
def test_une_saei_ne_modifie_pas_la_formation_d_une_autre():
    owner, owner_profile = make_saei('owner@test.bj')
    other, _ = make_saei('other@test.bj')
    formation = Formation.objects.create(
        saei=owner_profile, titre='Gestion', description='…', statut=Formation.Statut.PUBLIEE
    )
    other_client = auth(other)
    assert other_client.patch(
        f'/api/engagement/formations/{formation.id}/', {'titre': 'X'}, format='json'
    ).status_code == 404
    assert other_client.post(
        f'/api/engagement/formations/{formation.id}/modules/', {'titre': 'X'}, format='json'
    ).status_code == 404
    assert other_client.get(f'/api/engagement/formations/{formation.id}/inscrits/').status_code == 404


@pytest.mark.django_db
def test_saei_non_approuvee_ne_cree_pas_de_formation():
    user, _ = make_saei('pending@test.bj', status=Status.PENDING)
    response = auth(user).post(
        '/api/engagement/formations/', {'titre': 'X', 'description': 'Y'}, format='json'
    )
    assert response.status_code == 403
