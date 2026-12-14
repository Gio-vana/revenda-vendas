import pytest


@pytest.fixture
def config(config):
    # como no Kubernetes: o serviço fica atrás de um prefixo no API Gateway
    return config.model_copy(update={"root_path": "/servico"})


def test_swagger_chama_as_rotas_publicas_pela_raiz_do_gateway(client):
    esquema = client.get("/openapi.json").json()

    assert esquema["servers"] == [{"url": "/", "description": "API Gateway"}]
    assert esquema["paths"]["/health"]["get"]["servers"] == [{"url": "/servico"}]
