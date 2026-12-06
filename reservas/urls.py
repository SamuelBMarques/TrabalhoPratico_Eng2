from django.urls import path

from . import views

app_name = "reservas"

urlpatterns = [
    path("historico/", views.historico, name="historico"),
    path("minhas/", views.minhas, name="minhas"),
    path("<int:pk>/editar/", views.editar, name="editar"),
    path("<int:pk>/cancelar/", views.cancelar, name="cancelar"),
    path("quadras/<int:quadra_id>/horarios/", views.horarios, name="horarios"),
    path("quadras/<int:quadra_id>/reservar/", views.reservar, name="reservar"),
]
