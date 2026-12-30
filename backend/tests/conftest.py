"""Shared fixtures for backend tests.

Sets an isolated SQLite database BEFORE the app is imported, then provides
an authenticated TestClient plus ready-made customer/admin tokens.
"""

import os
import sys
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

# Must be set before `app.config` is imported (settings are cached).
TEST_DB_FILE = BACKEND_DIR / f"test_{uuid.uuid4().hex[:8]}.db"
os.environ["DATABASE_URL_OVERRIDE"] = f"sqlite:///{TEST_DB_FILE}"
# Keep email sending in console mode; tests mock send_email where needed.
os.environ.setdefault("EMAIL_PROVIDER", "console")
os.environ.setdefault("ENVIRONMENT", "development")

import pytest
from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, engine, SessionLocal  # noqa: E402
from app.models import User  # noqa: E402
from app.services.auth import create_token, hash_password  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _setup_database():
    """Create the schema once for the whole test run and clean up after."""
    Base.metadata.create_all(bind=engine)
    yield
    engine.dispose()
    try:
        os.remove(TEST_DB_FILE)
    except OSError:
        pass


@pytest.fixture(scope="session")
def db_session():
    """A long-lived session for arranging test data."""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _make_user(db, *, email, name, role="customer", password="pw123456"):
    user = db.query(User).filter(User.email == email).first()
    if not user:
        user = User(
            email=email,
            password_hash=hash_password(password),
            name=name,
            role=role,
            phone="",
            status="active",
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    return user


@pytest.fixture(scope="session")
def customer_a(db_session):
    return _make_user(db_session, email="alice-owner@test.local", name="Alice Owner")


@pytest.fixture(scope="session")
def customer_b(db_session):
    return _make_user(db_session, email="bob-other@test.local", name="Bob Other")


@pytest.fixture(scope="session")
def admin_user(db_session):
    return _make_user(db_session, email="admin@test.local", name="Admin", role="admin")


@pytest.fixture(scope="session")
def customer_a_token(customer_a):
    return create_token(customer_a.id, customer_a.role)


@pytest.fixture(scope="session")
def customer_b_token(customer_b):
    return create_token(customer_b.id, customer_b.role)


@pytest.fixture(scope="session")
def admin_token(admin_user):
    return create_token(admin_user.id, admin_user.role)


@pytest.fixture()
def client():
    """TestClient. Lifespan (seed) is intentionally NOT run; tests arrange their own data."""
    with TestClient(app, raise_server_exceptions=False) as c:
        c.headers.update({"Origin": "http://localhost:3000"})
        yield c


def auth_header(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}
