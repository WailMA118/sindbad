import logging
from flask import Blueprint, request, jsonify
from flask_login import login_required
from MySQLdb import IntegrityError

from models.db import get_cursor, close_cursor, commit, rollback
from utils.decorators import admin_required

admin_bp = Blueprint('admin', __name__)
logger   = logging.getLogger(__name__)


# =============================================================================
# TRAVELS
# =============================================================================

# ── POST /admin/travels ───────────────────────────────────────────────────────
@admin_bp.route('/travels', methods=['POST'])
@login_required
@admin_required
def add_travel():
    """
    Creates a new travel destination.
    The first image provided is stored in travel_images as is_main = TRUE.

    Expected JSON body:
    {
        "name"           : "Bethlehem Tour",
        "country"        : "Palestine",
        "description"    : "...",
        "price_base"     : 199.99,
        "available_seats": 30,
        "latitude"       : 31.7054,    <- optional
        "longitude"      : 35.2024,    <- optional
        "main_image_url" : "https://..." <- optional
    }
    """
    data = request.get_json(silent=True)
    if not data:
        return jsonify({'success': False,
                        'message': 'Invalid or missing JSON body.'}), 400

    # ── Required fields ───────────────────────────────────────────────────────
    name    = data.get('name', '').strip()
    country = data.get('country', '').strip()

    if not name:
        return jsonify({'success': False,
                        'message': 'name is required.'}), 400
    if not country:
        return jsonify({'success': False,
                        'message': 'country is required.'}), 400

    # ── price_base ────────────────────────────────────────────────────────────
    price_base = data.get('price_base')
    if price_base is None:
        return jsonify({'success': False,
                        'message': 'price_base is required.'}), 400
    try:
        price_base = float(price_base)
        if price_base < 0:
            raise ValueError
    except (ValueError, TypeError):
        return jsonify({'success': False,
                        'message': 'price_base must be a non-negative number.'}), 400

    # ── available_seats ───────────────────────────────────────────────────────
    available_seats = data.get('available_seats', 0)
    try:
        available_seats = int(available_seats)
        if available_seats < 0:
            raise ValueError
    except (ValueError, TypeError):
        return jsonify({'success': False,
                        'message': 'available_seats must be a non-negative integer.'}), 400

    # ── Optional fields ───────────────────────────────────────────────────────
    description   = data.get('description',   '').strip() or None
    main_image_url = data.get('main_image_url', '').strip() or None

    latitude  = data.get('latitude')
    longitude = data.get('longitude')

    try:
        latitude  = float(latitude)  if latitude  is not None else None
        longitude = float(longitude) if longitude is not None else None
    except (ValueError, TypeError):
        return jsonify({'success': False,
                        'message': 'latitude and longitude must be numbers.'}), 400

    cur = None
    try:
        cur = get_cursor()

        # ── Insert travel ─────────────────────────────────────────────────────
        cur.execute("""
            INSERT INTO travels
                (name, country, description, price_base,
                 available_seats, latitude, longitude)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        """, (name, country, description, price_base,
              available_seats, latitude, longitude))

        travel_id = cur.lastrowid

        # ── Insert main image if provided ─────────────────────────────────────
        if main_image_url:
            cur.execute("""
                INSERT INTO travel_images (travel_id, image_url, is_main)
                VALUES (%s, %s, TRUE)
            """, (travel_id, main_image_url))

        commit()

        return jsonify({
            'success'  : True,
            'message'  : 'Travel destination created successfully.',
            'data'     : {'travel_id': travel_id}
        }), 201

    except Exception as e:
        rollback()
        logger.error("[admin.add_travel] %s", e)
        return jsonify({'success': False,
                        'message': 'Could not create destination.'}), 500
    finally:
        close_cursor(cur)


# ── DELETE /admin/travels/<travel_id> ─────────────────────────────────────────
@admin_bp.route('/travels/<int:travel_id>', methods=['DELETE'])
@login_required
@admin_required
def delete_travel(travel_id):
    """
    Permanently deletes a travel destination.
    All related records (bookings, additions, ratings, images,
    wishlist entries, suggestions) are removed via CASCADE.
    """
    cur = None
    try:
        cur = get_cursor()

        cur.execute(
            "DELETE FROM travels WHERE travel_id = %s",
            (travel_id,)
        )
        commit()

        # rowcount = 0 means no row matched — travel didn't exist
        if cur.rowcount == 0:
            return jsonify({'success': False,
                            'message': 'Travel destination not found.'}), 404

        return jsonify({
            'success': True,
            'message': 'Travel destination deleted successfully.',
            'data'   : {'travel_id': travel_id}
        }), 200

    except IntegrityError as e:
        rollback()
        logger.error("[admin.delete_travel] IntegrityError %s", e)
        return jsonify({'success': False,
                        'message': 'Cannot delete — related records still exist.'}), 409
    except Exception as e:
        rollback()
        logger.error("[admin.delete_travel] %s", e)
        return jsonify({'success': False,
                        'message': 'Could not delete destination.'}), 500
    finally:
        close_cursor(cur)


# =============================================================================
# COMING SOON
# =============================================================================

# ── PATCH /admin/bookings/<booking_id>/status ─────────────────────────────────
# Update booking status (pending → confirmed → cancelled)
# Seat restoration on cancellation is handled by DB trigger.

# ── GET /admin/bookings ───────────────────────────────────────────────────────
# List all bookings with filters: status, user_id, travel_id
# Paginated. Includes user name, email, travel name, country.

# ── GET /admin/users ──────────────────────────────────────────────────────────
# List all users with filters: is_verified, is_admin
# Never returns password_hash.

# ── GET /admin/ratings ────────────────────────────────────────────────────────
# List all ratings with filters: travel_id, stars
# Includes user info and travel name.

# ── DELETE /admin/ratings/<rating_id> ─────────────────────────────────────────
# Remove inappropriate or spam reviews.

# ── PUT /admin/travels/<travel_id> ────────────────────────────────────────────
# Partial update of travel fields (name, country, description,
# price_base, available_seats, latitude, longitude).
# Image management handled separately via travel_images endpoints.

# ── POST /admin/travels/<travel_id>/images ────────────────────────────────────
# Add a new image to a travel destination.
# Accepts: image_url, is_main (bool).
# If is_main=True, demotes current main image first.

# ── DELETE /admin/travels/<travel_id>/images/<image_id> ───────────────────────
# Remove a specific image from a travel destination.
# Prevents deletion if it is the only image remaining.
