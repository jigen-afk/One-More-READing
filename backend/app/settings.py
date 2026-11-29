from dataclasses import dataclass, field
from os import getenv
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    database_url: str = f"sqlite:///{(ROOT / 'data' / 'reading.db').as_posix()}"
    owner_id: str = "local"
    model_api_key: str = field(default="", repr=False)
    model_base_url: str = ""
    model_name: str = ""
    weread_api_key: str = field(default="", repr=False)
    external_search: bool = False
    public_web_search: bool = True
    brave_search_api_key: str = field(default="", repr=False)
    typesafe_api_key: str = field(default="", repr=False)
    jev_model: str = "jev-latest"
    embedding_model_path: str = ""
    embedding_version: str = ""
    agent_loop: bool = True
    skill_loading: bool = True

    @classmethod
    def from_env(cls):
        load_dotenv(ROOT / ".env")
        return cls(
            database_url=getenv("DATABASE_URL") or cls.database_url,
            model_api_key=getenv("MODEL_API_KEY", ""),
            model_base_url=getenv("MODEL_BASE_URL", ""),
            model_name=getenv("MODEL_NAME", ""),
            weread_api_key=getenv("WEREAD_API_KEY", ""),
            external_search=getenv("EXTERNAL_SEARCH") == "1",
            public_web_search=getenv("PUBLIC_WEB_SEARCH", "1") == "1",
            brave_search_api_key=getenv("BRAVE_SEARCH_API_KEY", ""),
            typesafe_api_key=getenv("TYPESAFE_API_KEY", ""),
            jev_model=getenv("JEV_MODEL") or "jev-latest",
            embedding_model_path=getenv("EMBEDDING_MODEL_PATH", ""),
            embedding_version=getenv("EMBEDDING_VERSION", ""),
            agent_loop=getenv("AGENT_LOOP", "1") == "1",
            skill_loading=getenv("SKILL_LOADING", "1") == "1",
        )
