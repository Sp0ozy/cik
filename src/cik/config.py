from zoneinfo import ZoneInfo

from pydantic_settings import BaseSettings, SettingsConfigDict

RIGA = ZoneInfo("Europe/Riga")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    telegram_bot_token: str = ""
    database_url: str = "postgresql+asyncpg://cik:cik@localhost:5433/cik"
