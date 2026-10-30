from datetime import date
from decimal import Decimal, InvalidOperation
import re

def entry(day, category, amount, note, ident):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day): raise ValueError("invalid date")
    date.fromisoformat(day)
    if not category.strip(): raise ValueError("category is required")
    try: value = Decimal(amount)
    except InvalidOperation as exc: raise ValueError("invalid amount") from exc
    if not value.is_finite() or value <= 0 or value.as_tuple().exponent < -2: raise ValueError("invalid amount")
    return {"id": ident, "date": day, "category": category, "amount": f"{value:.2f}", "note": note}
