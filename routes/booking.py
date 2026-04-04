import logging
from datetime import date, datetime

from flask import Blueprint, request, jsonify
from flask_login import login_required, current_user
from MySQLdb import IntegrityError

from models.db import get_cursor, close_cursor, commit, rollback

booking_bp = Blueprint('booking', __name__)
logger     = logging.getLogger(__name__)


# ─── Helpers ──────────────────────────────────────────────────────────────────
def _serialize_date(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)


def _validate_addition_ids(addition_ids) -> tuple[list[int] | None, str | None]:
    """
    Validates that addition_ids is a list of positive integers.
    Returns (cleaned_list, error_message).
    """
    if not isinstance(addition_ids, list):
        return None, 'addition_ids must be a list.'
    cleaned = []
    for item in addition_ids:
        if not isinstance(item, int) or item <= 0:
            return None, 'Each addition_id must be a positive integer.'
        cleaned.append(item)
    return cleaned, None


# =============================================================================
# POST /booking/create
# =============================================================================
@booking_bp.route('/create', methods=['POST'])
@login_required
def create_booking():
    """
    Creates a new booking for the logged-in user.
    Atomically: validates seats → inserts booking → inserts additions.
    All in one transaction — either everything succeeds or nothing is saved.

    Body:
    {
        "travel_id"   : 3,
        "travel_date" : "2026-06-15",
        "people_count": 2,
        "addition_ids": [1, 4]   <- optional, defaults to []
    }

    Business rules:
    - travel_date must be today or in the future
    - people_count must be >= 1
    - available_seats must be >= people_count (checked atomically)
    - addition_ids must belong to the same travel
    - addition price is per booking (not multiplied by people_count)
    """
    data = request.get_json(silent=True)
    if not data:
        return jsonify({'success': False,
                        'message': 'Invalid or missing JSON body.'}), 400

    travel_id    = data.get('travel_id')
    travel_date  = data.get('travel_date')
    people_count = data.get('people_count', 1)
    addition_ids = data.get('addition_ids', [])

    # ── Validate types ────────────────────────────────────────────────────────
    if not isinstance(travel_id, int) or travel_id <= 0:
        return jsonify({'success': False,
                        'message': 'travel_id must be a positive integer.'}), 400

    if not isinstance(people_count, int) or people_count < 1:
        return jsonify({'success': False,
                        'message': 'people_count must be a positive integer.'}), 400

    cleaned_additions, err = _validate_addition_ids(addition_ids)
    if err:
        return jsonify({'success': False, 'message': err}), 400

    # ── Validate travel_date ──────────────────────────────────────────────────
    try:
        parsed_date = datetime.strptime(travel_date, '%Y-%m-%d').date()
    except (ValueError, TypeError):
        return jsonify({'success': False,
                        'message': 'travel_date must be a valid date in YYYY-MM-DD format.'}), 400

    if parsed_date < date.today():
        return jsonify({'success': False,
                        'message': 'travel_date cannot be in the past.'}), 400

    cur = None
    try:
        cur = get_cursor()

        # ── Fetch travel — lock row to prevent seat race condition ─────────────
        # SELECT FOR UPDATE ensures no other transaction can read/modify
        # available_seats between our check and our booking INSERT.
        cur.execute("""
            SELECT travel_id, price_base, available_seats
            FROM travels
            WHERE travel_id = %s
            FOR UPDATE
        """, (travel_id,))
        travel = cur.fetchone()

        if not travel:
            return jsonify({'success': False,
                            'message': 'Travel destination not found.'}), 404

        if travel['available_seats'] < people_count:
            return jsonify({'success': False,
                            'message': (
                                f"Not enough seats available. "
                                f"Only {travel['available_seats']} seat(s) left."
                            )}), 409

        base_price  = float(travel['price_base'] or 0)
        total_price = base_price * people_count

        # ── Validate all additions in one query ───────────────────────────────
        if cleaned_additions:
            placeholders = ','.join(['%s'] * len(cleaned_additions))
            cur.execute(f"""
                SELECT addition_id, price
                FROM additions
                WHERE addition_id IN ({placeholders})
                  AND travel_id = %s
            """, (*cleaned_additions, travel_id))
            found_additions = cur.fetchall()

            if len(found_additions) != len(cleaned_additions):
                found_ids    = {a['addition_id'] for a in found_additions}
                invalid_ids  = [i for i in cleaned_additions if i not in found_ids]
                return jsonify({'success': False,
                                'message': f"Invalid addition IDs for this travel: "
                                           f"{invalid_ids}"}), 400

            for addition in found_additions:
                total_price += float(addition['price'])

        # ── Decrement available seats ─────────────────────────────────────────
        cur.execute("""
            UPDATE travels
            SET available_seats = available_seats - %s
            WHERE travel_id = %s
        """, (people_count, travel_id))

        # ── Insert booking ────────────────────────────────────────────────────
        cur.execute("""
            INSERT INTO bookings
                (user_id, travel_id, travel_date, people_count, total_price, status)
            VALUES
                (%s, %s, %s, %s, %s, 'pending')
        """, (current_user.id, travel_id, parsed_date,
              people_count, round(total_price, 2)))

        booking_id = cur.lastrowid

        # ── Insert booking additions ──────────────────────────────────────────
        if cleaned_additions:
            cur.executemany("""
                INSERT INTO booking_additions (booking_id, addition_id)
                VALUES (%s, %s)
            """, [(booking_id, aid) for aid in cleaned_additions])

        # ── Single commit — entire booking is atomic ──────────────────────────
        commit()

        return jsonify({
            'success'    : True,
            'message'    : 'Booking created successfully.',
            'data': {
                'booking_id' : booking_id,
                'total_price': round(total_price, 2),
                'status'     : 'pending',
            }
        }), 201

    except IntegrityError as e:
        rollback()
        logger.error("[create_booking] IntegrityError %s", e)
        return jsonify({'success': False,
                        'message': 'Booking failed due to a data conflict.'}), 409

    except Exception as e:
        rollback()
        logger.error("[create_booking] %s", e)
        return jsonify({'success': False,
                        'message': 'Booking failed. Please try again.'}), 500

    finally:
        close_cursor(cur)


# =============================================================================
# GET /booking/my
# =============================================================================
@booking_bp.route('/my', methods=['GET'])
@login_required
def get_my_bookings():
    """
    Returns all bookings for the logged-in user with travel info and additions.
    Additions are fetched in a single batch query — no N+1.

    Query params:
        status (str): filter by 'pending' | 'confirmed' | 'cancelled'
    """
    status_filter = request.args.get('status', '').strip().lower()
    valid_statuses = {'pending', 'confirmed', 'cancelled'}

    cur = None
    try:
        cur = get_cursor()

        # ── Fetch bookings with main image ─────────────────────────────────────
        query = """
            SELECT
                b.booking_id,
                b.travel_id,
                b.travel_date,
                b.people_count,
                b.total_price,
                b.status,
                b.booking_date,
                t.name    AS travel_name,
                t.country AS travel_country,
                ti.image_url AS travel_image
            FROM bookings b
            JOIN travels t ON b.travel_id = t.travel_id
            LEFT JOIN travel_images ti
                   ON ti.travel_id = t.travel_id
                  AND ti.is_main   = TRUE
            WHERE b.user_id = %s
        """
        params = [current_user.id]

        if status_filter and status_filter in valid_statuses:
            query += " AND b.status = %s"
            params.append(status_filter)

        query += " ORDER BY b.booking_date DESC"

        cur.execute(query, tuple(params))
        bookings = cur.fetchall()

        if not bookings:
            return jsonify({'success': True, 'data': []}), 200

        # ── Fetch all additions in one batch query ─────────────────────────────
        booking_ids  = [b['booking_id'] for b in bookings]
        placeholders = ','.join(['%s'] * len(booking_ids))

        cur.execute(f"""
            SELECT
                ba.booking_id,
                a.addition_id,
                a.name,
                a.price
            FROM booking_additions ba
            JOIN additions a ON ba.addition_id = a.addition_id
            WHERE ba.booking_id IN ({placeholders})
        """, tuple(booking_ids))
        all_additions = cur.fetchall()

        # ── Group additions by booking_id in Python ───────────────────────────
        additions_map: dict[int, list] = {bid: [] for bid in booking_ids}
        for a in all_additions:
            additions_map[a['booking_id']].append({
                'addition_id': a['addition_id'],
                'name'       : a['name'],
                'price'      : float(a['price']),
            })

        result = [
            {
                'booking_id'    : b['booking_id'],
                'travel_id'     : b['travel_id'],
                'travel_name'   : b['travel_name'],
                'travel_country': b['travel_country'],
                'travel_image'  : b['travel_image'],
                'travel_date'   : _serialize_date(b['travel_date']),
                'people_count'  : b['people_count'],
                'total_price'   : float(b['total_price']),
                'status'        : b['status'],
                'booking_date'  : _serialize_date(b['booking_date']),
                'additions'     : additions_map[b['booking_id']],
            }
            for b in bookings
        ]

        return jsonify({'success': True, 'data': result}), 200

    except Exception as e:
        logger.error("[get_my_bookings] %s", e)
        return jsonify({'success': False,
                        'message': 'Could not retrieve bookings.'}), 500
    finally:
        close_cursor(cur)


# =============================================================================
# GET /booking/detail/<booking_id>
# =============================================================================
@booking_bp.route('/detail/<int:booking_id>', methods=['GET'])
@login_required
def get_booking_detail(booking_id):
    """
    Returns full detail for a single booking including additions.
    Users can only view their own bookings.
    """
    cur = None
    try:
        cur = get_cursor()

        cur.execute("""
            SELECT
                b.booking_id,
                b.travel_id,
                b.travel_date,
                b.people_count,
                b.total_price,
                b.status,
                b.booking_date,
                t.name        AS travel_name,
                t.country     AS travel_country,
                t.description AS travel_description,
                t.price_base  AS travel_price_base,
                ti.image_url  AS travel_image
            FROM bookings b
            JOIN travels t ON b.travel_id = t.travel_id
            LEFT JOIN travel_images ti
                   ON ti.travel_id = t.travel_id
                  AND ti.is_main   = TRUE
            WHERE b.booking_id = %s
              AND b.user_id    = %s
        """, (booking_id, current_user.id))
        booking = cur.fetchone()

        if not booking:
            return jsonify({'success': False,
                            'message': 'Booking not found.'}), 404

        cur.execute("""
            SELECT a.addition_id, a.name, a.price
            FROM booking_additions ba
            JOIN additions a ON ba.addition_id = a.addition_id
            WHERE ba.booking_id = %s
        """, (booking_id,))
        additions = cur.fetchall()

        return jsonify({
            'success': True,
            'data': {
                'booking_id'         : booking['booking_id'],
                'travel_id'          : booking['travel_id'],
                'travel_name'        : booking['travel_name'],
                'travel_country'     : booking['travel_country'],
                'travel_description' : booking['travel_description'],
                'travel_image'       : booking['travel_image'],
                'travel_price_base'  : float(booking['travel_price_base'] or 0),
                'travel_date'        : _serialize_date(booking['travel_date']),
                'people_count'       : booking['people_count'],
                'total_price'        : float(booking['total_price']),
                'status'             : booking['status'],
                'booking_date'       : _serialize_date(booking['booking_date']),
                'additions'          : [
                    {
                        'addition_id': a['addition_id'],
                        'name'       : a['name'],
                        'price'      : float(a['price']),
                    }
                    for a in additions
                ],
            }
        }), 200

    except Exception as e:
        logger.error("[get_booking_detail] %s", e)
        return jsonify({'success': False,
                        'message': 'Could not retrieve booking detail.'}), 500
    finally:
        close_cursor(cur)


# =============================================================================
# PATCH /booking/<booking_id>/cancel
# =============================================================================
@booking_bp.route('/<int:booking_id>/cancel', methods=['PATCH'])
@login_required
def cancel_booking(booking_id):
    """
    Cancels a pending booking owned by the logged-in user.
    Confirmed bookings cannot be cancelled by users — admin only.
    Seat restoration is handled by the DB trigger on status change.
    """
    cur = None
    try:
        cur = get_cursor()

        cur.execute("""
            SELECT booking_id, status
            FROM bookings
            WHERE booking_id = %s AND user_id = %s
        """, (booking_id, current_user.id))
        booking = cur.fetchone()

        if not booking:
            return jsonify({'success': False,
                            'message': 'Booking not found.'}), 404

        if booking['status'] == 'cancelled':
            return jsonify({'success': False,
                            'message': 'Booking is already cancelled.'}), 400

        if booking['status'] == 'confirmed':
            return jsonify({'success': False,
                            'message': ('Confirmed bookings cannot be cancelled. '
                                        'Please contact support.')}), 403

        cur.execute("""
            UPDATE bookings SET status = 'cancelled'
            WHERE booking_id = %s
        """, (booking_id,))
        commit()

        return jsonify({'success': True,
                        'message': 'Booking cancelled successfully.'}), 200

    except Exception as e:
        rollback()
        logger.error("[cancel_booking] %s", e)
        return jsonify({'success': False,
                        'message': 'Cancellation failed. Please try again.'}), 500
    finally:
        close_cursor(cur)