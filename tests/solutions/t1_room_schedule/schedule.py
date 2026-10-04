def assign_rooms(intervals):
    for pair in intervals:
        if not isinstance(pair,(list,tuple)) or len(pair)!=2 or any(type(v) is not int for v in pair) or pair[0]>=pair[1]:raise ValueError('interval')
    result=[None]*len(intervals);ends=[]
    for index in sorted(range(len(intervals)),key=lambda i:(*intervals[i],i)):
        start,end=intervals[index]
        room=next((i for i,value in enumerate(ends) if value<=start),len(ends))
        if room==len(ends):ends.append(end)
        else:ends[room]=end
        result[index]=room
    return result
