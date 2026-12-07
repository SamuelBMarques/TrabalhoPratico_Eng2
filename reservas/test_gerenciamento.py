"""US12, #83: consulta, filtros e alteração de status das reservas pelo administrador."""

from datetime import date, datetime, time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from quadras.services import cadastrar_quadra

from .models import Notificacao, Reserva
from .services import (
    Horario,
    alterar_status_reserva,
    listar_horarios_disponiveis,
    listar_reservas_para_administracao,
)

SEGUNDA = date(2030, 1, 7)
QUARTA = date(2030, 1, 9)
QUARTA_PASSADA = date(2030, 1, 2)
SENHA = "senha-teste-123"


class GerenciamentoReservasTestCase(TestCase):
    """Cenário comum: duas quadras, três contas e reservas de usuários diferentes."""

    @classmethod
    def setUpTestData(cls):
        usuarios = get_user_model().objects
        cls.aluno = usuarios.create_user("aluno@teste.com", "Ana Aluna", SENHA)
        cls.outro = usuarios.create_user("outro@teste.com", "Bruno Outro", SENHA)
        cls.admin = usuarios.create_user("admin@teste.com", "Carla Admin", SENHA, is_staff=True)

        cls.central = cadastrar_quadra("Quadra Central", "Futsal", time(8), time(18), ["seg", "qua"])
        cls.coberta = cadastrar_quadra("Quadra Coberta", "Vôlei", time(8), time(18), ["seg", "qua"])

        cls.da_aluna = Reserva.objects.create(
            usuario=cls.aluno, quadra=cls.central, data=SEGUNDA, hora_inicio=time(8), hora_fim=time(9),
        )
        cls.do_bruno = Reserva.objects.create(
            usuario=cls.outro, quadra=cls.coberta, data=QUARTA, hora_inicio=time(11), hora_fim=time(12),
        )
        cls.cancelada = Reserva.objects.create(
            usuario=cls.outro, quadra=cls.central, data=QUARTA, hora_inicio=time(14), hora_fim=time(15),
            status=Reserva.CANCELADA,
        )

    def setUp(self):
        # todas as reservas do cenário ficam no futuro em relação a este momento
        relogio = patch("django.utils.timezone.now", return_value=timezone.make_aware(datetime(2030, 1, 6, 10)))
        relogio.start()
        self.addCleanup(relogio.stop)
        self.url = reverse("reservas:gerenciar")

    def status_no_banco(self, reserva):
        return Reserva.objects.values_list("status", flat=True).get(pk=reserva.pk)


class ConsultaAdministrativaTests(GerenciamentoReservasTestCase):
    """#79 e #80: consulta das reservas de todos os usuários e filtros combináveis."""

    def test_lista_reservas_de_usuarios_diferentes(self):
        reservas = listar_reservas_para_administracao()

        self.assertEqual(set(reservas), {self.da_aluna, self.do_bruno, self.cancelada})
        self.assertEqual({reserva.usuario for reserva in reservas}, {self.aluno, self.outro})

    def test_filtra_por_data(self):
        self.assertEqual(
            set(listar_reservas_para_administracao(data=QUARTA)),
            {self.do_bruno, self.cancelada},
        )

    def test_filtra_por_quadra(self):
        self.assertEqual(
            set(listar_reservas_para_administracao(quadra=self.central)),
            {self.da_aluna, self.cancelada},
        )

    def test_filtra_por_status(self):
        self.assertEqual(
            list(listar_reservas_para_administracao(status=Reserva.CANCELADA)),
            [self.cancelada],
        )

    def test_combina_os_filtros_e_devolve_so_o_que_corresponde(self):
        self.assertEqual(
            list(listar_reservas_para_administracao(data=QUARTA, quadra=self.central, status=Reserva.CANCELADA)),
            [self.cancelada],
        )
        self.assertEqual(
            list(listar_reservas_para_administracao(data=SEGUNDA, quadra=self.coberta)),
            [],
        )

    def test_tela_apresenta_usuario_quadra_data_horario_e_status(self):
        self.client.force_login(self.admin)

        resposta = self.client.get(self.url)

        self.assertEqual(resposta.status_code, 200)
        self.assertTemplateUsed(resposta, "reservas/minhas.html")
        self.assertContains(resposta, "Ana Aluna")
        self.assertContains(resposta, "Bruno Outro")
        self.assertContains(resposta, "Quadra Central")
        self.assertContains(resposta, "07/01/2030")
        self.assertContains(resposta, "08:00 às 09:00")
        self.assertContains(resposta, "Cancelada")

    def test_tela_aplica_os_filtros_da_consulta(self):
        self.client.force_login(self.admin)

        resposta = self.client.get(self.url, {"quadra": self.coberta.pk, "status": Reserva.CONFIRMADA})

        self.assertEqual(list(resposta.context["reservas"]), [self.do_bruno])
        self.assertNotContains(resposta, "Ana Aluna")

    def test_tela_avisa_quando_nenhuma_reserva_corresponde_aos_filtros(self):
        self.client.force_login(self.admin)

        resposta = self.client.get(self.url, {"data": "2030-01-08"})

        self.assertEqual(list(resposta.context["reservas"]), [])
        self.assertContains(resposta, "Nenhuma reserva encontrada")

    def test_data_invalida_e_apontada_no_formulario(self):
        self.client.force_login(self.admin)

        resposta = self.client.get(self.url, {"data": "32/13/2030"})

        self.assertFormError(resposta.context["filtros"], "data", "Informe uma data válida.")

    def test_consulta_reflete_as_alteracoes_ja_gravadas(self):
        alterar_status_reserva(self.da_aluna, self.admin, Reserva.CANCELADA)

        canceladas = listar_reservas_para_administracao(status=Reserva.CANCELADA)

        self.assertEqual(set(canceladas), {self.da_aluna, self.cancelada})
        self.assertEqual(list(listar_reservas_para_administracao(status=Reserva.CONFIRMADA)), [self.do_bruno])

    def test_usuario_comum_nao_acessa_a_consulta_administrativa(self):
        self.client.force_login(self.aluno)

        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_visitante_e_levado_para_o_login(self):
        resposta = self.client.get(self.url)

        self.assertEqual(resposta.status_code, 302)
        self.assertIn(reverse("usuarios:login"), resposta.headers["Location"])


class AlteracaoStatusTests(GerenciamentoReservasTestCase):
    """#81: alteração do status de uma reserva pelo administrador."""

    def test_administrador_cancela_e_o_horario_volta_a_ficar_livre(self):
        alterar_status_reserva(self.da_aluna, self.admin, Reserva.CANCELADA)

        self.assertEqual(self.status_no_banco(self.da_aluna), Reserva.CANCELADA)
        self.assertIn(Horario(time(8), time(9)), listar_horarios_disponiveis(self.central, SEGUNDA))

    def test_administrador_reconfirma_reserva_cancelada_e_ocupa_o_horario(self):
        alterar_status_reserva(self.cancelada, self.admin, Reserva.CONFIRMADA)

        self.assertEqual(self.status_no_banco(self.cancelada), Reserva.CONFIRMADA)
        self.assertNotIn(Horario(time(14), time(15)), listar_horarios_disponiveis(self.central, QUARTA))

    def test_reconfirmacao_avisa_o_dono_da_reserva(self):
        alterar_status_reserva(self.cancelada, self.admin, Reserva.CONFIRMADA)

        aviso = Notificacao.objects.get(reserva=self.cancelada, tipo=Notificacao.CONFIRMACAO)
        self.assertEqual(aviso.usuario, self.outro)
        self.assertIn("confirmada", aviso.mensagem)

    def test_reconfirmacao_recusada_nao_deixa_aviso(self):
        Reserva.objects.create(
            usuario=self.aluno, quadra=self.central, data=QUARTA, hora_inicio=time(14), hora_fim=time(15),
        )

        with self.assertRaises(ValidationError):
            alterar_status_reserva(self.cancelada, self.admin, Reserva.CONFIRMADA)

        self.assertFalse(Notificacao.objects.filter(reserva=self.cancelada).exists())

    def test_nao_reconfirma_quando_outra_reserva_ja_ocupou_o_horario(self):
        Reserva.objects.create(
            usuario=self.aluno, quadra=self.central, data=QUARTA, hora_inicio=time(14), hora_fim=time(15),
        )

        with self.assertRaises(ValidationError):
            alterar_status_reserva(self.cancelada, self.admin, Reserva.CONFIRMADA)

        self.assertEqual(self.status_no_banco(self.cancelada), Reserva.CANCELADA)
        self.assertEqual(Reserva.objects.filter(quadra=self.central, data=QUARTA, status=Reserva.CONFIRMADA).count(), 1)

    def test_nao_reconfirma_reserva_que_ja_passou(self):
        passada = Reserva.objects.create(
            usuario=self.aluno, quadra=self.central, data=QUARTA_PASSADA, hora_inicio=time(8), hora_fim=time(9),
            status=Reserva.CANCELADA,
        )

        with self.assertRaises(ValidationError):
            alterar_status_reserva(passada, self.admin, Reserva.CONFIRMADA)

        self.assertEqual(self.status_no_banco(passada), Reserva.CANCELADA)

    def test_nao_cancela_reserva_que_ja_comecou(self):
        passada = Reserva.objects.create(
            usuario=self.aluno, quadra=self.coberta, data=QUARTA_PASSADA, hora_inicio=time(8), hora_fim=time(9),
        )

        with self.assertRaises(ValidationError):
            alterar_status_reserva(passada, self.admin, Reserva.CANCELADA)

        self.assertEqual(self.status_no_banco(passada), Reserva.CONFIRMADA)

    def test_repetir_o_status_atual_nao_altera_nada(self):
        with self.assertRaises(ValidationError):
            alterar_status_reserva(self.da_aluna, self.admin, Reserva.CONFIRMADA)

        self.assertEqual(self.status_no_banco(self.da_aluna), Reserva.CONFIRMADA)

    def test_status_desconhecido_e_recusado(self):
        with self.assertRaises(ValidationError):
            alterar_status_reserva(self.da_aluna, self.admin, "arquivada")

        self.assertEqual(self.status_no_banco(self.da_aluna), Reserva.CONFIRMADA)

    def test_usuario_comum_nao_altera_status_nem_da_propria_reserva(self):
        with self.assertRaises(PermissionDenied):
            alterar_status_reserva(self.da_aluna, self.aluno, Reserva.CANCELADA)

        self.assertEqual(self.status_no_banco(self.da_aluna), Reserva.CONFIRMADA)


class AcoesAdministrativasNaTelaTests(GerenciamentoReservasTestCase):
    """#82: ações da interface administrativa e as mensagens de resultado."""

    def alterar(self, reserva, status, filtros=""):
        return self.client.post(
            reverse("reservas:alterar_status", args=[reserva.pk]),
            {"status": status, "filtros_aplicados": filtros},
        )

    def avisos(self, resposta):
        """segue o redirecionamento e devolve as mensagens mostradas ao administrador."""
        return [str(aviso) for aviso in self.client.get(resposta.headers["Location"]).context["messages"]]

    def test_tela_oferece_cancelar_para_confirmada_e_confirmar_para_cancelada(self):
        self.client.force_login(self.admin)

        resposta = self.client.get(self.url)

        self.assertContains(resposta, reverse("reservas:alterar_status", args=[self.da_aluna.pk]))
        self.assertContains(resposta, reverse("reservas:alterar_status", args=[self.cancelada.pk]))

    def test_cancelamento_informa_o_resultado_e_mantem_os_filtros(self):
        self.client.force_login(self.admin)

        resposta = self.alterar(self.da_aluna, Reserva.CANCELADA, f"quadra={self.central.pk}&status=confirmada")

        self.assertEqual(resposta.headers["Location"], f"{self.url}?quadra={self.central.pk}&status=confirmada")
        self.assertEqual(self.status_no_banco(self.da_aluna), Reserva.CANCELADA)
        self.assertIn("agora está cancelada", self.avisos(resposta)[0])

    def test_confirmacao_volta_para_a_consulta_sem_filtros(self):
        self.client.force_login(self.admin)

        resposta = self.alterar(self.cancelada, Reserva.CONFIRMADA)

        self.assertRedirects(resposta, self.url)
        self.assertEqual(self.status_no_banco(self.cancelada), Reserva.CONFIRMADA)


    def test_operacao_invalida_informa_o_erro_e_preserva_a_reserva(self):
        self.client.force_login(self.admin)

        resposta = self.alterar(self.da_aluna, Reserva.CONFIRMADA)

        self.assertEqual(resposta.headers["Location"], self.url)
        self.assertEqual(self.status_no_banco(self.da_aluna), Reserva.CONFIRMADA)
        self.assertEqual(self.avisos(resposta), ["Essa reserva já está confirmada."])

    def test_status_invalido_nao_chega_ao_banco(self):
        self.client.force_login(self.admin)

        self.alterar(self.da_aluna, "arquivada")

        self.assertEqual(self.status_no_banco(self.da_aluna), Reserva.CONFIRMADA)

    def test_filtro_forjado_no_retorno_nao_sai_da_consulta_administrativa(self):
        self.client.force_login(self.admin)

        resposta = self.alterar(self.cancelada, Reserva.CONFIRMADA, "next=https://exemplo.invalido/&data=2030-01-09")

        self.assertEqual(resposta.headers["Location"], f"{self.url}?data=2030-01-09")

    def test_usuario_comum_nao_altera_status_pela_tela(self):
        self.client.force_login(self.aluno)

        resposta = self.alterar(self.da_aluna, Reserva.CANCELADA)

        self.assertEqual(resposta.status_code, 403)
        self.assertEqual(self.status_no_banco(self.da_aluna), Reserva.CONFIRMADA)

    def test_alteracao_de_status_so_aceita_post(self):
        self.client.force_login(self.admin)

        resposta = self.client.get(reverse("reservas:alterar_status", args=[self.da_aluna.pk]))

        self.assertEqual(resposta.status_code, 405)
