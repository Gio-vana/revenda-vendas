def test_a_venda_ordenada_do_mais_barato_ao_mais_caro(client, publicar):
    publicar(modelo="Caro", preco="150000")
    publicar(modelo="Barato", preco="45000.5")
    publicar(modelo="Medio", preco="90000")

    lista = client.get("/api/v1/veiculos/a-venda").json()

    assert [v["modelo"] for v in lista] == ["Barato", "Medio", "Caro"]
    assert lista[0]["preco"] == "45000.50"


def test_vendidos_ordenados_e_separados_dos_a_venda(client, publicar, comprar, pagar):
    caro = publicar(modelo="Caro", preco="150000")
    barato = publicar(modelo="Barato", preco="40000")
    publicar(modelo="Disponivel", preco="10000")
    for veiculo in (caro, barato):
        pagar(comprar(veiculo["id"]).json()["codigo_pagamento"])

    vendidos = client.get("/api/v1/veiculos/vendidos").json()
    a_venda = client.get("/api/v1/veiculos/a-venda").json()

    assert [v["modelo"] for v in vendidos] == ["Barato", "Caro"]
    assert [v["modelo"] for v in a_venda] == ["Disponivel"]


def test_listas_vazias(client):
    assert client.get("/api/v1/veiculos/a-venda").json() == []
    assert client.get("/api/v1/veiculos/vendidos").json() == []
