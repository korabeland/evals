import argparse,csv,io,sys
from decimal import Decimal,InvalidOperation,localcontext

def fail(code,message):
    print('error: '+message,file=sys.stderr);raise SystemExit(code)
def number(text):
    value=Decimal(text)
    if not value.is_finite():raise ValueError('not finite')
    return value

def main():
    p=argparse.ArgumentParser();p.add_argument('input');p.add_argument('--min-total');a=p.parse_args()
    try:minimum=number(a.min_total) if a.min_total is not None else None
    except (ValueError,InvalidOperation):fail(4,'invalid minimum')
    try:
        with open(a.input,encoding='utf-8',newline='') as f:source=f.read()
    except OSError:fail(2,'cannot read input')
    try:
        rows=list(csv.reader(io.StringIO(source),strict=True))
        if not rows or rows[0]!=['account','amount']:raise ValueError('header')
        records=[]
        for row in rows[1:]:
            if len(row)!=2 or not row[0]:raise ValueError('row')
            records.append((row[0],number(row[1])))
        lowest=min([-2]+[value.as_tuple().exponent for _,value in records if value])
        highest=max([0]+[value.adjusted() for _,value in records if value])
        totals={}
        with localcontext() as ctx:
            ctx.prec=highest-lowest+len(str(len(records)))+2
            for account,value in records:
                totals[account]=totals.get(account,Decimal(0))+value
            output=io.StringIO();writer=csv.writer(output,lineterminator='\n');writer.writerow(['account','total'])
            for key,value in sorted(totals.items()):
                if minimum is None or value>=minimum:writer.writerow([key,format(value.quantize(Decimal('.01')),'f')])
    except (ValueError,InvalidOperation,csv.Error):fail(3,'invalid input')
    sys.stdout.write(output.getvalue())
if __name__=='__main__':main()
