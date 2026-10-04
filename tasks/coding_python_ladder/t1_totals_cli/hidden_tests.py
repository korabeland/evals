import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])

import csv,io,subprocess,tempfile
from decimal import Decimal,ROUND_HALF_EVEN
ws=Path(sys.argv[1]); cli=ws/'totals.py'
def run(path,*args):
    return subprocess.run([sys.executable,str(cli),str(path),*args],capture_output=True,text=True)
with tempfile.TemporaryDirectory() as temp:
    p=Path(temp)/'input.csv'
    for i in range(45):
        records=[('b',str(i)+'.005'),('a,quoted','-0.005'),('b','0.010'),('z','-2.50')]
        buf=io.StringIO(); w=csv.writer(buf,lineterminator='\n');w.writerow(['account','amount']);w.writerows(records);p.write_text(buf.getvalue())
        totals={}
        for key,value in records:totals[key]=totals.get(key,Decimal(0))+Decimal(value)
        for args,minimum in [((),None),(('--min-total','0'),Decimal(0))]:
            out=io.StringIO();w=csv.writer(out,lineterminator='\n');w.writerow(['account','total'])
            w.writerows((k,format(v.quantize(Decimal('.01'),rounding=ROUND_HALF_EVEN),'f')) for k,v in sorted(totals.items()) if minimum is None or v>=minimum)
            result=run(p,*args);assert (result.returncode,result.stdout,result.stderr)==(0,out.getvalue(),'')
    for amount,total,included in [('1','1.00',True),('-1','-1.00',False),
                                 ('0.499999999999999999999999999999','0.50',False),
                                 ('1e-200','0.00',False)]:
        p.write_text(f'account,amount\ncancel,1e200\ncancel,{amount}\ncancel,-1e200\n')
        for args,expected in [((),'account,total\ncancel,'+total+'\n'),
                              (('--min-total','0.5'),'account,total\n'+('cancel,'+total+'\n' if included else ''))]:
            r=run(p,*args);assert (r.returncode,r.stdout,r.stderr)==(0,expected,'')
    p.write_text('account,amount\nlarge,1e200\n')
    r=run(p);assert (r.returncode,r.stdout,r.stderr)==(0,'account,total\nlarge,1'+'0'*200+'.00\n','')
    for bad in ['', 'amount,account\na,1\n','account,amount\n,1\n','account,amount\na,nan\n','account,amount\na,inf\n','account,amount\na,1,2\n','account,amount\n\n','account,amount\na\n','account,amount\n"unterminated,1\n']:
        p.write_text(bad);r=run(p);assert (r.returncode,r.stdout,r.stderr)==(3,'','error: invalid input\n'),(bad,r)
    p.write_text('account,amount\n');r=run(p);assert r.returncode==0 and r.stdout=='account,total\n'
    r=run(Path(temp)/'absent');assert (r.returncode,r.stdout,r.stderr)==(2,'','error: cannot read input\n')
    r=run(p,'--min-total','nan');assert (r.returncode,r.stdout,r.stderr)==(4,'','error: invalid minimum\n')
