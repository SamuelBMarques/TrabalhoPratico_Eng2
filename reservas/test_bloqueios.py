"""US13: cadastro, validacao e gerenciamento de bloqueios."""
from datetime import date, datetime, time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from quadras.services import cadastrar_quadra
from .models import Bloqueio, Notificacao, Reserva
from .services import ReservasConflitantes, cadastrar_bloqueio, listar_bloqueios, remover_bloqueio, versoes_das_reservas
from .services import Horario, alterar_reserva, criar_reserva, listar_horarios_disponiveis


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

    def reservar(self, inicio=time(10), fim=time(11), **kwargs):
        return Reserva.objects.create(usuario=self.usuario, quadra=self.quadra, data=self.data, hora_inicio=inicio, hora_fim=fim, **kwargs)

    def test_recusa_passado_e_inicio_exato_do_momento_atual(self):
        for data in [date(2030, 1, 5), date(2030, 1, 6)]:
            with self.subTest(data=data), self.assertRaises(ValidationError):
                self.cadastrar(data=data)

    def test_conflitos_parciais_contidos_e_duplicados(self):
        self.cadastrar(inicio=time(10), fim=time(12))
        for inicio, fim in [(time(10), time(12)), (time(9), time(11)), (time(11), time(13)), (time(10,30), time(11)), (time(9), time(13))]:
            with self.subTest(inicio=inicio, fim=fim), self.assertRaises(ValidationError):
                self.cadastrar(inicio=inicio, fim=fim)
        self.cadastrar(inicio=time(9), fim=time(10))
        self.cadastrar(inicio=time(12), fim=time(13))
        self.assertEqual(Bloqueio.objects.count(), 3)

    def test_conflitos_sao_isolados_por_quadra_e_data(self):
        self.cadastrar()
        self.cadastrar(data=date(2030, 1, 8))
        outra = cadastrar_quadra("Outra", "Volei", time(8), time(18), ["seg"])
        self.cadastrar(quadra=outra)
        self.assertEqual(Bloqueio.objects.count(), 3)

    def test_informa_conflitos_sem_cancelar_silenciosamente(self):
        reserva = self.reservar()
        with self.assertRaises(ReservasConflitantes) as contexto:
            self.cadastrar(inicio=time(10,30))
        self.assertEqual(contexto.exception.reservas, [reserva])
        reserva.refresh_from_db()
        self.assertEqual(reserva.status, Reserva.CONFIRMADA)
        self.assertFalse(Bloqueio.objects.exists())
        self.assertFalse(Notificacao.objects.exists())

    def test_confirmacao_explicita_cancela_e_notifica_titular(self):
        reserva = self.reservar()
        self.cadastrar(cancelar_conflitantes=True, reservas_confirmadas=versoes_das_reservas([reserva]))
        reserva.refresh_from_db()
        self.assertEqual(reserva.status, Reserva.CANCELADA)
        self.assertEqual(Notificacao.objects.get().usuario, self.usuario)
        self.assertEqual(Notificacao.objects.get().tipo, Notificacao.CANCELAMENTO)

    def test_confirmacao_desatualizada_exige_nova_decisao(self):
        primeira = self.reservar()
        segunda = self.reservar(inicio=time(11), fim=time(12))
        with self.assertRaises(ReservasConflitantes):
            self.cadastrar(fim=time(12), cancelar_conflitantes=True, reservas_confirmadas=versoes_das_reservas([primeira]))
        self.assertEqual(Reserva.objects.filter(status=Reserva.CONFIRMADA).count(), 2)
        self.assertFalse(Bloqueio.objects.exists())

    def test_reserva_iniciada_nao_pode_ser_cancelada_pelo_bloqueio(self):
        self.reservar(inicio=time(9), fim=time(11))
        with patch("django.utils.timezone.now", return_value=timezone.make_aware(datetime(2030, 1, 7, 10))):
            with self.assertRaisesMessage(ValidationError, "já iniciada"):
                self.cadastrar(inicio=time(10,30), cancelar_conflitantes=True)
        self.assertFalse(Bloqueio.objects.exists())

    def test_reserva_cancelada_nao_impede_bloqueio(self):
        self.reservar(status=Reserva.CANCELADA)
        self.cadastrar()
        self.assertEqual(Bloqueio.objects.count(), 1)

    def test_falha_no_bloqueio_desfaz_cancelamento_e_notificacao(self):
        reserva = self.reservar()
        with patch.object(Bloqueio, "save", side_effect=RuntimeError("falha")):
            with self.assertRaises(RuntimeError):
                self.cadastrar(cancelar_conflitantes=True, reservas_confirmadas=versoes_das_reservas([reserva]))
        reserva.refresh_from_db()
        self.assertEqual(reserva.status, Reserva.CONFIRMADA)
        self.assertFalse(Notificacao.objects.exists())

    def test_bloqueio_parcial_remove_horarios_e_remocao_libera(self):
        bloqueio = self.cadastrar(inicio=time(10,30), fim=time(11,30))
        horarios = listar_horarios_disponiveis(self.quadra, self.data)
        self.assertNotIn(Horario(time(10), time(11)), horarios)
        self.assertNotIn(Horario(time(11), time(12)), horarios)
        self.assertIn(Horario(time(9), time(10)), horarios)
        remover_bloqueio(bloqueio, self.admin)
        self.assertIn(Horario(time(10), time(11)), listar_horarios_disponiveis(self.quadra, self.data))

    def test_reserva_revalida_bloqueio_criado_apos_a_consulta(self):
        self.assertIn(Horario(time(10), time(11)), listar_horarios_disponiveis(self.quadra, self.data))
        self.cadastrar()
        with self.assertRaises(ValidationError):
            criar_reserva(self.usuario, self.quadra, self.data, time(10))
        self.assertFalse(Reserva.objects.exists())
        self.assertFalse(Notificacao.objects.exists())

    def test_alteracao_para_periodo_bloqueado_preserva_reserva(self):
        reserva = self.reservar(inicio=time(8), fim=time(9))
        self.cadastrar()
        with self.assertRaises(ValidationError):
            alterar_reserva(reserva, self.usuario, self.data, time(10))
        reserva.refresh_from_db()
        self.assertEqual(reserva.hora_inicio, time(8))

    def test_bloqueio_confirmado_mantem_periodo_indisponivel_apos_cancelar(self):
        reserva = self.reservar()
        self.cadastrar(cancelar_conflitantes=True, reservas_confirmadas=versoes_das_reservas([reserva]))
        self.assertNotIn(Horario(time(10), time(11)), listar_horarios_disponiveis(self.quadra, self.data))

    def dados_formulario(self, **kwargs):
        dados = {"quadra": self.quadra.pk, "data": self.data.isoformat(), "hora_inicio": "10:00", "hora_fim": "11:00", "motivo": "Manutenção"}
        dados.update(kwargs)
        return dados

    def test_interface_cadastra_lista_e_remove(self):
        self.client.force_login(self.admin)
        url = reverse("reservas:bloqueios")
        self.assertContains(self.client.get(url), "Nenhum bloqueio cadastrado")
        self.assertRedirects(self.client.post(url, self.dados_formulario()), url)
        self.assertContains(self.client.get(url), "Manutenção")
        remover = reverse("reservas:excluir_bloqueio", args=[Bloqueio.objects.get().pk])
        self.assertRedirects(self.client.post(remover), url)
        self.assertFalse(Bloqueio.objects.exists())

    def test_interface_exibe_conflitos_e_exige_confirmacao(self):
        reserva = self.reservar()
        self.client.force_login(self.admin)
        url = reverse("reservas:bloqueios")
        dados = self.dados_formulario()
        resposta = self.client.post(url, dados)
        self.assertContains(resposta, "Reservas conflitantes")
        self.assertEqual(resposta.context["conflitos"], [reserva])
        self.assertFalse(Bloqueio.objects.exists())
        dados.update(cancelar_conflitantes="sim", confirmacao=resposta.context["confirmacao"])
        self.assertRedirects(self.client.post(url, dados), url)
        reserva.refresh_from_db()
        self.assertEqual(reserva.status, Reserva.CANCELADA)
        self.assertEqual(Notificacao.objects.count(), 1)

    def test_interface_recusa_token_adulterado_e_periodo_modificado(self):
        reserva = self.reservar()
        self.client.force_login(self.admin)
        url = reverse("reservas:bloqueios")
        resposta = self.client.post(url, self.dados_formulario())
        token = resposta.context["confirmacao"]
        for dados in [
            self.dados_formulario(cancelar_conflitantes="sim", confirmacao=token + "x"),
            self.dados_formulario(cancelar_conflitantes="sim", confirmacao=token, hora_fim="12:00"),
        ]:
            with self.subTest(dados=dados):
                resposta = self.client.post(url, dados)
                self.assertContains(resposta, "Reservas conflitantes")
                self.assertFalse(Bloqueio.objects.exists())
        reserva.refresh_from_db()
        self.assertEqual(reserva.status, Reserva.CONFIRMADA)

    def test_interface_recusa_usuario_comum(self):
        self.client.force_login(self.usuario)
        url = reverse("reservas:bloqueios")
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, self.dados_formulario()).status_code, 403)

    def test_interface_mostra_erros_de_validacao(self):
        self.client.force_login(self.admin)
        resposta = self.client.post(reverse("reservas:bloqueios"), self.dados_formulario(hora_fim="09:00"))
        self.assertTrue(resposta.context["form"].errors)
        self.assertFalse(Bloqueio.objects.exists())

    def test_login_obrigatorio_para_consulta_e_remocao(self):
        bloqueio = self.cadastrar()
        self.assertEqual(self.client.get(reverse("reservas:bloqueios")).status_code, 302)
        self.assertEqual(self.client.post(reverse("reservas:excluir_bloqueio", args=[bloqueio.pk])).status_code, 302)
        self.assertTrue(Bloqueio.objects.filter(pk=bloqueio.pk).exists())

    def test_get_nao_remove_e_usuario_comum_nao_remove(self):
        bloqueio = self.cadastrar()
        url = reverse("reservas:excluir_bloqueio", args=[bloqueio.pk])
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.force_login(self.usuario)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.assertTrue(Bloqueio.objects.filter(pk=bloqueio.pk).exists())

    def test_csrf_obrigatorio_no_cadastro_e_remocao(self):
        bloqueio = self.cadastrar()
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        self.assertEqual(client.post(reverse("reservas:bloqueios"), self.dados_formulario()).status_code, 403)
        self.assertEqual(client.post(reverse("reservas:excluir_bloqueio", args=[bloqueio.pk])).status_code, 403)

    def test_reserva_surgida_apos_aviso_exige_nova_confirmacao(self):
        self.reservar()
        self.client.force_login(self.admin)
        url = reverse("reservas:bloqueios")
        dados = self.dados_formulario(hora_fim="12:00")
        resposta = self.client.post(url, dados)
        self.reservar(inicio=time(11), fim=time(12))
        dados.update(cancelar_conflitantes="sim", confirmacao=resposta.context["confirmacao"])
        nova_resposta = self.client.post(url, dados)
        self.assertEqual(len(nova_resposta.context["conflitos"]), 2)
        self.assertFalse(Bloqueio.objects.exists())
        self.assertEqual(Reserva.objects.filter(status=Reserva.CONFIRMADA).count(), 2)

    def test_checkbox_sem_token_nao_cancela(self):
        self.reservar()
        self.client.force_login(self.admin)
        self.client.post(reverse("reservas:bloqueios"), self.dados_formulario(cancelar_conflitantes="sim"))
        self.assertFalse(Bloqueio.objects.exists())
        self.assertEqual(Reserva.objects.get().status, Reserva.CONFIRMADA)

    def test_motivo_e_nome_sao_escapados(self):
        self.cadastrar(motivo='<script>alert("x")</script>')
        self.client.force_login(self.admin)
        resposta = self.client.get(reverse("reservas:bloqueios"))
        self.assertContains(resposta, "&lt;script&gt;")
        self.assertNotContains(resposta, '<script>alert("x")</script>')

    def test_remover_nao_reconfirma_reserva_cancelada(self):
        reserva = self.reservar()
        bloqueio = self.cadastrar(cancelar_conflitantes=True, reservas_confirmadas=versoes_das_reservas([reserva]))
        remover_bloqueio(bloqueio, self.admin)
        reserva.refresh_from_db()
        self.assertEqual(reserva.status, Reserva.CANCELADA)
        nova = criar_reserva(self.usuario, self.quadra, self.data, time(10))
        self.assertNotEqual(nova.pk, reserva.pk)

    def test_navegacao_administrativa_nao_e_exibida_ao_usuario(self):
        url = reverse("reservas:bloqueios")
        self.client.force_login(self.usuario)
        self.assertNotContains(self.client.get(reverse("quadras:lista")), url)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("quadras:lista")), url)

    def test_remover_inexistente_retorna_404(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(reverse("reservas:excluir_bloqueio", args=[99999])).status_code, 404)
