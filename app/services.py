"""Regras do serviço de venda de veículos.

A compra é uma saga em dois passos, coordenada por este serviço:

1. compra: o veículo é reservado (trava semântica: status RESERVADO) e a venda fica aguardando pagamento;
2. webhook de pagamento: EFETUADO conclui a venda (veículo VENDIDO); CANCELADO executa a compensação
   (venda cancelada e veículo de volta A_VENDA).

Cada passo avisa o software principal por meio da outbox, na mesma transação local.
"""

import secrets
from datetime import UTC, date, datetime

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import outbox
from app.models import StatusVeiculo, StatusVenda, Veiculo, Venda, agora
from app.schemas import StatusPagamento, VeiculoPublicado


class ErroNegocio(Exception):
    def __init__(self, mensagem: str, status_http: int) -> None:
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.status_http = status_http


class NaoEncontrado(ErroNegocio):
    def __init__(self, mensagem: str) -> None:
        super().__init__(mensagem, 404)


class Conflito(ErroNegocio):
    def __init__(self, mensagem: str) -> None:
        super().__init__(mensagem, 409)


# Veículos (cópia local vinda do principal)


def sincronizar_veiculo(sessao: Session, veiculo_id: str, dados: VeiculoPublicado) -> Veiculo:
    """Grava o veículo publicado pelo principal. Mensagens repetidas ou fora de ordem são ignoradas."""
    veiculo = sessao.get(Veiculo, veiculo_id)
    if veiculo is None:
        veiculo = Veiculo(id=veiculo_id, status=StatusVeiculo.A_VENDA, **dados.model_dump())
        sessao.add(veiculo)
    elif dados.versao > veiculo.versao:
        for campo, valor in dados.model_dump().items():
            setattr(veiculo, campo, valor)
    sessao.commit()
    return veiculo


def listar_veiculos(sessao: Session, status: StatusVeiculo) -> list[Veiculo]:
    consulta = select(Veiculo).where(Veiculo.status == status).order_by(Veiculo.preco.asc(), Veiculo.id)
    return list(sessao.scalars(consulta))


def _avisar_principal(sessao: Session, veiculo_id: str, status: StatusVeiculo, venda_id: str) -> None:
    outbox.registrar(
        sessao,
        tipo=f"veiculo.{status.lower()}",
        caminho=f"/internal/veiculos/{veiculo_id}/status",
        payload={"status": status, "venda_id": venda_id, "ocorrido_em": agora().isoformat()},
    )


# Vendas (saga da compra)


def iniciar_compra(sessao: Session, veiculo_id: str, cpf: str, data_venda: date | None) -> Venda:
    veiculo = sessao.get(Veiculo, veiculo_id)
    if veiculo is None:
        raise NaoEncontrado("Veículo não encontrado")
    # UPDATE condicional: em compras simultâneas só uma altera a linha; as outras recebem 409
    reservado = sessao.execute(
        update(Veiculo)
        .where(Veiculo.id == veiculo_id, Veiculo.status == StatusVeiculo.A_VENDA)
        .values(status=StatusVeiculo.RESERVADO, atualizado_em=agora())
    )
    if reservado.rowcount != 1:
        sessao.rollback()
        raise Conflito("Veículo indisponível para compra")
    venda = Venda(
        veiculo_id=veiculo.id,
        cpf_comprador=cpf,
        data_venda=data_venda or datetime.now(UTC).date(),
        preco=veiculo.preco,
        codigo_pagamento=f"PAG-{secrets.token_hex(6)}",
    )
    sessao.add(venda)
    sessao.flush()
    _avisar_principal(sessao, veiculo.id, StatusVeiculo.RESERVADO, venda.id)
    try:
        sessao.commit()
    except IntegrityError as erro:
        sessao.rollback()
        raise Conflito("Veículo indisponível para compra") from erro
    sessao.refresh(venda)
    return venda


def obter_venda(sessao: Session, venda_id: str) -> Venda:
    venda = sessao.get(Venda, venda_id)
    if not venda:
        raise NaoEncontrado("Venda não encontrada")
    return venda


def listar_vendas(sessao: Session, status: StatusVenda | None = None, cpf: str | None = None) -> list[Venda]:
    consulta = select(Venda).order_by(Venda.criada_em.desc())
    if status:
        consulta = consulta.where(Venda.status == status)
    if cpf:
        consulta = consulta.where(Venda.cpf_comprador == cpf)
    return list(sessao.scalars(consulta))


def processar_pagamento(sessao: Session, codigo_pagamento: str, resultado: StatusPagamento) -> Venda:
    # FOR UPDATE: duas notificações da mesma venda não são processadas ao mesmo tempo
    consulta = select(Venda).where(Venda.codigo_pagamento == codigo_pagamento).with_for_update()
    venda = sessao.scalar(consulta)
    if not venda:
        raise NaoEncontrado("Código de pagamento não encontrado")

    esperado = StatusVenda.EFETIVADA if resultado == StatusPagamento.EFETUADO else StatusVenda.CANCELADA
    if venda.status == esperado:
        return venda  # notificação repetida: nada a fazer
    if venda.status != StatusVenda.AGUARDANDO_PAGAMENTO:
        raise Conflito(f"Venda já está {venda.status}")

    if resultado == StatusPagamento.EFETUADO:
        venda.status = StatusVenda.EFETIVADA
        venda.efetivada_em = agora()
        venda.veiculo.status = StatusVeiculo.VENDIDO
    else:
        # compensação da saga: libera o veículo para outra compra
        venda.status = StatusVenda.CANCELADA
        venda.cancelada_em = agora()
        venda.veiculo.status = StatusVeiculo.A_VENDA
    _avisar_principal(sessao, venda.veiculo_id, StatusVeiculo(venda.veiculo.status), venda.id)
    sessao.commit()
    return venda
