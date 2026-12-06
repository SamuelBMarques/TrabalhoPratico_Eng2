# US13 — Bloquear horários (#14)

Acesso: **Gerenciar quadras → Gerenciar bloqueios**. Apenas administradores podem consultar, cadastrar e remover bloqueios. O modelo existente `Bloqueio` foi reaproveitado, sem nova migração.

## Regras

- Quadra, data, início e fim são obrigatórios; motivo é opcional, com até 200 caracteres.
- O início deve ser anterior ao fim e o período ainda não pode ter começado.
- Bloqueios não podem se sobrepor na mesma quadra e data. Períodos adjacentes são permitidos.
- O bloqueio pode cobrir qualquer intervalo futuro, inclusive parte de um horário ou período fora do funcionamento. Ele restringe a disponibilidade; nunca cria horários disponíveis.
- Reservas confirmadas conflitantes são apresentadas antes da conclusão. O administrador pode desistir ou confirmar explicitamente o cancelamento das reservas listadas. Reservas já iniciadas não são canceladas: nesse caso, deve escolher outro período.
- A confirmação é assinada e vinculada aos dados do bloqueio e às versões das reservas exibidas. Se houver mudanças ou novas reservas, os conflitos precisam ser conferidos novamente.
- Cancelamentos, notificações dos titulares e bloqueio são gravados na mesma transação. Uma falha desfaz toda a operação.
- A criação/alteração de reservas e o cadastro/remoção de bloqueios serializam as escritas pela quadra antes de revalidar a disponibilidade. Uma atualização neutra da quadra fornece bloqueio de escrita também no SQLite, onde `select_for_update` não bloqueia linhas.
- Remover um bloqueio atualiza a disponibilidade, mas não reativa reservas que foram canceladas. Outras reservas, bloqueios e horários de funcionamento continuam sendo respeitados.

## Entregas

| Issue | Entrega |
| --- | --- |
| #84 | Serviços administrativos de cadastro, consulta e remoção |
| #85 | Validação e decisão explícita sobre reservas conflitantes |
| #86 | Disponibilidade e proteção transacional das operações |
| #87 | Formulário, listagem, confirmação e remoção pela interface |
| #88 | Testes de serviços, interface, permissões, CSRF e integração |

## Verificação

`python manage.py test reservas.test_bloqueios` cobre o gerenciamento, os conflitos, a disponibilidade e a segurança das operações. `python manage.py test` executa também as regressões de login, quadras, horários, reservas, histórico e notificações.

Para conferir pela interface: cadastrar um bloqueio parcial, verificar que os horários sobrepostos não aparecem na consulta e remover o bloqueio. Em seguida, tentar bloquear uma reserva futura, conferir o aviso, confirmar o cancelamento e consultar a notificação na conta do titular.
