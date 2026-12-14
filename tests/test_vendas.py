import threading

import pytest

from app.schemas import mascarar_cpf
from tests.conftest import CPF


def _status_veiculo(client, veiculo_id: str) -> str | None:
    for lista in ("a-venda", "vendidos"):
        for veiculo in client.get(f"/api/v1/veiculos/{lista}").json():
            if veiculo["id"] == veiculo_id:
                return veiculo["status"]
    return None  # reservado não aparece em nenhuma das listas


def test_venda_efetuada_conclui_a_saga(client, publicar, comprar, pagar):
    veiculo = publicar(preco="80000")

    compra = comprar(veiculo["id"], cpf="529.982.247-25", data_venda="2026-12-14")

    assert compra.status_code == 201
    venda = compra.json()
    assert venda["status"] == "AGUARDANDO_PAGAMENTO"
    assert venda["cpf_comprador"] == "***.982.247-**"
    assert venda["data_venda"] == "2026-12-14"
    assert venda["preco"] == "80000.00"
    assert venda["codigo_pagamento"].startswith("PAG-")
    assert _status_veiculo(client, veiculo["id"]) is None

    pagamento = pagar(venda["codigo_pagamento"], "EFETUADO")

    assert pagamento.status_code == 200
    assert pagamento.json()["status"] == "EFETIVADA"
    assert pagamento.json()["efetivada_em"] is not None
    assert _status_veiculo(client, veiculo["id"]) == "VENDIDO"


def test_pagamento_cancelado_compensa_e_devolve_veiculo(client, publicar, comprar, pagar):
    veiculo = publicar()
    venda = comprar(veiculo["id"]).json()

    resposta = pagar(venda["codigo_pagamento"], "CANCELADO")

    assert resposta.status_code == 200
    assert resposta.json()["status"] == "CANCELADA"
    assert resposta.json()["cancelada_em"] is not None
    assert _status_veiculo(client, veiculo["id"]) == "A_VENDA"
    # depois da compensação, outra pessoa pode comprar
    assert comprar(veiculo["id"], cpf="11144477735").status_code == 201


def test_data_da_venda_padrao_e_hoje(publicar, comprar):
    from datetime import UTC, datetime

    venda = comprar(publicar()["id"]).json()

    assert venda["data_venda"] == datetime.now(UTC).date().isoformat()


def test_compra_de_veiculo_reservado_retorna_409(publicar, comprar):
    veiculo = publicar()
    comprar(veiculo["id"])

    resposta = comprar(veiculo["id"], cpf="11144477735")

    assert resposta.status_code == 409


def test_compra_de_veiculo_inexistente_retorna_404(comprar):
    assert comprar("nao-existe").status_code == 404


@pytest.mark.parametrize("cpf", ["12345678900", "11111111111", "123", "abc"])
def test_cpf_invalido_retorna_422(publicar, comprar, cpf):
    assert comprar(publicar()["id"], cpf=cpf).status_code == 422


def test_webhook_repetido_e_idempotente(publicar, comprar, pagar):
    venda = comprar(publicar()["id"]).json()
    pagar(venda["codigo_pagamento"], "EFETUADO")

    repetido = pagar(venda["codigo_pagamento"], "EFETUADO")

    assert repetido.status_code == 200
    assert repetido.json()["status"] == "EFETIVADA"


def test_webhook_contraditorio_retorna_409(publicar, comprar, pagar):
    venda = comprar(publicar()["id"]).json()
    pagar(venda["codigo_pagamento"], "EFETUADO")

    assert pagar(venda["codigo_pagamento"], "CANCELADO").status_code == 409


def test_webhook_codigo_desconhecido_retorna_404(pagar):
    assert pagar("PAG-000000000000").status_code == 404


def test_webhook_exige_segredo(client, publicar, comprar):
    venda = comprar(publicar()["id"]).json()
    corpo = {"codigo_pagamento": venda["codigo_pagamento"], "status": "EFETUADO"}

    assert client.post("/api/v1/pagamentos/webhook", json=corpo).status_code == 401
    errado = {"X-Webhook-Secret": "errado"}
    assert client.post("/api/v1/pagamentos/webhook", json=corpo, headers=errado).status_code == 401


def test_webhook_sem_segredo_configurado_retorna_503(app, client):
    app.state.config.webhook_secret = None

    resposta = client.post(
        "/api/v1/pagamentos/webhook",
        json={"codigo_pagamento": "PAG-000000000000", "status": "EFETUADO"},
        headers={"X-Webhook-Secret": "x"},
    )

    assert resposta.status_code == 503


def test_webhook_status_invalido_retorna_422(pagar):
    assert pagar("PAG-000000000000", "APROVADO").status_code == 422


def test_consultar_e_listar_vendas(client, publicar, comprar, pagar):
    primeira = comprar(publicar()["id"]).json()
    segunda = comprar(publicar()["id"], cpf="11144477735").json()
    pagar(segunda["codigo_pagamento"])

    assert client.get(f"/api/v1/vendas/{primeira['id']}").json()["id"] == primeira["id"]
    assert client.get("/api/v1/vendas/nao-existe").status_code == 404
    assert len(client.get("/api/v1/vendas").json()) == 2
    efetivadas = client.get("/api/v1/vendas", params={"status": "EFETIVADA"}).json()
    assert [v["id"] for v in efetivadas] == [segunda["id"]]


def test_cpf_nao_aparece_inteiro_nem_serve_de_filtro(client, publicar, comprar):
    comprar(publicar()["id"])
    comprar(publicar()["id"], cpf="11144477735")

    corpo = client.get("/api/v1/vendas", params={"cpf": CPF}).text
    assert CPF not in corpo and "11144477735" not in corpo
    assert corpo.count("cpf_comprador") == 2  # o parâmetro cpf é ignorado: não filtra


def test_mascara_de_cpf_com_tamanho_inesperado():
    assert mascarar_cpf("123") == "***.***.***-**"


def test_compras_simultaneas_so_uma_vence(config, publicar, comprar):
    if config.database_url.startswith("sqlite"):
        pytest.skip("Concorrência real é testada no CI, contra PostgreSQL")
    veiculo = publicar()
    resultados: list[int] = []
    barreira = threading.Barrier(5)

    def tentar():
        barreira.wait()
        resultados.append(comprar(veiculo["id"]).status_code)

    threads = [threading.Thread(target=tentar) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(resultados) == [201, 409, 409, 409, 409]
