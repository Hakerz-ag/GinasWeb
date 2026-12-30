"""Payments router — payment tracking for multiple methods (Stripe, cash, check, Venmo, Zelle, pay-at-location)."""

import logging
import stripe
from fastapi import APIRouter, HTTPException, Depends, Request, Header
from sqlalchemy.orm import Session
from typing import Optional

from app.database import get_db
from app.models import Payment, User, CourtBooking, ClassEnrollment, ClassSession, PaymentMethodConfig
from app.schemas import (
    PaymentOut, PaymentCreate, PaymentUpdate, MessageResponse, PaymentMethodConfigSchema,
    ALL_PAYMENT_METHODS, PAYMENT_METHOD_LABELS,
)
from app.config import get_settings
from app.services.auth_middleware import get_current_user, require_admin

settings = get_settings()

# Configure Stripe SDK — only if secret key is set
if settings.stripe_secret_key:
    stripe.api_key = settings.stripe_secret_key

router = APIRouter()
logger = logging.getLogger(__name__)


# ── Payment method configuration ────────────────────────────────────────────
# Gina can toggle which methods she accepts via the DB config table.
# Falls back to env vars / defaults if no DB row exists yet.

def _get_config(db: Session) -> PaymentMethodConfig:
    """Get the singleton config row, creating it from defaults if needed."""
    config = db.query(PaymentMethodConfig).filter(PaymentMethodConfig.id == "pmc-singleton").first()
    if not config:
        # First run — create from env defaults
        config = PaymentMethodConfig(
            id="pmc-singleton",
            stripe_enabled=bool(settings.stripe_secret_key),
            cash_enabled=settings.cash_enabled,
            check_enabled=settings.check_enabled,
            venmo_enabled=settings.venmo_enabled,
            zelle_enabled=settings.zelle_enabled,
            pay_at_location_enabled=settings.pay_at_location_enabled,
            venmo_handle=getattr(settings, 'venmo_handle', ''),
            zelle_info=getattr(settings, 'zelle_info', ''),
        )
        db.add(config)
        db.commit()
        db.refresh(config)
    return config


def _get_enabled_methods(db: Session = None) -> dict:
    """Return which payment methods are enabled and their display info.
    
    If a DB session is provided, reads from the config table.
    Otherwise falls back to env var defaults.
    """
    stripe_secret_available = bool(settings.stripe_secret_key)
    
    # Defaults from env vars
    enabled_map = {
        "stripe": stripe_secret_available,
        "cash": settings.cash_enabled,
        "check": settings.check_enabled,
        "venmo": settings.venmo_enabled,
        "zelle": settings.zelle_enabled,
        "pay_at_location": settings.pay_at_location_enabled,
    }
    venmo_handle = getattr(settings, 'venmo_handle', '')
    zelle_info = getattr(settings, 'zelle_info', '')

    # Override with DB config if available
    if db:
        config = _get_config(db)
        enabled_map["stripe"] = config.stripe_enabled and stripe_secret_available
        enabled_map["cash"] = config.cash_enabled
        enabled_map["check"] = config.check_enabled
        enabled_map["venmo"] = config.venmo_enabled
        enabled_map["zelle"] = config.zelle_enabled
        enabled_map["pay_at_location"] = config.pay_at_location_enabled
        venmo_handle = config.venmo_handle
        zelle_info = config.zelle_info

    methods = []
    for method in ALL_PAYMENT_METHODS:
        entry = {
            "id": method,
            "label": PAYMENT_METHOD_LABELS.get(method, method),
            "enabled": enabled_map.get(method, False),
        }
        # Mark cash/check as reservation-only so frontend can present special instructions
        if method in ("cash", "check"):
            entry["reservation_only"] = True
        methods.append(entry)

    return {
        "methods": methods,
        "venmo_handle": venmo_handle,
        "zelle_info": zelle_info,
        "stripe_publishable_key": settings.stripe_publishable_key if stripe_secret_available else '',
    }


@router.get("/methods")
def get_payment_methods(db: Session = Depends(get_db)):
    """Return available payment methods and their configuration.
    
    The frontend uses this to show the right payment options to customers.
    Reads from the DB config table so Gina can toggle methods from the admin UI.
    """
    return _get_enabled_methods(db)


@router.get("/config", response_model=PaymentMethodConfigSchema)
def get_payment_config(db: Session = Depends(get_db), current_user: User = Depends(require_admin)):
    """Get the current payment method configuration (admin only)."""
    config = _get_config(db)
    return PaymentMethodConfigSchema(
        stripe_enabled=config.stripe_enabled,
        cash_enabled=config.cash_enabled,
        check_enabled=config.check_enabled,
        venmo_enabled=config.venmo_enabled,
        zelle_enabled=config.zelle_enabled,
        pay_at_location_enabled=config.pay_at_location_enabled,
        venmo_handle=config.venmo_handle,
        zelle_info=config.zelle_info,
    )


@router.put("/config", response_model=PaymentMethodConfigSchema)
def update_payment_config(
    body: PaymentMethodConfigSchema,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Update which payment methods are enabled (admin only)."""
    config = _get_config(db)
    config.stripe_enabled = body.stripe_enabled
    config.cash_enabled = body.cash_enabled
    config.check_enabled = body.check_enabled
    config.venmo_enabled = body.venmo_enabled
    config.zelle_enabled = body.zelle_enabled
    config.pay_at_location_enabled = body.pay_at_location_enabled
    config.venmo_handle = body.venmo_handle
    config.zelle_info = body.zelle_info
    db.commit()
    db.refresh(config)
    return PaymentMethodConfigSchema(
        stripe_enabled=config.stripe_enabled,
        cash_enabled=config.cash_enabled,
        check_enabled=config.check_enabled,
        venmo_enabled=config.venmo_enabled,
        zelle_enabled=config.zelle_enabled,
        pay_at_location_enabled=config.pay_at_location_enabled,
        venmo_handle=config.venmo_handle,
        zelle_info=config.zelle_info,
    )


@router.get("", response_model=list[PaymentOut])
def list_payments(
    user_id: str = None,
    status: str = None,
    payment_type: str = None,
    payment_method: str = None,
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List payments, optionally filter by user, status, type, or method."""
    query = db.query(Payment)
    # Non-admin users can only see their own payments
    if current_user.role != 'admin':
        query = query.filter(Payment.user_id == current_user.id)
    if user_id:
        query = query.filter(Payment.user_id == user_id)
    if status:
        query = query.filter(Payment.status == status)
    if payment_type:
        query = query.filter(Payment.payment_type == payment_type)
    if payment_method:
        query = query.filter(Payment.payment_method == payment_method)
    query = query.order_by(Payment.created_at.desc())
    return query.offset(offset).limit(limit).all()


@router.get("/stats")
def get_payment_stats(db: Session = Depends(get_db), current_user: User = Depends(require_admin)):
    """Get payment statistics for the admin dashboard."""
    from sqlalchemy import func
    total_revenue = db.query(func.sum(Payment.amount)).filter(Payment.status == "completed").scalar() or 0
    pending_revenue = db.query(func.sum(Payment.amount)).filter(Payment.status == "pending").scalar() or 0
    total_payments = db.query(Payment).count()
    completed_payments = db.query(Payment).filter(Payment.status == "completed").count()

    # Breakdown by payment method
    method_breakdown = {}
    for method in ALL_PAYMENT_METHODS:
        method_total = db.query(func.sum(Payment.amount)).filter(
            Payment.payment_method == method,
            Payment.status == "completed",
        ).scalar() or 0
        method_count = db.query(Payment).filter(
            Payment.payment_method == method,
        ).count()
        method_breakdown[method] = {
            "total": float(method_total),
            "count": method_count,
            "label": PAYMENT_METHOD_LABELS.get(method, method),
        }

    return {
        "total_revenue": float(total_revenue),
        "pending_revenue": float(pending_revenue),
        "total_payments": total_payments,
        "completed_payments": completed_payments,
        "method_breakdown": method_breakdown,
    }


@router.get("/{payment_id}", response_model=PaymentOut)
def get_payment(payment_id: str, db: Session = Depends(get_db)):
    """Get a single payment by ID."""
    payment = db.query(Payment).filter(Payment.id == payment_id).first()
    if not payment:
        raise HTTPException(status_code=404, detail="Payment not found")
    return payment


@router.post("", response_model=PaymentOut, status_code=201)
def create_payment(body: PaymentCreate, db: Session = Depends(get_db)):
    """Create a payment record for any payment method.
    
    For Stripe payments, this creates a pending record that gets updated
    when the Stripe webhook confirms payment.
    
    For offline methods (cash, check, Venmo, Zelle, pay-at-location),
    the payment starts as "pending" and Gina marks it "completed" when
    she receives the money.
    """
    # Validate payment method
    if body.payment_method not in ALL_PAYMENT_METHODS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid payment method. Must be one of: {', '.join(ALL_PAYMENT_METHODS)}"
        )

    # Verify user exists
    user = db.query(User).filter(User.id == body.user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # For offline methods, set status based on method
    initial_status = "pending"
    # Cash/check are reservation-only: mark as 'reserved' and add admin note explaining payment policy
    if body.payment_method in ("cash", "check"):
        initial_status = "reserved"
        admin_note = "Reservation only: customer must pay on first day of class or may be banned."
    else:
        admin_note = None
    if body.payment_method == "pay_at_location":
        initial_status = "pending"  # Customer pays when they arrive; Gina confirms

    payment = Payment(
        user_id=body.user_id,
        amount=body.amount,
        payment_type=body.payment_type,
        payment_method=body.payment_method,
        related_id=body.related_id,
        booking_id=body.booking_id,
        enrollment_id=body.enrollment_id,
        description=body.description,
        status=initial_status,
        admin_notes=admin_note or "",
    )
    db.add(payment)
    db.commit()
    db.refresh(payment)
    return payment


# ── Stripe Checkout Session ──────────────────────────────────────────────────

@router.post("/create-checkout-session")
def create_stripe_checkout_session(
    user_id: str,
    amount: int,           # Amount in cents (e.g., 3500 = $35.00)
    payment_type: str,     # "class", "booking", "assessment"
    related_id: str = "",
    description: str = "",
    db: Session = Depends(get_db),
):
    """Create a Stripe Checkout Session for card payments.
    
    The customer is redirected to a Stripe-hosted payment page where they
    enter their card number. After payment, Stripe redirects them back to
    the site and a webhook confirms the payment.
    
    This is the "just enter your card" experience — the customer never
    leaves your site's branding, and Stripe handles all the security (PCI compliance).
    
    Args:
        user_id: The user making the payment
        amount: Amount in cents (e.g., 3500 for $35.00)
        payment_type: What they're paying for ("class", "booking", "assessment")
        related_id: ID of the related class/booking/assessment
        description: Human-readable description
    """
    if not settings.stripe_secret_key:
        raise HTTPException(status_code=400, detail="Stripe is not configured. Use an offline payment method instead.")

    # Verify user exists
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # Create a pending payment record first
    payment = Payment(
        user_id=user_id,
        amount=amount / 100,  # Convert cents to dollars
        payment_type=payment_type,
        payment_method="stripe",
        related_id=related_id,
        description=description,
        status="pending",
    )
    db.add(payment)
    db.commit()
    db.refresh(payment)

    try:
        # Create Stripe Checkout Session
        # This is what gives the customer the "enter your card number" experience
        checkout_session = stripe.checkout.Session.create(
            payment_method_types=["card"],  # Accept credit/debit cards
            line_items=[
                {
                    "price_data": {
                        "currency": settings.stripe_currency,
                        "product_data": {
                            "name": description or f"{payment_type.title()} Payment",
                            "description": f"{payment_type.title()} — Gina's Tennis World",
                        },
                        "unit_amount": amount,  # Amount in cents
                    },
                    "quantity": 1,
                },
            ],
            mode="payment",
            success_url=f"{settings.frontend_url}/checkout/success?session_id={{CHECKOUT_SESSION_ID}}&payment_id={payment.id}",
            cancel_url=f"{settings.frontend_url}/checkout/cancel?payment_id={payment.id}",
            metadata={
                "payment_id": payment.id,
                "user_id": user_id,
                "payment_type": payment_type,
                "related_id": related_id or "",
            },
            customer_email=user.email,
        )

        # Save the checkout session ID on the payment
        payment.stripe_checkout_session_id = checkout_session.id
        db.commit()

        return {
            "checkout_url": checkout_session.url,
            "session_id": checkout_session.id,
            "payment_id": payment.id,
        }

    except stripe.error.StripeError as e:
        # If Stripe fails, mark the payment as failed
        payment.status = "failed"
        payment.admin_notes = f"Stripe error: {str(e)}"
        db.commit()
        raise HTTPException(status_code=400, detail=f"Stripe error: {str(e)}")


@router.put("/{payment_id}", response_model=PaymentOut)
def update_payment(payment_id: str, body: PaymentUpdate, db: Session = Depends(get_db), current_user: User = Depends(require_admin)):
    """Update a payment — admin only. Gina uses this to confirm offline payments.

    Examples:
      - Mark a cash payment as completed: {"status": "completed", "admin_notes": "Cash received"}
      - Mark a check as completed: {"status": "completed", "admin_notes": "Check #1234 cleared"}
      - Mark a Venmo payment as completed: {"status": "completed", "admin_notes": "Venmo received from @user"}
      - Update Stripe payment with intent ID: {"stripe_payment_intent_id": "pi_xxx", "status": "completed"}
    """
    payment = db.query(Payment).filter(Payment.id == payment_id).first()
    if not payment:
        raise HTTPException(status_code=404, detail="Payment not found")

    if body.status is not None:
        payment.status = body.status
    if body.payment_method is not None:
        if body.payment_method not in ALL_PAYMENT_METHODS:
            raise HTTPException(status_code=400, detail=f"Invalid payment method: {body.payment_method}")
        payment.payment_method = body.payment_method
    if body.stripe_payment_intent_id is not None:
        payment.stripe_payment_intent_id = body.stripe_payment_intent_id
    if body.stripe_checkout_session_id is not None:
        payment.stripe_checkout_session_id = body.stripe_checkout_session_id
    if body.admin_notes is not None:
        payment.admin_notes = body.admin_notes

    db.commit()
    db.refresh(payment)
    return payment


@router.post("/{payment_id}/confirm", response_model=PaymentOut)
def confirm_offline_payment(
    payment_id: str,
    admin_notes: str = "",
    transaction_reference: str = "",
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Convenience endpoint: Gina confirms she received an offline payment. Admin only.
    
    For Venmo/Zelle payments, a transaction_reference is recommended for audit trail.
    Sends an automated confirmation email to the customer.
    """
    payment = db.query(Payment).filter(Payment.id == payment_id).first()
    if not payment:
        raise HTTPException(status_code=404, detail="Payment not found")

    # For Venmo/Zelle, strongly recommend a transaction reference
    if payment.payment_method in ("venmo", "zelle") and not transaction_reference:
        # Don't block, but add a note
        if not admin_notes:
            admin_notes = "Confirmed without transaction reference"

    payment.status = "completed"
    payment.confirmed_by = current_user.id
    payment.confirmed_at = __import__('datetime').datetime.utcnow()
    if admin_notes:
        payment.admin_notes = admin_notes
    if transaction_reference:
        payment.admin_notes = (payment.admin_notes or "") + f" [Ref: {transaction_reference}]"

    db.commit()
    db.refresh(payment)

    # Send confirmation email to the customer
    try:
        from app.services.email_service import send_email
        user = db.query(User).filter(User.id == payment.user_id).first()
        if user:
            method_label = {
                "cash": "Cash", "check": "Check", "venmo": "Venmo",
                "zelle": "Zelle", "pay_at_location": "Pay at Location",
            }.get(payment.payment_method, payment.payment_method)
            send_email(
                to_email=user.email,
                subject=f"Payment Confirmed — {method_label} — Gina's Tennis World",
                html_body=f"""
                <h2>Payment Confirmed</h2>
                <p>Hi {user.name},</p>
                <p>Your {method_label} payment of <strong>${payment.amount:.2f}</strong> has been confirmed by Gina.</p>
                <p><strong>Payment details:</strong></p>
                <ul>
                    <li>Amount: ${payment.amount:.2f}</li>
                    <li>Method: {method_label}</li>
                    <li>Description: {payment.description or 'N/A'}</li>
                    <li>Confirmed: {payment.confirmed_at.strftime('%B %d, %Y at %I:%M %p') if payment.confirmed_at else 'N/A'}</li>
                </ul>
                <p>Thank you!</p>
                <p>— Gina's Tennis World</p>
                """,
            )
    except Exception:
        # Don't fail the confirmation, but make delivery failure visible in logs
        # and in the payment's admin notes so it can be re-checked and re-sent.
        logger.exception(
            "Payment confirmation email failed (payment=%s method=%s)",
            payment.id, payment.payment_method,
        )
        payment.admin_notes = (payment.admin_notes or "") + " [⚠ Email delivery failed — verify with customer]"
        db.commit()
        db.refresh(payment)

    return payment


@router.post("/stripe-webhook", status_code=200)
async def stripe_webhook(request: Request, db: Session = Depends(get_db)):
    """
    Stripe webhook handler — receives payment events from Stripe.
    
    This is how Stripe tells your server that a payment went through.
    When a customer enters their card and pays, Stripe sends an event here
    and we update the payment status automatically.
    
    Events handled:
    - checkout.session.completed → Mark payment as completed
    - payment_intent.succeeded → Update payment with intent ID
    - payment_intent.failed → Mark payment as failed
    - charge.refunded → Mark payment as refunded
    """
    payload = await request.body()
    sig_header = request.headers.get("stripe-signature", "")

    # Verify webhook signature in production
    if settings.stripe_webhook_secret:
        try:
            event = stripe.Webhook.construct_event(
                payload, sig_header, settings.stripe_webhook_secret
            )
        except stripe.error.SignatureVerificationError:
            raise HTTPException(status_code=400, detail="Invalid Stripe signature")
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Webhook error: {str(e)}")
    else:
        # In development (no webhook secret), just parse the JSON
        try:
            event = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid payload")

    event_type = event.get("type", "")

    # ── Handle checkout.session.completed ────────────────────────────────
    if event_type == "checkout.session.completed":
        session_data = event["data"]["object"]
        payment_id = session_data.get("metadata", {}).get("payment_id")
        if payment_id:
            payment = db.query(Payment).filter(Payment.id == payment_id).first()
            if payment:
                payment.status = "completed"
                payment.stripe_checkout_session_id = session_data.get("id", "")
                payment.stripe_payment_intent_id = session_data.get("payment_intent", "")
                db.commit()
                print(f"✅ Stripe checkout completed for payment {payment_id}")

    # ── Handle payment_intent.succeeded ──────────────────────────────────
    elif event_type == "payment_intent.succeeded":
        intent_data = event["data"]["object"]
        intent_id = intent_data.get("id", "")
        # Find payment by stripe_payment_intent_id
        payment = db.query(Payment).filter(
            Payment.stripe_payment_intent_id == intent_id
        ).first()
        if payment:
            payment.status = "completed"
            db.commit()

    # ── Handle payment_intent.failed ─────────────────────────────────────
    elif event_type == "payment_intent.payment_failed":
        intent_data = event["data"]["object"]
        intent_id = intent_data.get("id", "")
        payment = db.query(Payment).filter(
            Payment.stripe_payment_intent_id == intent_id
        ).first()
        if payment:
            payment.status = "failed"
            payment.admin_notes = f"Stripe payment failed: {intent_data.get('last_payment_error', {}).get('message', 'Unknown error')}"
            db.commit()

    # ── Handle charge.refunded ───────────────────────────────────────────
    elif event_type == "charge.refunded":
        charge_data = event["data"]["object"]
        payment_intent_id = charge_data.get("payment_intent", "")
        payment = db.query(Payment).filter(
            Payment.stripe_payment_intent_id == payment_intent_id
        ).first()
        if payment:
            payment.status = "refunded"
            payment.admin_notes = f"Refunded via Stripe on {event.get('created', '')}"
            db.commit()

    return {"status": "received", "event_type": event_type}


@router.delete("/{payment_id}", response_model=MessageResponse)
def delete_payment(payment_id: str, db: Session = Depends(get_db), current_user: User = Depends(require_admin)):
    """Delete a payment record (admin only)."""
    payment = db.query(Payment).filter(Payment.id == payment_id).first()
    if not payment:
        raise HTTPException(status_code=404, detail="Payment not found")
    db.delete(payment)
    db.commit()
    return MessageResponse(message="Payment deleted")


@router.get("/reconciliation")
def get_payment_reconciliation(
    month: str = "",  # Format: "YYYY-MM" e.g. "2026-06"
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Monthly payment reconciliation report for the admin.
    
    Returns a summary of all payments for a given month, broken down by method,
    with totals for completed, pending, and reserved payments.
    """
    from sqlalchemy import func, extract
    
    query = db.query(Payment)
    
    if month:
        # Filter by month (format: "YYYY-MM")
        try:
            year, m = month.split("-")
            query = query.filter(
                extract('year', Payment.created_at) == int(year),
                extract('month', Payment.created_at) == int(m),
            )
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="Invalid month format. Use YYYY-MM")
    else:
        # Default to current month
        from datetime import datetime
        now = datetime.utcnow()
        query = query.filter(
            extract('year', Payment.created_at) == now.year,
            extract('month', Payment.created_at) == now.month,
        )
    
    payments = query.order_by(Payment.created_at.desc()).all()
    
    # Build summary
    summary = {
        "total_amount": 0,
        "completed_amount": 0,
        "pending_amount": 0,
        "reserved_amount": 0,
        "by_method": {},
        "payments": [],
    }
    
    for p in payments:
        amount = p.amount or 0
        summary["total_amount"] += amount
        
        if p.status == "completed":
            summary["completed_amount"] += amount
        elif p.status == "reserved":
            summary["reserved_amount"] += amount
        else:
            summary["pending_amount"] += amount
        
        method = p.payment_method or "unknown"
        if method not in summary["by_method"]:
            summary["by_method"][method] = {"count": 0, "total": 0}
        summary["by_method"][method]["count"] += 1
        summary["by_method"][method]["total"] += amount
        
        summary["payments"].append({
            "id": p.id,
            "user_id": p.user_id,
            "amount": amount,
            "method": method,
            "status": p.status,
            "description": p.description or "",
            "admin_notes": p.admin_notes or "",
            "confirmed_by": p.confirmed_by,
            "confirmed_at": str(p.confirmed_at) if p.confirmed_at else None,
            "created_at": str(p.created_at) if p.created_at else None,
        })
    
    return summary