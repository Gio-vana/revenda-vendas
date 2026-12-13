import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def agora() -> datetime:
    return datetime.now(UTC)


def _novo_id() -> str:
    return str(uuid.uuid4())


class StatusVeiculo(StrEnum):
    A_VENDA = "A_VENDA"
    RESERVADO = "RESERVADO"
    VENDIDO = "VENDIDO"


class StatusVenda(StrEnum):
    AGUARDANDO_PAGAMENTO = "AGUARDANDO_PAGAMENTO"
    EFETIVADA = "EFETIVADA"
    CANCELADA = "CANCELADA"


class Veiculo(Base):
    """Cópia local dos veículos cadastrados no software principal (modelo de leitura).

    Os dados descritivos chegam do principal; o status é controlado aqui, pela venda.
    """

    __tablename__ = "veiculos"
    __table_args__ = (Index("ix_veiculos_status_preco", "status", "preco"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    marca: Mapped[str] = mapped_column(String(60))
    modelo: Mapped[str] = mapped_column(String(80))
    ano: Mapped[int] = mapped_column(Integer)
    cor: Mapped[str] = mapped_column(String(40))
    preco: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    versao: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default=StatusVeiculo.A_VENDA)
    atualizado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=agora, onupdate=agora)


class Venda(Base):
    __tablename__ = "vendas"
    __table_args__ = (
        # no máximo uma venda não cancelada por veículo, garantido pelo banco
        Index(
            "ux_vendas_veiculo_ativa",
            "veiculo_id",
            unique=True,
            postgresql_where=text("status <> 'CANCELADA'"),
            sqlite_where=text("status <> 'CANCELADA'"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_novo_id)
    veiculo_id: Mapped[str] = mapped_column(ForeignKey("veiculos.id"), index=True)
    cpf_comprador: Mapped[str] = mapped_column(String(11), index=True)
    data_venda: Mapped[date] = mapped_column(Date)
    preco: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    status: Mapped[str] = mapped_column(String(25), default=StatusVenda.AGUARDANDO_PAGAMENTO)
    codigo_pagamento: Mapped[str] = mapped_column(String(20), unique=True)
    criada_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=agora)
    efetivada_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelada_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    veiculo: Mapped[Veiculo] = relationship(lazy="joined", innerjoin=True)


class EventoSaida(Base):
    """Outbox: evento gravado na mesma transação da venda e entregue depois ao principal."""

    __tablename__ = "eventos_saida"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tipo: Mapped[str] = mapped_column(String(40))
    caminho: Mapped[str] = mapped_column(String(200))
    payload: Mapped[dict] = mapped_column(JSON)
    tentativas: Mapped[int] = mapped_column(Integer, default=0)
    proxima_tentativa_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=agora)
    entregue_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    descartado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ultimo_erro: Mapped[str | None] = mapped_column(Text)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=agora)
