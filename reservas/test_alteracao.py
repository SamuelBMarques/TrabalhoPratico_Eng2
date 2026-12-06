"""US09, #78: alteração de reservas no serviço e na interface."""

from datetime import date, datetime, time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from quadras.services import cadastrar_quadra

from .models import Bloqueio, Reserva
from .services import Horario, alterar_reserva, listar_horarios_disponiveis


class AlteracaoReservaTests(TestCase):
    segunda = date(2030, 1, 7)
    quarta = date(2030, 1, 9)

    @classmethod
    def setUpTestData(cls):
        usuarios = get_user_model().objects
        cls.dono = usuarios.create_user("dono@teste.com", "Titular", "senha-teste-123")
        cls.outro = usuarios.create_user("outro@teste.com", "Outro aluno", "senha-teste-123")
        cls.admin = usuarios.create_user(
            "admin@teste.com", "Administrador", "senha-teste-123", is_staff=True,
        )
        cls.quadra = cadastrar_quadra("Quadra Central", "Futsal", time(8), time(18), ["seg", "qua"])
        cls.reserva = Reserva.objects.create(
            quadra=cls.quadra, usuario=cls.dono, data=cls.segunda, hora_inicio=time(8), hora_fim=time(9),
        )
        cls.outra_reserva = Reserva.objects.create(
            quadra=cls.quadra, usuario=cls.outro, data=cls.quarta, hora_inicio=time(11), hora_fim=time(12),
        )
        Bloqueio.objects.create(
            quadra=cls.quadra, data=cls.quarta, hora_inicio=time(12, 30), hora_fim=time(13, 30),
        )

    def setUp(self):
        agora = timezone.make_aware(datetime(2030, 1, 6, 10))
        relogio = patch("django.utils.timezone.now", return_value=agora)
        relogio.start()
        self.addCleanup(relogio.stop)
        self.url = reverse("reservas:editar", args=[self.reserva.pk])
        self.minhas = reverse("reservas:minhas")
        self.estado_original = self.estado_no_banco()

    def estado_no_banco(self, reserva=None):
        reserva = reserva or self.reserva
        return Reserva.objects.values_list(
            "data", "hora_inicio", "hora_fim", "usuario_id", "quadra_id", "status",
        ).get(pk=reserva.pk)

    def enviar_alteracao(self, data, inicio, versao):
        return self.client.post(self.url, {
            "data": data,
            "hora_inicio": inicio,
            "versao_reserva": versao,
        })

    def test_altera_data_e_hora_liberando_o_periodo_anterior(self):
        alterada = alterar_reserva(self.reserva, self.dono, self.quarta, time(14))

        self.assertEqual(alterada.pk, self.reserva.pk)
        self.assertEqual(
            self.estado_no_banco(),
            (self.quarta, time(14), time(15), self.dono.pk, self.quadra.pk, Reserva.CONFIRMADA),
        )
        self.assertEqual(Reserva.objects.count(), 2)
        self.assertIn(Horario(time(8), time(9)), listar_horarios_disponiveis(self.quadra, self.segunda))
        self.assertNotIn(Horario(time(14), time(15)), listar_horarios_disponiveis(self.quadra, self.quarta))

    def test_administrador_pode_alterar_sem_mudar_o_titular(self):
        alterar_reserva(self.reserva, self.admin, self.segunda, time(10))

        self.assertEqual(
            self.estado_no_banco(),
            (self.segunda, time(10), time(11), self.dono.pk, self.quadra.pk, Reserva.CONFIRMADA),
        )

    def test_outro_usuario_nao_pode_alterar_a_reserva(self):
        with self.assertRaises(PermissionDenied):
            alterar_reserva(self.reserva, self.outro, self.quarta, time(14))

        self.assertEqual(self.estado_no_banco(), self.estado_original)

    def test_horario_ocupado_ou_parcialmente_bloqueado_preserva_a_reserva(self):
        for inicio in [time(11), time(12), time(13)]:
            with self.subTest(inicio=inicio):
                with self.assertRaises(ValidationError):
                    alterar_reserva(self.reserva, self.dono, self.quarta, inicio)

                self.assertEqual(self.estado_no_banco(), self.estado_original)
                livres = listar_horarios_disponiveis(self.quadra, self.segunda)
                self.assertNotIn(Horario(time(8), time(9)), livres)

    def test_data_ou_horario_invalidos_preservam_a_reserva(self):
        casos = [
            ("2030-01-09", time(14)),
            (self.quarta, "14:00"),
            (date(2030, 1, 2), time(14)),
            (date(2030, 1, 8), time(14)),
            (self.quarta, time(14, 30)),
            (self.quarta, time(18)),
        ]
        for data, inicio in casos:
            with self.subTest(data=data, inicio=inicio):
                with self.assertRaises(ValidationError):
                    alterar_reserva(self.reserva, self.dono, data, inicio)

                self.assertEqual(self.estado_no_banco(), self.estado_original)

    def test_reservas_canceladas_ou_ja_iniciadas_nao_podem_ser_alteradas(self):
        for data, status in [(self.segunda, Reserva.CANCELADA), (date(2030, 1, 2), Reserva.CONFIRMADA)]:
            with self.subTest(data=data, status=status):
                reserva = Reserva.objects.create(
                    quadra=self.quadra, usuario=self.dono, data=data, hora_inicio=time(9), hora_fim=time(10),
                    status=status,
                )
                original = self.estado_no_banco(reserva)

                with self.assertRaises(ValidationError):
                    alterar_reserva(reserva, self.dono, self.quarta, time(14))

                self.assertEqual(self.estado_no_banco(reserva), original)

    def test_banco_recusa_conflito_mesmo_apos_consulta_indicar_horario_livre(self):
        estado_outra_reserva = self.estado_no_banco(self.outra_reserva)
        with patch("reservas.services.listar_horarios_disponiveis", return_value=[Horario(time(11), time(12))]):
            with self.assertRaises(ValidationError):
                alterar_reserva(self.reserva, self.dono, self.quarta, time(11))

        self.assertEqual(self.estado_no_banco(), self.estado_original)
        self.assertEqual(self.estado_no_banco(self.outra_reserva), estado_outra_reserva)
        self.assertEqual(
            (self.reserva.data, self.reserva.hora_inicio, self.reserva.hora_fim),
            (self.segunda, time(8), time(9)),
        )

    def test_cancelamento_ocorrido_apos_carregar_a_reserva_impede_alteracao(self):
        # Simula o cancelamento feito por outra requisição após carregar a reserva.
        Reserva.objects.filter(pk=self.reserva.pk).update(status=Reserva.CANCELADA)

        with self.assertRaises(ValidationError):
            alterar_reserva(self.reserva, self.dono, self.quarta, time(14))

        self.assertEqual(self.estado_no_banco(), (*self.estado_original[:-1], Reserva.CANCELADA))

    def test_interface_exibe_horarios_livres_e_confirma_alteracao(self):
        self.client.force_login(self.dono)
        self.assertContains(self.client.get(self.minhas), self.url)

        consulta = self.client.get(self.url, {"data": self.quarta.isoformat()})
        self.assertContains(consulta, "07/01/2030 · 08:00 às 09:00")
        self.assertContains(consulta, "14:00 às 15:00")
        self.assertNotContains(consulta, "11:00 às 12:00")
        self.assertNotContains(consulta, "12:00 às 13:00")

        resposta = self.enviar_alteracao(self.quarta.isoformat(), "14:00:00", consulta.context["versao_reserva"])

        self.assertRedirects(resposta, self.minhas, fetch_redirect_response=False)
        self.assertContains(
            self.client.get(self.minhas), "Reserva alterada: Quadra Central, 09/01/2030, das 14:00 às 15:00.",
        )
        self.assertEqual(self.estado_no_banco()[:3], (self.quarta, time(14), time(15)))

    def test_interface_exige_login_e_bloqueia_acesso_de_outro_usuario(self):
        self.client.force_login(self.dono)
        versao = self.client.get(self.url).context["versao_reserva"]
        self.client.logout()
        login = reverse("usuarios:login")

        self.assertRedirects(self.client.get(self.url), f"{login}?next={self.url}")
        resposta = self.enviar_alteracao(self.quarta.isoformat(), "14:00:00", versao)
        self.assertRedirects(resposta, f"{login}?next={self.url}")
        self.client.force_login(self.outro)
        self.assertNotContains(self.client.get(self.minhas), self.url)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.enviar_alteracao(self.quarta.isoformat(), "14:00:00", versao).status_code, 403)
        self.assertEqual(self.estado_no_banco(), self.estado_original)

    def test_interface_recusa_horario_que_foi_ocupado_apos_a_consulta(self):
        self.client.force_login(self.dono)
        consulta = self.client.get(self.url, {"data": self.quarta.isoformat()})
        self.assertContains(consulta, "14:00 às 15:00")
        Reserva.objects.create(
            quadra=self.quadra, usuario=self.outro, data=self.quarta, hora_inicio=time(14), hora_fim=time(15),
        )

        resposta = self.enviar_alteracao(self.quarta.isoformat(), "14:00:00", consulta.context["versao_reserva"])

        self.assertContains(resposta, "Esse horário não está mais disponível.")
        self.assertContains(resposta, "07/01/2030 · 08:00 às 09:00")
        self.assertEqual(self.estado_no_banco(), self.estado_original)

    def test_formulario_de_aba_antiga_preserva_a_alteracao_mais_recente(self):
        self.client.force_login(self.dono)
        primeira_aba = self.client.get(self.url, {"data": self.quarta.isoformat()})
        segunda_aba = self.client.get(self.url)

        resposta = self.enviar_alteracao(self.quarta.isoformat(), "14:00:00", primeira_aba.context["versao_reserva"])
        self.assertRedirects(resposta, self.minhas)
        estado_atualizado = self.estado_no_banco()

        resposta = self.enviar_alteracao(self.segunda.isoformat(), "10:00:00", segunda_aba.context["versao_reserva"])

        self.assertContains(resposta, "o formulário estava desatualizado", status_code=409)
        self.assertContains(resposta, "09/01/2030 · 14:00 às 15:00", status_code=409)
        self.assertEqual(estado_atualizado[:3], (self.quarta, time(14), time(15)))
        self.assertEqual(self.estado_no_banco(), estado_atualizado)
