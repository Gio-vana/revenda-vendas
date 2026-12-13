import os
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Base
from app.main import create_app

WEBHOOK_SECRET = "segredo-de-teste"
TOKEN_SERVICO = "token-de-teste"
CPF = "52998224725"


class PrincipalFalso:
    """Faz o papel do software principal nas chamadas HTTP que este serviço faz."""

    def __init__(self) -> None:
        self.recebidas: list[httpx.Request] = []
        self.respostas: list[int | Exception] = []  # fila de respostas; vazia = 200

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.recebidas.append(request)
        resposta = self.respostas.pop(0) if self.respostas else 200
        if isinstance(resposta, Exception):
            raise resposta
        return httpx.Response(resposta, json={})


@pytest.fixture
def config(tmp_path) -> Settings:
    # Em CI, TEST_DATABASE_URL aponta para um PostgreSQL real
    url = os.environ.get("TEST_DATABASE_URL", f"sqlite:///{tmp_path / 'teste.db'}")
    return Settings(
        _env_file=None,
        database_url=url,
        webhook_secret=WEBHOOK_SECRET,
        token_servico=TOKEN_SERVICO,
        outbox_intervalo_segundos=0,
    )


@pytest.fixture
def principal() -> PrincipalFalso:
    return PrincipalFalso()


@pytest.fixture
def app(config, principal):
    aplicacao = create_app(config, transporte_principal=httpx.MockTransport(principal))
    yield aplicacao
    Base.metadata.drop_all(aplicacao.state.sessoes.kw["bind"])


@pytest.fixture
def client(app):
    with TestClient(app) as cliente:
        yield cliente


@pytest.fixture
def entregador(app):
    return app.state.entregador


@pytest.fixture
def servico() -> dict:
    return {"X-Token-Servico": TOKEN_SERVICO}


@pytest.fixture
def webhook() -> dict:
    return {"X-Webhook-Secret": WEBHOOK_SECRET}


@pytest.fixture
def publicar(client, servico):
    """Simula o software principal publicando um veículo neste serviço."""

    def _publicar(veiculo_id: str | None = None, **campos) -> dict:
        veiculo_id = veiculo_id or str(uuid.uuid4())
        dados = {"marca": "Toyota", "modelo": "Corolla", "ano": 2022, "cor": "Prata", "preco": "100000.00", "versao": 1}
        dados.update(campos)
        resposta = client.put(f"/internal/veiculos/{veiculo_id}", json=dados, headers=servico)
        assert resposta.status_code == 200, resposta.text
        return resposta.json()

    return _publicar


@pytest.fixture
def comprar(client):
    def _comprar(veiculo_id: str, cpf: str = CPF, **extras):
        return client.post("/api/v1/vendas", json={"veiculo_id": veiculo_id, "cpf": cpf, **extras})

    return _comprar


@pytest.fixture
def pagar(client, webhook):
    def _pagar(codigo: str, status: str = "EFETUADO"):
        return client.post(
            "/api/v1/pagamentos/webhook", json={"codigo_pagamento": codigo, "status": status}, headers=webhook
        )

    return _pagar
