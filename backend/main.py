import asyncio
import os
import socket
from contextlib import asynccontextmanager, suppress
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as SHTTP
from sqlalchemy import text
from backend.config import SERVER_IP
from backend.database import SessionLocal, engine, Base
from backend import models
from backend.proctor_admin import router as proctor_admin_router
from backend.proctor_recorder import ProctorRecorder
from backend.proctor_routes import build_runtime, router as proctor_router
from backend.routes_auth import router as auth_router
from backend.routes_exams import router as exams_router
from backend.security import client_ip


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        Base.metadata.create_all(bind=engine)
    except Exception as e:
        print("table creation failed:", e)
    app.state.recorder = ProctorRecorder()
    app.state.proctor = await asyncio.to_thread(build_runtime)
    maintenance = asyncio.create_task(app.state.recorder.maintain())
    try:
        yield
    finally:
        maintenance.cancel()
        with suppress(asyncio.CancelledError):
            await maintenance
        await asyncio.to_thread(app.state.proctor.close)


app = FastAPI(title="ExamGuard", lifespan=lifespan)

os.makedirs("uploads/questions", exist_ok=True)
app.mount("/api/v1/uploads", StaticFiles(directory="uploads"), name="uploads")


@app.exception_handler(RequestValidationError)
async def val_handler(req, exc):
    msg = "; ".join(str(e["loc"][-1]) + ": " + e["msg"] for e in exc.errors())
    return JSONResponse(status_code=400, content={"success": False, "data": None, "error": msg})


@app.exception_handler(SHTTP)
async def http_handler(req, exc):
    return JSONResponse(status_code=exc.status_code, content={"success": False, "data": None, "error": exc.detail})


@app.exception_handler(Exception)
async def err_handler(req, exc):
    return JSONResponse(status_code=500, content={"success": False, "data": None, "error": "Internal server error"})


@app.get("/api/v1/health")
def health():
    up = False
    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
        up = True
    except Exception:
        up = False
    finally:
        db.close()
    return {"hostname": socket.gethostname(), "ip": SERVER_IP, "database": up}


@app.get("/api/v1/whoami")
def whoami(request: Request):
    real = client_ip(request)
    where = "local" if real == SERVER_IP or real.startswith("127.") else "remote"
    return {
        "client_ip": real,
        "peer_ip": request.client.host,
        "x_real_ip": request.headers.get("x-real-ip"),
        "server_ip": SERVER_IP,
        "location": where,
    }


app.include_router(auth_router)
app.include_router(exams_router)
app.include_router(proctor_router)
app.include_router(proctor_admin_router)
