"""Start PCS-View:  python run.py   (env: PORT, HOST, PCS_DATA_DIR, PCS_API_KEY, ...)"""
import os

import uvicorn

if __name__ == "__main__":
    uvicorn.run("pcsview.api:app_factory", factory=True, host=os.environ.get("HOST", "127.0.0.1"),
                port=int(os.environ.get("PORT", "8000")), log_level="info")
