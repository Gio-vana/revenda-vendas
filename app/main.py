import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.config import Settings
from app.db import criar_fabrica_sessoes, criar_tabelas
from app.outbox import Entregador
from app.routers import interno, publico
from app.services import ErroNegocio

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


async def _laco_outbox(entregador: Entregador, intervalo: float) -> None:
    while True:
        try:
            await asyncio.to_thread(entregador.entregar_pendentes)
        except Exception:  # noqa: BLE001 - o laço não pode morrer por um erro pontual
            logging.getLogger("revenda.outbox").exception("erro no laço da outbox")
        await asyncio.sleep(intervalo)


def create_app(config: Settings | None = None, transporte_principal: httpx.BaseTransport | None = None) -> FastAPI:
    config = config or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await asyncio.to_thread(criar_tabelas, app.state.sessoes.kw["bind"])
        tarefa = None
        if config.outbox_intervalo_segundos > 0:
            tarefa = asyncio.create_task(_laco_outbox(app.state.entregador, config.outbox_intervalo_segundos))
        yield
        if tarefa:
            tarefa.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await tarefa

    app = FastAPI(
        title="Revenda de Veículos - Serviço de Vendas",
        description=(
            "Listagens de veículos à venda e vendidos, venda de veículos e webhook de pagamento.\n\n"
            "Serviço isolado, com banco de dados próprio. Recebe os veículos do software principal e "
            "devolve a ele o andamento de cada venda, por HTTP."
        ),
        version="1.0.0",
        root_path=config.root_path,
        # as rotas públicas são chamadas pela raiz do API Gateway (onde valem os limites de requisição);
        # o prefixo do serviço no gateway serve só a documentação e o /health
        servers=[{"url": "/", "description": "API Gateway"}],
        root_path_in_servers=False,
        lifespan=lifespan,
    )
    app.state.config = config
    app.state.sessoes = criar_fabrica_sessoes(config.database_url)
    cliente = httpx.Client(
        base_url=config.principal_url,
        timeout=config.timeout_segundos,
        headers={"X-Token-Servico": config.token_servico or ""},
        transport=transporte_principal,
    )
    app.state.entregador = Entregador(app.state.sessoes, cliente)

    @app.exception_handler(ErroNegocio)
    async def erro_negocio(_: Request, erro: ErroNegocio) -> JSONResponse:
        return JSONResponse(status_code=erro.status_http, content={"detail": erro.mensagem})

    @app.get("/health/live", include_in_schema=False)
    def vivo() -> dict:
        return {"status": "ok"}

    @app.get(
        "/health",
        openapi_extra={"servers": [{"url": config.root_path or "/"}]},
        tags=["Saúde"],
        summary="Saúde do serviço e da comunicação com o principal",
    )
    def health() -> dict:
        entregador: Entregador = app.state.entregador
        return {
            "status": "ok",
            "eventos_pendentes": entregador.pendentes(),
            "circuito_principal": entregador.circuito.estado,
        }

    app.include_router(publico.veiculos)
    app.include_router(publico.vendas)
    app.include_router(publico.pagamentos)
    app.include_router(interno.router)
    return app
