import heapq

def resolve(graph):
    if not isinstance(graph,dict): raise ValueError('graph must be an object')
    for name,deps in graph.items():
        if not isinstance(name,str) or not isinstance(deps,list): raise ValueError('invalid dependency graph')
        for dep in deps:
            if dep not in graph: raise ValueError(f'missing dependency {dep}')
    dependents={node:[] for node in graph}; remaining={node:len(set(deps)) for node,deps in graph.items()}
    for node,deps in graph.items():
        for dep in set(deps): dependents[dep].append(node)
    ready=[node for node,count in remaining.items() if count==0]; heapq.heapify(ready); result=[]
    while ready:
        node=heapq.heappop(ready); result.append(node)
        for parent in dependents[node]:
            remaining[parent]-=1
            if remaining[parent]==0: heapq.heappush(ready,parent)
    if len(result)!=len(graph): raise ValueError('dependency cycle detected')
    return result
