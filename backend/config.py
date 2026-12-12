import os
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")
JWT_SECRET = os.getenv("JWT_SECRET")
FERNET_KEY = os.getenv("FERNET_KEY")
SERVER_IP = os.getenv("SERVER_IP", "127.0.0.1")
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"
TRUSTED_PROXY = os.getenv("TRUSTED_PROXY", "")

if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is missing in .env")
if not JWT_SECRET:
    raise RuntimeError("JWT_SECRET is missing in .env")
if not FERNET_KEY:
    raise RuntimeError("FERNET_KEY is missing in .env")