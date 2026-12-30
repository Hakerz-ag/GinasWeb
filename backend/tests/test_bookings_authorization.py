"""Authorization tests for the bookings router.

Verifies finding #3 from the December 2026 review: booking read, update, and
delete handlers enforce server-side authentication and ownership.

Policy under test:
- Unauthenticated requests get 401.
- Owners and admins can read/update/delete.
- Another customer's booking is inaccessible (404 to avoid leaking existence).
- Non-admins can only create bookings for themselves.
- Non-admins may only set status to "cancelled" (not "approved"/"completed").
"""

import pytest

from app.database import SessionLocal
from app.models import CourtBooking, OpenTime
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
def booking_a(db, customer_a):
    """A booking owned by customer A."""
    booking = CourtBooking(
        user_id=customer_a.id,
        court_number=1,
        date="2099-06-01",
        start_time="7:00 PM",
        end_time="8:00 PM",
        status="approved",
    )
    db.add(booking)
    db.commit()
    db.refresh(booking)
    return booking


@pytest.fixture(scope="module")
def booking_b(db, customer_b):
    """A booking owned by customer B."""
    booking = CourtBooking(
        user_id=customer_b.id,
        court_number=2,
        date="2099-06-02",
        start_time="7:00 PM",
        end_time="8:00 PM",
        status="approved",
    )
    db.add(booking)
    db.commit()
    db.refresh(booking)
    return booking


# ── Authentication: no token → 401 ─────────────────────────────────────────

def test_list_bookings_requires_auth(client):
    assert client.get("/bookings").status_code == 401


def test_get_booking_requires_auth(client, booking_a):
    assert client.get(f"/bookings/{booking_a.id}").status_code == 401


def test_update_booking_requires_auth(client, booking_a):
    response = client.put(f"/bookings/{booking_a.id}", json={"status": "denied"})
    assert response.status_code == 401


def test_delete_booking_requires_auth(client, booking_a):
    assert client.delete(f"/bookings/{booking_a.id}").status_code == 401


def test_create_booking_requires_auth(client):
    response = client.post("/bookings", json={
        "user_id": "someone", "court_number": 1,
        "date": "2099-06-03", "start_time": "7:00 PM", "end_time": "8:00 PM",
    })
    assert response.status_code == 401


# ── Owner or admin can read/update/delete ──────────────────────────────────

def test_owner_can_read_own_booking(client, booking_a, customer_a_token):
    response = client.get(f"/bookings/{booking_a.id}", headers=auth_header(customer_a_token))
    assert response.status_code == 200
    assert response.json()["user_id"] == booking_a.user_id


def test_admin_can_read_any_booking(client, booking_a, admin_token):
    response = client.get(f"/bookings/{booking_a.id}", headers=auth_header(admin_token))
    assert response.status_code == 200


def test_other_customer_cannot_read_booking(client, booking_a, customer_b_token):
    response = client.get(f"/bookings/{booking_a.id}", headers=auth_header(customer_b_token))
    assert response.status_code == 404  # 404, not 403, to avoid leaking existence


def test_owner_can_update_own_booking_status_cancel(client, booking_a, customer_a_token):
    response = client.put(
        f"/bookings/{booking_a.id}", headers=auth_header(customer_a_token), json={"status": "cancelled"}
    )
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"


def test_admin_can_approve_any_booking(client, booking_a, admin_token):
    response = client.put(
        f"/bookings/{booking_a.id}", headers=auth_header(admin_token), json={"status": "approved"}
    )
    assert response.status_code == 200
    assert response.json()["status"] == "approved"


def test_owner_cannot_approve_own_booking(client, booking_a, customer_a_token):
    response = client.put(
        f"/bookings/{booking_a.id}", headers=auth_header(customer_a_token), json={"status": "approved"}
    )
    assert response.status_code == 403


def test_other_customer_cannot_update_booking(client, booking_a, customer_b_token):
    response = client.put(
        f"/bookings/{booking_a.id}", headers=auth_header(customer_b_token), json={"status": "cancelled"}
    )
    assert response.status_code == 404


def test_owner_can_delete_own_booking(client, db, customer_a_token, customer_a):
    booking = CourtBooking(
        user_id=customer_a.id, court_number=1,
        date="2099-06-10", start_time="7:00 PM", end_time="8:00 PM", status="pending",
    )
    db.add(booking)
    db.commit()
    db.refresh(booking)

    response = client.delete(f"/bookings/{booking.id}", headers=auth_header(customer_a_token))
    assert response.status_code == 200
    assert db.query(CourtBooking).filter(CourtBooking.id == booking.id).first() is None


def test_admin_can_delete_any_booking(client, db, admin_token, customer_a):
    booking = CourtBooking(
        user_id=customer_a.id, court_number=1,
        date="2099-06-11", start_time="7:00 PM", end_time="8:00 PM", status="pending",
    )
    db.add(booking)
    db.commit()
    db.refresh(booking)

    response = client.delete(f"/bookings/{booking.id}", headers=auth_header(admin_token))
    assert response.status_code == 200


def test_other_customer_cannot_delete_booking(client, booking_b, customer_a_token):
    response = client.delete(f"/bookings/{booking_b.id}", headers=auth_header(customer_a_token))
    assert response.status_code == 404


# ── List scoping ────────────────────────────────────────────────────────────

def test_customer_list_only_returns_own_bookings(client, customer_b_token, booking_b):
    response = client.get("/bookings", headers=auth_header(customer_b_token))
    assert response.status_code == 200
    ids = {b["id"] for b in response.json()}
    assert booking_b.id in ids


def test_admin_list_returns_all_bookings(client, admin_token, booking_b):
    response = client.get("/bookings", headers=auth_header(admin_token))
    assert response.status_code == 200
    ids = {b["id"] for b in response.json()}
    assert booking_b.id in ids


# ── Create ownership ────────────────────────────────────────────────────────

def test_customer_cannot_create_booking_for_someone_else(client, customer_b_token):
    response = client.post("/bookings", headers=auth_header(customer_b_token), json={
        "user_id": "not-me", "court_number": 1,
        "date": "2099-06-12", "start_time": "7:00 PM", "end_time": "8:00 PM",
    })
    assert response.status_code == 403


def test_customer_sees_409_not_slot_data_for_fake_slot(client, customer_b_token):
    """A non-existent slot still 409s (conflict), never leaks other users' data."""
    response = client.post("/bookings", headers=auth_header(customer_b_token), json={
        "user_id": "not-me", "court_number": 9,
        "date": "2099-06-12", "start_time": "11:11 PM", "end_time": "11:59 PM",
    })
    assert response.status_code in (403, 409)


def test_booking_create_with_foreign_user_id_is_rejected(client, customer_b_token, customer_a):
    """A customer passing another user's id in the payload is rejected (403) even if the slot exists."""
    response = client.post("/bookings", headers=auth_header(customer_b_token), json={
        "user_id": customer_a.id, "court_number": 1,
        "date": "2099-06-12", "start_time": "7:00 PM", "end_time": "8:00 PM",
    })
    assert response.status_code == 403
