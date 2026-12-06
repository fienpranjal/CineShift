"""Small server-side wrapper around the Razorpay REST API."""
import hashlib
import hmac

import requests
from flask import current_app


API_URL = 'https://api.razorpay.com/v1'


def _request(method, path, payload=None):
    response = requests.request(
        method,
        f'{API_URL}/{path.lstrip("/")}',
        auth=(current_app.config['RAZORPAY_KEY_ID'], current_app.config['RAZORPAY_KEY_SECRET']),
        json=payload,
        timeout=15,
    )
    if response.status_code >= 400:
        try:
            body = response.json()
        except ValueError:
            body = {}
        error = body.get('error', {}) if isinstance(body, dict) else {}
        if not isinstance(error, dict):
            error = {}
        current_app.logger.error(
            'Razorpay API rejected %s %s (HTTP %s, code=%s, field=%s): %s',
            method, path, response.status_code, error.get('code') or 'unknown',
            error.get('field') or 'unknown',
            error.get('description') or error.get('reason') or 'No error description provided',
        )
    response.raise_for_status()
    return response.json()


def create_order(amount_paise, booking_id):
    return _request('POST', '/orders', {
        'amount': amount_paise,
        'currency': 'INR',
        'receipt': f'booking-{booking_id}',
        'notes': {'booking_id': str(booking_id)},
    })


def verify_signature(order_id, payment_id, signature):
    secret = current_app.config['RAZORPAY_KEY_SECRET']
    if not secret or not order_id or not payment_id or not signature:
        return False
    message = f'{order_id}|{payment_id}'.encode()
    expected = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature or '')


def _capture_if_authorized(payment, amount_paise):
    if payment.get('status') == 'authorized':
        _request('POST', f'/payments/{payment["id"]}/capture', {
            'amount': amount_paise,
            'currency': 'INR',
        })
        payment = _request('GET', f'/payments/{payment["id"]}')
    return payment


def verified_payment(payment_id, order_id, amount_paise):
    payment = _request('GET', f'/payments/{payment_id}')
    if payment.get('order_id') != order_id:
        raise ValueError('Payment does not belong to this booking.')
    if payment.get('amount') != amount_paise or payment.get('currency') != 'INR':
        raise ValueError('Payment amount or currency does not match this booking.')
    payment = _capture_if_authorized(payment, amount_paise)
    if (payment.get('status') != 'captured' or payment.get('amount') != amount_paise
            or payment.get('currency') != 'INR'):
        raise ValueError('Razorpay has not captured the expected payment.')
    return payment


def captured_order_payment(order_id, amount_paise):
    result = _request('GET', f'/orders/{order_id}/payments')
    for payment in result.get('items', []):
        if payment.get('status') not in ('authorized', 'captured'):
            continue
        try:
            return verified_payment(payment['id'], order_id, amount_paise)
        except ValueError:
            continue
    return None


def refund_payment(payment_id, amount_paise, reference):
    existing = _request('GET', f'/payments/{payment_id}/refunds')
    for refund in existing.get('items', []):
        if (refund.get('notes') or {}).get('reference') == str(reference):
            return refund
    return _request('POST', f'/payments/{payment_id}/refund', {
        'amount': amount_paise,
        'notes': {'reference': str(reference)},
    })


def get_refund(payment_id, refund_id):
    return _request('GET', f'/payments/{payment_id}/refunds/{refund_id}')
