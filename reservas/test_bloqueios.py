"""US13: cadastro, validacao e gerenciamento de bloqueios."""
from datetime import date, datetime, time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.utils import timezone

from quadras.services import cadastrar_quadra
from .models import Bloqueio, Reserva
from .services import cadastrar_bloqueio, listar_bloqueios, remover_bloqueio


class BloqueiosTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_user("admin-bloqueios@teste.com", "Admin", "senha-teste", is_staff=True)
        cls.usuario = get_user_model().objects.create_user("bloqueios@teste.com", "Titular", "senha-teste")
        cls.quadra = cadastrar_quadra("Central", "Futsal", time(8), time(18), ["seg", "ter"])
        cls.data = date(2030, 1, 7)

    def setUp(self):
        relogio = patch("django.utils.timezone.now", return_value=timezone.make_aware(datetime(2030, 1, 6, 10)))
        relogio.start()
        self.addCleanup(relogio.stop)

    def cadastrar(self, **kwargs):
        dados = dict(usuario=self.admin, quadra=self.quadra, data=self.data, inicio=time(10), fim=time(11))
        dados.update(kwargs)
        return cadastrar_bloqueio(**dados)

    def test_cadastra_com_motivo_opcional_e_consulta(self):
        primeiro = self.cadastrar()
        segundo = self.cadastrar(inicio=time(12), fim=time(13), motivo=" Manutenção ")
        self.assertEqual(primeiro.motivo, "")
        self.assertEqual(segundo.motivo, "Manutenção")
        self.assertEqual(list(listar_bloqueios(self.admin)), [primeiro, segundo])

    def test_remove_bloqueio(self):
        bloqueio = self.cadastrar()
        remover_bloqueio(bloqueio, self.admin)
        self.assertFalse(Bloqueio.objects.exists())

    def test_servicos_exigem_administrador(self):
        bloqueio = self.cadastrar()
        for usuario in [self.usuario, AnonymousUser()]:
            with self.subTest(usuario=usuario):
                with self.assertRaises(PermissionDenied):
                    self.cadastrar(usuario=usuario)
                with self.assertRaises(PermissionDenied):
                    listar_bloqueios(usuario)
                with self.assertRaises(PermissionDenied):
                    remover_bloqueio(bloqueio, usuario)
        self.assertEqual(Bloqueio.objects.count(), 1)

    def test_dados_invalidos_nao_sao_persistidos(self):
        for dados in [{"fim": time(10)}, {"fim": time(9)}, {"data": "invalida"}, {"motivo": "x" * 201}]:
            with self.subTest(dados=dados), self.assertRaises(ValidationError):
                self.cadastrar(**dados)
        self.assertFalse(Bloqueio.objects.exists())
