"""The farmer's Analytics page: the farm's records as charts."""
from datetime import date

from flask import Blueprint, render_template, request
from sqlalchemy import func

from app.analytics import farm_analytics
from app.decorators import farmer_required
from app.extensions import db
from app.farm import current_farm_id
from app.models import CommercialInfo, HealthRecord, Livestock, MortalityRecord

analytics_bp = Blueprint("analytics", __name__, url_prefix="/analytics")

# The periods the buttons offer. "all" runs from the farm's first record to today.
PERIODS = {"12": 12, "24": 24, "60": 60, "all": None}
MAX_MONTHS = 120          # ten years: more than that makes the monthly charts unreadable


def first_record_date(farm_id, today=None):
    """The day of the farm's earliest record: a birth on the farm, an illness, a death or a sale.
    (An animal that was already grown when it was registered doesn't count: its birth date says
    nothing about when the farm began keeping records.)"""
    today = today or date.today()
    farm = Livestock.farmer_id == farm_id
    firsts = [
        db.session.query(func.min(Livestock.date_of_birth)).filter(farm, Livestock.b_record_id.isnot(None)).scalar(),   # born on the farm
        db.session.query(func.min(HealthRecord.date)).join(Livestock, HealthRecord.animal).filter(farm).scalar(),
        db.session.query(func.min(MortalityRecord.date_of_death)).join(Livestock, MortalityRecord.animal).filter(farm).scalar(),
        db.session.query(func.min(CommercialInfo.date)).join(Livestock, CommercialInfo.animal).filter(farm).scalar(),
    ]
    return min((d for d in firsts if d), default=today)


def months_of_history(farm_id, today=None):
    """How many calendar months the farm's records cover, counting this one."""
    today = today or date.today()
    first = first_record_date(farm_id, today)
    months = (today.year - first.year) * 12 + today.month - first.month + 1
    return max(12, min(months, MAX_MONTHS))      # never fewer than a year, never more than ten


@analytics_bp.route("/")
@farmer_required
def index():
    farm_id, today = current_farm_id(), date.today()
    first_year = min(first_record_date(farm_id, today).year, today.year)
    years = list(range(today.year, first_year - 1, -1))              # newest first: 2026, 2025, ...
    year = request.args.get("year", type=int)
    if year in years:
        # One calendar year, January to December. The current year runs to today.
        if year == today.year:
            data = farm_analytics(farm_id, today.month, today)
        else:
            data = farm_analytics(farm_id, 12, date(year, 12, 31))
        months, choice = len(data["months"]), None
    else:
        year = None
        choice = request.args.get("months", "12")
        if choice not in PERIODS:
            choice = "12"
        months = PERIODS[choice] or months_of_history(farm_id, today)
        data = farm_analytics(farm_id, months)
    return render_template("analytics/index.html", data=data, months=months, choice=choice, year=year, years=years,
                           periods=[("12", "12 months"), ("24", "24 months"), ("60", "5 years"), ("all", "All time")])