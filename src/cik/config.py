from zoneinfo import ZoneInfo

from pydantic_settings import BaseSettings, SettingsConfigDict

RIGA = ZoneInfo("Europe/Riga")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    telegram_bot_token: str = ""
    database_url: str = "postgresql+asyncpg://cik:cik@127.0.0.1:5433/cik"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
