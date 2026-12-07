"""Serviços de disponibilidade, criação, alteração e cancelamento de reservas."""
import datetime
from typing import NamedTuple

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F, Q, QuerySet
from django.utils import timezone

from quadras.models import HorarioFuncionamento, Quadra

from .models import Bloqueio, Notificacao, Reserva

DURACAO_HORARIO = datetime.timedelta(hours=1)


class Horario(NamedTuple):
    inicio: datetime.time
    fim: datetime.time


def gerar_horarios_de_funcionamento(quadra: Quadra, data: datetime.date) -> list[Horario]:
    """divide o funcionamento do dia em horarios de 1 hora, a partir da abertura."""
    # weekday() comeca na segunda, mesma ordem de Quadra.DIAS_SEMANA
    codigo_do_dia = Quadra.DIAS_SEMANA[data.weekday()][0]
    horarios_detalhados = HorarioFuncionamento.objects.filter(quadra=quadra, dia_semana=codigo_do_dia)
    if horarios_detalhados.exists():
        intervalos = []
        # se o dia tem blocos, so os ativos contam, todos desativados fecha o dia
        for horario in horarios_detalhados.filter(ativo=True):
            inicio = datetime.datetime.combine(data, horario.hora_inicio)
            fechamento = datetime.datetime.combine(data, horario.hora_fim)
            while inicio + DURACAO_HORARIO <= fechamento:
                fim = inicio + DURACAO_HORARIO
                intervalos.append(Horario(inicio.time(), fim.time()))
                inicio = fim
        return intervalos

    if codigo_do_dia not in quadra.dias_funcionamento:
        return []

    horarios = []
    inicio = datetime.datetime.combine(data, quadra.horario_abertura)
    fechamento = datetime.datetime.combine(data, quadra.horario_fechamento)
    # um pedaco menor que 1 hora no fim do dia nao vira horario
    while inicio + DURACAO_HORARIO <= fechamento:
        fim = inicio + DURACAO_HORARIO
        horarios.append(Horario(inicio.time(), fim.time()))
        inicio = fim
    return horarios


def buscar_periodos_ocupados(quadra: Quadra, data: datetime.date, *, ignorar_reserva_id: int | None = None) -> list[Horario]:
    """junta as reservas confirmadas e os bloqueios da quadra na data."""
    # reserva cancelada nao entra aqui, entao o horario dela volta a ficar livre na hora
    reservas = Reserva.objects.filter(quadra=quadra, data=data, status=Reserva.CONFIRMADA)
    if ignorar_reserva_id is not None:
        reservas = reservas.exclude(pk=ignorar_reserva_id)
    bloqueios = Bloqueio.objects.filter(quadra=quadra, data=data)
    periodos = list(reservas.values_list("hora_inicio", "hora_fim")) + list(bloqueios.values_list("hora_inicio", "hora_fim"))
    return [Horario(inicio, fim) for inicio, fim in periodos]


def listar_horarios_disponiveis(
    quadra: Quadra,
    data: datetime.date,
    agora: datetime.datetime | None = None,
    *,
    ignorar_reserva_id: int | None = None,
) -> list[Horario]:
    """retorna os horarios livres da quadra na data, sem os que ja passaram."""
    if not quadra.ativa:
        return []

    agora = agora or timezone.localtime()
    if data < agora.date():
        return []

    horarios = gerar_horarios_de_funcionamento(quadra, data)
    if data == agora.date():
        horarios = [horario for horario in horarios if horario.inicio > agora.time()]

    ocupados = buscar_periodos_ocupados(quadra, data, ignorar_reserva_id=ignorar_reserva_id)
    return [
        horario for horario in horarios
        if not any(horario.inicio < ocupado.fim and ocupado.inicio < horario.fim for ocupado in ocupados)
    ]


def horario_esta_disponivel(quadra: Quadra, data: datetime.date, inicio: datetime.time, fim: datetime.time) -> bool:
    """confere de novo um horario escolhido, usado pela criacao da reserva antes de salvar."""
    return Horario(inicio, fim) in listar_horarios_disponiveis(quadra, data)


def serializar_operacoes_da_quadra(quadra):
    # Atualizacao neutra adquire o bloqueio de escrita tambem no SQLite.
    # Deve ser chamada dentro da transacao, antes de consultar disponibilidade.
    Quadra.objects.filter(pk=quadra.pk).update(ativa=F("ativa"))
    quadra.refresh_from_db()


@transaction.atomic
def criar_reserva(usuario, quadra: Quadra, data: datetime.date, inicio: datetime.time) -> Reserva:
    """valida a disponibilidade e registra a reserva do usuario."""
    fim = (datetime.datetime.combine(data, inicio) + DURACAO_HORARIO).time()
    erro = ValidationError("Esse horário não está mais disponível. Escolha outro.")

    serializar_operacoes_da_quadra(quadra)
    if not horario_esta_disponivel(quadra, data, inicio, fim):
        raise erro

    try:
        with transaction.atomic():
            reserva = Reserva.objects.create(usuario=usuario, quadra=quadra, data=data, hora_inicio=inicio, hora_fim=fim)
            registrar_notificacao(reserva, Notificacao.CONFIRMACAO)
            return reserva
    except IntegrityError:
        # outra pessoa reservou o mesmo horario entre a verificacao e o registro
        raise erro from None


def listar_reservas_para_administracao(
    *,
    data: datetime.date | None = None,
    quadra: Quadra | None = None,
    status: str | None = None,
) -> QuerySet[Reserva]:
    """Reservas de todos os usuarios, com os filtros de data, quadra e status combinaveis."""
    # usuario e quadra ja vem juntos para a tela nao fazer uma consulta por reserva
    reservas = Reserva.objects.select_related("quadra", "usuario").order_by("-data", "-hora_inicio")
    if data is not None:
        reservas = reservas.filter(data=data)
    if quadra is not None:
        reservas = reservas.filter(quadra=quadra)
    if status:
        reservas = reservas.filter(status=status)
    return reservas


def listar_reservas_do_usuario(usuario) -> QuerySet[Reserva]:
    """retorna as reservas da propria conta, da mais recente para a mais antiga, com o status atual."""
    # a quadra ja vem junto para a tela nao fazer uma consulta por reserva
    return Reserva.objects.filter(usuario=usuario).select_related("quadra").order_by("-data", "-hora_inicio")


def listar_historico_do_usuario(usuario, *, data=None, quadra=None, status="", agora=None):
    """Consulta somente reservas encerradas ou canceladas da propria conta."""
    agora = agora or timezone.localtime()
    encerradas = Q(data__lt=agora.date()) | Q(data=agora.date(), hora_fim__lte=agora.time())
    reservas = listar_reservas_do_usuario(usuario).filter(Q(status=Reserva.CANCELADA) | encerradas)
    if data:
        reservas = reservas.filter(data=data)
    if quadra:
        reservas = reservas.filter(quadra=quadra)
    if status == "concluida":
        reservas = reservas.filter(encerradas, status=Reserva.CONFIRMADA)
    elif status:
        reservas = reservas.filter(status=status)
    return reservas.order_by("-data", "-hora_inicio", "-pk")


@transaction.atomic
def alterar_reserva(
    reserva: Reserva,
    usuario,
    data: datetime.date,
    inicio: datetime.time,
    agora: datetime.datetime | None = None,
) -> Reserva:
    """Altera o período de uma reserva confirmada na mesma quadra."""
    if reserva.usuario_id != usuario.pk and not usuario.is_staff:
        raise PermissionDenied
    if reserva.status != Reserva.CONFIRMADA:
        raise ValidationError("Só é possível alterar reservas confirmadas.")

    agora = agora or timezone.localtime()
    inicio_original = timezone.make_aware(datetime.datetime.combine(reserva.data, reserva.hora_inicio))
    if inicio_original <= agora:
        raise ValidationError("Não é possível alterar uma reserva que já começou ou já passou.")

    if not isinstance(data, datetime.date) or isinstance(data, datetime.datetime):
        raise ValidationError("Informe uma data válida.")
    if not isinstance(inicio, datetime.time):
        raise ValidationError("Informe um horário válido.")

    serializar_operacoes_da_quadra(reserva.quadra)
    horarios = listar_horarios_disponiveis(reserva.quadra, data, agora, ignorar_reserva_id=reserva.pk)
    horario = next((horario for horario in horarios if horario.inicio == inicio), None)
    if horario is None:
        raise ValidationError("Esse horário não está mais disponível. Escolha outro.")

    mudou = (data, horario.inicio, horario.fim) != (reserva.data, reserva.hora_inicio, reserva.hora_fim)

    # Evita sobrescrever um cancelamento ou uma alteração feita após a leitura da reserva.
    try:
        with transaction.atomic():
            atualizadas = Reserva.objects.filter(
                pk=reserva.pk,
                status=Reserva.CONFIRMADA,
                data=reserva.data,
                hora_inicio=reserva.hora_inicio,
                hora_fim=reserva.hora_fim,
            ).update(data=data, hora_inicio=horario.inicio, hora_fim=horario.fim)
            if not atualizadas:
                raise ValidationError("A reserva mudou desde a consulta. Atualize os dados e tente novamente.")
            reserva.data = data
            reserva.hora_inicio = horario.inicio
            reserva.hora_fim = horario.fim
            if mudou:
                registrar_notificacao(reserva, Notificacao.ALTERACAO)
    except IntegrityError:
        raise ValidationError("Esse horário não está mais disponível. Escolha outro.") from None

    return reserva


"""funcao que cancela uma reserva, conferindo dono, status e se ainda nao comecou"""
def cancelar_reserva(reserva: Reserva, usuario, agora: datetime.datetime | None = None) -> Reserva:
    # usuario comum so mexe na propria reserva, admin pode cancelar qualquer uma
    if reserva.usuario_id != usuario.pk and not usuario.is_staff:
        raise PermissionDenied

    # so reserva confirmada pode ser cancelada
    if reserva.status != Reserva.CONFIRMADA:
        raise ValidationError("Essa reserva já foi cancelada.")

    # junta data e hora pra comparar com o momento atual
    agora = agora or timezone.localtime()
    inicio = timezone.make_aware(datetime.datetime.combine(reserva.data, reserva.hora_inicio))

    # reserva que ja comecou ou ja passou nao da mais pra cancelar
    if inicio <= agora:
        raise ValidationError("Não é possível cancelar uma reserva que já começou ou já passou.")

    # muda so o status, a reserva continua no historico
    with transaction.atomic():
        atualizadas = Reserva.objects.filter(
            pk=reserva.pk, status=Reserva.CONFIRMADA, data=reserva.data,
            hora_inicio=reserva.hora_inicio, hora_fim=reserva.hora_fim,
        ).update(status=Reserva.CANCELADA)
        if not atualizadas:
            raise ValidationError("A reserva mudou desde a consulta. Atualize os dados e tente novamente.")
        registrar_notificacao(reserva, Notificacao.CANCELAMENTO)
    reserva.status = Reserva.CANCELADA
    return reserva


def confirmar_reserva(reserva: Reserva, usuario, agora: datetime.datetime | None = None) -> Reserva:
    """Reconfirma uma reserva cancelada, desde que o horário continue livre."""
    if not usuario.is_staff:
        raise PermissionDenied

    if reserva.status == Reserva.CONFIRMADA:
        raise ValidationError("Essa reserva já está confirmada.")

    agora = agora or timezone.localtime()
    indisponivel = "O horário dessa reserva não está mais disponível. Não é possível confirmá-la de novo."

    # a própria reserva fica de fora da busca para o período dela não contar como ocupado
    horarios = listar_horarios_disponiveis(reserva.quadra, reserva.data, agora, ignorar_reserva_id=reserva.pk)
    if Horario(reserva.hora_inicio, reserva.hora_fim) not in horarios:
        raise ValidationError(indisponivel)

    try:
        with transaction.atomic():
            atualizadas = Reserva.objects.filter(pk=reserva.pk, status=Reserva.CANCELADA).update(status=Reserva.CONFIRMADA)
            if not atualizadas:
                raise ValidationError("A reserva mudou desde a consulta. Atualize os dados e tente novamente.")
            registrar_notificacao(reserva, Notificacao.CONFIRMACAO)
    except IntegrityError:
        # outra pessoa reservou o mesmo horário entre a verificação e o registro
        raise ValidationError(indisponivel) from None

    reserva.status = Reserva.CONFIRMADA
    return reserva


def alterar_status_reserva(reserva: Reserva, usuario, status: str, agora: datetime.datetime | None = None) -> Reserva:
    """Aplica o status pedido pelo administrador reusando as regras de cada operação."""
    if not usuario.is_staff:
        raise PermissionDenied

    rotulos = dict(Reserva.STATUS)
    if status not in rotulos:
        raise ValidationError("Informe um status válido.")
    if status == reserva.status:
        raise ValidationError(f"Essa reserva já está {rotulos[status].lower()}.")

    if status == Reserva.CANCELADA:
        return cancelar_reserva(reserva, usuario, agora)
    return confirmar_reserva(reserva, usuario, agora)


def registrar_notificacao(reserva: Reserva, tipo: str) -> Notificacao:
    """Guarda o texto do evento para preservar os dados informados naquele momento."""
    acoes = {
        Notificacao.CONFIRMACAO: "confirmada",
        Notificacao.ALTERACAO: "alterada",
        Notificacao.CANCELAMENTO: "cancelada",
    }
    mensagem = (
        f"Reserva #{reserva.pk} {acoes[tipo]}: {reserva.quadra.nome}, "
        f"{reserva.data:%d/%m/%Y}, das {reserva.hora_inicio:%H:%M} às {reserva.hora_fim:%H:%M}."
    )
    return Notificacao.objects.create(usuario_id=reserva.usuario_id, reserva=reserva, tipo=tipo, mensagem=mensagem)


def listar_notificacoes_do_usuario(usuario):
    return Notificacao.objects.filter(usuario=usuario)


def marcar_notificacao_como_lida(notificacao: Notificacao, usuario):
    if notificacao.usuario_id != usuario.pk:
        raise PermissionDenied
    Notificacao.objects.filter(pk=notificacao.pk, usuario=usuario, lida=False).update(lida=True)


def exigir_administrador_de_reservas(usuario):
    if not usuario.is_authenticated or not usuario.is_staff:
        raise PermissionDenied


def listar_bloqueios(usuario):
    exigir_administrador_de_reservas(usuario)
    return Bloqueio.objects.select_related("quadra").order_by("-data", "hora_inicio", "pk")


def versoes_das_reservas(reservas):
    return [[r.pk, r.data.isoformat(), r.hora_inicio.isoformat(), r.hora_fim.isoformat()] for r in reservas]


class ReservasConflitantes(ValidationError):
    def __init__(self, reservas):
        self.reservas = reservas
        super().__init__("Existem reservas nesse período. Confira os conflitos antes de confirmar o cancelamento e o bloqueio.")


@transaction.atomic
def cadastrar_bloqueio(usuario, quadra, data, inicio, fim, motivo="", *, cancelar_conflitantes=False, reservas_confirmadas=None):
    exigir_administrador_de_reservas(usuario)
    serializar_operacoes_da_quadra(quadra)
    bloqueio = Bloqueio(quadra=quadra, data=data, hora_inicio=inicio, hora_fim=fim, motivo=motivo.strip())
    bloqueio.full_clean()
    agora = timezone.localtime()
    inicio_bloqueio = timezone.make_aware(datetime.datetime.combine(bloqueio.data, bloqueio.hora_inicio))
    if inicio_bloqueio <= agora:
        raise ValidationError({"data": "Escolha um período que ainda não começou."})
    if Bloqueio.objects.filter(quadra=quadra, data=bloqueio.data, hora_inicio__lt=bloqueio.hora_fim, hora_fim__gt=bloqueio.hora_inicio).exists():
        raise ValidationError({"hora_inicio": "Esse período conflita com outro bloqueio da quadra."})
    conflitos = list(Reserva.objects.filter(
        quadra=quadra, data=bloqueio.data, status=Reserva.CONFIRMADA,
        hora_inicio__lt=bloqueio.hora_fim, hora_fim__gt=bloqueio.hora_inicio,
    ).select_related("usuario", "quadra").order_by("pk"))
    if any(timezone.make_aware(datetime.datetime.combine(r.data, r.hora_inicio)) <= agora for r in conflitos):
        raise ValidationError("O bloqueio atinge uma reserva já iniciada. Escolha outro período.")
    if conflitos:
        if not cancelar_conflitantes or reservas_confirmadas != versoes_das_reservas(conflitos):
            raise ReservasConflitantes(conflitos)
        for reserva in conflitos:
            cancelar_reserva(reserva, usuario, agora)
    bloqueio.save()
    return bloqueio


@transaction.atomic
def remover_bloqueio(bloqueio, usuario):
    exigir_administrador_de_reservas(usuario)
    serializar_operacoes_da_quadra(bloqueio.quadra)
    bloqueio.delete()
