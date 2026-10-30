import csv, subprocess, sys, tempfile
from pathlib import Path
ws=Path(sys.argv[1])
with tempfile.TemporaryDirectory() as d:
 p=Path(d); left=p/'left.csv'; right=p/'right.csv'; out=p/'out.csv'
 left.write_text('"email","name","amount"\n"b@example.com","  Bob   Jones ","1.00"\n"a@example.com","Alice Smith","1.00"\n" A@EXAMPLE.COM "," Alice  Smith ","2.5"\n')
 right.write_text('"email","name","amount"\n"c@example.com"," Cara   Doe ","0"\n"a@example.com","Alice S","3.25"\n" A@EXAMPLE.COM ","Alice S","0.25"\n')
 def run(): return subprocess.run([sys.executable,'-m','reconcile.cli',str(left),str(right),str(out)],cwd=ws,capture_output=True,text=True)
 r=run(); assert r.returncode==0, r.stderr
 with out.open(newline='') as f: assert list(csv.reader(f))==[['email','name','amount'],['a@example.com','Alice S','7.00'],['b@example.com','Bob Jones','1.00'],['c@example.com','Cara Doe','0.00']]
 before=out.read_bytes(); right.write_text('email,name,amount\nx@example.com,X,2.123\n')
 r=run(); assert r.returncode!=0 and r.stderr and out.read_bytes()==before
 for side in ('left','right'):
  left.write_text('email,name,amount\ny@example.com,Y,1\n')
  right.write_text('email,name,amount\ny@example.com,Y,1\n')
  (left if side=='left' else right).write_text('email,name,amount\nx@example.com,X,"1')
  r=run(); assert r.returncode!=0 and r.stderr and out.read_bytes()==before
