"""formularios relacionados a consulta de horarios."""
import datetime

from django import forms
from django.utils import timezone

from quadras.models import Quadra
from .models import Bloqueio, Reserva


class BloqueioForm(forms.ModelForm):
    class Meta:
        model = Bloqueio
        fields = ["quadra", "data", "hora_inicio", "hora_fim", "motivo"]
        labels = {"quadra": "Quadra", "data": "Data", "hora_inicio": "Início", "hora_fim": "Fim", "motivo": "Motivo (opcional)"}
        widgets = {
            "data": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "hora_inicio": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
            "hora_fim": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
        }


class FiltroHistoricoForm(forms.Form):
    data = forms.DateField(required=False, label="Data", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    quadra = forms.ModelChoiceField(queryset=Quadra.objects.none(), required=False, empty_label="Todas as quadras")
    status = forms.ChoiceField(required=False, choices=[("", "Todos os status"), ("concluida", "Concluída"), (Reserva.CANCELADA, "Cancelada")])

    def __init__(self, *args, usuario, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["quadra"].queryset = Quadra.objects.filter(reservas__usuario=usuario).distinct().order_by("nome")


class ConsultaHorariosForm(forms.Form):
    """valida a data escolhida na consulta de horarios."""

    data = forms.DateField(
        label="Data",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        error_messages={"required": "Escolha uma data.", "invalid": "Informe uma data válida."},
    )

    def clean_data(self):
        data = self.cleaned_data["data"]
        if data < timezone.localdate():
            raise forms.ValidationError("Escolha hoje ou uma data futura.")
        return data


class ReservaForm(forms.Form):
    """valida a data e o horario enviados pelo botao de reservar."""

    data = forms.DateField()
    hora_inicio = forms.TimeField()


class AlterarReservaForm(forms.Form):
    hora_inicio = forms.TypedChoiceField(
        label="Novo horário",
        coerce=datetime.time.fromisoformat,
        error_messages={
            "required": "Escolha um horário.",
            "invalid_choice": "Esse horário não está mais disponível. Escolha outro.",
        },
    )

    def __init__(self, *args, horarios, **kwargs):
        super().__init__(*args, **kwargs)
        opcoes = [
            (horario.inicio.isoformat(), f"{horario.inicio:%H:%M} às {horario.fim:%H:%M}")
            for horario in horarios
        ]
        self.fields["hora_inicio"].choices = [("", "Selecione um horário"), *opcoes]


class FiltroReservasForm(forms.Form):
    """valida os filtros da consulta administrativa, todos opcionais e combinaveis."""

    data = forms.DateField(
        label="Data",
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        error_messages={"invalid": "Informe uma data válida."},
    )
    quadra = forms.ModelChoiceField(
        label="Quadra",
        required=False,
        queryset=Quadra.objects.all(),
        empty_label="Todas as quadras",
    )
    status = forms.ChoiceField(
        label="Status",
        required=False,
        choices=[("", "Todos os status"), *Reserva.STATUS],
        error_messages={"invalid_choice": "Informe um status válido."},
    )

    def filtros(self) -> dict:
        """so os filtros preenchidos, prontos para a consulta administrativa."""
        if not self.is_valid():
            return {}
        return {campo: valor for campo, valor in self.cleaned_data.items() if valor}


class AlterarStatusReservaForm(forms.Form):
    """valida o status enviado pelas acoes administrativas da reserva."""

    status = forms.ChoiceField(
        choices=Reserva.STATUS,
        error_messages={"required": "Escolha um status.", "invalid_choice": "Informe um status válido."},
    )
