from django.urls import path

from . import views

app_name = "reservas"

urlpatterns = [
    path("minhas/", views.minhas, name="minhas"),
    path("quadras/<int:quadra_id>/horarios/", views.horarios, name="horarios"),
    path("quadras/<int:quadra_id>/reservar/", views.reservar, name="reservar"),
]