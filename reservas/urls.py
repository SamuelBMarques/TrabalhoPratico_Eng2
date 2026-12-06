from django.urls import path

from . import views

app_name = "reservas"

urlpatterns = [
    path("minhas/", views.minhas, name="minhas"),
    path("gerenciar/", views.gerenciar, name="gerenciar"),
    path("<int:pk>/status/", views.alterar_status, name="alterar_status"),
    path("<int:pk>/editar/", views.editar, name="editar"),
    path("<int:pk>/cancelar/", views.cancelar, name="cancelar"),
    path("quadras/<int:quadra_id>/horarios/", views.horarios, name="horarios"),
    path("quadras/<int:quadra_id>/reservar/", views.reservar, name="reservar"),
]
