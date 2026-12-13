from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./vendas.db"
    root_path: str = ""

    # Comunicação com o software principal
    principal_url: str = "http://revenda-principal:8000"
    token_servico: str | None = None
    timeout_segundos: float = 3.0

    # Entrega dos eventos pendentes (outbox); 0 desliga o processamento em segundo plano
    outbox_intervalo_segundos: float = 2.0

    webhook_secret: str | None = None
