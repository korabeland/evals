from collections import defaultdict
from .parser import parse
def summarize(lines):
    paths=defaultdict(lambda:{'count':0,'errors':0,'total_ms':0}); requests=errors=0
    for line in lines:
        if not line.strip(): continue
        row=parse(line); requests+=1; bad=row['status']>=500; errors+=bad; item=paths[row['path']]; item['count']+=1; item['errors']+=bad; item['total_ms']+=row['duration_ms']
    result={}
    for path,item in sorted(paths.items()):
        item['average_ms']=round(item['total_ms']/item['count'],2); result[path]=item
    return {'requests':requests,'errors':errors,'paths':result}
