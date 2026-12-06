"""views relacionadas a consulta de horarios, a criacao e ao cancelamento de reservas."""
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.signing import Signer
from django.http import QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.http import require_POST, require_http_methods

from quadras.models import Quadra
from quadras.views import exigir_administrador

from .forms import (
    AlterarReservaForm,
    AlterarStatusReservaForm,
    ConsultaHorariosForm,
    FiltroReservasForm,
    ReservaForm,
)
from .models import Reserva
from .services import (
    alterar_reserva,
    alterar_status_reserva,
    cancelar_reserva,
    criar_reserva,
    listar_horarios_disponiveis,
    listar_reservas_do_usuario,
    listar_reservas_para_administracao,
)

# campos que a tela administrativa carrega entre a consulta e as acoes
FILTROS_RESERVAS = ("data", "quadra", "status")


def horarios(request, quadra_id):
    """mostra os horarios livres de uma quadra na data escolhida (hoje, se nenhuma for informada)."""
    quadra = get_object_or_404(Quadra, pk=quadra_id)
    form = ConsultaHorariosForm(request.GET or {"data": timezone.localdate()})

    data = None
    horarios_livres = []
    if form.is_valid():
        data = form.cleaned_data["data"]
        horarios_livres = listar_horarios_disponiveis(quadra, data)

    return render(request, "reservas/horarios.html", {"quadra": quadra, "form": form, "data": data, "horarios": horarios_livres})


@login_required
def reservar(request, quadra_id):
    """cria a reserva do usuario logado e volta para os horarios da mesma data."""
    quadra = get_object_or_404(Quadra, pk=quadra_id)
    url_horarios = reverse("reservas:horarios", args=[quadra.pk])

    # quem caiu no login no meio de uma reserva volta pra ca por GET
    if request.method != "POST":
        return redirect(url_horarios)

    form = ReservaForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Não foi possível reservar. Escolha um horário da lista.")
        return redirect(url_horarios)

    data = form.cleaned_data["data"]
    try:
        reserva = criar_reserva(request.user, quadra, data, form.cleaned_data["hora_inicio"])
    except ValidationError as erro:
        messages.error(request, erro.messages[0])
    else:
        messages.success(request, f"Reserva confirmada: {quadra.nome}, {reserva.data:%d/%m/%Y}, das {reserva.hora_inicio:%H:%M} às {reserva.hora_fim:%H:%M}.")
    return redirect(f"{url_horarios}?data={data.isoformat()}")


@login_required
def minhas(request):
    """lista as reservas do usuario logado, sem acesso as de outras contas."""
    # hoje vai pra tela pra mostrar o link de horarios so nas reservas canceladas que ainda nao passaram
    return render(request, "reservas/minhas.html", {"reservas": listar_reservas_do_usuario(request.user), "hoje": timezone.localdate()})


@login_required
def gerenciar(request):
    """lista as reservas de todos os usuarios para o administrador, com os filtros aplicados."""
    bloqueio = exigir_administrador(request)
    if bloqueio:
        return bloqueio

    filtros = FiltroReservasForm(request.GET)
    return render(request, "reservas/minhas.html", {
        "reservas": listar_reservas_para_administracao(**filtros.filtros()),
        "hoje": timezone.localdate(),
        "gerenciando": True,
        "filtros": filtros,
        # os filtros viajam junto com as acoes para a tela voltar com a mesma consulta
        "filtros_aplicados": request.GET.urlencode(),
    })


@login_required
@require_POST
def alterar_status(request, pk):
    """aplica o novo status pedido pelo administrador e volta para a consulta filtrada."""
    bloqueio = exigir_administrador(request)
    if bloqueio:
        return bloqueio

    reserva = get_object_or_404(Reserva.objects.select_related("quadra", "usuario"), pk=pk)
    form = AlterarStatusReservaForm(request.POST)
    if not form.is_valid():
        messages.error(request, form.errors["status"][0])
    else:
        try:
            alterar_status_reserva(reserva, request.user, form.cleaned_data["status"])
        except ValidationError as erro:
            messages.error(request, erro.messages[0])
        else:
            messages.success(
                request,
                f"Reserva de {reserva.usuario.nome} ({reserva.quadra.nome}, {reserva.data:%d/%m/%Y}, "
                f"às {reserva.hora_inicio:%H:%M}) agora está {reserva.get_status_display().lower()}.",
            )

    return redirect(url_da_consulta(request.POST.get("filtros_aplicados", "")))


def url_da_consulta(filtros_aplicados: str) -> str:
    """monta a URL da consulta administrativa preservando so os filtros conhecidos."""
    enviados = QueryDict(filtros_aplicados)
    filtros = {campo: enviados[campo] for campo in FILTROS_RESERVAS if enviados.get(campo)}
    url = reverse("reservas:gerenciar")
    return f"{url}?{urlencode(filtros)}" if filtros else url


@login_required
@require_http_methods(["GET", "POST"])
def editar(request, pk):
    reserva = get_object_or_404(Reserva.objects.select_related("quadra"), pk=pk)
    if reserva.usuario_id != request.user.pk and not request.user.is_staff:
        raise PermissionDenied
    # o administrador mexendo na reserva de outra pessoa volta para a consulta administrativa
    destino = "reservas:minhas" if reserva.usuario_id == request.user.pk else "reservas:gerenciar"
    if not reserva.pode_cancelar:
        messages.error(request, "Só é possível alterar reservas confirmadas que ainda não começaram.")
        return redirect(destino)

    salvando = request.method == "POST"
    # Vincula o formulário ao período que o usuário viu antes de editar.
    versao_reserva = Signer(salt="reservas.editar").sign_object([
        reserva.pk,
        reserva.data.isoformat(),
        reserva.hora_inicio.isoformat(),
        reserva.hora_fim.isoformat(),
    ])
    formulario_desatualizado = salvando and not constant_time_compare(
        request.POST.get("versao_reserva", ""), versao_reserva,
    )
    dados_data = request.POST if salvando else request.GET or {"data": reserva.data.isoformat()}
    consulta = ConsultaHorariosForm({"data": dados_data.get("data")})
    data = consulta.cleaned_data["data"] if consulta.is_valid() else None
    horarios = []
    if data is not None:
        horarios = listar_horarios_disponiveis(reserva.quadra, data, ignorar_reserva_id=reserva.pk)

    pode_enviar = salvando and not formulario_desatualizado
    initial = {}
    if data == reserva.data and not formulario_desatualizado:
        initial["hora_inicio"] = reserva.hora_inicio.isoformat()
    form = AlterarReservaForm(request.POST if pode_enviar else None, horarios=horarios, initial=initial)
    if pode_enviar and data is not None and form.is_valid():
        try:
            reserva = alterar_reserva(reserva, request.user, data, form.cleaned_data["hora_inicio"])
        except ValidationError as erro:
            form.add_error(None, erro)
        else:
            messages.success(
                request,
                f"Reserva alterada: {reserva.quadra.nome}, {reserva.data:%d/%m/%Y}, "
                f"das {reserva.hora_inicio:%H:%M} às {reserva.hora_fim:%H:%M}.",
            )
            return redirect(destino)

    return render(request, "reservas/editar.html", {
        "reserva": reserva, "consulta": consulta, "form": form, "data": data, "horarios": horarios,
        "versao_reserva": versao_reserva, "formulario_desatualizado": formulario_desatualizado,
    }, status=409 if formulario_desatualizado else 200)


"""funcao que recebe o pedido de cancelamento e mostra o resultado na tela"""
@login_required
@require_POST
def cancelar(request, pk):
    # se a reserva nao existe ja devolve pagina nao encontrada
    reserva = get_object_or_404(Reserva, pk=pk)

    try:
        cancelar_reserva(reserva, request.user)
    except ValidationError as erro:
        messages.error(request, erro.messages[0])
    else:
        messages.success(request, f"Reserva cancelada: {reserva.quadra.nome}, {reserva.data:%d/%m/%Y}, das {reserva.hora_inicio:%H:%M} às {reserva.hora_fim:%H:%M}. O horário já está livre para novas reservas.")

    return redirect("reservas:minhas")
