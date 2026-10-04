import copy

def integer(value):return type(value) is int

def event(value):
    if not isinstance(value,dict) or set(value)!= {'key','delta'} or not isinstance(value['key'],str) or not value['key'] or not integer(value['delta']):raise ValueError('event')
    return copy.deepcopy(value)

def validate(state):
    try:
        n,f,entries=state['next_id'],state['floor'],state['events']
        if not integer(n) or n<1 or not integer(f) or not 0<=f<n or not isinstance(entries,list):raise ValueError('state')
        previous=f
        for row in entries:
            if set(row)!= {'id','event'} or not integer(row['id']) or not previous<row['id']<n:raise ValueError('id')
            previous=row['id'];event(row['event'])
    except (KeyError,TypeError):raise ValueError('state')
    return state

class Operations:
    def append(self,value):
        value=event(value);state=self._load();identity=state['next_id']
        state['events'].append({'id':identity,'event':value});state['next_id']+=1;self._save(state);return identity
    def read(self,after=0):
        if not integer(after) or after<0:raise ValueError('after')
        return copy.deepcopy([r for r in self._load()['events'] if r['id']>after])
    def checkpoint(self,through):
        if not integer(through) or through<0:raise ValueError('through')
        state=self._load()
        if through>=state['next_id']:raise ValueError('through')
        state['floor']=max(state['floor'],through);state['events']=[r for r in state['events'] if r['id']>state['floor']];self._save(state)
