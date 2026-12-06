# Backwards-compatible entrypoint: `uvicorn main:app` still works.
from app.main import app  # noqa: F401
