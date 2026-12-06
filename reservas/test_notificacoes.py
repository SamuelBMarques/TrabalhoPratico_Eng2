"""US15: eventos persistidos, transacoes, leitura e isolamento por usuario."""
from datetime import date, datetime, time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from quadras.services import cadastrar_quadra
from .models import Notificacao, Reserva
from .services import alterar_reserva, cancelar_reserva, criar_reserva, marcar_notificacao_como_lida


class NotificacoesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.usuario = get_user_model().objects.create_user("notificacao@teste.com", "Titular", "senha-teste")
        cls.outro = get_user_model().objects.create_user("outro@teste.com", "Outro", "senha-teste")
        cls.admin = get_user_model().objects.create_user("admin@teste.com", "Admin", "senha-teste", is_staff=True)
        cls.quadra = cadastrar_quadra("Central", "Futsal", time(8), time(18), ["seg", "ter"])
        cls.data = date(2030, 1, 7)

    def setUp(self):
        relogio = patch("django.utils.timezone.now", return_value=timezone.make_aware(datetime(2030, 1, 6, 10)))
        relogio.start()
        self.addCleanup(relogio.stop)
        self.client.force_login(self.usuario)
        self.url = reverse("reservas:notificacoes")

    def criar(self):
        return criar_reserva(self.usuario, self.quadra, self.data, time(9))

    def test_confirmacao_persistida_com_dados_da_reserva(self):
        reserva = self.criar()
        aviso = Notificacao.objects.get()
        self.assertEqual((aviso.usuario, aviso.reserva, aviso.tipo, aviso.lida), (self.usuario, reserva, Notificacao.CONFIRMACAO, False))
        for dado in [f"#{reserva.pk}", "confirmada", "Central", "07/01/2030", "09:00", "10:00"]:
            self.assertIn(dado, aviso.mensagem)

    def test_alteracao_e_cancelamento_por_admin_notificam_o_titular(self):
        reserva = self.criar()
        primeira = Notificacao.objects.get().mensagem
        alterar_reserva(reserva, self.admin, date(2030, 1, 8), time(11))
        cancelar_reserva(reserva, self.admin)
        avisos = list(Notificacao.objects.order_by("pk"))
        self.assertEqual([a.tipo for a in avisos], ["confirmacao", "alteracao", "cancelamento"])
        self.assertTrue(all(a.usuario_id == self.usuario.pk for a in avisos))
        self.assertEqual(avisos[0].mensagem, primeira)
        self.assertIn("08/01/2030", avisos[1].mensagem)
        self.assertIn("11:00", avisos[2].mensagem)

    def test_criacao_conflitante_nao_gera_notificacao(self):
        self.criar()
        with self.assertRaises(ValidationError):
            self.criar()
        self.assertEqual(Notificacao.objects.count(), 1)

    def test_alteracao_sem_mudanca_nao_gera_notificacao(self):
        reserva = self.criar()
        alterar_reserva(reserva, self.usuario, reserva.data, reserva.hora_inicio)
        self.assertEqual(Notificacao.objects.count(), 1)

    def test_alteracao_invalida_e_acesso_alheio_nao_notificam(self):
        reserva = self.criar()
        with self.assertRaises(ValidationError):
            alterar_reserva(reserva, self.usuario, self.data, time(23))
        with self.assertRaises(PermissionDenied):
            cancelar_reserva(reserva, self.outro)
        self.assertEqual(Notificacao.objects.count(), 1)

    def test_cancelamento_repetido_ou_desatualizado_nao_duplica(self):
        reserva = self.criar()
        copia = Reserva.objects.get(pk=reserva.pk)
        cancelar_reserva(reserva, self.usuario)
        for alvo in [reserva, copia]:
            with self.subTest(alvo=alvo), self.assertRaises(ValidationError):
                cancelar_reserva(alvo, self.usuario)
        self.assertEqual(Notificacao.objects.count(), 2)

    def test_transacao_externa_desfaz_reserva_e_notificacao(self):
        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                self.criar()
                raise RuntimeError("rollback")
        self.assertFalse(Reserva.objects.exists())
        self.assertFalse(Notificacao.objects.exists())

    def test_falha_ao_notificar_desfaz_criacao(self):
        with patch("reservas.services.registrar_notificacao", side_effect=IntegrityError):
            with self.assertRaises(ValidationError):
                self.criar()
        self.assertFalse(Reserva.objects.exists())

    def test_falha_ao_notificar_desfaz_alteracao_e_cancelamento(self):
        reserva = self.criar()
        with patch("reservas.services.registrar_notificacao", side_effect=IntegrityError):
            with self.assertRaises(ValidationError):
                alterar_reserva(reserva, self.usuario, self.data, time(11))
            reserva.refresh_from_db()
            self.assertEqual(reserva.hora_inicio, time(9))
            with self.assertRaises(IntegrityError):
                cancelar_reserva(reserva, self.usuario)
        reserva.refresh_from_db()
        self.assertEqual(reserva.status, Reserva.CONFIRMADA)
        self.assertEqual(Notificacao.objects.count(), 1)

    def test_lista_e_leitura_apenas_do_titular_inclusive_para_admin(self):
        self.criar()
        aviso = Notificacao.objects.get()
        ler = reverse("reservas:ler_notificacao", args=[aviso.pk])
        for usuario in [self.outro, self.admin]:
            self.client.force_login(usuario)
            self.assertContains(self.client.get(self.url), "Nenhuma notificação")
            self.assertEqual(self.client.post(ler).status_code, 404)
            with self.assertRaises(PermissionDenied):
                marcar_notificacao_como_lida(aviso, usuario)
        aviso.refresh_from_db()
        self.assertFalse(aviso.lida)

    def test_marcar_lida_por_post_e_idempotente_preserva_reserva(self):
        reserva = self.criar()
        aviso = Notificacao.objects.get()
        ler = reverse("reservas:ler_notificacao", args=[aviso.pk])
        self.assertEqual(self.client.get(ler).status_code, 405)
        self.assertEqual(self.client.get(self.url).context["nao_lidas"], 1)
        for _ in range(2):
            self.assertRedirects(self.client.post(ler), self.url)
        aviso.refresh_from_db()
        reserva.refresh_from_db()
        self.assertTrue(aviso.lida)
        self.assertEqual(reserva.status, Reserva.CONFIRMADA)
        self.assertEqual(self.client.get(self.url).context["nao_lidas"], 0)

    def test_listagem_nao_marca_lida_e_exige_login(self):
        self.criar()
        self.client.get(self.url)
        self.assertFalse(Notificacao.objects.get().lida)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_csrf_obrigatorio_para_leitura(self):
        self.criar()
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.usuario)
        url = reverse("reservas:ler_notificacao", args=[Notificacao.objects.get().pk])
        self.assertEqual(client.post(url).status_code, 403)

    def test_fluxo_http_cria_altera_cancela_e_mostra_eventos(self):
        self.client.post(reverse("reservas:reservar", args=[self.quadra.pk]), {"data": self.data.isoformat(), "hora_inicio": "09:00"})
        reserva = Reserva.objects.get()
        editar = reverse("reservas:editar", args=[reserva.pk])
        versao = self.client.get(editar).context["versao_reserva"]
        resposta_edicao = self.client.post(editar, {"data": self.data.isoformat(), "hora_inicio": "11:00:00", "versao_reserva": versao})
        self.assertRedirects(resposta_edicao, reverse("reservas:minhas"))
        self.client.post(reverse("reservas:cancelar", args=[reserva.pk]))
        resposta = self.client.get(self.url)
        self.assertEqual(resposta.context["nao_lidas"], 3)
        for acao in ["confirmada", "alterada", "cancelada"]:
            self.assertContains(resposta, acao)

    def test_texto_da_quadra_e_escapado_na_interface(self):
        self.quadra.nome = '<script>alert("x")</script>'
        self.quadra.save()
        self.criar()
        resposta = self.client.get(self.url)
        self.assertNotContains(resposta, '<script>alert("x")</script>')
        self.assertContains(resposta, "&lt;script&gt;")
