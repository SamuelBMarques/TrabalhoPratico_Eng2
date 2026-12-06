"""US14: historico, filtros e privacidade."""
from datetime import date, datetime, time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from quadras.services import cadastrar_quadra
from .models import Reserva
from .services import listar_historico_do_usuario


class HistoricoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.usuario = get_user_model().objects.create_user("historico@teste.com", "Titular", "senha-teste")
        cls.outro = get_user_model().objects.create_user("outro@teste.com", "Outro", "senha-teste", is_staff=True)
        cls.quadra = cadastrar_quadra("Central", "Futsal", time(8), time(18), ["seg"])
        cls.outra = cadastrar_quadra("Outra", "Volei", time(8), time(18), ["seg"])
        cls.passada = cls.criar(cls.usuario, cls.quadra, date(2030, 1, 6), time(8), time(9))
        cls.encerrada = cls.criar(cls.usuario, cls.quadra, date(2030, 1, 7), time(9), time(10))
        cls.em_andamento = cls.criar(cls.usuario, cls.quadra, date(2030, 1, 7), time(10), time(11))
        cls.futura = cls.criar(cls.usuario, cls.quadra, date(2030, 1, 8), time(8), time(9))
        cls.cancelada = cls.criar(cls.usuario, cls.outra, date(2030, 1, 9), time(8), time(9), Reserva.CANCELADA)
        cls.alheia = cls.criar(cls.outro, cls.outra, date(2030, 1, 6), time(10), time(11))

    @classmethod
    def criar(cls, usuario, quadra, data, inicio, fim, status=Reserva.CONFIRMADA):
        return Reserva.objects.create(usuario=usuario, quadra=quadra, data=data, hora_inicio=inicio, hora_fim=fim, status=status)

    def setUp(self):
        relogio = patch("django.utils.timezone.now", return_value=timezone.make_aware(datetime(2030, 1, 7, 10)))
        relogio.start()
        self.addCleanup(relogio.stop)
        self.client.force_login(self.usuario)
        self.url = reverse("reservas:historico")

    def test_inclui_canceladas_e_encerradas_no_limite_do_fim(self):
        self.assertEqual(list(listar_historico_do_usuario(self.usuario)), [self.cancelada, self.encerrada, self.passada])

    def test_filtra_por_data_quadra_e_status(self):
        filtros = [
            ({"data": "2030-01-07"}, [self.encerrada]),
            ({"quadra": self.outra.pk}, [self.cancelada]),
            ({"status": "concluida"}, [self.encerrada, self.passada]),
            ({"status": "cancelada"}, [self.cancelada]),
            ({"data": "2030-01-09", "quadra": self.outra.pk, "status": "cancelada"}, [self.cancelada]),
        ]
        for dados, esperado in filtros:
            with self.subTest(dados=dados):
                resposta = self.client.get(self.url, dados)
                self.assertEqual(list(resposta.context["reservas"]), esperado)

    def test_filtros_invalidos_nao_exibem_resultados(self):
        for dados in [{"data": "invalida"}, {"quadra": 99999}, {"status": "qualquer"}]:
            with self.subTest(dados=dados):
                resposta = self.client.get(self.url, dados)
                self.assertTrue(resposta.context["form"].errors)
                self.assertFalse(resposta.context["reservas"].exists())

    def test_administrador_tambem_ve_apenas_proprio_historico(self):
        self.client.force_login(self.outro)
        resposta = self.client.get(self.url, {"usuario": self.usuario.pk})
        self.assertEqual(list(resposta.context["reservas"]), [self.alheia])

    def test_exige_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_consulta_nao_altera_status_nem_oferece_acoes(self):
        resposta = self.client.get(self.url)
        self.assertContains(resposta, "Concluída")
        self.assertContains(resposta, "Cancelada")
        self.assertNotContains(resposta, reverse("reservas:editar", args=[self.passada.pk]))
        self.assertEqual(self.client.post(self.url, {"status": "cancelada"}).status_code, 405)
        self.passada.refresh_from_db()
        self.assertEqual(self.passada.status, Reserva.CONFIRMADA)

    def test_estado_vazio(self):
        resposta = self.client.get(self.url, {"data": "2031-01-01"})
        self.assertContains(resposta, "Nenhuma reserva no histórico")

    def test_quadra_desativada_continua_no_historico(self):
        self.quadra.ativa = False
        self.quadra.save()
        self.assertIn(self.passada, listar_historico_do_usuario(self.usuario))

    def test_navegacao_em_minhas_reservas(self):
        self.assertContains(self.client.get(reverse("reservas:minhas")), self.url)
