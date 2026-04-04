import logging
from flask import Blueprint, request, jsonify
from flask_login import login_required, current_user
from MySQLdb import IntegrityError

from models.db import get_cursor, close_cursor, commit, rollback

user_bp = logging.getLogger(__name__)
user_bp = Blueprint('user', __name__)
logger  = logging.getLogger(__name__)


# ─── Helpers ──────────────────────────────────────────────────────────────────
def _main_image_join(alias: str = 't') -> str:
    """Returns the LEFT JOIN clause to fetch the main image for a travel."""
    return f"""
        LEFT JOIN travel_images ti
               ON ti.travel_id = {alias}.travel_id
              AND ti.is_main   = TRUE
    """


def _serialize_travel_summary(row: dict) -> dict:
    """Serializes a travel row for list views (no description, no heavy fields)."""
    return {
        'travel_id'      : row['travel_id'],
        'name'           : row['name'],
        'country'        : row['country'],
        'price_base'     : float(row['price_base']) if row['price_base'] is not None else None,
        'available_seats': row['available_seats'],
        'main_image'     : row.get('main_image'),
        'created_at'     : row['created_at'].isoformat() if row.get('created_at') else None,
    }


# ─── Constants ────────────────────────────────────────────────────────────────
_SORT_OPTIONS = {
    'price_asc' : 't.price_base ASC',
    'price_desc': 't.price_base DESC',
    'newest'    : 't.created_at DESC',
}
_DEFAULT_SORT     = 't.created_at DESC'
_DEFAULT_PAGE     = 1
_DEFAULT_PER_PAGE = 12


# =============================================================================
# GET /user/me
# =============================================================================
@user_bp.route('/me', methods=['GET'])
@login_required
def get_me():
    """Returns profile info for the currently logged-in user."""
    return jsonify({
        'success'    : True,
        'data': {
            'user_id'    : current_user.user_id,
            'name'       : current_user.name,
            'email'      : current_user.email,
            'is_admin'   : current_user.is_admin,
            'is_verified': current_user.is_verified,
            'created_at' : current_user.created_at.isoformat()
                           if current_user.created_at else None,
        }
    }), 200


# =============================================================================
# GET /user/travels
# =============================================================================
@user_bp.route('/travels', methods=['GET'])
def get_travels():
    """
    Returns a paginated list of travel destinations with optional filters.
    Main image is joined from travel_images (is_main = TRUE).

    Query params:
        country   (str)   : case-insensitive partial match
        min_price (float) : minimum base price
        max_price (float) : maximum base price
        sort_by   (str)   : 'price_asc' | 'price_desc' | 'newest'
        page      (int)   : page number, default 1
        per_page  (int)   : results per page, default 12, max 50
    """
    country = request.args.get('country', '').strip()
    sort_by = request.args.get('sort_by', '')

    try:
        min_price = (float(request.args['min_price'])
                     if 'min_price' in request.args else None)
        max_price = (float(request.args['max_price'])
                     if 'max_price' in request.args else None)
    except ValueError:
        return jsonify({'success': False,
                        'message': 'min_price and max_price must be numbers.'}), 400

    try:
        page     = max(1, int(request.args.get('page',     _DEFAULT_PAGE)))
        per_page = min(50, max(1, int(
                       request.args.get('per_page', _DEFAULT_PER_PAGE))))
    except ValueError:
        return jsonify({'success': False,
                        'message': 'page and per_page must be integers.'}), 400

    order_clause = _SORT_OPTIONS.get(sort_by, _DEFAULT_SORT)
    offset       = (page - 1) * per_page

    conditions, params = [], []

    if country:
        conditions.append("AND LOWER(t.country) LIKE LOWER(%s)")
        params.append(f"%{country}%")
    if min_price is not None:
        conditions.append("AND t.price_base >= %s")
        params.append(min_price)
    if max_price is not None:
        conditions.append("AND t.price_base <= %s")
        params.append(max_price)

    filter_clause = " ".join(conditions)

    count_query = f"""
        SELECT COUNT(DISTINCT t.travel_id) AS total
        FROM travels t
        WHERE 1=1 {filter_clause}
    """

    data_query = f"""
        SELECT
            t.travel_id,
            t.name,
            t.country,
            t.price_base,
            t.available_seats,
            t.created_at,
            ti.image_url AS main_image
        FROM travels t
        {_main_image_join()}
        WHERE 1=1 {filter_clause}
        ORDER BY {order_clause}
        LIMIT %s OFFSET %s
    """

    cur = None
    try:
        cur = get_cursor()

        cur.execute(count_query, tuple(params))
        total = cur.fetchone()['total']

        cur.execute(data_query, tuple(params) + (per_page, offset))
        travels = cur.fetchall()

        return jsonify({
            'success': True,
            'data'   : [_serialize_travel_summary(t) for t in travels],
            'meta'   : {
                'page'       : page,
                'per_page'   : per_page,
                'total'      : total,
                'total_pages': -(-total // per_page),
            }
        }), 200

    except Exception as e:
        logger.error("[get_travels] %s", e)
        return jsonify({'success': False,
                        'message': 'Could not retrieve destinations.'}), 500
    finally:
        close_cursor(cur)


# =============================================================================
# GET /user/travels/<travel_id>
# =============================================================================
@user_bp.route('/travels/<int:travel_id>', methods=['GET'])
def get_travel(travel_id):
    """
    Returns full details for a single travel destination in one query set:
      - Travel info
      - All images (gallery)
      - All additions (extra services)
      - Aggregate rating (avg stars + count)
      - Logged-in user's own rating (if authenticated)
      - Whether logged-in user has wishlisted this trip
    """
    cur = None
    try:
        cur = get_cursor()

        # ── 1. Travel + aggregate rating in one query ─────────────────────────
        cur.execute("""
            SELECT
                t.travel_id,
                t.name,
                t.country,
                t.description,
                t.price_base,
                t.available_seats,
                t.latitude,
                t.longitude,
                t.created_at,
                ROUND(AVG(r.stars), 1) AS avg_rating,
                COUNT(r.rating_id)     AS total_ratings
            FROM travels t
            LEFT JOIN ratings r ON r.travel_id = t.travel_id
            WHERE t.travel_id = %s
            GROUP BY t.travel_id
        """, (travel_id,))
        travel = cur.fetchone()

        if not travel:
            return jsonify({'success': False,
                            'message': 'Destination not found.'}), 404

        # ── 2. All images for gallery ─────────────────────────────────────────
        cur.execute("""
            SELECT image_id, image_url, is_main
            FROM travel_images
            WHERE travel_id = %s
            ORDER BY is_main DESC
        """, (travel_id,))
        images = cur.fetchall()

        # ── 3. Additions (extra services) ─────────────────────────────────────
        cur.execute("""
            SELECT addition_id, name, price
            FROM additions
            WHERE travel_id = %s
        """, (travel_id,))
        additions = cur.fetchall()

        # ── 4. Logged-in user context (own rating + wishlist status) ──────────
        user_rating    = None
        is_wishlisted  = False

        if current_user.is_authenticated:
            cur.execute("""
                SELECT stars, comment, created_at
                FROM ratings
                WHERE user_id = %s AND travel_id = %s
            """, (current_user.id, travel_id))
            own_rating = cur.fetchone()
            if own_rating:
                user_rating = {
                    'stars'     : own_rating['stars'],
                    'comment'   : own_rating['comment'],
                    'created_at': own_rating['created_at'].isoformat()
                                  if own_rating['created_at'] else None,
                }

            cur.execute("""
                SELECT 1 FROM wishlist
                WHERE user_id = %s AND travel_id = %s
            """, (current_user.id, travel_id))
            is_wishlisted = cur.fetchone() is not None

        return jsonify({
            'success': True,
            'data': {
                'travel': {
                    'travel_id'      : travel['travel_id'],
                    'name'           : travel['name'],
                    'country'        : travel['country'],
                    'description'    : travel['description'],
                    'price_base'     : float(travel['price_base'])
                                       if travel['price_base'] is not None else None,
                    'available_seats': travel['available_seats'],
                    'latitude'       : travel['latitude'],
                    'longitude'      : travel['longitude'],
                    'created_at'     : travel['created_at'].isoformat()
                                       if travel['created_at'] else None,
                },
                'images': [
                    {
                        'image_id' : img['image_id'],
                        'image_url': img['image_url'],
                        'is_main'  : bool(img['is_main']),
                    }
                    for img in images
                ],
                'additions': [
                    {
                        'addition_id': a['addition_id'],
                        'name'       : a['name'],
                        'price'      : float(a['price']),
                    }
                    for a in additions
                ],
                'rating': {
                    'avg_rating'   : float(travel['avg_rating'] or 0),
                    'total_ratings': travel['total_ratings'],
                },
                'user_context': {
                    'is_wishlisted': is_wishlisted,
                    'user_rating'  : user_rating,
                },
            }
        }), 200

    except Exception as e:
        logger.error("[get_travel] %s", e)
        return jsonify({'success': False,
                        'message': 'Could not retrieve destination.'}), 500
    finally:
        close_cursor(cur)


# =============================================================================
# GET /user/suggestions
# =============================================================================
@user_bp.route('/suggestions', methods=['GET'])
def get_suggestions():
    """
    Returns top travel destinations by precomputed suggestion score.
    Score = (avg_rating * 0.5) + (total_bookings * 0.3) + (total_favorites * 0.2)
    Recalculated daily by the MySQL event scheduler.

    Query params:
        limit (int): number of results, default 6, max 20
    """
    try:
        limit = min(int(request.args.get('limit', 6)), 20)
    except ValueError:
        limit = 6

    cur = None
    try:
        cur = get_cursor()
        cur.execute("""
            SELECT
                s.travel_id,
                s.score,
                s.avg_rating,
                s.total_bookings,
                s.total_favorites,
                s.calculated_at,
                t.name,
                t.country,
                t.price_base,
                t.available_seats,
                ti.image_url AS main_image
            FROM suggestions s
            JOIN travels t      ON t.travel_id  = s.travel_id
            {main_image_join}
            ORDER BY s.score DESC
            LIMIT %s
        """.format(main_image_join=_main_image_join('t')), (limit,))
        rows = cur.fetchall()

        result = [
            {
                'travel_id'      : r['travel_id'],
                'name'           : r['name'],
                'country'        : r['country'],
                'price_base'     : float(r['price_base'])
                                   if r['price_base'] is not None else None,
                'available_seats': r['available_seats'],
                'main_image'     : r['main_image'],
                'score'          : float(r['score'] or 0),
                'avg_rating'     : float(r['avg_rating'] or 0),
                'total_bookings' : r['total_bookings'],
                'total_favorites': r['total_favorites'],
                'calculated_at'  : r['calculated_at'].isoformat()
                                   if r['calculated_at'] else None,
            }
            for r in rows
        ]

        return jsonify({'success': True, 'data': result}), 200

    except Exception as e:
        logger.error("[get_suggestions] %s", e)
        return jsonify({'success': False,
                        'message': 'Could not retrieve suggestions.'}), 500
    finally:
        close_cursor(cur)


# =============================================================================
# POST /user/wishlist
# =============================================================================
@user_bp.route('/wishlist', methods=['POST'])
@login_required
def add_to_wishlist():
    """
    Adds a travel to the logged-in user's wishlist.
    Returns 200 (not 201) if it was already wishlisted — idempotent.

    Body: { "travel_id": 3 }
    """
    data = request.get_json(silent=True)
    if not data:
        return jsonify({'success': False,
                        'message': 'Invalid or missing JSON body.'}), 400

    travel_id = data.get('travel_id')
    if not isinstance(travel_id, int) or travel_id <= 0:
        return jsonify({'success': False,
                        'message': 'travel_id must be a positive integer.'}), 400

    cur = None
    try:
        cur = get_cursor()
        cur.execute("""
            INSERT INTO wishlist (user_id, travel_id)
            VALUES (%s, %s)
        """, (current_user.id, travel_id))
        commit()

        return jsonify({'success': True,
                        'message': 'Added to wishlist.'}), 201

    except IntegrityError as e:
        rollback()
        err_code = e.args[0]
        if err_code == 1062:   # Duplicate entry
            return jsonify({'success': True,
                            'message': 'Already in wishlist.'}), 200
        if err_code == 1452:   # FK violation — travel doesn't exist
            return jsonify({'success': False,
                            'message': 'Travel destination not found.'}), 404
        logger.error("[add_to_wishlist] IntegrityError %s", e)
        return jsonify({'success': False,
                        'message': 'Could not add to wishlist.'}), 500

    except Exception as e:
        rollback()
        logger.error("[add_to_wishlist] %s", e)
        return jsonify({'success': False,
                        'message': 'Could not add to wishlist.'}), 500
    finally:
        close_cursor(cur)


# =============================================================================
# DELETE /user/wishlist/<travel_id>
# =============================================================================
@user_bp.route('/wishlist/<int:travel_id>', methods=['DELETE'])
@login_required
def remove_from_wishlist(travel_id):
    """Removes a travel from the logged-in user's wishlist."""
    cur = None
    try:
        cur = get_cursor()
        cur.execute("""
            DELETE FROM wishlist
            WHERE user_id = %s AND travel_id = %s
        """, (current_user.id, travel_id))
        commit()

        if cur.rowcount == 0:
            return jsonify({'success': False,
                            'message': 'Item not found in wishlist.'}), 404

        return jsonify({'success': True,
                        'message': 'Removed from wishlist.'}), 200

    except Exception as e:
        rollback()
        logger.error("[remove_from_wishlist] %s", e)
        return jsonify({'success': False,
                        'message': 'Could not remove from wishlist.'}), 500
    finally:
        close_cursor(cur)


# =============================================================================
# GET /user/wishlist
# =============================================================================
@user_bp.route('/wishlist', methods=['GET'])
@login_required
def get_wishlist():
    """Returns all wishlist items for the logged-in user with travel summaries."""
    cur = None
    try:
        cur = get_cursor()
        cur.execute("""
            SELECT
                w.wishlist_id,
                t.travel_id,
                t.name,
                t.country,
                t.price_base,
                t.available_seats,
                ti.image_url AS main_image
            FROM wishlist w
            JOIN travels t {main_image_join}
                        ON w.travel_id = t.travel_id
            WHERE w.user_id = %s
            ORDER BY w.wishlist_id DESC
        """.format(main_image_join=_main_image_join('t')), (current_user.id,))
        items = cur.fetchall()

        result = [
            {
                'wishlist_id'    : item['wishlist_id'],
                'travel_id'      : item['travel_id'],
                'name'           : item['name'],
                'country'        : item['country'],
                'price_base'     : float(item['price_base'])
                                   if item['price_base'] is not None else None,
                'available_seats': item['available_seats'],
                'main_image'     : item['main_image'],
            }
            for item in items
        ]

        return jsonify({'success': True, 'data': result}), 200

    except Exception as e:
        logger.error("[get_wishlist] %s", e)
        return jsonify({'success': False,
                        'message': 'Could not retrieve wishlist.'}), 500
    finally:
        close_cursor(cur)


# =============================================================================
# POST /user/ratings
# =============================================================================
@user_bp.route('/ratings', methods=['POST'])
@login_required
def submit_rating():
    """
    Submits or updates a rating for a travel destination.
    One rating per user per travel — upsert on duplicate.

    Body: { "travel_id": 3, "stars": 4, "comment": "..." }
    comment is optional.
    """
    data = request.get_json(silent=True)
    if not data:
        return jsonify({'success': False,
                        'message': 'Invalid or missing JSON body.'}), 400

    travel_id = data.get('travel_id')
    stars     = data.get('stars')
    comment   = data.get('comment', '')

    if not isinstance(travel_id, int) or travel_id <= 0:
        return jsonify({'success': False,
                        'message': 'travel_id must be a positive integer.'}), 400

    if not isinstance(stars, int) or stars not in range(1, 6):
        return jsonify({'success': False,
                        'message': 'stars must be an integer between 1 and 5.'}), 400

    if not isinstance(comment, str):
        return jsonify({'success': False,
                        'message': 'comment must be a string.'}), 400

    cur = None
    try:
        cur = get_cursor()
        cur.execute("""
            INSERT INTO ratings (user_id, travel_id, stars, comment)
            VALUES (%s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                stars      = VALUES(stars),
                comment    = VALUES(comment),
                created_at = CURRENT_TIMESTAMP
        """, (current_user.id, travel_id, stars, comment.strip() or None))
        commit()

        return jsonify({'success': True,
                        'message': 'Rating submitted successfully.'}), 201

    except IntegrityError as e:
        rollback()
        if e.args[0] == 1452:  # FK violation — travel doesn't exist
            return jsonify({'success': False,
                            'message': 'Travel destination not found.'}), 404
        logger.error("[submit_rating] IntegrityError %s", e)
        return jsonify({'success': False,
                        'message': 'Could not submit rating.'}), 500

    except Exception as e:
        rollback()
        logger.error("[submit_rating] %s", e)
        return jsonify({'success': False,
                        'message': 'Could not submit rating.'}), 500
    finally:
        close_cursor(cur)


# =============================================================================
# DELETE /user/ratings/<travel_id>
# =============================================================================
@user_bp.route('/ratings/<int:travel_id>', methods=['DELETE'])
@login_required
def delete_rating(travel_id):
    """Deletes the logged-in user's rating for a travel destination."""
    cur = None
    try:
        cur = get_cursor()
        cur.execute("""
            DELETE FROM ratings
            WHERE user_id = %s AND travel_id = %s
        """, (current_user.id, travel_id))
        commit()

        if cur.rowcount == 0:
            return jsonify({'success': False,
                            'message': 'No rating found to delete.'}), 404

        return jsonify({'success': True,
                        'message': 'Rating deleted successfully.'}), 200

    except Exception as e:
        rollback()
        logger.error("[delete_rating] %s", e)
        return jsonify({'success': False,
                        'message': 'Could not delete rating.'}), 500
    finally:
        close_cursor(cur)