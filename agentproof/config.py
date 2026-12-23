import hashlib
import os
from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def database_url() -> str:
    return os.getenv("DATABASE_URL", f"sqlite:///{ROOT / 'agentproof.db'}")


def load_yaml(relative: str):
    return yaml.safe_load((ROOT / relative).read_text(encoding="utf-8"))


@lru_cache
def pricing() -> dict:
    return load_yaml("config/pricing.yaml")["models"]


def file_hash(relative: str) -> str:
    return hashlib.sha256((ROOT / relative).read_bytes()).hexdigest()


MAX_ACTIVE_RUNS = int(os.getenv("MAX_ACTIVE_RUNS", "2"))
MAX_RUNS_PER_MINUTE = int(os.getenv("MAX_RUNS_PER_MINUTE", "10"))
JOB_MAX_ATTEMPTS = 3
