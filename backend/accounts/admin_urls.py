from django.urls import path
from . import views
from .dashboard import AdminDashboardView

urlpatterns = [
    # Tableau de bord (indicateurs réels, vue multi-pays)
    path('dashboard/', AdminDashboardView.as_view(), name='admin-dashboard'),
    # Requêtes SAEI
    path(
        'saei-requests/',
        views.SaeiRequestListView.as_view(),
        name='saei-request-list',
    ),
    path(
        'saei-requests/<int:pk>/approve/',
        views.SaeiRequestApproveView.as_view(),
        name='saei-request-approve',
    ),
    path(
        'saei-requests/<int:pk>/reject/',
        views.SaeiRequestRejectView.as_view(),
        name='saei-request-reject',
    ),
    path(
        'saei-requests/<int:pk>/justificatif/',
        views.SaeiJustificatifView.as_view(),
        name='saei-request-justificatif',
    ),
    path('saei/<int:pk>/', views.SaeiDeleteView.as_view(), name='saei-delete'),
    # Utilisateurs
    path('users/', views.UserListView.as_view(), name='user-list'),
    path(
        'users/<int:pk>/',
        views.UserActivateDeactivateView.as_view(),
        name='user-activate-deactivate',
    ),
    # ADMIN (création/suppression par un admin)
    path('admins/', views.AdminCreateView.as_view(), name='admin-create'),
    path(
        'admins/<int:pk>/',
        views.AdminDeleteView.as_view(),
        name='admin-delete',
    ),
]
