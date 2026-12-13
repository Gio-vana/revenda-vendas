import time
from collections.abc import Callable
from enum import StrEnum


class EstadoCircuito(StrEnum):
    FECHADO = "FECHADO"
    ABERTO = "ABERTO"
    MEIO_ABERTO = "MEIO_ABERTO"


class CircuitBreaker:
    """Disjuntor simples: depois de N falhas seguidas, para de chamar o serviço por um tempo.

    Passado esse tempo, deixa uma chamada de teste passar (meio aberto). Se ela der certo, fecha;
    se falhar, abre de novo.
    """

    def __init__(
        self, limite_falhas: int = 3, tempo_aberto: float = 30.0, relogio: Callable[[], float] = time.monotonic
    ):
        self.limite_falhas = limite_falhas
        self.tempo_aberto = tempo_aberto
        self._relogio = relogio
        self._falhas = 0
        self._aberto_desde: float | None = None

    @property
    def estado(self) -> EstadoCircuito:
        if self._aberto_desde is None:
            return EstadoCircuito.FECHADO
        if self._relogio() - self._aberto_desde >= self.tempo_aberto:
            return EstadoCircuito.MEIO_ABERTO
        return EstadoCircuito.ABERTO

    def permite_chamada(self) -> bool:
        return self.estado != EstadoCircuito.ABERTO

    def registrar_sucesso(self) -> None:
        self._falhas = 0
        self._aberto_desde = None

    def registrar_falha(self) -> None:
        self._falhas += 1
        if self.estado == EstadoCircuito.MEIO_ABERTO or self._falhas >= self.limite_falhas:
            self._aberto_desde = self._relogio()


def espera_exponencial(tentativa: int, base: float = 1.0, maximo: float = 60.0) -> float:
    """Tempo até a próxima tentativa: 1s, 2s, 4s, 8s... limitado a `maximo`."""
    return min(base * 2 ** max(tentativa - 1, 0), maximo)
