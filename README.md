# Revenda de Veículos - Serviço de Vendas

Trabalho substitutivo do Tech Challenge da Fase 4 (FIAP PósTech - Software Architecture).
Giovana de Fatima Moraes - RM 366418

A plataforma está dividida em dois microsserviços, cada um com seu repositório, seu banco e seu pipeline:

- **revenda-vendas** (este): listagens de veículos à venda e vendidos, venda de veículos e webhook de pagamento.
- [**revenda-principal**](https://github.com/Gio-vana/revenda-principal): cadastro e edição de veículos, API Gateway e o restante da publicação no Kubernetes.

Ambiente publicado (até 31/01/2027):

- Swagger deste serviço: http://34.202.251.69/vendas/docs
- Veículos à venda: http://34.202.251.69/api/v1/veiculos/a-venda
- Veículos vendidos: http://34.202.251.69/api/v1/veiculos/vendidos

## O que é

O enunciado pede que os endpoints de listagem e de compra fiquem num serviço isolado, com banco próprio, para aguentar picos de acesso sem derrubar o resto da plataforma. É este serviço.

| Funcionalidade | Endpoint |
|---|---|
| Veículos à venda, do mais barato ao mais caro | `GET /api/v1/veiculos/a-venda` |
| Veículos vendidos, do mais barato ao mais caro | `GET /api/v1/veiculos/vendidos` |
| Efetuar a venda (CPF de quem comprou e data da venda) | `POST /api/v1/vendas` |
| Webhook da entidade de pagamento (efetuado ou cancelado) | `POST /api/v1/pagamentos/webhook` |
| Consultar e listar vendas | `GET /api/v1/vendas/{id}`, `GET /api/v1/vendas?status=` |

Campos que não estavam no enunciado e que a modelagem pediu:

- **Status do veículo**: `A_VENDA`, `RESERVADO` (venda feita, aguardando pagamento) e `VENDIDO`.
- **Status da venda**: `AGUARDANDO_PAGAMENTO`, `EFETIVADA` ou `CANCELADA`, com as datas de cada mudança.
- **Código do pagamento**: gerado na venda (`PAG-...`). É o que a entidade de pagamento informa no webhook.
- **Preço da venda**: copiado do veículo no momento da compra.
- **Versão do veículo**: número que cresce a cada edição no principal, para descartar mensagens repetidas ou fora de ordem.

O CPF é validado pelos dígitos verificadores e guardado só com números. Nas respostas ele sai mascarado (`***.982.247-**`) e não serve de filtro de busca, para a API não expor dados pessoais (LGPD). Se a data da venda não for enviada, vale a data do dia.

## Como foi implementado

Python 3.12, FastAPI, SQLAlchemy 2 e PostgreSQL 16. O serviço roda no Kubernetes (k3s) numa EC2 da AWS, atrás do API Gateway (Kong), que fica no repositório principal.

```
app/
  services.py    regras da venda (a saga)
  outbox.py      entrega dos eventos ao software principal
  resiliencia.py circuit breaker e espera exponencial
  models.py      Veiculo (cópia local), Venda, EventoSaida
  schemas.py     validação (CPF, contratos)
  routers/       endpoints públicos e internos
contratos/       contratos HTTP entre os dois serviços
k8s/             Deployment, Service, HPA, ConfigMap, banco e NetworkPolicy
tests/
```

### Venda como saga

A venda envolve os dois serviços, e cada um tem seu banco, então não existe uma transação única. Usei o padrão **saga orquestrada**, coordenada por este serviço:

```mermaid
sequenceDiagram
  autonumber
  participant C as Cliente
  participant V as Serviço de vendas
  participant P as Software principal
  participant G as Entidade de pagamento
  C->>V: POST /vendas (veículo, CPF, data)
  V->>V: reserva o veículo e cria a venda (mesma transação)
  V-->>C: 201 + código do pagamento
  V-)P: status RESERVADO (outbox)
  G->>V: webhook EFETUADO ou CANCELADO
  alt pagamento efetuado
    V->>V: venda EFETIVADA, veículo VENDIDO
    V-)P: status VENDIDO
  else pagamento cancelado (compensação)
    V->>V: venda CANCELADA, veículo volta A_VENDA
    V-)P: status A_VENDA
  end
```

- **Falta do "I" do ACID**: enquanto o pagamento não chega, o status `RESERVADO` funciona como uma trava semântica. Ninguém mais consegue comprar o veículo, e o principal não deixa editá-lo.
- **Compensação**: quando o pagamento é cancelado, a venda é cancelada e o veículo volta para a lista de veículos à venda.
- **Duas compras ao mesmo tempo**: a reserva é um `UPDATE ... WHERE status = 'A_VENDA'`, e um índice único parcial garante no banco uma venda ativa por veículo. Só uma compra passa; a outra recebe 409. Isso é testado contra PostgreSQL no CI.
- **Webhook idempotente**: a mesma notificação recebida duas vezes não muda nada. Uma notificação contraditória (cancelar uma venda já efetivada) recebe 409.

### Comunicação com o software principal

A comunicação é só por HTTP, e nenhum serviço lê o banco do outro.

- **Principal → vendas**: a cada cadastro ou edição, o principal envia o veículo para `PUT /internal/veiculos/{id}`. Este serviço guarda uma cópia local, e as listagens leem só dela. Assim um pico de acessos às listagens não chega ao principal (CQRS: modelo de leitura separado).
- **Vendas → principal**: a cada passo da saga, este serviço envia o novo status para `PUT /internal/veiculos/{id}/status`.

As rotas `/internal` exigem o header `X-Token-Servico` e não são publicadas no gateway.

Resiliência das chamadas:

- **Transactional Outbox**: o evento é gravado na tabela `eventos_saida`, na mesma transação da venda. Se o principal estiver fora do ar, nada se perde: o evento fica pendente.
- **Timeout** de 3 segundos por chamada.
- **Novas tentativas com espera exponencial** (1s, 2s, 4s... até 60s), mantendo a ordem dos eventos.
- **Circuit breaker**: depois de 3 falhas seguidas, para de chamar o principal por 30 segundos e depois testa com uma chamada.
- **Erro 4xx** é tratado como definitivo: o evento é descartado e o erro fica registrado.

`GET /health` mostra quantos eventos estão pendentes e o estado do circuito.

### Kubernetes

Os manifestos ficam em [`k8s/`](k8s):

- **Deployment** com readiness e liveness probes, requests e limits de CPU e memória.
- **Service** interno.
- **ConfigMap** para a configuração; as senhas ficam num Secret criado pelo pipeline.
- **HPA** de 1 a 3 réplicas, quando a CPU média passa de 70%.
- **PostgreSQL próprio** em StatefulSet, com volume persistente.
- **NetworkPolicy**: só os pods deste serviço acessam o banco de vendas.

## Como usar localmente

Precisa de Python 3.12. Com SQLite, sem Docker:

```bash
python -m venv .venv
source .venv/bin/activate        # no Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
TOKEN_SERVICO=local WEBHOOK_SECRET=local PRINCIPAL_URL=http://localhost:8001 \
  uvicorn app.main:create_app --factory --port 8002
```

Swagger em http://localhost:8002/docs. Para a plataforma completa (os dois serviços conversando), siga o README do [revenda-principal](https://github.com/Gio-vana/revenda-principal#como-usar-localmente).

Sem o principal, dá para simular a publicação de um veículo direto pela rota interna:

```bash
curl -X PUT localhost:8002/internal/veiculos/carro-1 -H "X-Token-Servico: local" -H "Content-Type: application/json" \
  -d '{"marca":"Fiat","modelo":"Uno","ano":2015,"cor":"Vermelho","preco":"30000","versao":1}'
```

## Como testar

```bash
pytest
```

Os testes rodam com SQLite por padrão e mostram a cobertura no final. O mínimo é 80%: abaixo disso o `pytest` falha (configurado no `pyproject.toml`). Hoje a cobertura passa de 95%.

O que está coberto:

- **Saga**: venda, efetivação, compensação, idempotência e conflitos.
- **Listagens**: ordenação por preço e separação entre veículos à venda e vendidos.
- **Validações**: CPF, payloads inválidos, segredo do webhook e token de serviço.
- **Comunicação**: outbox, novas tentativas, ordem dos eventos, descarte em 4xx e circuit breaker. O principal é simulado com `httpx.MockTransport`.
- **Contratos**: os arquivos em [`contratos/`](contratos) são os mesmos nos dois repositórios. Cada lado testa que envia e aceita exatamente o que está no contrato.

Para rodar contra PostgreSQL, como no CI, onde roda também o teste de compras simultâneas:

```bash
TEST_DATABASE_URL=postgresql+psycopg://usuario:senha@localhost:5432/teste pytest
```

## CI/CD

A `main` é protegida: toda mudança entra por Pull Request e só é mergeada com o CI verde.

- [`ci.yml`](.github/workflows/ci.yml) roda em todo PR:
  - lint (ruff);
  - testes com PostgreSQL e cobertura mínima de 80%, com o relatório no resumo da execução e como artefato;
  - build da imagem e validação dos manifestos Kubernetes (kubeconform).
- [`cd.yml`](.github/workflows/cd.yml) roda a cada merge na `main`:
  1. executa o CI;
  2. gera a imagem com a tag do commit e envia para o cluster;
  3. atualiza o Secret;
  4. aplica os manifestos e espera o rollout;
  5. testa o serviço pelo gateway.

Secrets do environment `producao`: `SSH_HOST`, `SSH_USER`, `SSH_PRIVATE_KEY`, `TOKEN_SERVICO`, `VENDAS_DB_PASSWORD` e `WEBHOOK_SECRET`.
