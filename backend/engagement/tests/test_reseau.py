"""Réseau, attribution de formations, médias des indicateurs et diffusion vidéo."""

from unittest import mock

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import EntrepreneurProfile, Role, SaeiProfile, Status, User
from engagement.medias import nettoyer_html
from engagement.models import Formation, InscriptionFormation, Message


def auth(user):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(user).access_token}')
    return client


def make_saei(email, pays='BJ', status=Status.APPROVED):
    user = User.objects.create_user(email=email, password='Pass12345!', role=Role.SAEI, status=status)
    SaeiProfile.objects.create(
        user=user, nom_structure_demandee=f'Structure {email}', pays=pays, ville='Ville',
        telephone_structure='+22900000000',
    )
    return user


def make_entrepreneur(email, first_name='Awa'):
    user = User.objects.create_user(
        email=email, password='Pass12345!', role=Role.ENTREPRENEUR, status=Status.APPROVED,
        first_name=first_name,
    )
    EntrepreneurProfile.objects.create(
        user=user, pays='BJ', ville='Cotonou', type_profil='startup', phase='CREATION'
    )
    return user


PNG = (
    b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00'
    b'\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00'
    b'\x00\x00IEND\xaeB`\x82'
)


# ---------------------------------------------------------------------------
# Réseau entrepreneurs
# ---------------------------------------------------------------------------
@pytest.mark.django_db
def test_invitation_puis_discussion_entre_entrepreneurs():
    awa = make_entrepreneur('awa@test.bj', 'Awa')
    koffi = make_entrepreneur('koffi@test.bj', 'Koffi')
    a, k = auth(awa), auth(koffi)

    annuaire = a.get('/api/engagement/reseau/annuaire/')
    assert annuaire.status_code == 200
    fiche = next(p for p in annuaire.data['results'] if p['id'] == koffi.id)
    assert fiche['relation']['statut'] == 'AUCUNE'
    assert 'email' not in fiche  # l'email n'est pas exposé

    # Sans invitation acceptée, pas de discussion directe.
    refus = a.post('/api/engagement/reseau/discussions/directe/', {'user_id': koffi.id}, format='json')
    assert refus.status_code == 403

    invitation = a.post(
        '/api/engagement/reseau/invitations/', {'destinataire_id': koffi.id, 'message': 'Salut'}, format='json'
    )
    assert invitation.status_code == 201, invitation.data

    recues = k.get('/api/engagement/reseau/invitations/').data
    assert recues[0]['statut'] == 'EN_ATTENTE'
    reponse = k.post(f'/api/engagement/reseau/invitations/{recues[0]["id"]}/', {'accepter': True}, format='json')
    assert reponse.status_code == 200
    discussion_id = reponse.data['discussion_id']
    assert discussion_id

    envoi = a.post(
        f'/api/engagement/reseau/discussions/{discussion_id}/messages/', {'content': 'Bonjour'}, format='json'
    )
    assert envoi.status_code == 201
    liste = k.get('/api/engagement/reseau/discussions/').data
    assert liste[0]['non_lus'] == 1
    assert liste[0]['titre'] == 'Awa'
    messages = k.get(f'/api/engagement/reseau/discussions/{discussion_id}/messages/').data
    assert [m['content'] for m in messages] == ['Bonjour']
    assert k.get('/api/engagement/reseau/discussions/').data[0]['non_lus'] == 0

    # Un tiers ne peut pas lire la discussion.
    intrus = auth(make_entrepreneur('intrus@test.bj'))
    assert intrus.get(f'/api/engagement/reseau/discussions/{discussion_id}/messages/').status_code == 403


@pytest.mark.django_db
def test_groupe_ouvert_et_groupe_sur_invitation():
    awa = make_entrepreneur('awa@test.bj')
    koffi = make_entrepreneur('koffi@test.bj')
    fatou = make_entrepreneur('fatou@test.bj')
    a, k, f = auth(awa), auth(koffi), auth(fatou)

    ouvert = a.post(
        '/api/engagement/reseau/groupes/',
        {'nom': 'Producteurs de cajou', 'description': 'Entraide', 'est_ouvert': True, 'inviter_ids': [koffi.id]},
        format='json',
    )
    assert ouvert.status_code == 201
    groupe_id = ouvert.data['id']

    # Fatou découvre le groupe ouvert et le rejoint librement.
    decouverte = f.get('/api/engagement/reseau/groupes/').data
    assert any(g['id'] == groupe_id for g in decouverte)
    assert f.post(f'/api/engagement/reseau/groupes/{groupe_id}/adhesion/').status_code == 200

    # Koffi accepte l'invitation reçue à la création.
    invitation = k.get('/api/engagement/reseau/invitations/').data[0]
    assert invitation['type'] == 'GROUPE'
    k.post(f'/api/engagement/reseau/invitations/{invitation["id"]}/', {'accepter': True}, format='json')

    a.post(f'/api/engagement/reseau/discussions/{groupe_id}/messages/', {'content': 'Bienvenue'}, format='json')
    groupe = next(d for d in f.get('/api/engagement/reseau/discussions/').data if d['id'] == groupe_id)
    assert groupe['membres_count'] == 3 and groupe['non_lus'] == 1

    # Groupe privé : impossible à rejoindre sans invitation.
    prive = a.post('/api/engagement/reseau/groupes/', {'nom': 'Bureau', 'est_ouvert': False}, format='json')
    assert f.post(f'/api/engagement/reseau/groupes/{prive.data["id"]}/adhesion/').status_code == 403

    # Quitter un groupe.
    assert f.delete(f'/api/engagement/reseau/groupes/{groupe_id}/adhesion/').status_code == 204


# ---------------------------------------------------------------------------
# Réseau SAEI
# ---------------------------------------------------------------------------
@pytest.mark.django_db
def test_saei_voit_et_ecrit_aux_saei_de_son_pays():
    benin_1 = make_saei('b1@test.bj', 'BJ')
    benin_2 = make_saei('b2@test.bj', 'BJ')
    senegal = make_saei('s1@test.sn', 'SN')
    make_saei('attente@test.bj', 'BJ', status=Status.PENDING)
    client = auth(benin_1)

    annuaire = client.get('/api/engagement/reseau/annuaire/').data['results']
    assert [p['id'] for p in annuaire] == [benin_2.id]

    ok = client.post(
        '/api/engagement/reseau/discussions/directe/', {'user_id': benin_2.id, 'message': 'Partenariat ?'},
        format='json',
    )
    assert ok.status_code == 200
    assert ok.data['dernier_message']['content'] == 'Partenariat ?'
    autre_pays = client.post('/api/engagement/reseau/discussions/directe/', {'user_id': senegal.id}, format='json')
    assert autre_pays.status_code == 403


# ---------------------------------------------------------------------------
# Formations : contenus typés, attribution et validation de lecture
# ---------------------------------------------------------------------------
@pytest.mark.django_db
def test_attribution_formation_et_lecture(tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        saei = make_saei('saei@test.bj')
        awa = make_entrepreneur('awa@test.bj')
        s, a = auth(saei), auth(awa)

        formation = s.post('/api/engagement/formations/', {'titre': 'Gestion', 'description': 'Bases'}, format='json')
        fid = formation.data['id']

        texte = s.post(
            f'/api/engagement/formations/{fid}/modules/',
            {'titre': 'Intro', 'type_contenu': 'TEXTE', 'contenu': '<h2>Titre</h2><p>Du <strong>gras</strong></p><script>x()</script>'},
            format='json',
        )
        assert texte.status_code == 201
        assert texte.data['contenu'] == '<h2>Titre</h2><p>Du <strong>gras</strong></p>'

        # Un « PDF » qui n'en est pas un est refusé.
        faux = s.post(
            f'/api/engagement/formations/{fid}/modules/',
            {'titre': 'Doc', 'type_contenu': 'PDF', 'fichier': SimpleUploadedFile('doc.png', PNG, 'image/png')},
            format='multipart',
        )
        assert faux.status_code == 400 and 'fichier' in faux.data['errors']
        pdf = s.post(
            f'/api/engagement/formations/{fid}/modules/',
            {'titre': 'Doc', 'type_contenu': 'PDF',
             'fichier': SimpleUploadedFile('doc.pdf', b'%PDF-1.4 test', 'application/pdf')},
            format='multipart',
        )
        assert pdf.status_code == 201, pdf.data

        # Attribution d'une formation non publiée.
        assert Formation.objects.get(pk=fid).statut == 'BROUILLON'
        attrib = s.post(
            f'/api/engagement/formations/{fid}/attribuer/',
            {'entrepreneur_ids': [awa.entrepreneur_profile.id], 'echeance': '2027-03-01'},
            format='json',
        )
        assert attrib.status_code == 200
        assert Message.objects.filter(type_message='NOTIFICATION', conversation__entrepreneur__user=awa).exists()

        attribuees = a.get('/api/engagement/formations/?attribuees=1').data['results']
        assert [f['id'] for f in attribuees] == [fid]
        assert attribuees[0]['attribution']['echeance'] == '2027-03-01'
        detail = a.get(f'/api/engagement/formations/{fid}/').data
        assert detail['modules'][0]['contenu']  # contenu accessible car attribuée

        for module in detail['modules']:
            assert a.post(f'/api/engagement/modules/{module["id"]}/terminer/').status_code == 200
        inscription = InscriptionFormation.objects.get(formation_id=fid)
        assert inscription.termine_le is not None

        dashboard = a.get('/api/engagement/entrepreneur/dashboard/').data
        assert dashboard['formations_attribuees'] == 1
        assert dashboard['formations_attribuees_terminees'] == 1


def test_nettoyage_html_liens():
    html = '<p><a href="javascript:alert(1)">x</a><a href="https://ex.org" onclick="x">ok</a><img src=x></p>'
    assert nettoyer_html(html) == (
        '<p><a>x</a><a href="https://ex.org" target="_blank" rel="noopener noreferrer">ok</a></p>'
    )


# ---------------------------------------------------------------------------
# Indicateurs : média cohérent avec le type
# ---------------------------------------------------------------------------
@pytest.mark.django_db
def test_indicateur_media_doit_correspondre_au_type(tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        client = auth(make_saei('saei@test.bj'))
        sans_media = client.post(
            '/api/engagement/indicateurs/', {'titre': 'Photo', 'type_media': 'IMAGE'}, format='multipart'
        )
        assert sans_media.status_code == 400 and 'media' in sans_media.data['errors']

        mauvaise_video = client.post(
            '/api/engagement/indicateurs/',
            {'titre': 'Vidéo', 'type_media': 'VIDEO', 'media': SimpleUploadedFile('a.png', PNG, 'image/png')},
            format='multipart',
        )
        assert mauvaise_video.status_code == 400

        image = client.post(
            '/api/engagement/indicateurs/',
            {'titre': 'Photo', 'type_media': 'IMAGE', 'media': SimpleUploadedFile('a.png', PNG, 'image/png')},
            format='multipart',
        )
        assert image.status_code == 201, image.data
        assert image.data['media'].endswith('.png')


# ---------------------------------------------------------------------------
# Diffusion des médias avec requêtes Range (lecture vidéo)
# ---------------------------------------------------------------------------
def test_media_range_requests(tmp_path, client):
    (tmp_path / 'videos').mkdir()
    (tmp_path / 'videos' / 'clip.mp4').write_bytes(bytes(range(256)) * 4)  # 1024 octets
    with override_settings(MEDIA_ROOT=tmp_path):
        complet = client.get('/media/videos/clip.mp4')
        assert complet.status_code == 200
        assert complet['Accept-Ranges'] == 'bytes'
        assert 'X-Frame-Options' not in complet  # aperçu PDF intégrable
        assert complet['Content-Type'] == 'video/mp4'

        partiel = client.get('/media/videos/clip.mp4', HTTP_RANGE='bytes=100-199')
        assert partiel.status_code == 206
        assert partiel['Content-Range'] == 'bytes 100-199/1024'
        assert b''.join(partiel.streaming_content) == (bytes(range(256)) * 4)[100:200]

        assert client.get('/media/videos/clip.mp4', HTTP_RANGE='bytes=5000-').status_code == 416
        assert client.get('/media/../settings.py').status_code == 404


def test_stockage_cloudinary_noms_et_urls():
    from config.storage_cloudinary import CloudinaryMediaStorage

    storage = CloudinaryMediaStorage()
    sdk = mock.MagicMock()
    sdk.config.return_value.cloud_name = 'demo'
    with mock.patch.object(CloudinaryMediaStorage, '_sdk', return_value=sdk):
        video = storage._save('indicateurs/clip.MP4', SimpleUploadedFile('clip.MP4', b'x'))
        assert video.startswith('cld/video/agriboussole/indicateurs/') and video.endswith('.mp4')
        assert sdk.uploader.upload_large.called
        assert len(video) < 100

        pdf = storage._save('formations/modules/cours.pdf', SimpleUploadedFile('cours.pdf', b'%PDF'))
        assert pdf.startswith('cld/raw/') and pdf.endswith('.pdf')
        assert storage.url(pdf).startswith('https://res.cloudinary.com/demo/raw/upload/agriboussole/')
