import logging
import time
from collections.abc import Iterator

from fastapi import Request
from sqlalchemy import Engine, create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


def criar_fabrica_sessoes(database_url: str) -> sessionmaker[Session]:
    connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
    engine = create_engine(database_url, pool_pre_ping=True, connect_args=connect_args)
    return sessionmaker(bind=engine, expire_on_commit=False)


def obter_sessao(request: Request) -> Iterator[Session]:
    with request.app.state.sessoes() as sessao:
        yield sessao


def criar_tabelas(engine: Engine, tentativas: int = 30, espera: float = 2.0) -> None:
    """Cria as tabelas, esperando o banco ficar pronto (no Kubernetes ele pode subir depois da aplicação)."""
    for tentativa in range(1, tentativas + 1):
        try:
            Base.metadata.create_all(engine)
            return
        except OperationalError:
            if tentativa == tentativas:
                raise
            logging.getLogger("revenda.db").warning("banco indisponível (tentativa %s), aguardando", tentativa)
            time.sleep(espera)
