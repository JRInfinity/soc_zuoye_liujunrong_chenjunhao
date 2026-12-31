SCENES={
'C-B':('B','B',0),'C-H0':('H0','H0',0),'C-H1':('H1','H1',0),
'M-B-H0':('B','H0',0),'M-H0-B':('H0','B',0),'M-B-H1':('B','H1',0),'M-H1-B':('H1','B',0),
'H-B-H0':('B','H0',1),'H-H0-B':('H0','B',2),
'T-B-H0':('B','H0',3),'T-H0-B':('H0','B',3)}
LAYOUTS=tuple(SCENES)
TARGETS=((10000,30000),(5000,35000),(15000,25000),(10370,30370))
def bank_list(layout):
    return [i//2%2 if state=='B' else int(state[-1]) for state in SCENES[layout][:2] for i in range(1024)]
def target_times(layout):return TARGETS[SCENES[layout][2]]
