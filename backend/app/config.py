from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llm_provider: str = "gemini"
    embedding_provider: str = "fastembed"

    # Local ONNX embeddings (zero API key, zero rate limits)
    fastembed_model: str = "BAAI/bge-small-en-v1.5"

    gemini_api_key: str = ""
    gemini_llm_model: str = "gemini-3.5-flash-lite"
    gemini_embed_model: str = "gemini-embedding-001"

    openai_api_key: str = ""
    openai_llm_model: str = "gpt-4o-mini"
    openai_embed_model: str = "text-embedding-3-small"

    ollama_base_url: str = "http://localhost:11434"
    ollama_llm_model: str = "qwen2.5-coder:7b"
    ollama_embed_model: str = "nomic-embed-text"

    data_dir: str = "./data"
    qdrant_path: str = "./data/qdrant"
    repos_dir: str = "./data/repos"

    # Authentication (HS256 JWT)
    jwt_secret: str = ""
    jwt_expire_hours: int = 168

    @property
    def base_dir(self) -> Path:
        return Path(__file__).resolve().parent.parent

    def resolved_data_dir(self) -> Path:
        p = (self.base_dir / self.data_dir).resolve()
        p.mkdir(parents=True, exist_ok=True)
        return p

    def resolved_qdrant_path(self) -> Path:
        p = (self.base_dir / self.qdrant_path).resolve()
        p.mkdir(parents=True, exist_ok=True)
        return p

    def resolved_repos_dir(self) -> Path:
        p = (self.base_dir / self.repos_dir).resolve()
        p.mkdir(parents=True, exist_ok=True)
        return p


settings = Settings()
