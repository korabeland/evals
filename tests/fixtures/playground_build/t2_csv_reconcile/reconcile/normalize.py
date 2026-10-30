from decimal import Decimal, InvalidOperation
import re

HEADER=['email','name','amount']
def normalize(row):
    if set(row)!=set(HEADER): raise ValueError('invalid headers')
    email=row['email'].strip().lower(); name=' '.join(row['name'].split()); raw=row['amount'].strip()
    if not email or not name: raise ValueError('email and name are required')
    if not re.fullmatch(r'\d+(\.\d{1,2})?',raw): raise ValueError('invalid amount')
    try: amount=Decimal(raw)
    except InvalidOperation as e: raise ValueError('invalid amount') from e
    return {'email':email,'name':name,'amount':amount}
