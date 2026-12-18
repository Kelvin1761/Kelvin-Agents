import screen

def test_adjustments_and_unknowns():
 b={('a',1):{'date':'2021-01-01','meeting':'a','race':1,'picks':[1,2,3], 'horses':[{'n':1,'raw':10},{'n':2,'raw':10},{'n':3,'raw':9}]}}
 features={('2021-01-01','a',1,1):{'j':True,'f':.2},('2021-01-01','a',1,2):{'j':None,'f':None}}
 c,n=screen.apply(b,features,-1,.5)
 assert n==2
 assert [h['raw'] for h in c[('a',1)]['horses']]==[9.1,10,9]
 assert c[('a',1)]['picks']==[2,1,3]
 assert b[('a',1)]['horses'][0]['raw']==10
