import re
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_serializer, field_validator

Preco = Annotated[
    Decimal, Field(gt=0, max_digits=12, decimal_places=2), AfterValidator(lambda v: v.quantize(Decimal("0.01")))
]


def cpf_valido(cpf: str) -> bool:
    if len(cpf) != 11 or cpf == cpf[0] * 11:
        return False
    for tamanho in (9, 10):
        soma = sum(int(d) * peso for d, peso in zip(cpf[:tamanho], range(tamanho + 1, 1, -1), strict=True))
        digito = (soma * 10 % 11) % 10
        if digito != int(cpf[tamanho]):
            return False
    return True


def mascarar_cpf(cpf: str) -> str:
    """Mantém só os seis dígitos do meio, no formato ***.982.247-**."""
    if len(cpf) != 11:
        return "***.***.***-**"
    return f"***.{cpf[3:6]}.{cpf[6:9]}-**"


class VeiculoSaida(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    marca: str
    modelo: str
    ano: int
    cor: str
    preco: Decimal
    status: str


class CompraEntrada(BaseModel):
    model_config = ConfigDict(extra="forbid")

    veiculo_id: str = Field(examples=["3fa85f64-5717-4562-b3fc-2c963f66afa6"])
    cpf: str = Field(examples=["52998224725"], description="CPF de quem comprou, com ou sem pontuação")
    data_venda: date | None = Field(default=None, description="Se não for informada, usa a data de hoje")

    @field_validator("cpf")
    @classmethod
    def validar_cpf(cls, valor: str) -> str:
        digitos = re.sub(r"\D", "", valor)
        if not cpf_valido(digitos):
            raise ValueError("CPF inválido")
        return digitos


class VendaSaida(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    veiculo_id: str
    cpf_comprador: str = Field(description="CPF de quem comprou, mascarado (LGPD)", examples=["***.982.247-**"])
    data_venda: date
    preco: Decimal
    status: str
    codigo_pagamento: str
    criada_em: datetime
    efetivada_em: datetime | None
    cancelada_em: datetime | None
    veiculo: VeiculoSaida

    @field_serializer("cpf_comprador")
    def _mascarar(self, cpf: str) -> str:
        return mascarar_cpf(cpf)


class StatusPagamento(StrEnum):
    EFETUADO = "EFETUADO"
    CANCELADO = "CANCELADO"


class NotificacaoPagamento(BaseModel):
    model_config = ConfigDict(extra="forbid")

    codigo_pagamento: str = Field(examples=["PAG-1a2b3c4d5e6f"])
    status: StatusPagamento


class VeiculoPublicado(BaseModel):
    """Contrato do evento enviado pelo software principal quando um veículo é cadastrado ou editado."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    marca: str = Field(min_length=1, max_length=60)
    modelo: str = Field(min_length=1, max_length=80)
    ano: int = Field(ge=1900)
    cor: str = Field(min_length=1, max_length=40)
    preco: Preco
    versao: int = Field(ge=1)
