# Histórico e notificações

## US14 — Histórico de reservas (#13)

O histórico é acessado em **Minhas reservas → Histórico de reservas**. Exibe somente as reservas da própria conta, inclusive para administradores, com filtros combináveis por data, quadra e status.

Reservas confirmadas cujo horário de fim já passou são apresentadas como **Concluída**. Essa classificação é calculada na consulta: não altera o status armazenado, não exige tarefa agendada e não significa comprovação de comparecimento. Reservas canceladas também aparecem, inclusive se a data ainda for futura. Reservas em andamento ou futuras confirmadas permanecem em Minhas reservas.

A consulta é somente leitura. Quadras desativadas continuam no histórico e nos filtros. Filtros inválidos exibem erros sem retornar uma listagem indevida.

Validação: `python manage.py test reservas.test_historico`.
