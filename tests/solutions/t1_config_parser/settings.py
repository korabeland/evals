import re
NAME=re.compile(r'[A-Za-z_][A-Za-z0-9_-]*\Z')
def parse_settings(text):
    logical=[];pending='';continued=False
    for physical in text.splitlines():
        line=pending+physical.lstrip() if continued else physical
        count=len(line)-len(line.rstrip('\\'))
        continued=count%2==1
        if continued:pending=line[:-1]
        else:logical.append(line);pending=''
    if continued:raise ValueError('continuation')
    sections={};section='default'
    for raw in logical:
        line=raw.strip()
        if not line or line[0] in '#;':continue
        if line.startswith('['):
            if not line.endswith(']') or not NAME.fullmatch(line[1:-1].strip()):raise ValueError('section')
            section=line[1:-1].strip();sections.setdefault(section,{})
            continue
        if '=' not in line:raise ValueError('assignment')
        key,value=line.split('=',1);key=key.strip();value=value.strip()
        if not NAME.fullmatch(key):raise ValueError('key')
        if value[:1] in ('"',"'"):
            quote=value[0];result='';i=1;closed=False
            while i<len(value):
                char=value[i]
                if char==quote:
                    if value[i+1:].strip():raise ValueError('suffix')
                    closed=True;break
                if char=='\\':
                    i+=1
                    if i==len(value) or value[i] not in ('\\',quote):raise ValueError('escape')
                    char=value[i]
                result+=char;i+=1
            if not closed:raise ValueError('quote')
            value=result
        sections.setdefault(section,{})[key]=value
    return sections
