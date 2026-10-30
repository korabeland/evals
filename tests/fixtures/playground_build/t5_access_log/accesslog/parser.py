import json
def parse(line):
    try: row=json.loads(line)
    except Exception as e: raise ValueError('invalid JSON line') from e
    if not isinstance(row,dict) or not isinstance(row.get('method'),str) or not row['method'].strip() or not isinstance(row.get('path'),str) or not row['path'].startswith('/'):
        raise ValueError('invalid method or path')
    for key in ('status','duration_ms'):
        if isinstance(row.get(key),bool) or not isinstance(row.get(key),int): raise ValueError(f'invalid {key}')
    if row['status']<100 or row['status']>599 or row['duration_ms']<0: raise ValueError('invalid numeric field')
    return row
