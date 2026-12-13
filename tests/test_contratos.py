"""Testes de contrato entre os dois serviços.

Os arquivos em contratos/ são iguais nos dois repositórios. Aqui conferimos os dois lados que
cabem a este serviço: o que ele recebe do principal e o que ele envia ao principal.
"""

import json
import uuid
from pathlib import Path

CONTRATOS = Path(__file__).parent.parent / "contratos"


def _contrato(nome: str) -> dict:
    return json.loads((CONTRATOS / f"{nome}.json").read_text(encoding="utf-8"))


def test_aceita_o_exemplo_do_contrato_veiculo_publicado(client, servico):
    contrato = _contrato("veiculo-publicado")
    caminho = contrato["caminho"].format(veiculo_id=uuid.uuid4())

    resposta = client.request(contrato["metodo"], caminho, json=contrato["exemplo"], headers=servico)

    assert resposta.status_code == 200
    assert resposta.json()["modelo"] == contrato["exemplo"]["modelo"]


def test_aceita_exatamente_os_campos_do_contrato(client, servico):
    contrato = _contrato("veiculo-publicado")
    corpo = {**contrato["exemplo"], "campo_que_nao_existe": 1}

    resposta = client.put(f"/internal/veiculos/{uuid.uuid4()}", json=corpo, headers=servico)

    assert set(contrato["campos"]) == set(contrato["exemplo"])
    assert resposta.status_code == 422


def test_envia_status_no_formato_do_contrato(publicar, comprar, entregador, principal):
    contrato = _contrato("status-veiculo")
    veiculo = publicar()
    comprar(veiculo["id"])

    entregador.entregar_pendentes()

    requisicao = principal.recebidas[0]
    assert requisicao.method == contrato["metodo"]
    assert requisicao.url.path == contrato["caminho"].format(veiculo_id=veiculo["id"])
    assert set(json.loads(requisicao.content)) == set(contrato["campos"])
    for cabecalho in contrato["cabecalhos"]:
        assert cabecalho in requisicao.headers
