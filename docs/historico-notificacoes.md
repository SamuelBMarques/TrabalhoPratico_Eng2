# Histórico e notificações

## US14 — Histórico de reservas (#13)

O histórico é acessado em **Minhas reservas → Histórico de reservas**. Exibe somente as reservas da própria conta, inclusive para administradores, com filtros combináveis por data, quadra e status.

Reservas confirmadas cujo horário de fim já passou são apresentadas como **Concluída**. Essa classificação é calculada na consulta: não altera o status armazenado, não exige tarefa agendada e não significa comprovação de comparecimento. Reservas canceladas também aparecem, inclusive se a data ainda for futura. Reservas em andamento ou futuras confirmadas permanecem em Minhas reservas.

A consulta é somente leitura. Quadras desativadas continuam no histórico e nos filtros. Filtros inválidos exibem erros sem retornar uma listagem indevida.

Validação: `python manage.py test reservas.test_historico`.

## US15 — Notificações (#12)

Canal adotado nesta implementação: **notificações internas persistidas no banco**, acessíveis pelo catálogo de quadras e por Minhas reservas. Não exige e-mail, serviço externo nem configuração adicional.

Os serviços de criação, alteração e cancelamento registram a notificação na mesma transação da reserva. Falhas desfazem ambas as operações. A notificação pertence ao titular da reserva, inclusive quando um administrador executa a ação. Reenvios de cancelamento e alterações sem mudança de período não geram eventos duplicados.

Cada mensagem preserva o número da reserva, a ação, a quadra, a data e o período daquele evento. Alterações posteriores não reescrevem mensagens anteriores. Reservas antigas não recebem notificações retroativas.

A tela exige login, mostra somente notificações da própria conta, informa a quantidade não lida e permite marcar cada mensagem como lida por POST com proteção CSRF. A leitura é idempotente e não altera a reserva.

Aplicação: `python manage.py migrate`. Validação: `python manage.py test reservas.test_notificacoes` e `python manage.py test`.
