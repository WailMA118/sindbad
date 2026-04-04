from functools import wraps
from flask import Blueprint, render_template, redirect, url_for, jsonify
from flask_login import login_required, current_user
from utils.decorators import admin_required

pages_bp = Blueprint('pages', __name__)


# ─── Page Routes ─────────────────────────────────────────────────────────────
@pages_bp.route('/')
def index():
    """
    Landing page — guests see base.html (login/register).
    Authenticated users are redirected to /home.
    """
    if current_user.is_authenticated:
        return redirect(url_for('pages.home'))
    return render_template('base.html', active_page='base')


@pages_bp.route('/home')
@login_required
def home():
    return render_template('home.html', active_page='home')


@pages_bp.route('/dashboard')
@login_required
def dashboard():
    return render_template('dashboard.html', active_page='dashboard')


@pages_bp.route('/explore')
@login_required
def explore():
    return render_template('explore.html', active_page='explore')


@pages_bp.route('/trip/<int:trip_id>')
@login_required
def trip_details(trip_id):
    return render_template('trip_details.html', trip_id=trip_id, active_page='explore')


@pages_bp.route('/admin_dashboard')
@login_required
@admin_required
def admin_dashboard():
    return render_template('admin_dashboard.html', active_page='admin')
