import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from app import services
from app.db import obter_sessao
from app.models import StatusVeiculo, StatusVenda, Veiculo, Venda
from app.schemas import CompraEntrada, NotificacaoPagamento, VeiculoSaida, VendaSaida

SessaoDep = Annotated[Session, Depends(obter_sessao)]

veiculos = APIRouter(prefix="/api/v1/veiculos", tags=["Listagens"])
vendas = APIRouter(prefix="/api/v1/vendas", tags=["Vendas"])
pagamentos = APIRouter(prefix="/api/v1/pagamentos", tags=["Pagamentos"])


@veiculos.get("/a-venda", response_model=list[VeiculoSaida], summary="Veículos à venda (do mais barato ao mais caro)")
def a_venda(sessao: SessaoDep) -> list[Veiculo]:
    return services.listar_veiculos(sessao, StatusVeiculo.A_VENDA)


@veiculos.get("/vendidos", response_model=list[VeiculoSaida], summary="Veículos vendidos (do mais barato ao mais caro)")
def vendidos(sessao: SessaoDep) -> list[Veiculo]:
    return services.listar_veiculos(sessao, StatusVeiculo.VENDIDO)


@vendas.post(
    "",
    response_model=VendaSaida,
    status_code=status.HTTP_201_CREATED,
    summary="Efetuar a venda de um veículo",
    description="Reserva o veículo e registra a venda (CPF de quem comprou e data da venda) aguardando pagamento. "
    "O `codigo_pagamento` retornado é usado pela entidade de pagamento no webhook.",
)
def comprar(dados: CompraEntrada, sessao: SessaoDep) -> Venda:
    return services.iniciar_compra(sessao, dados.veiculo_id, dados.cpf, dados.data_venda)


@vendas.get(
    "",
    response_model=list[VendaSaida],
    summary="Listar vendas",
    description="O CPF de quem comprou sai mascarado e não é aceito como filtro, para não expor dados pessoais.",
)
def listar(sessao: SessaoDep, status: StatusVenda | None = None) -> list[Venda]:
    return services.listar_vendas(sessao, status=status)


@vendas.get("/{venda_id}", response_model=VendaSaida, summary="Consultar venda")
def consultar(venda_id: str, sessao: SessaoDep) -> Venda:
    return services.obter_venda(sessao, venda_id)


def _validar_segredo(request: Request, x_webhook_secret: Annotated[str | None, Header()] = None) -> None:
    esperado = request.app.state.config.webhook_secret
    if not esperado:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Webhook de pagamento não configurado")
    if not x_webhook_secret or not hmac.compare_digest(x_webhook_secret, esperado):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Segredo do webhook inválido")


@pagamentos.post(
    "/webhook",
    response_model=VendaSaida,
    dependencies=[Depends(_validar_segredo)],
    summary="Webhook da entidade de pagamento",
    description="Recebe o código do pagamento e informa se foi `EFETUADO` (conclui a venda) ou `CANCELADO` "
    "(cancela a venda e devolve o veículo para a lista de veículos à venda). Exige o header `X-Webhook-Secret`.",
)
def webhook(notificacao: NotificacaoPagamento, sessao: SessaoDep) -> Venda:
    return services.processar_pagamento(sessao, notificacao.codigo_pagamento, notificacao.status)
