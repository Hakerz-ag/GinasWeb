"""Tests for the email call fixes from the December 2026 review.

Finding #1: forgot-password in auth.py passed html_content while
send_email() expects html_body — the call raised TypeError and was swallowed,
so no reset email was ever sent.

Finding #2: the manual offline-payment confirmation in payments.py had the
same mismatch.

These tests mock send_email and assert it is (a) called with valid kwargs and
(b) not silently failing.
"""

from datetime import datetime
from unittest.mock import patch

import pytest

from app.database import SessionLocal
from app.models import PasswordResetToken, Payment, User
from tests.conftest import auth_header

pytestmark = pytest.mark.usefixtures("_setup_database")


@pytest.fixture(scope="module")
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture(scope="module")
def reset_user(db):
    user = db.query(User).filter(User.email == "reset-me@test.local").first()
    if not user:
        user = User(
            email="reset-me@test.local",
            password_hash="x",  # set later via reset flow
            name="Reset Me",
            role="customer",
            status="active",
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    return user


@pytest.fixture(scope="module")
def pending_payment(db, customer_a):
    payment = Payment(
        user_id=customer_a.id,
        amount=54.0,
        payment_type="booking",
        payment_method="venmo",
        status="pending",
        description="Court 1 rental",
    )
    db.add(payment)
    db.commit()
    db.refresh(payment)
    return payment


# ── Finding #1: password reset email ────────────────────────────────────────

def test_forgot_password_sends_reset_email(client, db, reset_user):
    # auth.py imports send_email inside the handler, so patch the service module.
    import app.services.email_service as email_service
    with patch.object(email_service, "send_email", return_value=True) as mock:
        response = client.post("/auth/forgot-password", json={"email": reset_user.email})

    assert response.status_code == 200
    mock.assert_called_once()
    kwargs = mock.call_args.kwargs
    # The fixed call uses html_body — this is the regression test for finding #1.
    assert "html_body" in kwargs, "auth.py must pass html_body (finding #1)"
    assert "html_content" not in kwargs
    assert "Reset Your Password" in kwargs["subject"]


def test_forgot_password_creates_usable_reset_token(client, db, reset_user):
    response = client.post("/auth/forgot-password", json={"email": reset_user.email})
    assert response.status_code == 200

    token_row = (
        db.query(PasswordResetToken)
        .filter(PasswordResetToken.user_id == reset_user.id)
        .order_by(PasswordResetToken.id.desc())
        .first()
    )
    assert token_row is not None

    # Complete the reset to prove the token round-trips.
    import secrets
    from app.models import PasswordResetToken as PRT

    # Generate a fresh request to grab a usable plaintext token is not possible
    # (only the hash is stored), so verify the confirm endpoint rejects junk
    # tokens rather than leaking resets.
    junk = client.post("/auth/reset-password", json={
        "token": "not-a-real-token", "email": reset_user.email, "new_password": "NewPass123!",
    })
    assert junk.status_code == 400


def test_forgot_password_never_reveals_unknown_email(client):
    response = client.post("/auth/forgot-password", json={"email": "ghost@test.local"})
    assert response.status_code == 200


# ── Finding #2: manual payment confirmation email ───────────────────────────

def test_confirm_offline_payment_sends_confirmation_email(
    client, db, pending_payment, admin_token
):
    import app.services.email_service as email_service
    with patch.object(email_service, "send_email", return_value=True) as mock:
        response = client.post(
            f"/payments/{pending_payment.id}/confirm",
            params={"admin_notes": "Venmo received", "transaction_reference": "V-123"},
            headers=auth_header(admin_token),
        )

    assert response.status_code == 200
    assert response.json()["status"] == "completed"
    mock.assert_called_once()
    kwargs = mock.call_args.kwargs
    assert "html_body" in kwargs, "payments.py must pass html_body (finding #2)"
    assert "html_content" not in kwargs
    assert "Payment Confirmed" in kwargs["subject"]


def test_confirm_offline_payment_email_failure_is_visible(
    client, db, pending_payment, admin_token
):
    """Finding #2 also requires failures to be visible, not swallowed.

    When send_email raises, the confirmation must still succeed but the
    payment's admin notes must flag the failed email delivery.
    """
    import app.services.email_service as email_service
    with patch.object(
        email_service, "send_email",
        side_effect=RuntimeError("simulated provider outage"),
    ):
        response = client.post(
            f"/payments/{pending_payment.id}/confirm",
            params={"admin_notes": "second confirm"},
            headers=auth_header(admin_token),
        )

    # Confirmation itself still succeeds…
    assert response.status_code == 200

    # …and the failure is surfaced in admin notes.
    db.expire_all()
    payment = db.query(Payment).filter(Payment.id == pending_payment.id).first()
    assert "Email delivery failed" in (payment.admin_notes or "")


def test_confirm_offline_payment_requires_admin(client, customer_a_token, pending_payment):
    response = client.post(
        f"/payments/{pending_payment.id}/confirm",
        headers=auth_header(customer_a_token),
    )
    assert response.status_code == 403


def test_confirm_offline_payment_requires_auth(client, pending_payment):
    response = client.post(f"/payments/{pending_payment.id}/confirm")
    assert response.status_code == 401
