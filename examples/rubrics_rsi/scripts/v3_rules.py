"""Model-authored bounded reward expressions, evaluated without eval/exec."""
import ast,hashlib,json,math,re
from collections import Counter
FEATURES={'missing_mass','extra_mass','typed_loss','order_loss','code_missing','code_type_loss','duplicate_mass','title_loss','invalid','length_ratio'}
def digest(x):return hashlib.sha256(json.dumps(x,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
def norm(x):return re.sub(r'\s+',' ',x).strip()
def features(pred,gold,count=1,status='ok'):
 p=pred.get('blocks',[]);g=gold.get('blocks',[]);pt=Counter(re.findall(r'\w+|[^\w\s]',' '.join(b['text'] for b in p)));gt=Counter(re.findall(r'\w+|[^\w\s]',' '.join(b['text'] for b in g)))
 common=sum((pt&gt).values());pn=sum(pt.values());gn=sum(gt.values())
 pc=Counter(norm(b['text']) for b in p);gc=Counter(norm(b['text']) for b in g)
 important=[b for b in g if b['kind'] not in ('paragraph','quote')];code=[b for b in g if b['kind']=='code' and len(norm(b['text']))>=32]
 typed=lambda b:any(norm(x['text'])==norm(b['text']) and x['kind']==b['kind'] and x.get('heading_level')==b.get('heading_level') and x.get('list_type')==b.get('list_type') for x in p)
 indices=[next((j for j,x in enumerate(p) if norm(x['text'])==norm(b['text'])),None) for b in g];matched=[i for i in indices if i is not None]
 return dict(missing_mass=1-common/max(1,gn),extra_mass=1-common/max(1,pn),typed_loss=sum(not typed(b) for b in important)/max(1,len(important)),
  order_loss=sum(a>b for a,b in zip(matched,matched[1:]))/max(1,len(matched)-1),code_missing=sum(pc[norm(b['text'])]==0 for b in code)/max(1,len(code)),
  code_type_loss=sum(pc[norm(b['text'])]>0 and not typed(b) for b in code)/max(1,len(code)),duplicate_mass=sum(max(0,n-gc[t]) for t,n in pc.items() if gc[t]>0)/max(1,len(p)),
  title_loss=float(norm(pred.get('title','')).rstrip('¶')!=norm(gold.get('title','')).rstrip('¶')),invalid=float(count!=1 or not p),length_ratio=min(4.,pn/max(1,gn)))
def validate(candidate):
 if not isinstance(candidate,dict) or not isinstance(candidate.get('expression'),str):raise ValueError('expression required')
 if candidate.get('credit') not in ('all_edit','last_edit'):raise ValueError('credit')
 tree=ast.parse(candidate['expression'],mode='eval')
 nodes=list(ast.walk(tree))
 allowed=(ast.Expression,ast.BinOp,ast.UnaryOp,ast.Add,ast.Sub,ast.Mult,ast.Div,ast.USub,ast.UAdd,ast.Name,ast.Load,ast.Constant,ast.Call)
 if len(nodes)>100 or any(not isinstance(n,allowed) for n in nodes):raise ValueError('expression syntax')
 for n in nodes:
  if isinstance(n,ast.Name) and n.id not in FEATURES|{'min','max','abs'}:raise ValueError('unknown feature')
  if isinstance(n,ast.Constant) and (type(n.value) not in (int,float) or not math.isfinite(n.value) or abs(n.value)>10):raise ValueError('constant')
  if isinstance(n,ast.Call) and (not isinstance(n.func,ast.Name) or n.func.id not in ('min','max','abs') or n.keywords or not 1<=len(n.args)<=4):raise ValueError('function')
  if isinstance(n,ast.Call) and ((n.func.id=='abs' and len(n.args)!=1) or (n.func.id in ('min','max') and len(n.args)<2)):raise ValueError('function arity')
 return tree
def value(candidate,f):
 def run(n):
  if isinstance(n,ast.Expression):return run(n.body)
  if isinstance(n,ast.Constant):return n.value
  if isinstance(n,ast.Name):return f[n.id]
  if isinstance(n,ast.UnaryOp):return -run(n.operand) if isinstance(n.op,ast.USub) else run(n.operand)
  if isinstance(n,ast.Call):return {'min':min,'max':max,'abs':abs}[n.func.id](*[run(a) for a in n.args])
  a,b=run(n.left),run(n.right)
  if isinstance(n.op,ast.Add):return a+b
  if isinstance(n.op,ast.Sub):return a-b
  if isinstance(n.op,ast.Mult):return a*b
  return a/b if abs(b)>1e-9 else 0.
 v=run(validate(candidate))
 if not math.isfinite(v):raise ValueError('nonfinite')
 return min(.1,max(0.,float(v)))
def terms(decisions,credit,index,candidate):
 import reward_core
 base=reward_core.terms(decisions,credit,index);ids=[]
 for j,d in enumerate(decisions):
  if len(d['options'])>1 and d['options'][d['index']]['action'] in ('revise_rule','select_container','add_exclusion','remove_exclusion'):ids.append(j)
 if candidate['credit']=='last_edit':ids=ids[-1:]
 for j in ids:base[j]=base.get(j,0.)+.2*credit['source_advantages'][index]/len(ids)
 return {j:v for j,v in base.items() if abs(v)>1e-9}
