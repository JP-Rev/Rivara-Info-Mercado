import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DATABASE_URL", "sqlite://")  # en memoria
os.environ.setdefault("WEBHOOK_TOKEN", "secreto-test")
os.environ.setdefault("APP_PASSWORD", "")
