"""Entrega dos eventos gravados na tabela eventos_saida (padrão Transactional Outbox).

O evento é gravado na mesma transação que altera a venda. Um laço em segundo plano entrega os
pendentes por HTTP, em ordem, com timeout, nova tentativa com espera exponencial e circuit breaker.
Se o outro serviço estiver fora, nada se perde: o evento fica pendente até ser entregue.
"""

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.models import EventoSaida, agora
from app.resiliencia import CircuitBreaker, espera_exponencial

log = logging.getLogger("revenda.outbox")

# 4xx (exceto estes) é erro definitivo: repetir não vai resolver
_REPETIVEIS = {408, 425, 429}


def _utc(momento: datetime) -> datetime:
    # o SQLite devolve datas sem fuso; o PostgreSQL devolve com fuso
    return momento if momento.tzinfo else momento.replace(tzinfo=UTC)


def registrar(sessao: Session, tipo: str, caminho: str, payload: dict) -> None:
    """Agenda um evento. Quem chama é responsável pelo commit."""
    sessao.add(EventoSaida(tipo=tipo, caminho=caminho, payload=payload))


@dataclass
class Entregador:
    sessoes: sessionmaker[Session]
    cliente: httpx.Client
    circuito: CircuitBreaker = field(default_factory=CircuitBreaker)

    def pendentes(self) -> int:
        with self.sessoes() as sessao:
            return sessao.scalar(
                select(func.count()).where(EventoSaida.entregue_em.is_(None), EventoSaida.descartado_em.is_(None))
            )

    def entregar_pendentes(self, limite: int = 50) -> int:
        """Entrega os eventos vencidos, em ordem. Para no primeiro que falhar, para não inverter a ordem."""
        entregues = 0
        with self.sessoes() as sessao:
            eventos = sessao.scalars(
                select(EventoSaida)
                .where(EventoSaida.entregue_em.is_(None), EventoSaida.descartado_em.is_(None))
                .order_by(EventoSaida.id)
                .limit(limite)
            ).all()
            for evento in eventos:
                if _utc(evento.proxima_tentativa_em) > agora():
                    break
                if not self.circuito.permite_chamada():
                    log.warning("circuito aberto: entrega adiada")
                    break
                if not self._entregar(sessao, evento):
                    break
                entregues += 1
        return entregues

    def _entregar(self, sessao: Session, evento: EventoSaida) -> bool:
        evento.tentativas += 1
        try:
            resposta = self.cliente.put(evento.caminho, json=evento.payload)
        except httpx.HTTPError as erro:
            return self._falhou(sessao, evento, f"{type(erro).__name__}: {erro}")

        if resposta.is_success:
            evento.entregue_em = agora()
            evento.ultimo_erro = None
            sessao.commit()
            self.circuito.registrar_sucesso()
            return True
        if 400 <= resposta.status_code < 500 and resposta.status_code not in _REPETIVEIS:
            # o outro serviço recusou o conteúdo; registra e segue para os próximos
            evento.descartado_em = agora()
            evento.ultimo_erro = f"HTTP {resposta.status_code}: {resposta.text[:500]}"
            sessao.commit()
            log.error("evento %s descartado: %s", evento.id, evento.ultimo_erro)
            return True
        return self._falhou(sessao, evento, f"HTTP {resposta.status_code}")

    def _falhou(self, sessao: Session, evento: EventoSaida, erro: str) -> bool:
        evento.ultimo_erro = erro
        evento.proxima_tentativa_em = agora() + timedelta(seconds=espera_exponencial(evento.tentativas))
        sessao.commit()
        self.circuito.registrar_falha()
        log.warning("falha ao entregar evento %s (tentativa %s): %s", evento.id, evento.tentativas, erro)
        return False
