"""Comunicação com o software principal: outbox, novas tentativas e circuit breaker."""

import json

import httpx
import pytest
from sqlalchemy.exc import OperationalError

from app import db
from app.models import EventoSaida
from app.resiliencia import CircuitBreaker, EstadoCircuito, espera_exponencial


def _eventos(app) -> list[EventoSaida]:
    with app.state.sessoes() as sessao:
        return list(sessao.query(EventoSaida).order_by(EventoSaida.id))


def _vencer_esperas(app) -> None:
    from datetime import UTC, datetime

    with app.state.sessoes() as sessao:
        sessao.query(EventoSaida).update({EventoSaida.proxima_tentativa_em: datetime(2000, 1, 1, tzinfo=UTC)})
        sessao.commit()


def test_saga_avisa_o_principal_de_cada_passo_em_ordem(publicar, comprar, pagar, entregador, principal):
    veiculo = publicar()
    venda = comprar(veiculo["id"]).json()
    pagar(venda["codigo_pagamento"], "EFETUADO")

    assert entregador.entregar_pendentes() == 2

    caminhos = [r.url.path for r in principal.recebidas]
    corpos = [json.loads(r.content) for r in principal.recebidas]
    assert caminhos == [f"/internal/veiculos/{veiculo['id']}/status"] * 2
    assert [c["status"] for c in corpos] == ["RESERVADO", "VENDIDO"]
    assert all(c["venda_id"] == venda["id"] for c in corpos)
    assert entregador.pendentes() == 0


def test_compensacao_avisa_que_o_veiculo_voltou_a_venda(publicar, comprar, pagar, entregador, principal):
    venda = comprar(publicar()["id"]).json()
    pagar(venda["codigo_pagamento"], "CANCELADO")

    entregador.entregar_pendentes()

    assert [json.loads(r.content)["status"] for r in principal.recebidas] == ["RESERVADO", "A_VENDA"]


def test_principal_fora_do_ar_nao_perde_o_evento(app, publicar, comprar, entregador, principal):
    comprar(publicar()["id"])
    principal.respostas = [httpx.ConnectError("principal fora do ar")]

    assert entregador.entregar_pendentes() == 0
    evento = _eventos(app)[0]
    assert evento.tentativas == 1
    assert "ConnectError" in evento.ultimo_erro
    assert evento.entregue_em is None

    # antes do tempo de espera, não tenta de novo
    assert entregador.entregar_pendentes() == 0
    assert len(principal.recebidas) == 1

    _vencer_esperas(app)
    assert entregador.entregar_pendentes() == 1
    assert _eventos(app)[0].entregue_em is not None


def test_erro_5xx_e_repetido_e_mantem_a_ordem(app, publicar, comprar, pagar, entregador, principal):
    venda = comprar(publicar()["id"]).json()
    pagar(venda["codigo_pagamento"])
    principal.respostas = [503]

    assert entregador.entregar_pendentes() == 0
    # o segundo evento não passou na frente do primeiro
    assert len(principal.recebidas) == 1

    _vencer_esperas(app)
    assert entregador.entregar_pendentes() == 2
    assert [json.loads(r.content)["status"] for r in principal.recebidas[1:]] == ["RESERVADO", "VENDIDO"]


def test_erro_4xx_descarta_o_evento_e_segue(app, publicar, comprar, pagar, entregador, principal):
    venda = comprar(publicar()["id"]).json()
    pagar(venda["codigo_pagamento"])
    principal.respostas = [404]

    assert entregador.entregar_pendentes() == 2

    eventos = _eventos(app)
    assert eventos[0].descartado_em is not None
    assert "HTTP 404" in eventos[0].ultimo_erro
    assert eventos[1].entregue_em is not None


def test_circuito_abre_depois_de_falhas_seguidas(app, publicar, comprar, entregador, principal):
    comprar(publicar()["id"])
    principal.respostas = [503, 503, 503]
    for _ in range(3):
        _vencer_esperas(app)
        entregador.entregar_pendentes()

    assert entregador.circuito.estado == EstadoCircuito.ABERTO
    _vencer_esperas(app)
    assert entregador.entregar_pendentes() == 0
    assert len(principal.recebidas) == 3  # com o circuito aberto, nem tenta


def test_health_mostra_pendencias_e_circuito(client, publicar, comprar):
    comprar(publicar()["id"])

    corpo = client.get("/health").json()

    assert corpo == {"status": "ok", "eventos_pendentes": 1, "circuito_principal": "FECHADO"}
    assert client.get("/health/live").json() == {"status": "ok"}


def test_chamada_ao_principal_envia_token_e_tem_timeout(app, config, publicar, comprar, entregador, principal):
    comprar(publicar()["id"])

    entregador.entregar_pendentes()

    assert principal.recebidas[0].headers["X-Token-Servico"] == config.token_servico
    assert entregador.cliente.timeout.read == config.timeout_segundos


class _Relogio:
    def __init__(self) -> None:
        self.agora = 0.0

    def __call__(self) -> float:
        return self.agora


def test_circuit_breaker_ciclo_completo():
    relogio = _Relogio()
    circuito = CircuitBreaker(limite_falhas=2, tempo_aberto=10, relogio=relogio)

    circuito.registrar_falha()
    assert circuito.estado == EstadoCircuito.FECHADO
    circuito.registrar_falha()
    assert circuito.estado == EstadoCircuito.ABERTO
    assert not circuito.permite_chamada()

    relogio.agora = 10
    assert circuito.estado == EstadoCircuito.MEIO_ABERTO
    assert circuito.permite_chamada()

    # falha no teste do meio aberto: abre de novo
    circuito.registrar_falha()
    assert circuito.estado == EstadoCircuito.ABERTO

    relogio.agora = 25
    circuito.registrar_sucesso()
    assert circuito.estado == EstadoCircuito.FECHADO


def test_espera_exponencial_tem_limite():
    assert [espera_exponencial(t) for t in (1, 2, 3, 4)] == [1, 2, 4, 8]
    assert espera_exponencial(20) == 60


def test_criar_tabelas_espera_o_banco_ficar_pronto(monkeypatch):
    chamadas = []

    def create_all(_engine):
        chamadas.append(1)
        if len(chamadas) < 3:
            raise OperationalError("select 1", {}, Exception("banco subindo"))

    monkeypatch.setattr(db.Base.metadata, "create_all", create_all)

    db.criar_tabelas(object(), espera=0)

    assert len(chamadas) == 3


def test_criar_tabelas_desiste_depois_da_ultima_tentativa(monkeypatch):
    def create_all(_engine):
        raise OperationalError("select 1", {}, Exception("banco fora"))

    monkeypatch.setattr(db.Base.metadata, "create_all", create_all)

    with pytest.raises(OperationalError):
        db.criar_tabelas(object(), tentativas=2, espera=0)
