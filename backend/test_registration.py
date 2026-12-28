"""Run with python -m unittest backend.test_registration (requires httpx)."""

import os
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

with patch.dict(os.environ, DATABASE_URL="sqlite://", JWT_SECRET="x" * 32,
                FERNET_KEY=Fernet.generate_key().decode()):
    from backend import create_admin
    from backend.database import get_db
    from backend.models import User
    from backend.routes_auth import router


class RegistrationTests(unittest.TestCase):
    paths = ("/api/v1/auth/register", "/api/v1/auth/signup")
    account = {"full_name": "Test Candidate", "email": "test@example.com", "password": "test-only"}

    def setUp(self):
        engine = create_engine("sqlite://", poolclass=StaticPool,
                               connect_args={"check_same_thread": False})
        self.addCleanup(engine.dispose)
        User.__table__.create(engine)
        self.sessions = sessionmaker(bind=engine)

        def test_db():
            with self.sessions() as db:
                yield db

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = test_db
        self.client = TestClient(app, base_url="https://testserver")
        self.addCleanup(self.client.close)

    def test_candidate_with_and_without_explicit_role(self):
        for i, path in enumerate(self.paths):
            for j, fields in enumerate(({}, {"role": "user"})):
                data = {**self.account, **fields, "email": f"user{i}{j}@example.com"}
                response = self.client.post(path, json=data)
                self.assertEqual(response.status_code, 201)
                self.assertEqual(response.json()["data"]["role"], "user")
        with self.sessions() as db:
            self.assertEqual(db.query(User).filter_by(role="user").count(), 4)

    def test_public_examiner_requests_create_no_accounts(self):
        for path in self.paths:
            response = self.client.post(path, json={**self.account, "role": "admin"})
            self.assertIn(response.status_code, (400, 422))
        with self.sessions() as db:
            self.assertEqual(db.query(User).count(), 0)

    def run_admin_command(self):
        with patch.object(create_admin, "SessionLocal", self.sessions), \
             patch("builtins.input", side_effect=["Test Examiner", self.account["email"]]), \
             patch.object(create_admin, "getpass", return_value=self.account["password"]):
            create_admin.main()

    def test_admin_command_and_login(self):
        self.run_admin_command()
        response = self.client.post("/api/v1/auth/login", json=self.account)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["role"], "admin")

    def test_command_cannot_promote_an_existing_candidate(self):
        self.assertEqual(self.client.post(self.paths[0], json=self.account).status_code, 201)
        with self.assertRaises(SystemExit):
            self.run_admin_command()
        with self.sessions() as db:
            self.assertEqual(db.query(User).one().role, "user")
