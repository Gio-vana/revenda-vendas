import uuid

import pytest


def test_veiculo_publicado_aparece_na_lista(client, publicar):
    veiculo = publicar(preco="99000")

    assert veiculo["status"] == "A_VENDA"
    assert [v["id"] for v in client.get("/api/v1/veiculos/a-venda").json()] == [veiculo["id"]]


def test_edicao_com_versao_maior_atualiza(client, publicar):
    veiculo = publicar(preco="99000")

    publicar(veiculo["id"], preco="95000", cor="Azul", versao=2)

    atual = client.get("/api/v1/veiculos/a-venda").json()[0]
    assert atual["preco"] == "95000.00"
    assert atual["cor"] == "Azul"


def test_mensagem_antiga_ou_repetida_e_ignorada(client, publicar):
    veiculo = publicar(preco="99000", versao=3)

    publicar(veiculo["id"], preco="1000", versao=2)
    publicar(veiculo["id"], preco="2000", versao=3)

    assert client.get("/api/v1/veiculos/a-venda").json()[0]["preco"] == "99000.00"


def test_edicao_nao_altera_status_de_veiculo_reservado(client, publicar, comprar):
    veiculo = publicar()
    comprar(veiculo["id"])

    publicar(veiculo["id"], preco="1", versao=2)

    assert client.get("/api/v1/veiculos/a-venda").json() == []


@pytest.mark.parametrize("cabecalhos", [{}, {"X-Token-Servico": "errado"}])
def test_rota_interna_exige_token_de_servico(client, cabecalhos):
    corpo = {"marca": "A", "modelo": "B", "ano": 2020, "cor": "C", "preco": "1.00", "versao": 1}

    resposta = client.put(f"/internal/veiculos/{uuid.uuid4()}", json=corpo, headers=cabecalhos)

    assert resposta.status_code == 401


def test_rota_interna_sem_token_configurado_retorna_503(app, client):
    app.state.config.token_servico = None
    corpo = {"marca": "A", "modelo": "B", "ano": 2020, "cor": "C", "preco": "1.00", "versao": 1}

    resposta = client.put(f"/internal/veiculos/{uuid.uuid4()}", json=corpo, headers={"X-Token-Servico": "x"})

    assert resposta.status_code == 503


def test_payload_invalido_retorna_422(client, servico):
    corpo = {"marca": "A", "modelo": "B", "ano": 2020, "cor": "C", "preco": "-5", "versao": 1}

    resposta = client.put(f"/internal/veiculos/{uuid.uuid4()}", json=corpo, headers=servico)

    assert resposta.status_code == 422
