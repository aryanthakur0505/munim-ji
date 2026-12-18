"""Entry point for hosts that look for main.py at the project root (e.g. Railway).

Railway detects FastAPI and runs:  uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}
That needs an `app` here, so this file just re-exports the real one from app/main.py.
`python main.py` also works and listens on $PORT (default 8000).
"""
import os

from app.main import app  # noqa: F401  (the actual web app)

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
