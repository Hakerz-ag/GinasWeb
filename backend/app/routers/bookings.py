"""Bookings router — court booking CRUD."""

from fastapi import APIRouter, HTTPException, Depends
from datetime import datetime, timedelta
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import CourtBooking, OpenTime, Payment, Notification, User
from app.schemas import BookingOut, BookingCreate, BookingUpdate, MessageResponse
from app.services.auth_middleware import get_current_user, require_admin
from app.services.email_service import send_booking_email

router = APIRouter()


def _get_authorized_booking(
    booking_id: str,
    current_user: User,
    db: Session,
) -> CourtBooking:
    """Return the booking, enforcing owner-or-admin access.

    Raises 404 if the booking is missing or belongs to another user
    (returning 404 for other users' bookings avoids leaking existence).
    """
    booking = db.query(CourtBooking).filter(CourtBooking.id == booking_id).first()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")
    if booking.user_id != current_user.id and current_user.role != "admin":
        # Do not reveal that the booking exists.
        raise HTTPException(status_code=404, detail="Booking not found")
    return booking


@router.get("", response_model=list[BookingOut])
def list_bookings(status: str = None, user_id: str = None, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """List bookings, optionally filter by status or user."""
    query = db.query(CourtBooking)
    # Non-admin users can only see their own bookings
    if current_user.role != 'admin':
        query = query.filter(CourtBooking.user_id == current_user.id)
    if status:
        query = query.filter(CourtBooking.status == status)
    if user_id:
        query = query.filter(CourtBooking.user_id == user_id)
    return query.all()


@router.get("/{booking_id}", response_model=BookingOut)
def get_booking(booking_id: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Get a single booking. Only the owner or an admin can view a booking."""
    return _get_authorized_booking(booking_id, current_user, db)


@router.post("", response_model=BookingOut, status_code=201)
def create_booking(body: BookingCreate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Create a new court booking.

    Server-side ownership: user_id is always taken from the authenticated
    token for non-admins. Admins may create on behalf of another user.
    """
    if current_user.role != "admin" and body.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="You can only create bookings for yourself")

    try:
        booking_day = datetime.strptime(body.date, "%Y-%m-%d").strftime("%A")
    except ValueError:
        booking_day = body.date
    open_time = db.query(OpenTime).filter(
        OpenTime.day == booking_day,
        OpenTime.court == str(body.court_number),
        OpenTime.start_time == body.start_time,
        OpenTime.status == "available",
    ).first()
    if not open_time:
        raise HTTPException(status_code=409, detail="That court and time are not currently available.")
    if open_time.end_time != body.end_time:
        raise HTTPException(status_code=409, detail="Please select one of the complete available time slots.")
    open_time.status = "booked"
    booking = CourtBooking(
        user_id=body.user_id,
        court_number=body.court_number,
        date=body.date,
        start_time=body.start_time,
        end_time=body.end_time,
        contract_type=body.contract_type,
        ball_machine=body.ball_machine,
        party_size=1,
        notes=body.notes,
        status="pending",
    )
    db.add(booking)
    db.commit()
    db.refresh(booking)

    # Send booking confirmation email to customer and notification to Gina
    try:
        user = db.query(User).filter(User.id == body.user_id).first()
        if user:
            send_booking_email(
                to_email=user.email,
                name=user.name,
                court_number=body.court_number,
                date=body.date,
                start_time=body.start_time,
                end_time=body.end_time,
                contract_type=body.contract_type or "open-single",
                ball_machine=body.ball_machine or False,
                party_size=body.party_size or 2,
                notes=body.notes or "",
            )
    except Exception:
        pass  # Don't fail the booking if email fails

    return booking


@router.put("/{booking_id}", response_model=BookingOut)
def update_booking(booking_id: str, body: BookingUpdate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Update a booking — e.g., approve/deny.

    Admins can set any status. Owners may only cancel their own booking;
    owner changes are restricted so customers can't approve their own
    pending bookings.
    """
    booking = _get_authorized_booking(booking_id, current_user, db)

    if body.status is not None:
        if current_user.role == "admin":
            booking.status = body.status
        elif body.status == "cancelled":
            booking.status = "cancelled"
        else:
            raise HTTPException(status_code=403, detail="Only admins can change a booking to that status")

    db.commit()
    db.refresh(booking)
    return booking


@router.delete("/{booking_id}", response_model=MessageResponse)
def delete_booking(booking_id: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Delete a booking. Only the owner or an admin can delete."""
    booking = _get_authorized_booking(booking_id, current_user, db)
    # If this is a contract booking (e.g., 30-week / 15-week), apply refund policy:
    # - If the booking is cancelled at least 12 hours before the booking start, issue a 50% refund of completed payments.
    refund_messages = []
    try:
        is_contract = booking.contract_type != 'open-single'
        if is_contract:
            # try to parse booking start datetime (date: YYYY-MM-DD, start_time: e.g. '7:00 PM')
            try:
                start_dt = datetime.strptime(f"{booking.date} {booking.start_time}", "%Y-%m-%d %I:%M %p")
            except Exception:
                start_dt = None

            eligible_refund = False
            if start_dt:
                now = datetime.now()
                if now <= (start_dt - timedelta(hours=12)):
                    eligible_refund = True

            if eligible_refund:
                payments = db.query(Payment).filter(Payment.booking_id == booking.id, Payment.status == 'completed').all()
                for p in payments:
                    refund_amount = round(float(p.amount) * 0.5, 2)
                    # mark original payment refunded
                    p.status = 'refunded'
                    p.admin_notes = (p.admin_notes or '') + f" | 50% refunded (${refund_amount}) by automatic policy"
                    # create a refund record (negative amount)
                    refund = Payment(
                        user_id=booking.user_id,
                        amount=-refund_amount,
                        payment_type='refund',
                        payment_method='refund',
                        related_id=booking.id,
                        booking_id=booking.id,
                        description='50% contract refund',
                        status='completed',
                        admin_notes='Automatic 50% refund for contract cancellation',
                    )
                    db.add(refund)
                    refund_messages.append(f"Processed 50% refund of ${refund_amount} for payment {p.id}")
                db.commit()
                # notify user about refund(s)
                if refund_messages:
                    notif = Notification(
                        user_id=booking.user_id,
                        type='payment',
                        title='Refund Processed',
                        message='A 50% refund was processed for your cancelled contract booking.',
                        action_url='',
                        related_id=booking.id,
                    )
                    db.add(notif)
                    db.commit()

    except Exception:
        # Don't fail deletion if refund processing had an issue — fall back to deletion.
        pass

    db.delete(booking)
    db.commit()
    msg = "Booking deleted"
    if refund_messages:
        msg = "Booking deleted; " + "; ".join(refund_messages)
    return MessageResponse(message=msg)