import csv, os, tempfile
from decimal import Decimal
from pathlib import Path
from .normalize import HEADER, normalize

def read(path):
    with open(path,newline='',encoding='utf-8') as f:
        reader=csv.DictReader(f,strict=True)
        if reader.fieldnames!=HEADER: raise ValueError('invalid headers')
        rows=[]
        for row in reader:
            if None in row or any(value is None for value in row.values()): raise ValueError('malformed row')
            rows.append(normalize(row))
        return rows
def merge(left,right):
    def aggregate(rows):
        data={}
        for row in rows:
            old=data.get(row['email'])
            if old:
                row={'email':row['email'],'name':old['name'],'amount':old['amount']+row['amount']}
            data[row['email']]=row
        return data
    left_rows=aggregate(read(left)); right_rows=aggregate(read(right)); merged={}
    for email in sorted(left_rows.keys() | right_rows.keys()):
        old=left_rows.get(email); new=right_rows.get(email)
        if old and new:
            merged[email]={'email':email,'name':new['name'] or old['name'],'amount':old['amount']+new['amount']}
        else:
            merged[email]=new or old
    return [merged[k] for k in merged]
def merge_files(left,right,output):
    rows=merge(left,right); p=Path(output); p.parent.mkdir(parents=True,exist_ok=True); fd,name=tempfile.mkstemp(dir=p.parent,text=True)
    try:
        with os.fdopen(fd,'w',newline='',encoding='utf-8') as f:
            w=csv.writer(f,lineterminator='\n'); w.writerow(HEADER)
            for row in rows: w.writerow([row['email'],row['name'],f"{row['amount']:.2f}"])
        os.replace(name,p)
    finally:
        if os.path.exists(name): os.unlink(name)
