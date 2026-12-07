from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

urlpatterns = [
    # a pagina inicial manda pro login, quem ja esta logado o login joga direto pra lista de quadras
    path("", RedirectView.as_view(pattern_name="usuarios:login"), name="inicio"),
    path("admin/", admin.site.urls),
    path("quadras/", include("quadras.urls")),
    path("reservas/", include("reservas.urls")),
    path("", include("usuarios.urls")),
]
