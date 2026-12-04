"""Start the backend with the HOST/PORT from .env:  python run.py"""

import uvicorn

from app.config import load_settings

if __name__ == "__main__":
    s = load_settings()
    print(f"\n  AI P图 后端  engine={s.engine}  →  http://{s.host}:{s.port}/api/health\n")
    uvicorn.run("app.main:app", host=s.host, port=s.port, log_level="info")
