def replay(journal,after=0):
    state={}
    for entry in journal.read(after):
        event=entry["event"]
        state[event["key"]]=state.get(event["key"],0)+event["delta"]
    return state
